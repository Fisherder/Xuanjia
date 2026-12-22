import collections
import datetime
import math
import re
from urllib.parse import urlencode

from flask import Blueprint, Response, redirect, render_template, request, abort, stream_with_context
from sqlalchemy import and_, cast
from CTFd.models import db, Challenges, Solves, Users
from CTFd.utils import get_config
from CTFd.utils.user import get_current_user, is_admin
from CTFd.utils.decorators import authed_only, admins_only, ratelimit

from ..models import DojoUsers, DojoStudents
from ..product.preview_guard import is_preview_student_active, preview_write_payload
from ..utils.dojo import dojo_route

course = Blueprint("course", __name__)


@course.route("/dojo/<dojo>/course")
@course.route("/dojo/<dojo>/course/<resource>")
@dojo_route
def view_course(dojo, resource=None):
    if not dojo.course:
        params = {"view": "resources"}
        if resource:
            params["resource"] = str(resource)
        for passthrough in ("from", "returnTo", "preview"):
            val = request.args.get(passthrough)
            if val:
                params[passthrough] = val
        return redirect(f"/{dojo.reference_id}?{urlencode(params)}", code=308)

    preview_active = is_preview_student_active()
    if request.args.get("user"):
        if preview_active or not dojo.is_admin():
            abort(403)
        user = Users.query.filter_by(id=request.args.get("user")).first_or_404()
        name = f"{user.name} 的"
    else:
        user = get_current_user()
        name = "你的"

    is_course_admin = False if preview_active else (dojo.is_admin(user) if user else False)
    student = DojoStudents.query.filter_by(dojo=dojo, user=user).first()

    identity = dict(name=dojo.course.get("student_id", "身份标识"),
                    value=student.token if student else None)

    setup = {}
    setup["create_account"] = "complete" if user else "incomplete"
    setup["link_student"] = (
        "incomplete" if not student else
        "unknown" if not student.official else
        "complete"
    )

    setup_complete = all(status == "complete" for status in setup.values())

    return render_template("course.html",
                           name=name,
                           identity=identity,
                           setup=setup,
                           setup_complete=setup_complete,
                           user=user,
                           dojo=dojo,
                           is_course_admin=is_course_admin,
                           xj_can_manage_course=is_course_admin)


@course.route("/dojo/<dojo>/course/identity", methods=["PATCH"])
@dojo_route
@authed_only
@ratelimit(method="PATCH", limit=10, interval=60)
def update_identity(dojo):
    if is_preview_student_active():
        return preview_write_payload({"message": "镜像预览模式：身份信息更新已仿真，未写入真实学生数据。"})

    if not dojo.course:
        return {"success": False, "error": "该课程未启用学号身份绑定。"}, 400

    user = get_current_user()
    dojo_user = DojoUsers.query.filter_by(dojo=dojo, user=user).first()

    if dojo_user and dojo_user.type == "admin":
        return {"success": False, "error": "管理员无需绑定学生身份标识。"}

    if dojo_user:
        db.session.delete(dojo_user)

    identity = (request.get_json(silent=True) or {}).get("identity", "").strip()
    student = DojoStudents(dojo=dojo, user=user, token=identity)
    db.session.add(student)
    db.session.commit()

    if not student.official:
        identity_name = dojo.course.get("student_id", "身份标识")
        return {"success": True, "warning": f"你的 {identity_name} 不在官方学生名单中。"}

    return {"success": True}


@course.route("/dojo/<dojo>/admin/grades")
@dojo_route
@authed_only
def view_all_grades(dojo):
    if not dojo.is_admin():
        abort(403)
    return redirect(f"/teacher/courses?{urlencode({'dojo': dojo.reference_id, 'tab': 'grades'})}", code=308)


@course.route("/dojo/<dojo>/admin/users/<user_id>")
@dojo_route
@authed_only
def view_user_info(dojo, user_id):
    if not dojo.is_admin():
        abort(403)

    course_cfg = dojo.course if isinstance(dojo.course, dict) else {}
    user = Users.query.filter_by(id=user_id).first_or_404()
    student = DojoStudents.query.filter_by(dojo=dojo, user=user).first()
    identity = dict(identity_name=course_cfg.get("student_id", "身份标识"),
                    identity_value=student.token if student else None)

    return render_template("dojo_admin_user.html",
                           dojo=dojo,
                           user=user,
                           **identity)
