import json
from urllib.parse import quote, unquote

from sqlalchemy import event
from sqlalchemy.orm import Session
from CTFd.models import db

from .contracts import success_envelope
from .ui_rollout import normalize_space_id, resolve_unified_shell_context
from ..config import UI_RUNNING_CACHE_TTL, UI_USER_META_CACHE_TTL
from ..models import DojoAdmins, DojoUsers, Dojos, UserAccountPreferences
from ..models.global_agent import TeachingAgentActions, TeachingJobs
from ..utils.redis_pool import get_redis


SPACE_TO_MODE = {
    "portal": "public",
    "learn": "learning",
    "teach": "teaching",
    "govern": "admin",
}

MODE_TO_SPACE = {
    "public": "portal",
    "learning": "learn",
    "teaching": "teach",
    "admin": "govern",
}

MODE_DEFINITIONS = {
    "public": {
        "label": "公开门户",
        "href": "/",
        "homeHref": "/",
        "shortcut": "",
        "capabilities": ("course.discover", "course.preview"),
        "navigation": (
            ("首页", "/", "home"),
            ("发现课程", "/dojos", "book-open"),
            ("关于玄甲", "/about", "info"),
        ),
    },
    "learning": {
        "label": "学习",
        "href": "/student",
        "homeHref": "/student",
        "shortcut": "⌘⇧1",
        "capabilities": (
            "course.discover",
            "course.join",
            "learning.attempt",
            "learning.evidence.view",
            "learning.guide.use",
            "artifact.personal.create",
            "workspace.personal.use",
        ),
        "navigation": (
            ("今天", "/student", "calendar"),
            ("课程目录", "/dojos", "book-open"),
            ("AI 助教", "/guide", "sparkles"),
            ("实训台", "/workspace", "terminal"),
            ("成长档案", "/hacker/", "award"),
        ),
    },
    "teaching": {
        "label": "教学共创",
        "href": "/teacher/courses",
        "homeHref": "/teacher/courses",
        "shortcut": "⌘⇧2",
        "capabilities": (
            "course.create",
            "course.manage",
            "course.content.manage",
            "course.student.preview",
            "teaching.batch.create",
            "teaching.batch.review",
            "teaching.analytics.view",
            "workspace.preview.use",
        ),
        "navigation": (
            ("课程中心", "/teacher/courses", "layers"),
            ("AI 共创", "/teacher", "sparkles"),
            ("成绩管理", "/teacher/grades", "table-2"),
            ("教学素材库", "/teacher/library", "library"),
        ),
    },
    "admin": {
        "label": "治理",
        "href": "/admin",
        "homeHref": "/admin",
        "shortcut": "⌘⇧3",
        "capabilities": (
            "platform.overview.view",
            "platform.user.manage",
            "platform.course.manage",
            "platform.runtime.manage",
            "platform.content.manage",
            "platform.settings.manage",
            "platform.audit.view",
        ),
        "navigation": (
            ("平台概览", "/admin", "gauge"),
            ("用户与权限", "/admin/users", "users"),
            ("课程治理", "/admin/dojos", "layers"),
            ("运行环境", "/admin/desktops", "server"),
            ("内容与评测", "/admin/challenges", "clipboard-check"),
            ("平台设置", "/admin/config", "settings"),
            ("提交审计", "/admin/submissions", "history"),
        ),
    },
}


def _ui_user_meta_key(user_id):
    return f"ui:user_meta:v1:{user_id}"


def _ui_running_key(user_id, mode):
    return f"ui:running:v1:{user_id}:{mode}"


def invalidate_ui_user_meta(user_id):
    if user_id is None:
        return
    try:
        get_redis(decode_responses=True).delete(_ui_user_meta_key(user_id))
    except Exception:
        pass


def invalidate_ui_running(user_id):
    if user_id is None:
        return
    try:
        client = get_redis(decode_responses=True)
        client.delete(
            _ui_running_key(user_id, "learning"),
            _ui_running_key(user_id, "teaching"),
            _ui_running_key(user_id, "admin"),
        )
    except Exception:
        pass


def _record_dirty_meta_uid(user_id):
    if user_id is None:
        return
    invalidate_ui_user_meta(user_id)
    try:
        db.session.info.setdefault("_ui_meta_dirty_uids", set()).add(user_id)
    except Exception:
        pass


def _record_dirty_running_uid(user_id):
    if user_id is None:
        return
    invalidate_ui_running(user_id)
    try:
        db.session.info.setdefault("_ui_running_dirty_uids", set()).add(user_id)
    except Exception:
        pass


def _on_membership_or_pref_change(_mapper, _connection, target):
    _record_dirty_meta_uid(getattr(target, "user_id", None))


def _on_job_change(_mapper, _connection, target):
    _record_dirty_running_uid(getattr(target, "owner_id", None))


def _on_action_change(_mapper, _connection, target):
    _record_dirty_running_uid(getattr(target, "actor_id", None))


for _evt in ("after_insert", "after_update", "after_delete"):
    event.listen(DojoUsers, _evt, _on_membership_or_pref_change, propagate=True)
    event.listen(UserAccountPreferences, _evt, _on_membership_or_pref_change)
    event.listen(TeachingJobs, _evt, _on_job_change)
    event.listen(TeachingAgentActions, _evt, _on_action_change)


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _flush_ui_dirty_caches(session):
    for uid in session.info.pop("_ui_meta_dirty_uids", ()) or ():
        invalidate_ui_user_meta(uid)
    for uid in session.info.pop("_ui_running_dirty_uids", ()) or ():
        invalidate_ui_running(uid)


def teacher_mode_available(user):
    if user is None:
        return False
    if getattr(user, "type", None) == "admin":
        return True
    rows = (
        db.session.query(Dojos.data)
        .join(DojoAdmins, DojoAdmins.dojo_id == Dojos.dojo_id)
        .filter(DojoAdmins.user_id == user.id)
        .all()
    )
    for (data,) in rows:
        info = data if isinstance(data, dict) else {}
        if not info.get("readOnly") and not info.get("archived"):
            return True
    return False


def preferred_product_mode(user, cookie):
    prefix = f"user_{user.id}:" if user else ""
    value = unquote(str(cookie or ""))
    return value[len(prefix):] if prefix and value.startswith(prefix) else None


def _mode_ids(user, *, is_teacher=None):
    if user is None:
        return ["public"]
    mode_ids = ["learning"]
    is_admin = getattr(user, "type", None) == "admin"
    teacher_flag = teacher_mode_available(user) if is_teacher is None else bool(is_teacher)
    if is_admin or teacher_flag:
        mode_ids.append("teaching")
    if is_admin:
        mode_ids.append("admin")
    return mode_ids


def current_product_mode(path, user=None, requested_mode=None, allowed_mode_ids=None, preferred_mode=None):
    allowed = set(allowed_mode_ids or _mode_ids(user))
    requested = str(requested_mode or "").strip().lower()
    if requested:
        mapped_req = SPACE_TO_MODE.get(normalize_space_id(requested), requested)
        if mapped_req in allowed:
            return mapped_req
    unified = resolve_unified_shell_context(user, path=path, request_args={}, cookies={})
    mapped_space_mode = SPACE_TO_MODE.get(unified["space"], "public")
    if mapped_space_mode in allowed:
        return mapped_space_mode
    if preferred_mode:
        mapped_pref = SPACE_TO_MODE.get(normalize_space_id(preferred_mode), preferred_mode)
        if mapped_pref in allowed and unified["depth"] == "D0":
            return mapped_pref
    if user is not None and "learning" in allowed:
        return "learning"
    return "public"


def available_modes(user, mode_ids=None):
    mode_ids = mode_ids or _mode_ids(user)
    return [
        {
            "id": mode_id,
            "spaceId": MODE_TO_SPACE[mode_id],
            "label": MODE_DEFINITIONS[mode_id]["label"],
            "href": MODE_DEFINITIONS[mode_id]["href"],
            "homeHref": MODE_DEFINITIONS[mode_id]["homeHref"],
            "shortcut": MODE_DEFINITIONS[mode_id]["shortcut"],
        }
        for mode_id in mode_ids
    ]


def mode_capabilities(user, mode, mode_ids=None):
    if mode == "public":
        return list(MODE_DEFINITIONS[mode]["capabilities"])
    allowed = set(mode_ids or _mode_ids(user))
    return list(MODE_DEFINITIONS[mode]["capabilities"]) if mode in allowed else []


def mode_navigation(user, mode, mode_ids=None, path="/"):
    capabilities = set(mode_capabilities(user, mode, mode_ids))
    if not capabilities and mode != "public":
        return []
    full_path = str(path or "/")
    route_path = full_path.split("?", 1)[0]
    def match_score(href):
        target_path, separator, target_query = href.partition("?")
        if target_path == "/":
            return 1 if route_path == "/" else 0
        if route_path != target_path and not route_path.startswith(f"{target_path}/"):
            return 0
        if target_path == route_path.rstrip("/") == "/teacher" and target_query == "view=conversation":
            return len(target_path) * 10 + 1
        if not separator:
            if target_path == "/teacher" and "view=conversation" in full_path:
                return 0
            return len(target_path) * 10
        return len(target_path) * 10 + 1 if target_query in full_path else 0

    navigation = MODE_DEFINITIONS[mode]["navigation"]
    scores = [match_score(href) for _, href, _ in navigation]
    best_score = max(scores, default=0)
    return [
        {
            "label": label,
            "href": href,
            "icon": icon,
            "current": best_score > 0 and score == best_score,
        }
        for (label, href, icon), score in zip(navigation, scores)
    ]


def _preferences(user):
    row = UserAccountPreferences.query.filter_by(user_id=user.id).first() if user else None
    return {
        "theme": getattr(row, "appearance", "system") if row else "system",
        "appearance": getattr(row, "appearance", "system") if row else "system",
        "palette": getattr(row, "palette", "academy") if row else "academy",
        "reducedMotion": bool(getattr(row, "reduced_motion", False)) if row else False,
        "locale": "zh-CN",
    }


def _user_scope_ids(user):
    rows = (
        db.session.query(Dojos.id, Dojos.dojo_id, Dojos.official)
        .join(DojoUsers, DojoUsers.dojo_id == Dojos.dojo_id)
        .filter(DojoUsers.user_id == user.id)
        .all()
    )
    return sorted(
        {
            quote(
                dojo_slug if official else f"{dojo_slug}~{Dojos.int_to_hex(dojo_id)}",
                safe="",
            )
            for dojo_slug, dojo_id, official in rows
        }
    )


def _cached_user_meta(user, *, include_scopes=True):
    if user is None:
        return {
            "is_teacher": False,
            "scope_ids": [],
            "preferences": _preferences(None),
        }

    cache_key = _ui_user_meta_key(user.id)
    try:
        raw = get_redis(decode_responses=True).get(cache_key)
        if raw:
            cached = json.loads(raw)
            if (
                isinstance(cached, dict)
                and "is_teacher" in cached
                and "preferences" in cached
                and (not include_scopes or "scope_ids" in cached)
            ):
                return cached
    except Exception:
        pass

    meta = {
        "is_teacher": teacher_mode_available(user),
        "scope_ids": _user_scope_ids(user),
        "preferences": _preferences(user),
    }
    try:
        get_redis(decode_responses=True).set(
            cache_key,
            json.dumps(meta),
            ex=UI_USER_META_CACHE_TTL,
        )
    except Exception:
        pass
    return meta


def _passive_running_container(user):
    if user is None:
        return None
    try:
        from ..utils import current_container_for_display_cached

        container = current_container_for_display_cached(user)
    except Exception:
        return None
    if container is None:
        return None
    labels = dict(getattr(container, "labels", None) or {})
    dojo_id = str(labels.get("dojo.dojo_id") or "")
    module_id = str(labels.get("dojo.module_id") or "")
    challenge_id = str(labels.get("dojo.challenge_id") or "")
    return {
        "running": True,
        "dojoId": dojo_id,
        "moduleId": module_id,
        "challengeId": challenge_id,
        "dojoName": str(labels.get("dojo.dojo_name") or dojo_id),
        "challengeName": str(labels.get("dojo.challenge_name") or challenge_id or "进行中"),
        "expiresAt": labels.get("dojo.expires_at"),
        "href": "/workspace",
    }


def _running_summary(user, mode):
    if user is None:
        return {
            "jobs": 0,
            "tasksRequiringAction": 0,
            "pendingApprovals": 0,
            "runtimeState": "none",
            "runtime": None,
        }

    jobs_and_tasks = None
    cache_key = _ui_running_key(user.id, mode)
    try:
        raw = get_redis(decode_responses=True).get(cache_key)
        if raw:
            cached = json.loads(raw)
            if isinstance(cached, dict) and "jobs" in cached:
                jobs_and_tasks = {
                    "jobs": int(cached.get("jobs") or 0),
                    "tasksRequiringAction": int(cached.get("tasksRequiringAction") or 0),
                }
    except Exception:
        pass

    if jobs_and_tasks is None:
        jobs = TeachingJobs.query.filter(
            TeachingJobs.owner_id == user.id,
            TeachingJobs.status.in_(("QUEUED", "RUNNING", "RETRYING")),
        ).count()
        tasks = (
            TeachingAgentActions.query.filter(
                TeachingAgentActions.actor_id == user.id,
                TeachingAgentActions.status.in_(("PLANNED", "PENDING", "WAITING_APPROVAL")),
            ).count()
            if mode == "teaching"
            else 0
        )
        jobs_and_tasks = {"jobs": jobs, "tasksRequiringAction": tasks}
        try:
            get_redis(decode_responses=True).set(
                cache_key,
                json.dumps(jobs_and_tasks),
                ex=UI_RUNNING_CACHE_TTL,
            )
        except Exception:
            pass

    runtime = _passive_running_container(user)
    return {
        "jobs": jobs_and_tasks["jobs"],
        "tasksRequiringAction": jobs_and_tasks["tasksRequiringAction"],
        "pendingApprovals": jobs_and_tasks["tasksRequiringAction"],
        "runtimeState": "running" if runtime else "none",
        "runtime": runtime,
    }


def build_ui_bootstrap(
    user,
    path,
    requested_mode=None,
    request_id=None,
    *,
    include_scopes=True,
    include_running=True,
    preferred_mode=None,
):
    meta = _cached_user_meta(user, include_scopes=include_scopes)
    mode_ids = _mode_ids(user, is_teacher=meta["is_teacher"])
    mode = current_product_mode(path, user, requested_mode, mode_ids, preferred_mode)
    scope_ids = list(meta.get("scope_ids") or []) if (user is not None and include_scopes) else []
    viewer = None
    if user is not None:
        viewer = {
            "id": f"user_{user.id}",
            "displayName": user.name,
            "role": "admin" if getattr(user, "type", None) == "admin" else "user",
        }
    data = {
        "viewer": viewer,
        "mode": mode,
        "space": MODE_TO_SPACE.get(mode, "portal"),
        "availableModes": available_modes(user, mode_ids),
        "capabilities": mode_capabilities(user, mode, mode_ids),
        "scopes": {"courseIds": sorted(set(scope_ids))},
        "navigation": mode_navigation(user, mode, mode_ids, path),
        "running": _running_summary(user, mode) if include_running else None,
        "preferences": dict(meta["preferences"]),
        "request": {"id": request_id},
    }
    return success_envelope(data, request_id=request_id)
