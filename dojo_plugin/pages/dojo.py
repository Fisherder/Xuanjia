import collections
import json
import shutil
import subprocess
import threading
from pathlib import Path
from urllib.parse import urlencode
import logging
import traceback
import datetime
import sys
import re

import docker.errors
import requests

from ..agent_runtime.scope import build_scope, ScopeError

from flask import Blueprint, render_template, abort, send_file, redirect, url_for, Response, stream_with_context, request, g
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.sql import or_
from CTFd.plugins import bypass_csrf_protection
from CTFd.models import Challenges, db, Solves, Users
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user, is_admin
from CTFd.utils.helpers import get_infos

from ..utils import current_container_for_display_cached, get_all_containers, render_markdown
from ..utils.redis_pool import get_redis
from ..utils.stats import get_container_stats, get_dojo_stats, get_challenge_solves
from ..utils.dojo import dojo_route, get_current_dojo_challenge, dojo_update, dojo_admins_only
from ..utils.image_pulls import enqueue_dojo_image_pulls
from ..utils.query_timer import query_timeout
from ..models import (
    Dojos,
    DojoChallenges,
    DojoMembers,
    DojoModules,
    DojoResources,
    DojoStudents,
    DojoUsers,
    LearningItemProgress,
    TeachingArtifacts,
)
from ..config import AGENT_RUNTIME_PUBLIC_ORIGIN, DOJOS_DIR, DOJO_EDIT_URLS_CACHE_TTL
from ..product.preview_guard import is_preview_student_active

dojo = Blueprint("pwncollege_dojo", __name__)
#pylint:disable=redefined-outer-name
logger = logging.getLogger(__name__)

_EDIT_URLS_L1_LOCK = threading.Lock()
_EDIT_URLS_L1 = {}


def _git_head_mtime_ns(dojo):
    try:
        return (dojo.path / ".git" / "HEAD").stat().st_mtime_ns
    except OSError:
        return 0


def _edit_urls_redis_key(dojo_id):
    return f"dojo:git_edit_urls:v1:{dojo_id}"


def invalidate_dojo_edit_urls(dojo_id):
    with _EDIT_URLS_L1_LOCK:
        for key in [k for k in _EDIT_URLS_L1 if k[0] == dojo_id]:
            _EDIT_URLS_L1.pop(key, None)
    try:
        get_redis(decode_responses=True).delete(_edit_urls_redis_key(dojo_id))
    except Exception:
        pass


def _cached_dojo_edit_bundle(dojo, modules):
    if not (dojo.official and dojo.repository and dojo.path.exists()):
        return None
    head_mtime = _git_head_mtime_ns(dojo)
    l1_key = (dojo.dojo_id, head_mtime)
    with _EDIT_URLS_L1_LOCK:
        cached = _EDIT_URLS_L1.get(l1_key)
        if cached is not None:
            return cached

    redis_key = _edit_urls_redis_key(dojo.dojo_id)
    try:
        raw = get_redis(decode_responses=True).get(redis_key)
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("mtime") == head_mtime:
                with _EDIT_URLS_L1_LOCK:
                    _EDIT_URLS_L1[l1_key] = parsed
                return parsed
    except Exception:
        pass

    branch = get_dojo_branch(dojo)
    dojo_description_url = (
        find_description_edit_url(
            dojo,
            ["DESCRIPTION.md", "dojo.yml"],
            search_pattern=re.compile(r"^description:"),
            branch=branch,
        )
        if dojo.description
        else None
    )
    module_urls = {}
    for module in modules:
        mod_desc_url = (
            find_description_edit_url(
                dojo,
                [f"{module.id}/DESCRIPTION.md", f"{module.id}/module.yml", "dojo.yml"],
                search_pattern=re.compile(r"^description:"),
                branch=branch,
            )
            if module.description
            else None
        )
        challenge_urls = {}
        for challenge in module.challenges:
            if challenge.description:
                challenge_urls[challenge.id] = find_description_edit_url(
                    dojo,
                    [
                        f"{module.id}/{challenge.id}/DESCRIPTION.md",
                        f"{module.id}/{challenge.id}/challenge.yml",
                        f"{module.id}/module.yml",
                        "dojo.yml",
                    ],
                    search_pattern=re.compile(
                        rf"^\s*-?\s*id:\s*[\"']?{re.escape(challenge.id)}[\"']?"
                    ),
                    branch=branch,
                )
        resource_urls = {}
        for resource in module.resources:
            if resource.type == "markdown":
                resource_urls[str(resource.resource_index)] = find_description_edit_url(
                    dojo,
                    [f"{module.id}/module.yml", "dojo.yml"],
                    search_pattern=re.compile(
                        rf"^\s*-?\s*name:\s*[\"']?{re.escape(resource.name)}[\"']?"
                    ),
                    branch=branch,
                )
        module_urls[module.id] = {
            "description": mod_desc_url,
            "challenges": challenge_urls,
            "resources": resource_urls,
        }

    bundle = {
        "mtime": head_mtime,
        "branch": branch,
        "dojo_description": dojo_description_url,
        "modules": module_urls,
    }
    with _EDIT_URLS_L1_LOCK:
        for key in [k for k in _EDIT_URLS_L1 if k[0] == dojo.dojo_id]:
            _EDIT_URLS_L1.pop(key, None)
        _EDIT_URLS_L1[l1_key] = bundle
    try:
        get_redis(decode_responses=True).set(
            redis_key,
            json.dumps(bundle),
            ex=DOJO_EDIT_URLS_CACHE_TTL,
        )
    except Exception:
        pass
    return bundle


def _safe_display_container(user):
    try:
        return current_container_for_display_cached(user)
    except (docker.errors.DockerException, requests.RequestException):
        logger.warning("Workspace status is unavailable while rendering the course")
        return None


def _is_visibility_open(visibility, now):
    if visibility is None:
        return True
    if visibility.start and now < visibility.start:
        return False
    if visibility.stop and now > visibility.stop:
        return False
    return True


def _module_visible_challenges_in_memory(module, now, *, required_only=False):
    result = []
    for challenge in module.challenges:
        if required_only and not challenge.required:
            continue
        if (challenge.data or {}).get("publication_state") == "DRAFT":
            continue
        if not challenge.supported():
            continue
        if not _is_visibility_open(challenge.visibility, now):
            continue
        result.append(challenge)
    return result

def get_dojo_branch(dojo):
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=dojo.path,
            capture_output=True,
            text=True,
            timeout=1
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    return "main"

def find_description_edit_url(dojo, relative_paths, search_pattern=None, branch="main"):
    if not (dojo.official and dojo.repository):
        return None

    for relative_path in relative_paths:
        full_path = dojo.path / relative_path

        if not full_path.exists():
            continue

        line_num = 1
        if relative_path.endswith('.yml') and search_pattern:
            with open(full_path, 'r') as f:
                content = f.read()
            match = search_pattern.search(content)
            if match:
                line_num = content[:match.start()].count('\n') + 1

        return f"https://github.com/{dojo.repository}/edit/{branch}/{relative_path}#L{line_num}"

    return None


def resolve_dojo_path(dojo, *parts):
    base = dojo.path.resolve()
    candidate = (dojo.path / Path(*parts)).resolve()
    if not candidate.is_relative_to(base):
        abort(404)
    return candidate


@dojo.route("/<dojo>")
@dojo.route("/<dojo>/")
@dojo_route
def listing(dojo):
    infos = get_infos()
    user = get_current_user()
    dojo_user = DojoUsers.query.filter_by(dojo=dojo, user=user).first() if user else None
    raw_course_admin = dojo.is_admin(user) if user else False
    is_course_admin = False if is_preview_student_active() else raw_course_admin
    active_course_view = str(request.args.get("view") or "overview").strip().lower()
    if active_course_view not in {"overview", "grades", "resources", "activity"}:
        active_course_view = "overview"
    stats = get_dojo_stats(dojo)
    awards = dojo.awards()
    module_container_counts = collections.Counter(
        container["module"]
        for container in get_container_stats()
        if container["dojo"] == dojo.reference_id
    )
    stats["active"] = sum(module_container_counts.values())

    modules = (
        DojoModules.query.filter_by(dojo_id=dojo.dojo_id)
        .options(
            selectinload(DojoModules.visibility),
            selectinload(DojoModules._challenges).selectinload(DojoChallenges.visibility),
            selectinload(DojoModules._resources).selectinload(DojoResources.visibility),
        )
        .order_by(DojoModules.module_index)
        .all()
    )
    set_committed_value(dojo, "_modules", modules)
    edit_bundle = _cached_dojo_edit_bundle(dojo, modules) if dojo.description else None
    description_edit_url = edit_bundle.get("dojo_description") if edit_bundle else None

    solved_ids = set()
    if user:
        solved_ids = {
            challenge_id
            for (challenge_id,) in DojoChallenges.solves(
                user=user,
                dojo=dojo,
                ignore_visibility=True,
                ignore_admins=False,
            ).with_entities(DojoChallenges.challenge_id).all()
        }
    now = datetime.datetime.utcnow()
    course_modules = []
    for module in modules:
        if not (_is_visibility_open(module.visibility, now) or is_course_admin):
            continue
        required = _module_visible_challenges_in_memory(module, now, required_only=True)
        solved = sum(row.challenge_id in solved_ids for row in required)
        course_modules.append(
            {
                "module": module,
                "required": len(required),
                "solved": solved,
                "nextChallenge": next(
                    (row for row in required if row.challenge_id not in solved_ids),
                    None,
                ),
            }
        )
    next_module = next(
        (row for row in course_modules if row["nextChallenge"] is not None),
        course_modules[0] if course_modules else None,
    )

    return render_template(
        "dojo.html",
        dojo=dojo,
        user=user,
        dojo_user=dojo_user,
        is_course_admin=is_course_admin,
        xj_can_manage_course=is_course_admin,
        active_course_view=active_course_view,
        stats=stats,
        infos=infos,
        awards=awards,
        module_container_counts=module_container_counts,
        description_edit_url=description_edit_url,
        student_course_context={
            "modules": course_modules,
            "byModuleId": {row["module"].id: row for row in course_modules},
            "next": next_module,
            "required": sum(row["required"] for row in course_modules),
            "solved": sum(row["solved"] for row in course_modules),
        },
    )


@dojo_route
def _view_dojo_path_bound(dojo, path, subpath=None):
    module = DojoModules.from_id(dojo.reference_id, path).first()
    if module:
        if subpath:
            DojoChallenges.query.filter_by(
                dojo=dojo,
                module=module,
                id=subpath,
            ).first_or_404()
            return view_module(dojo, module, scroll_to_challenge=subpath)
        return view_module(dojo, module)
    elif path in dojo.pages and not subpath:
        return view_page(dojo, path)
    else:
        abort(404)


@dojo.route("/<dojo>/<path>")
@dojo.route("/<dojo>/<path>/")
@dojo.route("/<dojo>/<path>/<subpath>")
@dojo.route("/<dojo>/<path>/<subpath>/")
def view_dojo_path(dojo, path, subpath=None):
    if dojo == "learn" and subpath is not None:
        from .learning import unified_learning_player

        return unified_learning_player(dojo=path, module=subpath)
    return _view_dojo_path_bound(dojo=dojo, path=path, subpath=subpath)


@dojo.route("/active-module")
@dojo.route("/active-module/")
@authed_only
def active_module():
    user = get_current_user()
    container = _safe_display_container(user)
    active_challenge = get_current_dojo_challenge(user, container=container)
    if not active_challenge:
        return {}

    g.dojo = active_challenge.dojo

    current_challenge = active_challenge
    now = datetime.datetime.utcnow()
    module_challenges = (
        DojoChallenges.query.filter_by(
            dojo_id=current_challenge.dojo_id,
            module_index=current_challenge.module_index,
        )
        .options(selectinload(DojoChallenges.visibility))
        .order_by(DojoChallenges.challenge_index)
        .all()
    )
    challenges = [
        challenge
        for challenge in module_challenges
        if (challenge.data or {}).get("publication_state") != "DRAFT"
        and challenge.supported()
        and _is_visibility_open(challenge.visibility, now)
    ]
    if current_challenge not in challenges:
        return {}
    current_index = challenges.index(current_challenge)

    previous_challenge = challenges[current_index - 1] if current_index > 0 else None
    next_challenge = challenges[current_index + 1] if current_index < (len(challenges) - 1) else None

    def challenge_info(challenge):
        if not challenge:
            return {}
        return {
            "module_name": challenge.module.name,
            "module_id": challenge.module.id,
            "dojo_name": challenge.dojo.name,
            "dojo_reference_id": challenge.dojo.reference_id,
            "challenge_id": challenge.challenge_id,
            "challenge_name": challenge.name,
            "challenge_reference_id": challenge.id,
            "description": render_markdown(challenge.description).strip() if challenge == current_challenge else None,
        }

    return {
        "c_previous": challenge_info(previous_challenge),
        "c_current": challenge_info(current_challenge),
        "c_next": challenge_info(next_challenge),
    }


@dojo.route("/dojo/<dojo>")
@dojo_route
def view_dojo(dojo):
    query = request.query_string.decode("utf-8", errors="ignore")
    target = url_for("pwncollege_dojo.listing", dojo=dojo.reference_id)
    return redirect(f"{target}?{query}" if query else target, code=308)


def _no_store_redirect(location, *, code=303):
    response = redirect(location, code=code)
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@dojo.route("/dojo/<dojo>/join", methods=["GET", "POST"])
@dojo.route("/dojo/<dojo>/join/", methods=["GET", "POST"])
@authed_only
def join_dojo(dojo):
    dojo = Dojos.from_id(dojo).first()
    if not dojo:
        abort(404)

    course_url = url_for("pwncollege_dojo.listing", dojo=dojo.reference_id)
    if request.method != "POST":
        # Enrollment is a state change and must never happen through a GET.
        # Keep the legacy entrypoint as a clean redirect so old bookmarks do
        # not break, while requiring an explicit user action on the course.
        return _no_store_redirect(course_url)

    if not (dojo.official or dojo.type in {"public", "course"}):
        abort(404)
    if dojo.password:
        # Password-protected legacy courses now use the course-code flow. A
        # secret is never accepted in a URL or reflected into navigation.
        return _no_store_redirect("/student#join-course")

    try:
        member = DojoMembers(dojo=dojo, user=get_current_user())
        db.session.add(member)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()

    return _no_store_redirect(course_url)


@dojo.route("/dojo/<dojo>/join/<path:_legacy_secret>", methods=["GET"])
@authed_only
def legacy_join_dojo(dojo, _legacy_secret):
    """Retire password-bearing enrollment URLs without performing a write."""
    course = Dojos.from_id(dojo).first()
    if not course:
        abort(404)
    destination = (
        "/student#join-course"
        if course.password
        else url_for("pwncollege_dojo.listing", dojo=course.reference_id)
    )
    return _no_store_redirect(destination)


@dojo.route("/dojo/<dojo>/update/", methods=["GET", "POST"])
@dojo.route("/dojo/<dojo>/update/<update_code>", methods=["GET", "POST"])
@bypass_csrf_protection
def update_dojo(dojo, update_code=None):
    dojo = Dojos.from_id(dojo).first()
    if not dojo:
        return {"success": False, "error": "未找到课程。"}, 404

    if dojo.update_code != update_code:
        return {"success": False, "error": "无权执行此操作。"}, 403

    try:
        dojo_update(dojo)
        db.session.commit()
        invalidate_dojo_edit_urls(dojo.dojo_id)
    except IntegrityError as e:
        db.session.rollback()
        error = str(e)
        match = re.search(r"Key \(dojo_id, module_index, id\)=\(.*?,\s*(\d+),\s*([^\)]+)\)", error)

        if not match:
            print(f"ERROR: Dojo update failed with unparsed IntegrityError for {dojo}", file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
            return {"success": False, "error": "课程数据完整性错误：可能存在重复的题目 ID。"}, 400

        module_index_str, challenge_id = match.groups()
        module_index = int(module_index_str)
        challenge_id = challenge_id.strip()

        if module_index >= len(dojo.modules):
            print(f"ERROR: IntegrityError for {dojo} references out-of-bounds module_index {module_index}", file=sys.stderr, flush=True)
            return {"success": False, "error": "课程数据完整性错误：单元数据不一致。"}, 400

        module = dojo.modules[module_index]
        challenge = next((c for c in module.challenges if c.id == challenge_id), None)

        module_name = module.name
        challenge_name = challenge.name if challenge else challenge_id
        error_message = f"单元“{module_name}”中重复使用了题目 ID “{challenge_id}”。"

        return {"success": False, "error": error_message}, 400

    except Exception as e:
        db.session.rollback()
        print(f"ERROR: Dojo update failed for {dojo}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        return {"success": False, "error": "更新课程失败，请检查课程配置。"}, 400

    try:
        enqueue_dojo_image_pulls(dojo)
    except Exception as e:
        logger.error(f"Failed to enqueue image pulls for {dojo.reference_id}: {e}", exc_info=True)
    return {"success": True}

@dojo.route("/dojo/<dojo>/delete/", methods=["POST"])
@authed_only
def delete_dojo(dojo):
    dojo = Dojos.from_id(dojo).first()
    if not dojo:
        return {"success": False, "error": "未找到课程。"}, 404

    # Check if the current user is an admin of the dojo
    if not is_admin():
        abort(403)

    learning_path = DOJOS_DIR / ".learning" / dojo.hex_dojo_id
    try:
        challenge_ids = [
            challenge_id
            for challenge_id, in (
                db.session.query(DojoChallenges.challenge_id)
                .filter(DojoChallenges.dojo_id == dojo.dojo_id)
                .all()
            )
        ]
        DojoUsers.query.filter(DojoUsers.dojo_id == dojo.dojo_id).delete()
        Dojos.query.filter(Dojos.dojo_id == dojo.dojo_id).delete()
        db.session.flush()
        if challenge_ids:
            referenced_ids = {
                challenge_id
                for challenge_id, in (
                    db.session.query(DojoChallenges.challenge_id)
                    .filter(DojoChallenges.challenge_id.in_(challenge_ids))
                    .all()
                )
            }
            orphan_ids = set(challenge_ids) - referenced_ids
            if orphan_ids:
                Challenges.query.filter(Challenges.id.in_(orphan_ids)).delete(
                    synchronize_session=False
                )
        db.session.commit()
        shutil.rmtree(learning_path, ignore_errors=True)
    except Exception as e:
        db.session.rollback()
        print(f"ERROR: Dojo failed for {dojo}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        return {"success": False, "error": "删除课程失败，请稍后重试。"}, 400
    return {"success": True}

@dojo.route("/dojo/<dojo>/admin/")
@dojo_route
@dojo_admins_only
def view_dojo_admin(dojo):
    return render_template("dojo_admin.html", dojo=dojo, is_admin=is_admin)


@dojo.route("/dojo/<dojo>/admin/activity")
@dojo_route
@dojo_admins_only
def view_dojo_activity(dojo):
    containers = get_all_containers(dojo)

    actives = []
    now = datetime.datetime.now()
    for container in containers:
        user_id = container.labels["dojo.user_id"]
        dojo_id = container.labels["dojo.dojo_id"]
        module_id = container.labels["dojo.module_id"]
        challenge_id = container.labels["dojo.challenge_id"]

        user = Users.query.filter_by(id=user_id).first()
        challenge = DojoChallenges.from_id(dojo_id, module_id, challenge_id).first()

        created = datetime.datetime.fromisoformat(container.attrs["Created"].split(".")[0])
        uptime = now - created

        actives.append(dict(user=user, challenge=challenge, uptime=uptime))
    actives.sort(key=lambda active: active["uptime"])

    solves = dojo.solves().order_by(Solves.date).all()

    return render_template("dojo_activity.html", dojo=dojo, actives=actives, solves=solves)


@dojo.route("/dojo/<dojo>/solves/", methods=["GET", "POST"])
@dojo.route("/dojo/<dojo>/solves/<solves_code>/<format>", methods=["GET", "POST"])
@bypass_csrf_protection
def dojo_solves(dojo, solves_code=None, format="csv"):
    dojo = Dojos.from_id(dojo).first()
    if not dojo:
        return {"success": False, "error": "未找到课程。"}, 404

    if dojo.solves_code != solves_code:
        return {"success": False, "error": "无权访问此资源。"}, 403

    solves_query = (
        dojo
        .solves(ignore_visibility=True)
        .filter(or_(DojoUsers.user_id != None, ~Users.hidden))
        .order_by(DojoChallenges.module_index, DojoChallenges.challenge_index, Solves.date)
        .with_entities(Solves.user_id, Users.name, DojoModules.id, DojoChallenges.id, Solves.date)
    )
    solves_rows = [
        (user_id, user_name, module, challenge, solved_at.replace(tzinfo=datetime.timezone.utc))
        for user_id, user_name, module, challenge, solved_at in solves_query.all()
    ]

    if format == "csv":
        db.session.remove()
        def stream():
            yield "user_id,module,challenge,time\n"
            for user_id, _, module, challenge, solved_at in solves_rows:
                yield f"{user_id},{module},{challenge},{solved_at}\n"
        headers = {"Content-Disposition": "attachment; filename=data.csv"}
        return Response(stream_with_context(stream()), headers=headers, mimetype="text/csv")
    elif format == "json":
        username_filter = request.args.get("user_name", None)
        return [
            dict(zip(("user_id","user_name","module","challenge","time"), row))
            for row in solves_rows
            if username_filter is None or row[1] == username_filter
        ]
    else:
        return {"success": False, "error": "导出格式无效。"}, 400


def view_module(dojo, module, scroll_to_challenge=None, active_item_id=None):
    user = get_current_user()
    user_solves = set(solve.challenge_id for solve in (
        module.solves(user=user, ignore_visibility=True, ignore_admins=False, required_only=False) if user else []
    ))
    total_solves = get_challenge_solves(module)
    if total_solves is None:
        total_solves = dict(query_timeout(
            module.solves().group_by(Solves.challenge_id).with_entities(Solves.challenge_id, db.func.count()).all,
            5000,
            []
        ))
    container = _safe_display_container(user)
    practice = container.labels.get("dojo.mode") == "privileged" if container else False
    current_challenge = get_current_dojo_challenge(user, container=container)

    raw_course_admin = dojo.is_admin(user) if user else False
    is_course_admin = False if is_preview_student_active() else raw_course_admin
    student = DojoStudents.query.filter_by(dojo=dojo, user=user).first() if user else None
    assessments = []
    if student or is_course_admin:
        now = datetime.datetime.now(datetime.timezone.utc)
        for assessment in module.assessments:
            date = datetime.datetime.fromisoformat(assessment["date"])
            until = date.astimezone(datetime.timezone.utc) - now
            if until < datetime.timedelta(0):
                continue
            date = str(date)
            until = " ".join(
                f"{count} {unit}{'s' if count != 1 else ''}"
                for count, unit in zip(
                    (until.days, *divmod(until.seconds // 60, 60)),
                    ("day", "hour", "minute")
                ) if count
            ) or "now"
            assessments.append(dict(
                name=assessment["type"].title(),
                date=date,
                until=until,
            ))

    challenge_container_counts = collections.Counter(
        container["challenge"]
        for container in get_container_stats()
        if container["module"] == module.id and container["dojo"] == dojo.reference_id
    )

    all_modules = (
        DojoModules.query.filter_by(dojo_id=dojo.dojo_id)
        .options(
            selectinload(DojoModules.visibility),
            selectinload(DojoModules._challenges).selectinload(DojoChallenges.visibility),
            selectinload(DojoModules._resources).selectinload(DojoResources.visibility),
        )
        .order_by(DojoModules.module_index)
        .all()
    )
    set_committed_value(dojo, "_modules", all_modules)
    loaded_module = next((row for row in all_modules if row.module_index == module.module_index), module)

    module_description_edit_url = None
    challenge_description_edit_urls = {}
    resource_description_edit_urls = {}

    edit_bundle = _cached_dojo_edit_bundle(dojo, all_modules)
    if edit_bundle:
        mod_bundle = (edit_bundle.get("modules") or {}).get(loaded_module.id) or {}
        module_description_edit_url = mod_bundle.get("description")
        challenge_description_edit_urls = dict(mod_bundle.get("challenges") or {})
        resource_description_edit_urls = {
            int(idx): url
            for idx, url in (mod_bundle.get("resources") or {}).items()
            if str(idx).isdigit()
        }

    now = datetime.datetime.utcnow()
    visible_challenges = set(_module_visible_challenges_in_memory(loaded_module, now))
    visible_modules = [
        row for row in all_modules
        if _is_visibility_open(row.visibility, now) or is_course_admin
    ]
    module_position = visible_modules.index(loaded_module) if loaded_module in visible_modules else None
    previous_module = visible_modules[module_position - 1] if module_position else None
    next_module = (
        visible_modules[module_position + 1]
        if module_position is not None and module_position < len(visible_modules) - 1
        else None
    )

    resource_progress = {}
    if user:
        progress_rows = (
            LearningItemProgress.query.filter_by(
                user_id=user.id,
                dojo_id=dojo.dojo_id,
                module_index=loaded_module.module_index,
            )
            .filter(LearningItemProgress.item_type.in_(("resource", "slide")))
            .all()
        )
        status_rank = {"NOT_STARTED": 0, "IN_PROGRESS": 1, "COMPLETED": 2, "MASTERED": 3}
        alias_to_canonical = {}
        non_header_resources = [
            r for r in (loaded_module.resources or []) if getattr(r, "type", None) != "header"
        ]
        for pos, res in enumerate(non_header_resources, start=1):
            canon = str(getattr(res, "id", None) or f"res-{res.resource_index}")
            alias_to_canonical[canon] = canon
            alias_to_canonical[f"resource-{pos}"] = canon
        for u_pos, u_item in enumerate(loaded_module.unified_items, start=1):
            if getattr(u_item, "item_type", None) == "resource" and getattr(u_item, "type", None) != "header":
                canon = str(getattr(u_item, "id", None) or f"res-{u_item.resource_index}")
                alias_to_canonical.setdefault(f"resource-{u_pos}", canon)
        for row in progress_rows:
            raw_id = str(row.item_id or "")
            canon = alias_to_canonical.get(raw_id, raw_id)
            st = str(row.status or "NOT_STARTED").upper()
            if status_rank.get(st, 0) >= status_rank.get(resource_progress.get(canon, "NOT_STARTED"), 0):
                resource_progress[canon] = st

    return render_template(
        "module.html",
        debate_activities=(TeachingArtifacts.query.filter_by(
            dojo_id=dojo.dojo_id, module_index=loaded_module.module_index,
            artifact_type="debate", status="PUBLISHED", self_workspace_id=None,
        ).order_by(TeachingArtifacts.sort_order, TeachingArtifacts.updated.desc()).all() if user else []),
        dojo=dojo,
        module=loaded_module,
        is_course_admin=is_course_admin,
        xj_can_manage_course=is_course_admin,
        visible_challenges=visible_challenges,
        user_solves=user_solves,
        resource_progress=resource_progress,
        total_solves=total_solves,
        user=user,
        practice=practice,
        assessments=assessments,
        challenge_container_counts=challenge_container_counts,
        module_description_edit_url=module_description_edit_url,
        challenge_description_edit_urls=challenge_description_edit_urls,
        resource_description_edit_urls=resource_description_edit_urls,
        scroll_to_challenge=scroll_to_challenge,
        active_item_id=active_item_id,
        current_dojo_challenge=(
            {
                "dojo_id": current_challenge.dojo.reference_id,
                "module_id": current_challenge.module.id,
                "challenge_id": current_challenge.id,
            }
            if current_challenge
            else None
        ),
        current_challenge_id=(current_challenge.challenge_id if current_challenge else None),
        current_dojo_custom_js=(current_challenge.dojo.custom_js if current_challenge else None),
        course_outline={
            "position": module_position + 1 if module_position is not None else None,
            "total": len(visible_modules),
            "previous": previous_module,
            "next": next_module,
        },
    )


def view_page(dojo, page):
    file_path = resolve_dojo_path(dojo, page)
    if file_path.is_file():
        assert dojo.privileged or dojo.official
        return send_file(file_path)

    markdown_path = resolve_dojo_path(dojo, f"{page}.md")
    if markdown_path.is_file():
        content = render_markdown(markdown_path.read_text())
        return render_template("markdown.html", dojo=dojo, content=content)

    if file_path.is_dir():
        user = get_current_user()
        user_path = resolve_dojo_path(dojo, page, f"{user.id}")
        if user and user_path.is_file():
            assert dojo.privileged or dojo.official
            return send_file(user_path)
        user_markdown_path = resolve_dojo_path(dojo, page, f"{user.id}.md")
        if user and user_markdown_path.is_file():
            content = render_markdown(user_markdown_path.read_text())
            return render_template("markdown.html", dojo=dojo, content=content)
        default_markdown_path = resolve_dojo_path(dojo, page, "default.md")
        if default_markdown_path.is_file():
            content = render_markdown(default_markdown_path.read_text())
            return render_template("markdown.html", dojo=dojo, content=content)

    abort(404)
