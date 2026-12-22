from __future__ import annotations

from flask import g, jsonify, make_response, request
from flask_restx import Namespace, Resource
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...product.preview_guard import (
    PREVIEW_TTL_SECONDS,
    SESSION_PREVIEW_ENDPOINT,
    _audit_denied_preview,
    apply_preview_cookie,
    can_use_student_preview,
    clear_preview_cookie,
    is_preview_scope_mismatch,
    is_preview_student_active,
    safe_preview_return_href,
)

session_preview_namespace = Namespace("session", description="Session preview state controls")


def _parse_active_flag(raw) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    text = str(raw or "").strip().lower()
    return text in {"1", "true", "yes", "on", "student"}


@session_preview_namespace.route("/preview")
class SessionPreview(Resource):
    def get(self):
        user = get_current_user()
        active = is_preview_student_active()
        mismatch = is_preview_scope_mismatch()
        return {
            "success": True,
            "active": active,
            "preview": active,
            "previewMode": active,
            "scopeMismatch": mismatch,
            "canPreview": can_use_student_preview(user),
            "exit_endpoint": SESSION_PREVIEW_ENDPOINT,
        }

    @authed_only
    def post(self):
        user = get_current_user()
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            payload = {}
        active = _parse_active_flag(payload.get("active"))
        return_href = safe_preview_return_href(payload.get("returnHref") or payload.get("returnTo"))

        if not active:
            g.xj_stateless_preview = False
            g.xj_preview_scope_mismatch = False
            g.xj_preview_clear_cookie = True
            response = make_response(
                jsonify(
                    {
                        "success": True,
                        "active": False,
                        "preview": False,
                        "previewMode": False,
                        "scopeMismatch": False,
                        "returnHref": return_href,
                        "exit_endpoint": SESSION_PREVIEW_ENDPOINT,
                    }
                ),
                200,
            )
            clear_preview_cookie(response)
            response.headers["X-XJ-Preview-Mode"] = "off"
            return response

        if not can_use_student_preview(user):
            _audit_denied_preview(user, "api")
            return make_response(
                jsonify(
                    {
                        "success": False,
                        "error": "FORBIDDEN",
                        "errorCode": "PREVIEW_FORBIDDEN",
                        "active": False,
                        "preview": False,
                        "previewMode": False,
                        "exit_endpoint": SESSION_PREVIEW_ENDPOINT,
                        "message": "仅教师或平台管理员可开启学生视角预览。",
                    }
                ),
                403,
            )

        g.xj_stateless_preview = True
        g.xj_preview_scope_mismatch = False
        response = make_response(
            jsonify(
                {
                    "success": True,
                    "active": True,
                    "preview": True,
                    "previewMode": True,
                    "scopeMismatch": False,
                    "ttlSeconds": PREVIEW_TTL_SECONDS,
                    "returnHref": return_href,
                    "exit_endpoint": SESSION_PREVIEW_ENDPOINT,
                }
            ),
            200,
        )
        apply_preview_cookie(response, user.id)
        response.headers["X-XJ-Preview-Mode"] = "student"
        return response
