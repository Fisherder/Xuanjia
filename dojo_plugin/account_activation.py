import datetime

from flask import jsonify, redirect, request
from sqlalchemy import event
from sqlalchemy.orm import Session
from CTFd.models import db
from CTFd.utils.user import get_current_user

from .config import ACTIVATION_CACHE_TTL
from .utils.redis_pool import get_redis


class AssignedAccountActivation(db.Model):
    __tablename__ = "assigned_account_activations"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    completed_at = db.Column(db.DateTime)


def _activation_cache_key(user_id):
    return f"user:activated:v1:{user_id}"


def invalidate_activation_cache(user_id):
    if user_id is None:
        return
    try:
        get_redis(decode_responses=True).delete(_activation_cache_key(user_id))
    except Exception:
        pass


def _mark_activation_dirty(user_id):
    invalidate_activation_cache(user_id)
    try:
        db.session.info.setdefault("_activation_dirty_uids", set()).add(user_id)
    except Exception:
        pass


@event.listens_for(Session, "after_rollback")
def _clear_activation_cache_on_rollback(session):
    dirty_uids = session.info.pop("_activation_dirty_uids", None)
    if not dirty_uids:
        return
    for uid in dirty_uids:
        invalidate_activation_cache(uid)


@event.listens_for(Session, "after_commit")
def _clear_activation_dirty_on_commit(session):
    dirty_uids = session.info.pop("_activation_dirty_uids", None)
    if not dirty_uids:
        return
    for uid in dirty_uids:
        invalidate_activation_cache(uid)


def activation_required(user):
    if user is None:
        return False
    cache_key = _activation_cache_key(user.id)
    try:
        cached = get_redis(decode_responses=True).get(cache_key)
        if cached == "0":
            return False
        if cached == "1":
            return True
    except Exception:
        pass

    record = AssignedAccountActivation.query.filter_by(user_id=user.id).first()
    required = record is not None and record.completed_at is None
    try:
        get_redis(decode_responses=True).set(
            cache_key,
            "1" if required else "0",
            ex=ACTIVATION_CACHE_TTL,
        )
    except Exception:
        pass
    return required


def require_password_change(user):
    record = AssignedAccountActivation.query.filter_by(user_id=user.id).first()
    if record is None:
        record = AssignedAccountActivation(user_id=user.id)
        db.session.add(record)
    record.completed_at = None
    _mark_activation_dirty(user.id)


def complete_password_change(user):
    completed = datetime.datetime.utcnow()
    record = AssignedAccountActivation.query.filter_by(user_id=user.id).first()
    if record is None:
        record = AssignedAccountActivation(user_id=user.id)
        db.session.add(record)
    record.completed_at = completed
    _mark_activation_dirty(user.id)


def require_account_activation():
    path = request.path
    if request.method == "OPTIONS" or request.endpoint in {"views.themes", "views.themes_beta", "static"} or path.startswith(("/themes/", "/static/", "/assets/")) or path == "/favicon.ico":
        return None
    if path in {"/activate-account", "/login", "/logout", "/pwncollege_api/v1/auth/login", "/pwncollege_api/v1/auth/logout", "/pwncollege_api/v1/users/activation"}:
        return None
    user = get_current_user()
    if not activation_required(user):
        return None
    if path.startswith("/pwncollege_api/"):
        return jsonify({"success": False, "errorCode": "ACCOUNT_ACTIVATION_REQUIRED", "errors": ["请先修改初始密码以激活账号。"], "activationUrl": "/activate-account"}), 403
    target = path + ("?" + request.query_string.decode("utf-8", "replace") if request.query_string else "")
    from urllib.parse import urlencode
    return redirect("/activate-account?" + urlencode({"next": target}))
