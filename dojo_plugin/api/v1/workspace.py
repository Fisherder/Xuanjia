import hmac
import logging
import os
import hashlib
import base64
import datetime
import re
import uuid

import docker.errors

from flask_restx import Namespace, Resource
from flask import abort, request, session
from sqlalchemy import or_
from CTFd.models import Users, db
from CTFd.utils.user import get_current_user, is_admin
from CTFd.utils.decorators import admins_only, authed_only

logger = logging.getLogger(__name__)

from ...models import LearningAttempts, LearningAuditEvents, TeachingArtifacts, DojoAdmins
from ...agent_runtime.artifacts import artifact_for_viewer, current_artifact_revision
from ...agent_runtime.scope import ScopeError, build_scope
from ...product.contracts import error_envelope, success_envelope
from ...utils import get_current_container, container_password, user_node
from ...utils.background_stats import publish_stat_event
from ...utils.request_logging import get_trace_id
from ...utils.workspace import start_on_demand_service, reset_home
from ...pages.workspace import forward_workspace, forward_port, forward_short_port, _challenge_for_running_container
from ...utils.dojo import get_current_dojo_challenge
from ...config import WORKSPACE_SECRET, WORKSPACE_SESSION_SECONDS
from ...runtime_profiles import container_runtime_profile
from ...assignment_workspaces import coding_workspace_options
from ...workspace_lifecycle import normalize_lifecycle_runtime_env, resolve_clipboard_policy
from .workspace_tokens import (
    issue_desktop_capability_token,
    sign_workspace_policy_claim,
    verify_workspace_policy_claim,
)


workspace_namespace = Namespace(
    "workspace", description="Endpoint to manage workspace iframe urls"
)


def _workspace_demo_view(artifact, user, challenge, teacher):
    if artifact.artifact_type not in {"simulation", "attack-defense-scene", "interactive-lesson"}:
        return None
    if artifact.status not in {"DRAFT", "PERSONAL_DRAFT", "PUBLISHED", "CHANGES_REQUESTED"}:
        return None
    owned = artifact.owner_id == user.id
    published = bool(challenge and artifact.dojo_id == challenge.dojo_id
                     and artifact.status == "PUBLISHED" and artifact.self_workspace_id is None)
    if not published and not (owned and (artifact.self_workspace_id is not None or teacher)):
        return None
    role = "teacher" if owned and teacher and artifact.self_workspace_id is None else "student"
    try:
        artifact_for_viewer(artifact.id, user)
        build_scope(user, role=role, dojo_id=artifact.dojo_id,
                    module_index=artifact.module_index, workspace_id=artifact.self_workspace_id)
    except ScopeError:
        return None
    if artifact.artifact_type == "interactive-lesson":
        revision = current_artifact_revision(artifact)
        content = (revision.content or {}) if revision else {}
        if not isinstance(content, dict):
            return None
        lesson = content.get("lesson", content)
        items = lesson.get("artifacts") if isinstance(lesson, dict) else None
        if not isinstance(items, list) or not any(
            isinstance(item, dict) and isinstance(item.get("content"), dict)
            and item["content"].get("renderingMode") == "cinematic-v1"
            for item in items
        ):
            return None
    same_module = bool(challenge and artifact.dojo_id == challenge.dojo_id
                       and artifact.module_index == challenge.module_index)
    return {
        "id": artifact.id,
        "title": artifact.title,
        "source": "本章节" if published and same_module else "本课程" if published else "我的创作",
        "role": role,
        "dojoId": artifact.dojo_id,
        "moduleIndex": artifact.module_index,
        "workspaceId": artifact.self_workspace_id,
        "url": f"/learning/artifacts/{artifact.id}",
        "priority": 0 if same_module else 1 if published else 2,
    }


@workspace_namespace.route("/demos")
class WorkspaceDemos(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        challenge = get_current_dojo_challenge() or _challenge_for_running_container(user)
        teacher = bool(getattr(user, "type", None) == "admin"
                       or DojoAdmins.query.filter_by(user_id=user.id).first())
        criteria = TeachingArtifacts.owner_id == user.id
        if challenge:
            criteria = or_(criteria, (TeachingArtifacts.dojo_id == challenge.dojo_id)
                           & (TeachingArtifacts.status == "PUBLISHED")
                           & (TeachingArtifacts.self_workspace_id.is_(None)))
        rows = (TeachingArtifacts.query.filter(criteria,
                TeachingArtifacts.artifact_type.in_(["simulation", "attack-defense-scene", "interactive-lesson"]),
                TeachingArtifacts.status.in_(["DRAFT", "PERSONAL_DRAFT", "PUBLISHED", "CHANGES_REQUESTED"]))
                .order_by(TeachingArtifacts.updated.desc()).limit(100).all())
        items = [item for row in rows if (item := _workspace_demo_view(row, user, challenge, teacher))]
        items.sort(key=lambda item: item["priority"])
        for item in items:
            item.pop("priority")
        return {"success": True, "artifacts": items}

_ADMIN_RUNTIME_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def _product_request_id():
    request_id = str(get_trace_id() or "").strip()
    return uuid.uuid4().hex if request_id in {"", "NONE", "LOCAL"} else request_id[:64]


def _runtime_audit(actor, target, *, outcome, request_id, idempotency_key, details=None):
    event = LearningAuditEvents(
        actor_id=actor.id,
        action="admin.runtime.stop",
        resource_type="workspace_runtime",
        resource_id=str(target.id),
        outcome=outcome,
        details={
            "requestId": request_id,
            "idempotencyKey": idempotency_key,
            "targetUserId": target.id,
            **(details or {}),
        },
    )
    db.session.add(event)
    return event


def _runtime_replay(actor_id, target_id, idempotency_key):
    # JSON implementations differ between the supported development and
    # production databases. Keep the SQL query indexed and bounded, then
    # compare the non-secret idempotency value in Python.
    events = (
        LearningAuditEvents.query.filter_by(
            actor_id=actor_id,
            action="admin.runtime.stop",
            resource_type="workspace_runtime",
            resource_id=str(target_id),
        )
        .order_by(LearningAuditEvents.created.desc())
        .limit(50)
        .all()
    )
    return next(
        (
            event
            for event in events
            if str((event.details or {}).get("idempotencyKey") or "")
            == idempotency_key
        ),
        None,
    )


def _workspace_expiration(container):
    raw = container.labels.get("dojo.expires_at")
    try:
        expires_at = datetime.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        created = (container.attrs or {}).get("Created")
        try:
            created_at = datetime.datetime.fromisoformat(str(created).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None, None
        expires_at = created_at + datetime.timedelta(seconds=WORKSPACE_SESSION_SECONDS)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=datetime.timezone.utc)
    now = datetime.datetime.now(datetime.timezone.utc)
    return expires_at.isoformat().replace("+00:00", "Z"), max(
        0, int((expires_at - now).total_seconds())
    )

@workspace_namespace.route("/ssh")
class WorkspaceSSH(Resource):
    @authed_only
    def get(self):
        from ...models import SSHKeys
        from ...utils.workspace_ssh import connection_instructions
        user = get_current_user()
        container = get_current_container(user)
        challenge = None
        ready = False
        if container is not None and container.status == "running":
            challenge = {"dojo_id": container.labels.get("dojo.dojo_id"),
                         "module_id": container.labels.get("dojo.module_id"),
                         "challenge_id": container.labels.get("dojo.challenge_id")}
            try:
                container.get_archive("/run/dojo/var/ready")
                ready = True
            except docker.errors.NotFound:
                pass
        return {"success": True, **connection_instructions(user.id),
                "key_count": SSHKeys.query.filter_by(user_id=user.id).count(),
                "active": container is not None, "ready": ready,
                "current_challenge": challenge,
                "routing": "public-key-to-current-user-workspace",
                "guest_type": container_runtime_profile(container).id if container else None}


@workspace_namespace.route("")
class view_desktop(Resource):
    @authed_only
    def get(self):
        user_id = request.args.get("user")
        password = request.args.get("password")
        service = request.args.get("service", None)
        port = request.args.get("port", None)

        if user_id and not password and not is_admin():
            abort(403)

        user = get_current_user() if not user_id else Users.query.filter_by(id=int(user_id)).first_or_404()
        container = get_current_container(user)
        if not container:
            return {"success": False, "active": False}
        expires_at, remaining_seconds = _workspace_expiration(container)

        # Get current challenge information from container labels
        challenge_info = None
        if container.labels.get("dojo.challenge_id"):
            challenge_info = {
                "dojo_id": container.labels.get("dojo.dojo_id"),
                "module_id": container.labels.get("dojo.module_id"),
                "challenge_id": container.labels.get("dojo.challenge_id")
            }


        elif not service or not port:
            return {"success": False, "active": True, "current_challenge": challenge_info}

        if not WORKSPACE_SECRET:
            abort(500)
            return

        container_id = container.id[:12]
        message = container_id

        node = user_node(user)
        if node is not None and node != 0:
            message = f"{container_id}:192.168.42.{node + 1}"

        digest = hmac.new(
            WORKSPACE_SECRET.encode(),
            message.encode(),
            hashlib.sha256
        ).digest()

        signature = base64.urlsafe_b64encode(digest).decode()

        view_only = False
        iframe_src = None
        web_url = None
        desktop_capability = None
        vnc_password = None
        clipboard_policy = resolve_clipboard_policy(container, user=user)
        exam_mode = clipboard_policy in {"locked", "flag_only"} or str(
            (container.labels or {}).get("dojo.exam_mode") or ""
        ).strip().lower() in {"1", "true", "yes", "on"}
        policy_claim = sign_workspace_policy_claim(
            container_id=container_id,
            clipboard_policy=clipboard_policy,
            exam_mode=exam_mode,
            secret=WORKSPACE_SECRET,
        )
        _cache_workspace_policy(container_id, clipboard_policy=clipboard_policy, exam_mode=exam_mode)
        legacy_password_in_url = str(
            os.getenv("DOJO_WORKSPACE_LEGACY_VNC_PASSWORD_URL", "0")
        ).strip().lower() in {"1", "true", "yes", "on"}

        if not service == "desktop":
            if user_id and not is_admin():
                abort(403)

        if service:
            if service == "desktop":
                interact_password = container_password(container, "desktop", "interact")
                view_password = container_password(container, "desktop", "view")

                if user_id and password:
                    if not hmac.compare_digest(password, interact_password) and not hmac.compare_digest(password, view_password):
                        abort(403)
                    legacy_pw = password[:8]
                else:
                    legacy_pw = interact_password[:8]

                view_only = user_id is not None
                service_param = "~".join(("desktop", str(user.id), container_password(container, "desktop")))
                desktop_capability = issue_desktop_capability_token(
                    user_id=user.id,
                    container_id=container_id,
                    service="desktop",
                    view_only=view_only,
                    clipboard_policy=clipboard_policy,
                    exam_mode=exam_mode,
                    secret=WORKSPACE_SECRET,
                )

                vnc_params = {
                    "autoconnect": 1,
                    "reconnect": 1,
                    "reconnect_delay": 200,
                    "resize": container_runtime_profile(container).desktop_resize,
                    "path": forward_workspace(service=service_param, service_path="websockify", signature=signature, message=message, include_host=False),
                    "view_only": int(view_only),
                    "cap": desktop_capability["token"],
                }
                vnc_password = legacy_pw
                if legacy_password_in_url:
                    vnc_params["password"] = legacy_pw
                iframe_src = forward_workspace(service=service_param, service_path="vnc.html", signature=signature, message=message, **vnc_params)

            elif service == "desktop-windows":
                service_param = "~".join(("desktop-windows", str(user.id), container_password(container, "desktop-windows")))
                desktop_capability = issue_desktop_capability_token(
                    user_id=user.id,
                    container_id=container_id,
                    service="desktop-windows",
                    view_only=view_only,
                    clipboard_policy=clipboard_policy,
                    exam_mode=exam_mode,
                    secret=WORKSPACE_SECRET,
                )
                vnc_params = {
                    "autoconnect": 1,
                    "reconnect": 1,
                    "reconnect_delay": 200,
                    "resize": "scale",
                    "path": forward_workspace(service=service_param, service_path="websockify", signature=signature, message=message, include_host=False),
                    "cap": desktop_capability["token"],
                }
                vnc_password = container_password(container, "desktop-windows", "interact")[:8]
                if legacy_password_in_url:
                    vnc_params["password"] = vnc_password
                iframe_src = forward_workspace(service=service_param, service_path="vnc.html", signature=signature, message=message, **vnc_params)
            elif service == "code":
                try:
                    launch_options = coding_workspace_options(container, fallback=coding_workspace_folder(user))
                except ValueError as error:
                    return {"success": False, "active": True, "error": str(error)}, 409
                iframe_src = forward_workspace(
                    service=service,
                    service_path="",
                    signature=signature,
                    message=message,
                    **launch_options,
                )
            else:
                iframe_src = forward_workspace(service=service, service_path="", signature=signature, message=message)

            if start_on_demand_service(user, service) is False:
                return {"success": False, "active": True, "error": f"无法启动工作区服务：{service}"}
        elif port:
            bootstrap_url, _ = forward_short_port(
                port=port,
                service_path="",
                user=user,
                signature=signature,
                message=message,
            )
            iframe_src = forward_port(port=port, signature=signature, message=message, user=user)
            web_url = bootstrap_url

        return {
            "success": True,
            "active": True,
            "iframe_src": iframe_src,
            "web_url": web_url,
            "service": service,
            "workspace_id": container_id,
            "csrf_nonce": session.get("nonce"),
            "runtime_environment": container_runtime_profile(container).id,
            "runtime_env": normalize_lifecycle_runtime_env(container),
            "clipboard_policy": clipboard_policy,
            "exam_mode": exam_mode,
            "policy_claim": policy_claim,
            "desktop_capability": desktop_capability,
            "vnc_password": vnc_password,
            "view_only": view_only,
            "port": port,
            "setPort": os.getenv("DOJO_ENV") == "development",
            "current_challenge": challenge_info,
            "expires_at": expires_at,
            "remaining_seconds": remaining_seconds,
            "preserves_home_on_close": True,
        }


@workspace_namespace.route("/admin/runtimes/<int:user_id>/stop")
class AdminRuntimeStop(Resource):
    @admins_only
    def post(self, user_id):
        request_id = _product_request_id()
        actor = get_current_user()
        target = Users.query.get(user_id)
        if target is None:
            return error_envelope(
                "RUNTIME_OWNER_NOT_FOUND",
                "该运行环境所属账号已不存在，请刷新列表后重试。",
                request_id=request_id,
                status=404,
                recovery={"label": "刷新运行环境列表", "href": "/admin/desktops"},
            ), 404

        body = request.get_json(silent=True) or {}
        header_key = str(request.headers.get("Idempotency-Key") or "").strip()
        body_key = str(body.get("idempotencyKey") or "").strip()
        idempotency_key = header_key or body_key
        if header_key and body_key and header_key != body_key:
            return error_envelope(
                "IDEMPOTENCY_KEY_MISMATCH",
                "请求头与请求体中的幂等键不一致，请勿重复提交。",
                request_id=request_id,
                status=409,
            ), 409
        if not _ADMIN_RUNTIME_IDEMPOTENCY_RE.fullmatch(idempotency_key):
            return error_envelope(
                "IDEMPOTENCY_KEY_REQUIRED",
                "停止环境需要有效的幂等键，以便网络中断后安全重试。",
                request_id=request_id,
                status=422,
                field_errors=[{
                    "field": "idempotencyKey",
                    "message": "请提供 8 至 128 位字母、数字或 . _ : -。",
                }],
            ), 422

        replay = _runtime_replay(actor.id, target.id, idempotency_key)
        if replay is not None and replay.outcome in {"ALLOW", "NOOP"}:
            stored = dict((replay.details or {}).get("result") or {})
            stored.update({"replayed": True, "auditEventId": replay.id})
            return success_envelope(
                stored,
                request_id=request_id,
                meta={"idempotentReplay": True},
            )

        confirmation = str(body.get("confirmUser") or "").strip()
        if body.get("confirmed") is not True or confirmation != target.name:
            return error_envelope(
                "RUNTIME_STOP_CONFIRMATION_REQUIRED",
                "请输入完整账号名称并确认影响范围后再停止环境。",
                request_id=request_id,
                status=422,
                field_errors=[{
                    "field": "confirmUser",
                    "message": f"请输入“{target.name}”。",
                }],
                recovery={"label": "返回运行环境列表", "href": "/admin/desktops"},
            ), 422

        try:
            container = get_current_container(target)
        except docker.errors.DockerException:
            _runtime_audit(
                actor,
                target,
                outcome="FAIL",
                request_id=request_id,
                idempotency_key=idempotency_key,
                details={"reasonCode": "RUNTIME_NODE_UNAVAILABLE"},
            )
            db.session.commit()
            return error_envelope(
                "RUNTIME_NODE_UNAVAILABLE",
                "暂时无法连接运行节点，环境状态没有被改写。",
                request_id=request_id,
                status=503,
                retryable=True,
                recovery={"label": "使用同一请求安全重试", "href": "/admin/desktops"},
            ), 503

        if container is None:
            result_data = {
                "userId": target.id,
                "userName": target.name,
                "state": "stopped",
                "alreadyStopped": True,
                "message": "该运行环境此前已经停止，列表状态可以安全刷新。",
            }
            event = _runtime_audit(
                actor,
                target,
                outcome="NOOP",
                request_id=request_id,
                idempotency_key=idempotency_key,
                details={"reasonCode": "ALREADY_STOPPED", "result": result_data},
            )
            db.session.commit()
            result_data["auditEventId"] = event.id
            return success_envelope(result_data, request_id=request_id)

        labels = dict(container.labels or {})
        runtime_snapshot = {
            "courseId": str(labels.get("dojo.dojo_id") or "")[:128] or None,
            "moduleId": str(labels.get("dojo.module_id") or "")[:128] or None,
            "challengeId": str(labels.get("dojo.challenge_id") or "")[:128] or None,
            "containerId": str(container.id or "")[:12] or None,
        }
        try:
            # Reuse the same lifecycle cleanup as a learner-requested stop so
            # node placement and ephemeral volumes remain consistent.
            from .docker import remove_container

            remove_container(target)
            try:
                container.reload()
            except docker.errors.NotFound:
                pass
            else:
                raise RuntimeError("container-still-present")

            attempt_user_id = labels.get("dojo.as_user_id") or target.id
            try:
                attempt_user_id = int(attempt_user_id)
            except (TypeError, ValueError):
                attempt_user_id = target.id
            attempt = (
                LearningAttempts.query.filter_by(user_id=attempt_user_id)
                .filter(LearningAttempts.status.in_(["ACTIVE", "RUNNING", "PROVISIONING"]))
                .order_by(LearningAttempts.started.desc())
                .first()
            )
            if attempt is not None:
                attempt.status = "STOPPED"
                attempt.completed = datetime.datetime.utcnow()
            publish_stat_event("container_stats_update", {})
            result_data = {
                "userId": target.id,
                "userName": target.name,
                "state": "stopped",
                "alreadyStopped": False,
                "message": "运行环境已停止，学习记录与已保存文件保持不变。",
            }
            event = _runtime_audit(
                actor,
                target,
                outcome="ALLOW",
                request_id=request_id,
                idempotency_key=idempotency_key,
                details={"before": runtime_snapshot, "after": {"state": "stopped"}, "result": result_data},
            )
            db.session.commit()
            result_data["auditEventId"] = event.id
            return success_envelope(result_data, request_id=request_id)
        except Exception:
            db.session.rollback()
            _runtime_audit(
                actor,
                target,
                outcome="FAIL",
                request_id=request_id,
                idempotency_key=idempotency_key,
                details={"reasonCode": "RUNTIME_STOP_FAILED", "before": runtime_snapshot},
            )
            db.session.commit()
            return error_envelope(
                "RUNTIME_STOP_FAILED",
                "运行环境未能确认停止，请依据请求编号排查后使用同一请求重试。",
                request_id=request_id,
                status=503,
                retryable=True,
                recovery={"label": "刷新并重试", "href": "/admin/desktops"},
            ), 503


@workspace_namespace.route("/reset_home")
class ResetHome(Resource):
    @authed_only
    def post(self):
        user = get_current_user()

        if not get_current_container(user):
            return {"success": False, "error": "未找到正在运行的工作区。请先启动题目后重试。"}

        try:
            reset_home(user.id)
        except AssertionError as e:
            return {"success": False, "error": f"重置失败：{e}"}

        return {"success": True, "message": "Home 目录已成功重置。"}


def _cache_workspace_policy(container_id, *, clipboard_policy, exam_mode):
    try:
        from ...workspace_prewarm import get_workspace_redis
        import json as _json

        get_workspace_redis(decode_responses=True).setex(
            f"workspace:policy:{str(container_id)[:12]}",
            43200,
            _json.dumps({"clipboardPolicy": clipboard_policy, "examMode": bool(exam_mode)}),
        )
    except Exception:
        pass


def _read_cached_workspace_policy(container_id):
    try:
        from ...workspace_prewarm import get_workspace_redis
        import json as _json

        raw = get_workspace_redis(decode_responses=True).get(f"workspace:policy:{str(container_id)[:12]}")
        if raw:
            parsed = _json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
    except Exception:
        pass
    return None


def _clipboard_policy_allows(policy: str, direction: str, *, flag_only_request: bool = False) -> bool:
    normalized = str(policy or "bidirectional").strip().lower()
    if normalized == "bidirectional":
        return True
    if normalized == "guest_to_host_only":
        return direction == "guest_to_host"
    if normalized == "flag_only":
        return direction == "guest_to_host" and flag_only_request
    return False


@workspace_namespace.route("/type-text")
class WorkspaceTypeText(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        body = request.get_json(silent=True) or {}
        text = str(body.get("text") or "")
        container = get_current_container(user)
        if container is None:
            return error_envelope(
                "NO_WORKSPACE",
                "当前没有运行中的实验环境。",
                status=409,
                recovery={"label": "返回今天", "href": "/student"},
            ), 409
        policy = resolve_clipboard_policy(container, user=user)
        if not _clipboard_policy_allows(policy, "type_text"):
            return error_envelope(
                "CLIPBOARD_POLICY_DENIED",
                f"当前剪贴板策略（{policy}）禁止向实验环境注入文本。",
                status=403,
            ), 403
        from ...agent_runtime.guest_input import type_text_in_guest

        try:
            result = type_text_in_guest(container, text, clipboard_policy=policy)
        except PermissionError as exc:
            return error_envelope("CLIPBOARD_POLICY_DENIED", str(exc), status=403), 403
        except ValueError as exc:
            return error_envelope(
                "TYPE_TEXT_FAILED",
                str(exc),
                status=400,
                recovery={"label": "打开实验环境", "href": "/workspace"},
            ), 400
        return success_envelope({"typed": len(text), "exitCode": result.get("exitCode"), "backend": result.get("backend")})


def _clipboard_workspace_matches(container, body=None):
    requested = (body or {}).get("workspaceId") or request.args.get("workspaceId")
    return not requested or (isinstance(requested, str) and re.fullmatch(r"[0-9a-f]{12}",requested) and hmac.compare_digest(requested, container.id[:12]))


@workspace_namespace.route("/clipboard")
class WorkspaceClipboard(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        container = get_current_container(user)
        if container is None:
            return error_envelope(
                "NO_WORKSPACE",
                "当前没有运行中的实验环境。",
                status=409,
                recovery={"label": "返回今天", "href": "/student"},
            ), 409
        if not _clipboard_workspace_matches(container):
            return error_envelope("WORKSPACE_CHANGED", "实验环境已变化，请重新连接后再复制。", status=409), 409
        policy = resolve_clipboard_policy(container, user=user)
        from ...agent_runtime.guest_clipboard import read_guest_clipboard, verified_flag, clipboard_capabilities, clipboard_keymap

        if request.args.get("capabilities") == "1":
            capabilities = clipboard_capabilities(container)
            return success_envelope({
                **capabilities,
                **clipboard_keymap(container, capabilities.get("backend")),
                "clipboardPolicy": policy,
                "available": bool(capabilities.get("available")) and policy != "locked",
                "workspaceId": container.id[:12],
            })
        is_flag_only = str(request.args.get("flag_only") or "").strip().lower() in {"1", "true", "yes"}
        if not _clipboard_policy_allows(policy, "guest_to_host", flag_only_request=is_flag_only):
            return error_envelope(
                "CLIPBOARD_POLICY_DENIED",
                f"当前剪贴板策略（{policy}）禁止读取实验环境剪贴板。",
                status=403,
            ), 403
        flag = verified_flag(container)
        if is_flag_only:
            return success_envelope({"available": flag is not None, "flag": flag, "flagOnly": True, "clipboardPolicy": policy})
        try:
            state = read_guest_clipboard(container, clipboard_policy=policy)
        except PermissionError as exc:
            return error_envelope("CLIPBOARD_POLICY_DENIED", str(exc), status=403), 403
        except ValueError as error:
            return error_envelope("CLIPBOARD_READ_FAILED", str(error), status=409), 409
        return success_envelope(
            {
                "available": bool(state.get("available")),
                "reason": state.get("reason"),
                "text": state.get("text") or "",
                "flag": flag,
                "backend": state.get("backend"),
                "clipboardPolicy": policy,
                "maxBytes": 65536,
                "workspaceId": container.id[:12],
            }
        )

    @authed_only
    def post(self):
        user = get_current_user()
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return error_envelope("CLIPBOARD_INVALID_INPUT", "剪贴板请求格式无效", status=400), 400
        text = body.get("text")
        container = get_current_container(user)
        if container is None:
            return error_envelope(
                "NO_WORKSPACE",
                "当前没有运行中的实验环境。",
                status=409,
                recovery={"label": "返回今天", "href": "/student"},
            ), 409
        if not _clipboard_workspace_matches(container, body):
            return error_envelope("WORKSPACE_CHANGED", "实验环境已变化，请重新连接后再粘贴。", status=409), 409
        policy = resolve_clipboard_policy(container, user=user)
        if not _clipboard_policy_allows(policy, "host_to_guest"):
            return error_envelope(
                "CLIPBOARD_POLICY_DENIED",
                f"当前剪贴板策略（{policy}）禁止向实验环境粘贴内容。",
                status=403,
            ), 403
        from ...agent_runtime.guest_clipboard import write_guest_clipboard

        try:
            result = write_guest_clipboard(container, text, clipboard_policy=policy)
        except PermissionError as exc:
            return error_envelope("CLIPBOARD_POLICY_DENIED", str(exc), status=403), 403
        except ValueError as exc:
            return error_envelope(
                "CLIPBOARD_WRITE_FAILED",
                str(exc),
                status=400,
                recovery={"label": "打开实验环境", "href": "/workspace"},
            ), 400
        return success_envelope({
            "characters": len(text),
            "bytes": result.get("bytes"),
            "backend": result.get("backend"),
            "pasteChord": result.get("pasteChord"),
            "clipboardPolicy": policy,
            "workspaceId": container.id[:12],
            "exitCode": result.get("exitCode"),
        })


@workspace_namespace.route("/policy/filebridge-auth")
class WorkspaceFilebridgeAuth(Resource):
    def get(self):
        original_uri = str(request.headers.get("X-Original-URI") or request.args.get("uri") or "")
        raw_container_id = str(
            request.headers.get("X-Workspace-Container-Id")
            or request.args.get("container_id")
            or request.args.get("containerId")
            or ""
        ).strip()
        container_id = raw_container_id.split(":", 1)[0][:12]
        if not container_id and original_uri:
            match = re.search(r"/(?:w|workspace)/([0-9a-f]{12})/", original_uri)
            if match:
                container_id = match.group(1)

        claim_token = (
            request.headers.get("X-Workspace-Policy-Claim")
            or request.cookies.get("aisecedu_workspace_policy")
            or request.args.get("policyClaim")
        )
        if claim_token:
            try:
                verified = verify_workspace_policy_claim(
                    claim_token,
                    expected_container_id=container_id or None,
                    secret=WORKSPACE_SECRET,
                )
            except ValueError:
                return (
                    error_envelope(
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        status=403,
                    ),
                    403,
                )
            if verified.get("examMode") or verified.get("clipboardPolicy") in {"locked", "flag_only"}:
                return (
                    error_envelope(
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        status=403,
                    ),
                    403,
                )
            return (
                success_envelope(
                    {
                        "allowed": True,
                        "containerId": verified["containerId"],
                        "clipboardPolicy": verified["clipboardPolicy"],
                        "examMode": False,
                    }
                ),
                200,
                {
                    "X-Workspace-Clipboard-Policy": verified["clipboardPolicy"],
                    "X-Workspace-Exam-Mode": "0",
                },
            )

        user = None
        try:
            user = get_current_user()
        except Exception:
            user = None

        if user is not None:
            container = get_current_container(user)
            if container is None:
                return error_envelope("NO_WORKSPACE", "当前没有运行中的实验环境。", status=409), 409
            if container_id and not hmac.compare_digest(container_id, container.id[:12]):
                return (
                    error_envelope(
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        status=403,
                    ),
                    403,
                )
            policy = resolve_clipboard_policy(container, user=user)
            labels = container.labels or {}
            exam_mode = policy in {"locked", "flag_only"} or str(
                labels.get("dojo.exam_mode") or ""
            ).strip().lower() in {"1", "true", "yes", "on"} or str(
                labels.get("dojo.filebridge_blocked") or ""
            ).strip().lower() in {"1", "true", "yes", "on"}
            if exam_mode:
                return (
                    error_envelope(
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                        status=403,
                    ),
                    403,
                )
            return (
                success_envelope(
                    {
                        "allowed": True,
                        "containerId": container.id[:12],
                        "clipboardPolicy": policy,
                        "examMode": False,
                    }
                ),
                200,
                {
                    "X-Workspace-Clipboard-Policy": policy,
                    "X-Workspace-Exam-Mode": "0",
                },
            )

        if container_id:
            cached = _read_cached_workspace_policy(container_id)
            if cached is not None:
                policy = str(cached.get("clipboardPolicy") or "bidirectional")
                exam_mode = bool(cached.get("examMode")) or policy in {"locked", "flag_only"}
                if exam_mode:
                    return (
                        error_envelope(
                            "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                            "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                            status=403,
                        ),
                        403,
                    )
                return (
                    success_envelope(
                        {
                            "allowed": True,
                            "containerId": container_id,
                            "clipboardPolicy": policy,
                            "examMode": False,
                        }
                    ),
                    200,
                    {
                        "X-Workspace-Clipboard-Policy": policy,
                        "X-Workspace-Exam-Mode": "0",
                    },
                )

        return (
            error_envelope(
                "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY",
                status=403,
            ),
            403,
        )


@workspace_namespace.route("/display")
class WorkspaceDisplay(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return error_envelope("DISPLAY_INVALID_INPUT", "显示设置请求格式无效", status=400), 400
        width = body.get("width")
        height = body.get("height")
        if (
            type(width) is not int
            or type(height) is not int
            or not (320 <= width <= 3840)
            or not (240 <= height <= 2160)
        ):
            return error_envelope("DISPLAY_INVALID_INPUT", "视口尺寸参数无效", status=400), 400
        container = get_current_container(user)
        if container is None:
            return error_envelope(
                "NO_WORKSPACE",
                "当前没有运行中的实验环境。",
                status=409,
                recovery={"label": "返回今天", "href": "/student"},
            ), 409
        if not _clipboard_workspace_matches(container, body):
            return error_envelope("WORKSPACE_CHANGED", "实验环境已变化，请重新连接后再试。", status=409), 409
        exact = str(body.get("mode") or "auto").strip().lower() == "exact"
        raw_scale = body.get("scaleFactor")
        try:
            scale_factor = float(raw_scale) if raw_scale is not None else 1.0
        except (TypeError, ValueError):
            scale_factor = 1.0
        raw_dpi = body.get("dpi")
        dpi = int(raw_dpi) if isinstance(raw_dpi, int) else None
        from ...agent_runtime.guest_display import resize_guest_display

        try:
            result = resize_guest_display(
                container,
                width,
                height,
                exact=exact,
                scale_factor=scale_factor,
                dpi=dpi,
            )
        except ValueError as exc:
            return error_envelope(
                "DISPLAY_RESIZE_FAILED",
                str(exc),
                status=409,
                recovery={"label": "打开实验环境", "href": "/workspace"},
            ), 409
        return success_envelope({**result, "workspaceId": container.id[:12]})


@workspace_namespace.route("/desktop-log")
class WorkspaceDesktopLog(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        body = request.get_json(silent=True) or {}
        logger.info(
            "desktop diagnostic user=%s kind=%s elapsedMs=%s detail=%s href=%s",
            user.id,
            str(body.get("kind"))[:60],
            body.get("elapsedMs"),
            str(body.get("detail"))[:400],
            str(body.get("href"))[:200],
        )
        return success_envelope({"recorded": True})


from ...lab_environments import register_api, coding_workspace_folder
register_api(workspace_namespace)

from .workspace_prewarm_api import register_workspace_prewarm_route
register_workspace_prewarm_route(workspace_namespace)

from .workspace_checkpoints import register_workspace_checkpoints_routes
register_workspace_checkpoints_routes(workspace_namespace)

from .grading import register_workspace_environment_check_route
register_workspace_environment_check_route(workspace_namespace)


@workspace_namespace.route("/status")
class WorkspaceStatus(Resource):
    @authed_only
    def get(self):
        from ...workspace_lifecycle import runtime_status
        return success_envelope(runtime_status(get_current_user()))
