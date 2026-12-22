import collections
import hashlib
import math
from urllib.parse import urlencode

from flask import Blueprint, make_response, render_template, redirect, request, url_for
from sqlalchemy import case
from sqlalchemy.orm.attributes import set_committed_value
from CTFd.models import Users, db
from CTFd.utils import get_config
from CTFd.utils.user import get_current_user
from CTFd.utils.decorators import authed_only, admins_only

from ..config import ANON_DOJOS_CACHE_TTL
from ..models import DojoChallenges, DojoModules, Dojos, DojoAdmins, DojoUsers
from ..product.preview_guard import is_preview_student_active
from ..utils.dojo import generate_ssh_keypair
from ..utils.redis_pool import singleflight_swr
from ..utils.stats import get_container_stats


dojos = Blueprint("pwncollege_dojos", __name__)


def _dojo_catalog_aggregates():
    modules_subquery = (
        db.session.query(
            DojoModules.dojo_id.label("dojo_id"),
            db.func.count().label("modules_count"),
        )
        .group_by(DojoModules.dojo_id)
        .subquery()
    )
    challenges_subquery = (
        db.session.query(
            DojoChallenges.dojo_id.label("dojo_id"),
            db.func.count().label("challenges_count"),
            db.func.coalesce(
                db.func.sum(case((DojoChallenges.required.is_(True), 1), else_=0)),
                0,
            ).label("required_challenges_count"),
        )
        .filter(DojoChallenges.supported())
        .group_by(DojoChallenges.dojo_id)
        .subquery()
    )
    return modules_subquery, challenges_subquery


def _render_dojos_listing_html(template, user):
    categorized_dojos = {
        "welcome": [],
        "topic": [],
        "public": [],
        "course": [],
        "member": [],
        "admin": [],
        "next": [],
    }

    preview_active = is_preview_student_active()
    hidden_ids = set(str(get_config(f"course_catalog_hidden_user_{user.id}", "") or "").split(",")) if user else set()
    admin_dojo_ids = set()
    membership_ids = set()
    modules_subquery, challenges_subquery = _dojo_catalog_aggregates()
    dojo_query = (
        Dojos.viewable(user=user)
        .outerjoin(modules_subquery, Dojos.dojo_id == modules_subquery.c.dojo_id)
        .outerjoin(challenges_subquery, Dojos.dojo_id == challenges_subquery.c.dojo_id)
        .add_columns(
            db.func.coalesce(modules_subquery.c.modules_count, 0).label("modules_count"),
            db.func.coalesce(challenges_subquery.c.challenges_count, 0).label("challenges_count"),
            db.func.coalesce(challenges_subquery.c.required_challenges_count, 0).label("required_challenges_count"),
        )
    )
    if user:
        solves_subquery = (
            DojoChallenges.solves(user=user, ignore_visibility=True, ignore_admins=False)
            .group_by(DojoChallenges.dojo_id)
            .with_entities(DojoChallenges.dojo_id, db.func.count().label("solve_count"))
            .subquery()
        )
        dojo_rows = (
            dojo_query
            .outerjoin(solves_subquery, Dojos.dojo_id == solves_subquery.c.dojo_id)
            .add_columns(db.func.coalesce(solves_subquery.c.solve_count, 0).label("solve_count"))
            .all()
        )
        admin_dojo_ids = {
            dojo_id
            for (dojo_id,) in db.session.query(DojoAdmins.dojo_id)
            .filter(DojoAdmins.user_id == user.id)
            .all()
        }
        membership_ids = {
            dojo_id
            for (dojo_id,) in db.session.query(DojoUsers.dojo_id)
            .filter(DojoUsers.user_id == user.id)
            .all()
        }
    else:
        dojo_rows = [(*row, 0) for row in dojo_query.all()]

    for dojo, mod_cnt, chal_cnt, req_cnt, solves in dojo_rows:
        set_committed_value(dojo, "modules_count", int(mod_cnt or 0))
        set_committed_value(dojo, "challenges_count", int(chal_cnt or 0))
        set_committed_value(dojo, "required_challenges_count", int(req_cnt or 0))
        if str(dojo.dojo_id) in hidden_ids:
            continue
        if not (dojo.type == "hidden" or (dojo.type == "example" and dojo.official)):
            categorized_dojos.setdefault(dojo.type, []).append((dojo, solves))
        if dojo.dojo_id in membership_ids:
            categorized_dojos["member"].append((dojo, solves))
        if not preview_active and dojo.dojo_id in admin_dojo_ids:
            categorized_dojos["admin"].append((dojo, 0))

    curriculum = categorized_dojos["welcome"] + categorized_dojos["topic"]

    getting_started = next((
        (dojo, solves) for dojo, solves in categorized_dojos["welcome"]
        if dojo.reference_id == "welcome"
    ), None)

    if not user:
        categorized_dojos["next"] = [getting_started] if getting_started else []
    else:
        categorized_dojos["next"] = []

        for i, (dojo, solves) in enumerate(curriculum):
            if solves < dojo.required_challenges_count and (solves > 0 or i > 0 and curriculum[i - 1][1] > 0):
                categorized_dojos["next"].append((dojo, solves))

        if not categorized_dojos["next"]:
            if getting_started and getting_started[1] == 0:
                categorized_dojos["next"].append(getting_started)
            elif all(solves >= dojo.required_challenges_count for dojo, solves in curriculum):
                categorized_dojos["next"] = categorized_dojos["public"][:]

    dojo_container_counts = collections.Counter(stats["dojo"] for stats in get_container_stats())

    all_rows = []
    seen = set()
    for group in categorized_dojos.values():
        for dojo, solves in group:
            if dojo.dojo_id in seen:
                continue
            seen.add(dojo.dojo_id)
            if preview_active or not user or getattr(user, "type", None) != "admin":
                if dojo.type in {"hidden", "example"} and dojo.dojo_id not in membership_ids:
                    continue
            data = dojo.data if isinstance(dojo.data, dict) else {}
            raw_duration = data.get("estimated_minutes") or data.get("duration_minutes")
            try:
                duration = max(0, int(raw_duration)) if raw_duration is not None else None
            except (TypeError, ValueError):
                duration = None
            content_type = str(data.get("learning_type") or data.get("content_type") or "").upper()
            if content_type not in {"THEORY", "CTF", "SIMULATION"}:
                content_type = "CTF" if dojo.challenges_count else "THEORY"
            difficulty = str(data.get("difficulty") or data.get("level") or "未标注")[:40]
            topic = str(data.get("topic") or data.get("category") or "网络安全")[:80]
            all_rows.append(
                {
                    "dojo": dojo,
                    "solves": int(solves or 0),
                    "joined": dojo.dojo_id in membership_ids,
                    "topic": topic,
                    "difficulty": difficulty,
                    "contentType": content_type,
                    "durationMinutes": duration,
                    "provider": "OFFICIAL" if dojo.official else "TEACHER",
                    "publisher": "玄甲官方" if dojo.official else "课程教师",
                }
            )
    tab = str(request.args.get("tab") or ("mine" if user else "discover")).lower()
    if tab not in {"mine", "discover"}:
        tab = "mine" if user else "discover"
    query = str(request.args.get("q") or "").strip()[:120]
    topic_filter = str(request.args.get("topic") or "").strip()[:80]
    difficulty_filter = str(request.args.get("difficulty") or "").strip()[:40]
    type_filter = str(request.args.get("type") or "").strip().upper()[:24]
    duration_filter = str(request.args.get("duration") or "").strip().lower()[:24]
    provider_filter = str(request.args.get("provider") or "").strip().upper()[:24]
    rows = [row for row in all_rows if row["joined"] == (tab == "mine")]
    if query:
        needle = query.casefold()
        rows = [
            row for row in rows
            if needle in str(row["dojo"].name or row["dojo"].id).casefold()
            or needle in str(row["dojo"].description or "").casefold()
            or needle in row["topic"].casefold()
        ]
    if topic_filter:
        rows = [row for row in rows if row["topic"] == topic_filter]
    if difficulty_filter:
        rows = [row for row in rows if row["difficulty"] == difficulty_filter]
    if type_filter:
        rows = [row for row in rows if row["contentType"] == type_filter]
    if provider_filter:
        rows = [row for row in rows if row["provider"] == provider_filter]
    if duration_filter:
        rows = [
            row for row in rows
            if row["durationMinutes"] is not None and (
                duration_filter == "short" and row["durationMinutes"] <= 120
                or duration_filter == "medium" and 120 < row["durationMinutes"] <= 600
                or duration_filter == "long" and row["durationMinutes"] > 600
            )
        ]
    rows.sort(key=lambda row: (not row["dojo"].official, str(row["dojo"].name or row["dojo"].id).casefold()))
    try:
        page = max(1, int(request.args.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    per_page = 24
    total_pages = max(1, math.ceil(len(rows) / per_page))
    page = min(page, total_pages)
    page_rows = rows[(page - 1) * per_page:page * per_page]
    base_args = {
        key: value
        for key, value in {
            "tab": tab,
            "q": query,
            "topic": topic_filter,
            "difficulty": difficulty_filter,
            "type": type_filter,
            "duration": duration_filter,
            "provider": provider_filter,
        }.items()
        if value
    }
    def page_url(target):
        return f"/dojos?{urlencode({**base_args, 'page': target})}"
    catalog = {
        "tab": tab,
        "query": query,
        "topic": topic_filter,
        "difficulty": difficulty_filter,
        "contentType": type_filter,
        "duration": duration_filter,
        "provider": provider_filter,
        "rows": page_rows,
        "total": len(rows),
        "page": page,
        "totalPages": total_pages,
        "previousUrl": page_url(page - 1) if page > 1 else None,
        "nextUrl": page_url(page + 1) if page < total_pages else None,
        "topics": sorted({row["topic"] for row in all_rows if not row["joined"]}),
        "difficulties": sorted({row["difficulty"] for row in all_rows if not row["joined"]}),
        "mineCount": sum(row["joined"] for row in all_rows),
        "discoverCount": sum(not row["joined"] for row in all_rows),
    }
    return render_template(
        template,
        user=user,
        categorized_dojos=categorized_dojos,
        dojo_container_counts=dojo_container_counts,
        catalog=catalog,
        xj_can_manage_course=False if preview_active else bool(admin_dojo_ids or (user and getattr(user, "type", None) == "admin")),
    )


@dojos.route("/dojos")
def listing(template="dojos.html"):
    user = get_current_user()
    if user is None:
        canonical_args = urlencode(sorted(request.args.items(multi=True)))
        digest = hashlib.sha256(f"{template}:{canonical_args}".encode("utf-8")).hexdigest()[:24]
        html = singleflight_swr(
            f"anon:dojos:v1:{digest}",
            ANON_DOJOS_CACHE_TTL,
            lambda: _render_dojos_listing_html(template, None),
        )
        response = make_response(html)
        response.headers["Cache-Control"] = "private, no-cache"
        response.vary.add("Cookie")
        return response

    response = make_response(_render_dojos_listing_html(template, user))
    response.cache_control.no_store = True
    return response


@dojos.route("/dojos/create")
@authed_only
def dojo_create():
    public_key, private_key = generate_ssh_keypair()
    return render_template(
        "dojo_create.html",
        public_key=public_key,
        private_key=private_key,
        example_dojos=Dojos.viewable().where(Dojos.data["type"].astext == "example").all(),
    )




@dojos.route("/admin/dojos")
@admins_only
def view_all_dojos():
    query_text = str(request.args.get("q") or "").strip()[:120]
    source = str(request.args.get("source") or "all").strip().lower()
    if source not in {"all", "repository", "database"}:
        source = "all"
    try:
        page = max(1, int(request.args.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    page_size = 25

    query = Dojos.query
    if query_text:
        pattern = f"%{query_text}%"
        query = query.filter(
            db.or_(Dojos.name.ilike(pattern), Dojos.id.ilike(pattern))
        )
    if source == "repository":
        query = query.filter(Dojos.repository.isnot(None))
    elif source == "database":
        query = query.filter(Dojos.repository.is_(None))

    total = query.order_by(None).count()
    total_pages = max(1, math.ceil(total / page_size))
    page = min(page, total_pages)
    courses = (
        query.options(
            db.undefer(Dojos.modules_count),
            db.undefer(Dojos.challenges_count),
        )
        .order_by(*Dojos.ordering())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    course_ids = [course.dojo_id for course in courses]
    membership_counts = dict(
        db.session.query(DojoUsers.dojo_id, db.func.count(DojoUsers.user_id))
        .filter(DojoUsers.dojo_id.in_(course_ids))
        .group_by(DojoUsers.dojo_id)
        .all()
    ) if course_ids else {}
    teacher_rows = (
        db.session.query(DojoAdmins.dojo_id, Users.name)
        .join(Users, Users.id == DojoAdmins.user_id)
        .filter(DojoAdmins.dojo_id.in_(course_ids))
        .order_by(Users.name)
        .all()
    ) if course_ids else []
    teachers = collections.defaultdict(list)
    for course_id, name in teacher_rows:
        teachers[course_id].append(name)

    workflow_labels = {
        "draft": "草稿",
        "queued": "等待处理",
        "running": "处理中",
        "validating": "验证中",
        "needs_review": "待审核",
        "partial_success": "部分完成",
        "published": "已发布",
        "failed": "处理失败",
        "canceled": "已取消",
    }
    rows = []
    for course in courses:
        data = course.data if isinstance(course.data, dict) else {}
        raw_workflow = str(data.get("status") or "").strip().lower()
        archived = bool(data.get("archived"))
        workflow = "archived" if archived else raw_workflow
        if archived:
            workflow_label = "已归档"
        elif workflow in workflow_labels:
            workflow_label = workflow_labels[workflow]
        else:
            workflow_label = "状态待补充"
        repository_backed = bool(course.repository)
        issues = []
        if not course.name:
            issues.append("缺少课程名称")
        if not archived and not raw_workflow:
            issues.append("未标注发布状态")
        rows.append(
            {
                "id": course.reference_id,
                "name": course.name or course.id,
                "source": "repository" if repository_backed else "database",
                "sourceLabel": "Git 仓库" if repository_backed else "平台创建",
                "workflow": workflow or "unknown",
                "workflowLabel": workflow_label,
                "teacherNames": teachers[course.dojo_id],
                "studentCount": max(
                    0,
                    int(membership_counts.get(course.dojo_id, 0))
                    - len(teachers[course.dojo_id]),
                ),
                "moduleCount": int(course.modules_count or 0),
                "itemCount": int(course.challenges_count or 0),
                "issues": issues,
                "href": f"/{course.reference_id}?from=/admin/dojos",
                "manageHref": f"/teacher/courses?{urlencode({'dojo': course.reference_id, 'from': '/admin/dojos'})}",
            }
        )

    base_args = {
        key: value
        for key, value in {"q": query_text, "source": source}.items()
        if value and value != "all"
    }

    def page_url(target):
        return f"/admin/dojos?{urlencode({**base_args, 'page': target})}"

    return render_template(
        "admin_dojos.html",
        course_rows=rows,
        catalog={
            "query": query_text,
            "source": source,
            "total": total,
            "page": page,
            "totalPages": total_pages,
            "previousUrl": page_url(page - 1) if page > 1 else None,
            "nextUrl": page_url(page + 1) if page < total_pages else None,
        },
    )


def dojos_override():
    return redirect(url_for("pwncollege_dojos.listing"), code=308)
