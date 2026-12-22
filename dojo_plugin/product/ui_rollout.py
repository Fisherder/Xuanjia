from __future__ import annotations

import hashlib
import hmac
import json
import os
import pathlib
from typing import Any

from flask import current_app, g, has_app_context, request

DEFAULT_V4_SPACES = ("portal", "learn", "teach", "govern")
SPACE_ALIASES = {
    "public": "portal",
    "portal": "portal",
    "student": "learn",
    "course": "learn",
    "learning": "learn",
    "learn": "learn",
    "teacher": "teach",
    "teaching": "teach",
    "teach": "teach",
    "admin": "govern",
    "govern": "govern",
}
UI_OVERRIDE_COOKIE = "xj_ui"
SESSION_PREVIEW_ENDPOINT = "/pwncollege_api/v1/session/preview"
_MANIFEST_CACHE: dict[str, Any] = {"path": None, "mtime": None, "data": {}}

_AUTH_GATE_PATHS = frozenset(
    {
        "/login",
        "/register",
        "/reset_password",
        "/activate-account",
        "/confirm",
        "/integrations/rainier/launch",
    }
)
_AUTH_GATE_PREFIXES = ("/reset_password/", "/confirm/")
_RESERVED_TOP_SEGMENTS = frozenset(
    {
        "admin",
        "teacher",
        "student",
        "learning",
        "learn",
        "dojos",
        "dojo",
        "workspace",
        "guide",
        "sensai",
        "hacker",
        "settings",
        "about",
        "terms",
        "privacy",
        "research",
        "feed",
        "login",
        "register",
        "logout",
        "reset_password",
        "forgot-password",
        "reset-password",
        "confirm",
        "verify-email",
        "activate-account",
        "integrations",
        "pwncollege_api",
        "api",
        "themes",
        "static",
        "plugins",
        "metrics",
        "active-module",
        "community",
        "leaderboard",
        "challenges",
        "teams",
        "events",
        "desktop",
        "w",
    }
)


def normalize_space_id(raw: str | None) -> str:
    return SPACE_ALIASES.get(str(raw or "").strip().lower(), "portal")


def safe_internal_path(raw: str | None, *, current_path: str | None = None) -> str | None:
    candidate = str(raw or "").strip()
    if not candidate or not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return None
    if any(ord(ch) < 32 for ch in candidate):
        return None
    lowered = candidate.lower()
    if any(lowered.startswith(bad) for bad in ("/login", "/logout", "/register", "/activate-account")):
        return None
    if "/delete" in lowered:
        return None
    clean_cand = candidate.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    if current_path is not None:
        clean_cur = str(current_path).split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
        if clean_cand == clean_cur and "?" not in candidate and "#" not in candidate:
            return None
    return candidate


def _dist_dir() -> pathlib.Path:
    here = pathlib.Path(__file__).resolve()
    candidates = [
        here.parents[2] / "dojo_theme" / "static" / "dist",
        here.parents[3] / "themes" / "dojo_theme" / "static" / "dist" if len(here.parents) > 3 else here.parents[2],
        pathlib.Path("/opt/CTFd/CTFd/themes/dojo_theme/static/dist"),
    ]
    for path in candidates:
        if (path / "manifest.json").is_file():
            return path
    return candidates[0]


def _load_manifest() -> dict[str, str]:
    manifest_path = _dist_dir() / "manifest.json"
    try:
        stat = manifest_path.stat()
    except OSError:
        return {}
    if _MANIFEST_CACHE["path"] == str(manifest_path) and _MANIFEST_CACHE["mtime"] == stat.st_mtime_ns:
        return _MANIFEST_CACHE["data"]
    try:
        parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
        data = {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        data = {}
    _MANIFEST_CACHE.update({"path": str(manifest_path), "mtime": stat.st_mtime_ns, "data": data})
    return data


def xj_asset(name: str) -> str:
    clean = str(name or "").lstrip("/")
    if not clean:
        return "/themes/dojo_theme/static/dist/"
    mapped = _load_manifest().get(clean)
    if mapped:
        rel = mapped.lstrip("/")
        return f"/{rel}" if rel.startswith("themes/") else f"/themes/dojo_theme/static/{rel}"
    return f"/themes/dojo_theme/static/{clean}" if clean.startswith("dist/") else f"/themes/dojo_theme/static/dist/{clean}"


def _signing_secret() -> bytes:
    secret = current_app.config.get("SECRET_KEY") if has_app_context() else None
    return str(secret or os.getenv("SECRET_KEY") or "aisecedu-ui-rollout").encode("utf-8")


def sign_ui_override(version: str) -> str:
    ver = "v3" if str(version).strip().lower() == "v3" else "v4"
    sig = hmac.new(_signing_secret(), f"xj_ui:{ver}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{ver}.{sig}"


def verify_ui_override(token: str | None) -> str | None:
    raw = str(token or "").strip()
    if "." not in raw:
        return None
    ver, sig = raw.split(".", 1)
    if ver not in {"v3", "v4"}:
        return None
    return ver if hmac.compare_digest(sig, sign_ui_override(ver).split(".", 1)[1]) else None


def can_preview_ui_override(user) -> bool:
    if has_app_context() and (current_app.debug or current_app.testing):
        return True
    if str(os.getenv("DOJO_ENV") or "").strip().lower() in {"development", "test", "staging"}:
        return True
    return user is not None and getattr(user, "type", None) == "admin"


def enabled_v4_spaces() -> set[str]:
    raw = os.getenv("AISECEDU_UI_V4_SPACES")
    if not raw or not str(raw).strip():
        return set(DEFAULT_V4_SPACES)
    return {normalize_space_id(item) for item in str(raw).split(",") if item.strip()}


def user_bucket_percent(user_id: int | str) -> int:
    return int(hashlib.sha256(f"platform-ui-v4:{user_id}".encode("utf-8")).hexdigest()[:8], 16) % 100


def _global_navigation(spine_mode: str, clean_path: str) -> list[dict[str, Any]]:
    definitions: dict[str, tuple[tuple[str, str, str, str], ...]] = {
        "global-portal": (
            ("home", "首页", "/", "home"),
            ("discover", "发现课程", "/dojos", "book-open"),
            ("about", "关于玄甲", "/about", "info"),
        ),
        "global-learn": (
            ("student", "今天", "/student", "calendar"),
            ("dojos", "课程目录", "/dojos", "book-open"),
            ("guide", "AI 助教", "/guide", "sparkles"),
            ("workspace", "实训台", "/workspace", "terminal"),
            ("hacker", "成长档案", "/hacker/", "award"),
        ),
        "global-teach": (
            ("courses", "课程中心", "/teacher/courses", "layers"),
            ("cocreate", "AI 共创", "/teacher", "sparkles"),
            ("grades", "成绩管理", "/teacher/grades", "table-2"),
            ("library", "教学素材库", "/teacher/library", "library"),
        ),
        "global-govern": (
            ("overview", "平台概览", "/admin", "gauge"),
            ("users", "用户与权限", "/admin/users", "users"),
            ("dojos", "课程治理", "/admin/dojos", "layers"),
            ("desktops", "运行环境", "/admin/desktops", "server"),
            ("challenges", "内容与评测", "/admin/challenges", "clipboard-check"),
            ("config", "平台设置", "/admin/config", "settings"),
            ("submissions", "提交审计", "/admin/submissions", "history"),
        ),
    }
    rows = definitions.get(spine_mode, ())
    if not rows:
        return []

    def score_href(href: str) -> int:
        target = href.split("?", 1)[0].rstrip("/") or "/"
        if target == "/":
            return 1 if clean_path == "/" else 0
        if clean_path == target:
            return len(target) * 10 + 5
        if clean_path.startswith(f"{target}/"):
            return len(target) * 10
        return 0

    scores = [score_href(href) for _, _, href, _ in rows]
    best = max(scores, default=0)
    return [
        {
            "key": key,
            "label": label,
            "href": href,
            "icon": icon,
            "current": best > 0 and score == best,
        }
        for (key, label, href, icon), score in zip(rows, scores)
    ]


def _course_spine_items(dojo_ref: str, clean_path: str, view_arg: str) -> list[dict[str, Any]]:
    is_grades = clean_path == f"/dojo/{dojo_ref}/learning" or view_arg == "grades"
    is_resources = clean_path.startswith(f"/dojo/{dojo_ref}/course") or view_arg == "resources"
    is_activity = clean_path == f"/dojo/{dojo_ref}/activity" or view_arg == "activity"
    is_overview = not (is_grades or is_resources or is_activity)
    return [
        {"key": "overview", "label": "概览与大纲", "href": f"/{dojo_ref}", "icon": "book-open", "current": is_overview},
        {"key": "grades", "label": "成绩掌握度", "href": f"/dojo/{dojo_ref}/learning", "icon": "bar-chart", "current": is_grades},
        {"key": "resources", "label": "资料与说明", "href": f"/{dojo_ref}?view=resources", "icon": "file-text", "current": is_resources},
        {"key": "activity", "label": "课程动态", "href": f"/{dojo_ref}?view=activity", "icon": "activity", "current": is_activity},
    ]


def _course_studio_items(dojo_ref: str, clean_path: str, tab_arg: str) -> list[dict[str, Any]]:
    is_settings = clean_path.startswith(f"/dojo/{dojo_ref}/admin") and not clean_path.endswith("/grades") and not clean_path.endswith("/activity")
    active = tab_arg
    if active == "students":
        active = "grades"
    if not active:
        if clean_path.endswith("/grades"):
            active = "grades"
        elif clean_path.endswith("/activity"):
            active = "activity"
        elif is_settings:
            active = "settings"
        else:
            active = "overview"
    return [
        {"key": "overview", "label": "编排大纲", "href": f"/teacher/courses?dojo={dojo_ref}&tab=overview", "icon": "layers", "current": active == "overview"},
        {"key": "courseware", "label": "课件", "href": f"/teacher/courses?dojo={dojo_ref}&tab=courseware", "icon": "file-text", "current": active == "courseware"},
        {"key": "questions", "label": "题目与作业", "href": f"/teacher/courses?dojo={dojo_ref}&tab=questions", "icon": "clipboard-check", "current": active == "questions"},
        {"key": "demos", "label": "演示", "href": f"/teacher/courses?dojo={dojo_ref}&tab=demos", "icon": "play", "current": active == "demos"},
        {"key": "grades", "label": "成绩", "href": f"/teacher/courses?dojo={dojo_ref}&tab=grades", "icon": "table-2", "current": active == "grades"},
        {"key": "settings", "label": "成员与设置", "href": f"/dojo/{dojo_ref}/admin/", "icon": "settings", "current": active in {"settings", "activity"}},
    ]


def _return_label_for_course(return_href: str) -> str:
    if return_href.startswith("/admin/dojos"):
        return "返回课程治理"
    if return_href.startswith("/teacher/courses"):
        return "返回课程中心"
    if return_href.startswith("/teacher"):
        return "返回 AI 共创"
    if return_href.startswith("/student"):
        return "返回今天"
    return "返回课程目录"


def _available_spaces_for(user, product_context: dict | None = None) -> list[dict[str, str]]:
    if user is None:
        return [{"id": "portal", "label": "公开门户", "href": "/dojos", "shortcut": ""}]
    raw_modes = (product_context or {}).get("availableModes") or []
    mode_ids = {normalize_space_id(m.get("id")) for m in raw_modes if isinstance(m, dict) and m.get("id")}
    is_admin = getattr(user, "type", None) == "admin" or "govern" in mode_ids
    is_teacher = is_admin or "teach" in mode_ids
    spaces = [{"id": "learn", "label": "学习", "href": "/student", "shortcut": "⌘⇧1"}]
    if is_teacher:
        spaces.append({"id": "teach", "label": "教学共创", "href": "/teacher/courses", "shortcut": "⌘⇧2"})
    if is_admin:
        spaces.append({"id": "govern", "label": "治理", "href": "/admin", "shortcut": "⌘⇧3"})
    return spaces


def resolve_platform_ui_version(*, user=None, space: str = "portal", request_args=None, cookies=None) -> str:
    norm_space = normalize_space_id(space)
    if can_preview_ui_override(user):
        q_ver = str((request_args or {}).get("xj_ui") or "").strip().lower()
        if q_ver in {"v3", "v4"}:
            if has_app_context():
                g.xj_ui_set_cookie = q_ver
            return q_ver
        c_ver = verify_ui_override((cookies or {}).get(UI_OVERRIDE_COOKIE))
        if c_ver in {"v3", "v4"}:
            return c_ver
    if str(os.getenv("AISECEDU_PLATFORM_UI_VERSION") or "v4").strip().lower() == "v3" or norm_space not in enabled_v4_spaces():
        return "v3"
    raw_pct = os.getenv("AISECEDU_PLATFORM_UI_PERCENT")
    if raw_pct is not None and str(raw_pct).strip() != "":
        try:
            pct = max(0, min(100, int(str(raw_pct).strip())))
        except ValueError:
            pct = 100
        uid = getattr(user, "id", None)
        if pct == 0 or (pct < 100 and (uid is None or user_bucket_percent(uid) >= pct)):
            return "v3"
    return "v4"


def resolve_unified_shell_context(
    user,
    path: str | None = None,
    *,
    product_context: dict | None = None,
    request_args=None,
    cookies=None,
    dojo=None,
    module=None,
    challenge=None,
) -> dict[str, Any]:
    req_path = path if path is not None else (request.path if has_app_context() else "/")
    req_args = request_args if request_args is not None else (request.args if has_app_context() else {})
    req_cookies = cookies if cookies is not None else (request.cookies if has_app_context() else {})
    clean = str(req_path or "/").split("?", 1)[0].rstrip("/") or "/"
    parts = [p for p in clean.split("/") if p]
    is_authed = user is not None

    from_arg = req_args.get("from") if hasattr(req_args, "get") else None
    return_arg = req_args.get("returnTo") if hasattr(req_args, "get") else None
    next_arg = req_args.get("next") if hasattr(req_args, "get") else None
    dojo_arg = str((req_args.get("dojo") if hasattr(req_args, "get") else None) or "").strip()
    view_arg = str((req_args.get("view") if hasattr(req_args, "get") else None) or "").strip().lower()
    tab_arg = str((req_args.get("tab") if hasattr(req_args, "get") else None) or "").strip().lower()
    origin_title = str((req_args.get("originTitle") if hasattr(req_args, "get") else None) or "").strip()[:64]

    g_dojo = dojo or (getattr(g, "dojo", None) if has_app_context() else None)
    g_player = getattr(g, "xj_player_item", None) if has_app_context() else None
    dojo_ref = getattr(g_dojo, "reference_id", None) or (g_player.get("dojoRef") if isinstance(g_player, dict) else None) or ""
    dojo_name = getattr(g_dojo, "name", None) or getattr(g_dojo, "id", None) or ""
    module_id = getattr(module, "id", None) or (g_player.get("moduleId") if isinstance(g_player, dict) else None) or ""
    module_name = getattr(module, "name", None) or ""
    challenge_id = getattr(challenge, "id", None) or ""

    space = "portal"
    spine_mode = "global-portal"
    shell_layout = "standard"
    depth = "D0"
    scene = "portal"
    back_anchor: dict[str, str] | None = None
    course_spine: dict[str, Any] | None = None
    navigation: list[dict[str, Any]] = []

    if clean in _AUTH_GATE_PATHS or clean.startswith(_AUTH_GATE_PREFIXES):
        space = "portal"
        spine_mode = "focused-minimal"
        shell_layout = "focused-minimal"
        depth = "D0"
        scene = "auth_gate"
        target_href = safe_internal_path(next_arg, current_path=clean) or ("/student" if is_authed else "/")
        back_anchor = {"href": target_href, "label": "返回学习空间" if is_authed else "返回首页"}
    elif clean == "/teacher":
        space = "teach"
        spine_mode = "cocreate-spa"
        shell_layout = "spa"
        depth = "D2"
        scene = "cocreate_workbench"
        fallback = f"/teacher/courses?dojo={dojo_arg}" if dojo_arg else "/teacher/courses"
        target_href = safe_internal_path(return_arg or from_arg, current_path=clean) or fallback
        back_anchor = {"href": target_href, "label": f"返回 {origin_title}" if origin_title else "返回课程中心"}
    elif (
        (len(parts) >= 3 and parts[0] == "teacher" and parts[1] == "courses" and parts[2] != "new")
        or (clean == "/teacher/courses" and bool(dojo_arg))
        or (len(parts) >= 3 and parts[0] == "dojo" and parts[2] in {"admin", "studio"})
    ):
        resolved_ref = dojo_ref or (parts[2] if parts[0] == "teacher" and len(parts) >= 3 else (parts[1] if parts[0] == "dojo" and len(parts) >= 2 else dojo_arg))
        space = "teach"
        spine_mode = "course-studio"
        depth = "D1"
        scene = "teacher_studio"
        target_href = safe_internal_path(from_arg or return_arg, current_path=clean) or "/teacher/courses"
        label = "返回课程治理" if target_href.startswith("/admin/dojos") else "返回课程中心"
        back_anchor = {"href": target_href, "label": label}
        items = _course_studio_items(resolved_ref, clean, tab_arg) if resolved_ref else []
        navigation = items
        if resolved_ref:
            course_spine = {
                "dojoRef": resolved_ref,
                "dojoName": dojo_name or resolved_ref,
                "moduleId": module_id or None,
                "moduleName": module_name or None,
                "returnTo": target_href,
                "returnLabel": label,
                "items": items,
            }
    elif clean == "/workspace" or clean.startswith("/workspace/"):
        space = "learn"
        spine_mode = "lab-focus"
        depth = "D2"
        scene = "workspace_lab"
        if dojo_ref and module_id and challenge_id:
            fallback = f"/{dojo_ref}/{module_id}/{challenge_id}"
            fallback_label = "返回章节页"
        elif dojo_ref and module_id:
            fallback = f"/{dojo_ref}/{module_id}"
            fallback_label = "返回章节页"
        else:
            fallback = "/student"
            fallback_label = "返回学习空间"
        target_href = safe_internal_path(return_arg or from_arg, current_path=clean) or fallback
        back_anchor = {"href": target_href, "label": fallback_label}
        if dojo_ref:
            course_spine = {
                "dojoRef": dojo_ref,
                "dojoName": dojo_name or dojo_ref,
                "moduleId": module_id or None,
                "moduleName": module_name or None,
                "returnTo": target_href,
                "returnLabel": fallback_label,
                "items": _course_spine_items(dojo_ref, clean, view_arg),
            }
    elif clean in {"/guide", "/sensai"} or clean.startswith(("/guide/", "/sensai/")):
        space = "learn"
        spine_mode = "guide-chat"
        depth = "D2"
        scene = "guide_chat"
        target_href = safe_internal_path(return_arg or from_arg, current_path=clean) or "/student"
        back_anchor = {"href": target_href, "label": f"返回 {origin_title}" if origin_title else "返回今天"}
    elif (
        (len(parts) >= 3 and parts[0] == "learn")
        or (len(parts) >= 4 and parts[0] == "dojo" and parts[2] == "module")
        or (len(parts) >= 2 and parts[0] not in _RESERVED_TOP_SEGMENTS)
    ):
        resolved_ref = dojo_ref or (parts[1] if parts[0] in {"learn", "dojo"} else parts[0])
        resolved_mod = module_id or (parts[3] if parts[0] == "dojo" and len(parts) >= 4 else (parts[2] if parts[0] == "learn" else parts[1]))
        space = "learn"
        spine_mode = "module-player"
        depth = "D2"
        scene = "module_player"
        fallback = f"/{resolved_ref}" if resolved_ref else "/dojos"
        target_href = safe_internal_path(return_arg or from_arg, current_path=clean) or fallback
        label = f"返回 {dojo_name}" if dojo_name else "返回课程主页"
        back_anchor = {"href": target_href, "label": label}
        items = _course_spine_items(resolved_ref, clean, view_arg) if resolved_ref else []
        navigation = items
        if resolved_ref:
            course_spine = {
                "dojoRef": resolved_ref,
                "dojoName": dojo_name or resolved_ref,
                "moduleId": resolved_mod or None,
                "moduleName": module_name or None,
                "returnTo": target_href,
                "returnLabel": label,
                "items": items,
            }
    elif (len(parts) == 1 and parts[0] not in _RESERVED_TOP_SEGMENTS) or (len(parts) >= 2 and parts[0] == "dojo"):
        resolved_ref = dojo_ref or (parts[1] if parts[0] == "dojo" else parts[0])
        space = "learn"
        spine_mode = "course-spine"
        depth = "D1"
        scene = "course_home"
        fallback = "/dojos?tab=mine" if is_authed else "/dojos?tab=discover"
        target_href = safe_internal_path(from_arg or return_arg, current_path=clean) or fallback
        label = _return_label_for_course(target_href)
        back_anchor = {"href": target_href, "label": label}
        items = _course_spine_items(resolved_ref, clean, view_arg) if resolved_ref else []
        navigation = items
        if resolved_ref:
            course_spine = {
                "dojoRef": resolved_ref,
                "dojoName": dojo_name or resolved_ref,
                "moduleId": None,
                "moduleName": None,
                "returnTo": target_href,
                "returnLabel": label,
                "items": items,
            }
    elif clean == "/admin" or clean.startswith("/admin/"):
        space = "govern"
        spine_mode = "global-govern"
        depth = "D0"
        scene = "admin_console"
        navigation = _global_navigation(spine_mode, clean)
    elif clean.startswith("/teacher/") or clean == "/dojos/create":
        space = "teach"
        spine_mode = "global-teach"
        depth = "D0"
        scene = "teacher_studio"
        navigation = _global_navigation(spine_mode, clean)
    elif clean == "/dojos":
        if is_authed:
            space = "learn"
            spine_mode = "global-learn"
        else:
            space = "portal"
            spine_mode = "global-portal"
        depth = "D0"
        scene = "catalog"
        navigation = _global_navigation(spine_mode, clean)
    elif clean.startswith(("/student", "/learning", "/hacker", "/settings", "/feed")) or clean == "/integrations/rainier/status":
        space = "learn"
        spine_mode = "global-learn"
        depth = "D0"
        scene = "student_hub"
        navigation = _global_navigation(spine_mode, clean)
    else:
        if is_authed:
            space = "learn"
            spine_mode = "global-learn"
        else:
            space = "portal"
            spine_mode = "global-portal"
        depth = "D0"
        scene = "portal"
        navigation = _global_navigation(spine_mode, clean)

    ui_version = resolve_platform_ui_version(user=user, space=space, request_args=req_args, cookies=req_cookies)
    available_spaces = _available_spaces_for(user, product_context)
    active_nav_key = next((item["key"] for item in navigation if item.get("current")), None)
    preview_active = bool(getattr(g, "xj_stateless_preview", False)) if has_app_context() else False
    preview_mismatch = bool(getattr(g, "xj_preview_scope_mismatch", False)) if has_app_context() else False
    live_summary = (
        product_context.get("running")
        if is_authed and isinstance(product_context, dict) and isinstance(product_context.get("running"), dict)
        else None
    )
    appearance = str(((product_context or {}).get("preferences") or {}).get("appearance") or "light").strip().lower()
    theme = "dark" if appearance == "dark" else "light"

    return {
        "uiVersion": ui_version,
        "space": space,
        "spineMode": spine_mode,
        "shellLayout": shell_layout,
        "depth": depth,
        "scene": scene,
        "backAnchor": back_anchor,
        "availableSpaces": available_spaces,
        "navigation": navigation,
        "courseSpine": course_spine,
        "activeNavKey": active_nav_key,
        "preview": {
            "active": preview_active,
            "scopeMismatch": preview_mismatch,
            "exitEndpoint": SESSION_PREVIEW_ENDPOINT,
        },
        "liveSummary": live_summary,
        "theme": theme,
    }


def resolve_shell_space(path: str | None, *, is_authed: bool = False) -> tuple[str, str]:
    stub_user = object() if is_authed else None
    ctx = resolve_unified_shell_context(stub_user, path=path, request_args={}, cookies={})
    return ctx["space"], ctx["scene"]


def platform_shell_context(
    user,
    path: str | None = None,
    *,
    product_context: dict | None = None,
    request_args=None,
    cookies=None,
    dojo=None,
    module=None,
    challenge=None,
) -> dict[str, Any]:
    unified = resolve_unified_shell_context(
        user,
        path=path,
        product_context=product_context,
        request_args=request_args,
        cookies=cookies,
        dojo=dojo,
        module=module,
        challenge=challenge,
    )
    back_anchor = unified["backAnchor"]
    preview = unified["preview"]
    return {
        "xj_shell_context": unified,
        "xj_ui_version": unified["uiVersion"],
        "platform_ui_version": unified["uiVersion"],
        "xj_space": unified["space"],
        "shell_space": unified["space"],
        "xj_spine_mode": unified["spineMode"],
        "xj_shell_layout": unified["shellLayout"],
        "xj_depth": unified["depth"],
        "xj_scene": unified["scene"],
        "xj_return_href": back_anchor["href"] if back_anchor else None,
        "xj_return_label": back_anchor["label"] if back_anchor else None,
        "xj_course_spine": unified["courseSpine"],
        "xj_s1_navigation": unified["navigation"],
        "xj_available_spaces": unified["availableSpaces"],
        "xj_live_summary": unified["liveSummary"],
        "xj_preview_active": preview["active"],
        "xj_is_preview_student": preview["active"],
        "xj_preview_scope_mismatch": preview["scopeMismatch"],
        "xj_preview_exit_endpoint": preview["exitEndpoint"],
        "xj_player_item": getattr(g, "xj_player_item", None) if has_app_context() else None,
        "resolved_theme": unified["theme"],
    }
