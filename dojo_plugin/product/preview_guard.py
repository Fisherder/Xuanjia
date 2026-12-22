from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time

from flask import current_app, g, has_app_context, jsonify, request
from CTFd.models import db
from CTFd.utils.user import get_current_user

from ..models import LearningAuditEvents
from .capabilities import teacher_mode_available

logger = logging.getLogger(__name__)

PREVIEW_COOKIE_NAME = "xj_preview"
PREVIEW_TTL_SECONDS = 1800
SESSION_PREVIEW_ENDPOINT = "/pwncollege_api/v1/session/preview"
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_HARD_BLOCKED_PREFIXES = ("/pwncollege_api/v1/rainier/", "/integrations/rainier/")
_MANAGEMENT_DOMAIN_PREFIXES = (
    "/teacher",
    "/admin",
    "/pwncollege_api/v1/teaching",
    "/pwncollege_api/v1/admin",
    "/pwncollege_api/v1/material-library",
    "/api/v1/configs",
    "/api/v1/users",
)
_SIMULATED_PREFIXES = (
    "/pwncollege_api/v1/learning/resume-state",
    "/pwncollege_api/v1/learning/notes",
    "/pwncollege_api/v1/learning/checkpoints",
    "/pwncollege_api/v1/learning/weekly-goals",
    "/pwncollege_api/v1/learning/discussions",
    "/pwncollege_api/v1/learning/attempts",
    "/pwncollege_api/v1/learning/events",
    "/pwncollege_api/v1/learning/telemetry",
    "/pwncollege_api/v1/learning/tutor",
    "/pwncollege_api/v1/learning/guide",
    "/pwncollege_api/v1/coursework/submissions",
    "/pwncollege_api/v1/debates/",
    "/pwncollege_api/v1/simulations/",
    "/pwncollege_api/v1/workspace/prewarm",
    "/api/v1/challenges/attempt",
)


def is_management_domain_path(path: str | None) -> bool:
    clean = str(path or "").split("?", 1)[0].rstrip("/") or "/"
    if clean == SESSION_PREVIEW_ENDPOINT:
        return False
    for prefix in _MANAGEMENT_DOMAIN_PREFIXES:
        if clean == prefix or clean.startswith(f"{prefix}/"):
            return True
    parts = [p for p in clean.split("/") if p]
    return len(parts) >= 3 and parts[0] == "dojo" and parts[2] in {"admin", "studio"}


def safe_preview_return_href(raw: str | None) -> str | None:
    candidate = str(raw or "").strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return None
    lowered = candidate.lower()
    if any(lowered.startswith(bad) for bad in ("/login", "/logout", "/register", "/activate-account")):
        return None
    if "/delete" in lowered:
        return None
    return candidate


def _preview_secret() -> bytes:
    secret = current_app.config.get("SECRET_KEY") if has_app_context() else None
    return str(secret or os.getenv("SECRET_KEY") or "aisecedu-preview-guard").encode("utf-8")


def sign_preview_token(user_id: int, *, ttl_seconds: int = PREVIEW_TTL_SECONDS, now: int | None = None) -> str:
    exp = int(time.time() if now is None else now) + max(60, int(ttl_seconds))
    body = f"student:{int(user_id)}:{exp}"
    sig = hmac.new(_preview_secret(), body.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{body}:{sig}"


def verify_preview_token(token: str | None, user_id: int, *, now: int | None = None) -> bool:
    parts = str(token or "").strip().split(":")
    if len(parts) != 4 or parts[0] != "student":
        return False
    try:
        tok_uid, exp = int(parts[1]), int(parts[2])
    except ValueError:
        return False
    if tok_uid != int(user_id) or int(time.time() if now is None else now) > exp:
        return False
    expected = hmac.new(_preview_secret(), f"student:{tok_uid}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return hmac.compare_digest(parts[3], expected)


def can_use_student_preview(user) -> bool:
    if user is None:
        return False
    if getattr(user, "type", None) == "admin":
        return True
    try:
        return bool(teacher_mode_available(user))
    except Exception:
        return False


def is_preview_student_active() -> bool:
    return bool(has_app_context() and getattr(g, "xj_stateless_preview", False))


def is_student_preview() -> bool:
    return is_preview_student_active()


def is_preview_scope_mismatch() -> bool:
    return bool(has_app_context() and getattr(g, "xj_preview_scope_mismatch", False))


def effective_can_manage(raw_can_manage: bool) -> bool:
    if is_preview_student_active() and not is_preview_scope_mismatch():
        return False
    return bool(raw_can_manage)


def apply_preview_cookie(response, user_id: int) -> None:
    response.set_cookie(
        PREVIEW_COOKIE_NAME,
        sign_preview_token(user_id),
        max_age=PREVIEW_TTL_SECONDS,
        path="/",
        httponly=True,
        samesite="Lax",
        secure=bool(has_app_context() and request.is_secure),
    )


def clear_preview_cookie(response) -> None:
    response.delete_cookie(PREVIEW_COOKIE_NAME, path="/")


def preview_write_payload(extra: dict | None = None) -> dict:
    payload = {
        "success": True,
        "preview": True,
        "previewMode": True,
        "persisted": False,
        "message": "镜像预览模式：操作已仿真，未写入真实学生数据。",
    }
    if extra:
        payload.update(extra)
    return payload


def _audit_denied_preview(user, source: str) -> None:
    try:
        db.session.add(
            LearningAuditEvents(
                actor_id=getattr(user, "id", None),
                action="preview.student.denied",
                resource_type="platform_preview",
                resource_id=str(request.path)[:128],
                outcome="DENIED",
                details={"source": source, "method": request.method},
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.debug("Skipped preview denied audit persistence", exc_info=True)


def _preview_exit_requested() -> bool:
    header_val = str(request.headers.get("X-XJ-Preview") or "").strip().lower()
    query_val = str(request.args.get("preview") or "").strip().lower()
    return header_val in {"0", "off", "exit", "false"} or query_val in {"0", "off", "exit", "false"}


def _preview_source() -> str | None:
    if str(request.headers.get("X-XJ-Preview") or "").strip().lower() == "student":
        return "header"
    if str(request.args.get("preview") or "").strip().lower() == "student":
        return "query"
    return "cookie" if request.cookies.get(PREVIEW_COOKIE_NAME) else None


def preview_before_request():
    g.xj_stateless_preview = False
    g.xj_preview_scope_mismatch = False
    g.xj_preview_actor_id = None
    g.xj_preview_set_cookie = False
    g.xj_preview_clear_cookie = False
    g.xj_preview_bypass_rollback = False
    path = request.path or ""
    if path == SESSION_PREVIEW_ENDPOINT and request.method in _MUTATING_METHODS:
        g.xj_preview_bypass_rollback = True
        return None
    if _preview_exit_requested():
        g.xj_preview_clear_cookie = True
        return None
    source = _preview_source()
    user = get_current_user() if source else None
    if source is None or user is None:
        return None
    if source == "cookie" and not verify_preview_token(request.cookies.get(PREVIEW_COOKIE_NAME), user.id):
        return None
    if not can_use_student_preview(user):
        _audit_denied_preview(user, source)
        return None
    g.xj_stateless_preview = True
    g.xj_preview_actor_id = user.id
    if is_management_domain_path(path):
        g.xj_preview_scope_mismatch = True
        if request.method in _MUTATING_METHODS:
            db.session.rollback()
            return (
                jsonify(
                    {
                        "success": False,
                        "error": "PREVIEW_SCOPE_MISMATCH",
                        "errorCode": "PREVIEW_SCOPE_MISMATCH",
                        "preview": True,
                        "previewMode": True,
                        "scopeMismatch": True,
                        "persisted": False,
                        "exit_endpoint": SESSION_PREVIEW_ENDPOINT,
                        "message": "当前仍处于学生镜像预览态，管理与教研写操作已拦截。请先退出学生预览后重试。",
                    }
                ),
                409,
            )
        return None
    g.xj_preview_set_cookie = source == "query" and request.method == "GET"
    if request.method not in _MUTATING_METHODS:
        return None
    if any(path.startswith(p) for p in _HARD_BLOCKED_PREFIXES):
        db.session.rollback()
        return jsonify({"success": False, "errorCode": "PREVIEW_WRITE_BLOCKED", "preview": True, "previewMode": True, "persisted": False, "error": "镜像预览模式：已拦截外部成绩或正式提交。"}), 409
    if path.endswith("/turns/stream"):
        return None
    if any(path.startswith(p) for p in _SIMULATED_PREFIXES):
        db.session.rollback()
        extra = {"data": {"status": "preview", "message": "镜像预览模式：Flag 校验已仿真，未写入真实解题记录。"}} if path.startswith("/api/v1/challenges/attempt") else None
        return jsonify(preview_write_payload(extra)), 200
    return None


def preview_after_request(response):
    if has_app_context() and getattr(g, "xj_preview_bypass_rollback", False):
        return response
    if has_app_context() and getattr(g, "xj_preview_clear_cookie", False):
        clear_preview_cookie(response)
        return response
    if is_preview_student_active():
        try:
            db.session.rollback()
        except Exception:
            pass
        response.headers["X-XJ-Preview-Mode"] = "student"
        if is_preview_scope_mismatch():
            response.headers["X-XJ-Preview-Scope-Mismatch"] = "1"
        if getattr(g, "xj_preview_set_cookie", False) and getattr(g, "xj_preview_actor_id", None) is not None:
            apply_preview_cookie(response, g.xj_preview_actor_id)
    return response


def install_preview_guard(app) -> None:
    if getattr(app, "_xj_preview_guard_installed", False):
        return
    app._xj_preview_guard_installed = True
    app.before_request(preview_before_request)
    app.after_request(preview_after_request)
