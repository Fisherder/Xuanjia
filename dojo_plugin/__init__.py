from . import submission_query_optimization
import datetime
import base64
import gzip
import hashlib
import json
import logging
import sys
import os
import pathlib
import uuid

from email.message import EmailMessage
from email.utils import formatdate
from urllib.parse import quote, urlparse, urlunparse

from flask import Response, g, jsonify, render_template, request, redirect, current_app
from itsdangerous.exc import BadSignature
from marshmallow_sqlalchemy import field_for
from sqlalchemy import inspect, text
from CTFd.models import db, Challenges, Users, Solves
from CTFd.utils.user import get_current_user
from CTFd.plugins import bypass_csrf_protection, register_admin_plugin_menu_bar
from CTFd.plugins.challenges import CHALLENGE_CLASSES, BaseChallenge
from CTFd.plugins.flags import FLAG_CLASSES, BaseFlag, FlagException

from .models import (
    DojoChallenges,
    Dojos,
    Emojis,
)
from .config import (
    AISECEDU_SKIP_WORKER_BOOTSTRAP,
    DOJO_HOST,
    DOJO_HTTP_ENABLED,
    DOJO_IP_MODE,
    SQLALCHEMY_MAX_OVERFLOW,
    SQLALCHEMY_POOL_PRE_PING,
    SQLALCHEMY_POOL_RECYCLE,
    SQLALCHEMY_POOL_SIZE,
    SQLALCHEMY_POOL_TIMEOUT,
    bootstrap,
)
from .utils import unserialize_user_flag, render_markdown
from .utils.dojo import get_current_dojo_challenge
from .utils.awards import update_awards
from .utils.feed import publish_challenge_solve
from .utils.query_timer import init_query_timer
from .utils.request_logging import get_trace_id, setup_logging, setup_trace_id_tracking, setup_uncaught_error_logging
from .learning.student_experience import error_contract, student_ux_rollout
from .product.capabilities import build_ui_bootstrap, preferred_product_mode
from .product.preview_guard import (
    install_preview_guard,
    is_preview_scope_mismatch,
    is_preview_student_active,
)
from .product.ui_rollout import (
    UI_OVERRIDE_COOKIE,
    platform_shell_context,
    safe_internal_path,
    sign_ui_override,
    xj_asset,
)
from .account_activation import require_account_activation
from .product.metadata import page_metadata
from .pages.dojos import dojos, dojos_override
from .pages.dojo import dojo
from .pages.workspace import workspace
from .pages.sensai import sensai
from .pages.admin_product import (
    admin_challenges,
    admin_challenges_new,
    admin_config,
    admin_overview,
    admin_submissions,
    admin_users,
    admin_users_new,
)
from .pages.users import users
from .pages.settings import settings_override
from .pages.course import course
from .pages.research import research
from .pages.feed import feed
from .pages.index import static_html_override
from .pages.test_error import test_error_pages
from .pages.learning import learning as learning_pages
from .pages.rainier import rainier_pages
from .api import api
from .utils.events import publish_queued_events
from .utils import listeners
from .agent_runtime.metrics import record_teaching_api_response


REMOVED_PLATFORM_TABLES = (
    "course_activity_responses",
    "course_resources",
    "course_activities",
    "course_profiles",
    "openmaic_launch_tickets",
)


def enable_agent_runtime_service_csrf_bypass(app):
    """Exempt only service-authenticated global-agent runtime routes from CSRF.

    Flask-RESTX registers a generated view function for each Resource, so a
    decorator on the Resource method is not visible to CTFd's CSRF hook. Mark
    the generated functions after blueprint registration instead. The browser
    launch endpoint remains CSRF protected.
    """

    prefix = "/pwncollege_api/v1/teaching/runtime/"
    launch_path = f"{prefix}launch"
    for rule in app.url_map.iter_rules():
        if rule.rule.startswith(prefix) and rule.rule != launch_path:
            view = app.view_functions.get(rule.endpoint)
            if view is not None:
                bypass_csrf_protection(view)


def drop_removed_platform_tables():
    if db.engine.dialect.name == "postgresql":
        db.session.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtextextended('aisecedu.drop_removed_platform_tables', 0))"
            )
        )
    inspector = inspect(db.session.connection())
    existing = set(inspector.get_table_names())
    targets = [name for name in REMOVED_PLATFORM_TABLES if name in existing]
    if not targets:
        db.session.rollback()
        return []
    snapshot_root = pathlib.Path(
        os.getenv("PLATFORM_REMOVAL_SNAPSHOT_ROOT")
        or os.getenv("COURSE_SYSTEM_REMOVAL_SNAPSHOT_ROOT")
        or "/data/platform-removal"
    )
    snapshot_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(snapshot_root, 0o700)
    stamp = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    snapshot = snapshot_root / f"removed-platform-{stamp}-{os.getpid()}.jsonl.gz"
    temporary = snapshot.with_suffix(snapshot.suffix + ".tmp")
    temporary.touch(mode=0o600, exist_ok=False)
    counts = {}
    table_metadata = {}
    with gzip.open(temporary, "wt", encoding="utf-8") as handle:
        for table_name in targets:
            counts[table_name] = db.session.execute(
                text(f'SELECT COUNT(*) FROM "{table_name}"')
            ).scalar_one()
            table_metadata[table_name] = {
                "columns": [
                    {
                        "name": column["name"],
                        "type": str(column["type"]),
                        "nullable": column.get("nullable"),
                    }
                    for column in inspector.get_columns(table_name)
                ],
                "primaryKey": inspector.get_pk_constraint(table_name),
                "foreignKeys": inspector.get_foreign_keys(table_name),
                "indexes": inspector.get_indexes(table_name),
            }
        handle.write(
            json.dumps(
                {
                    "type": "manifest",
                    "created": stamp,
                    "tables": table_metadata,
                    "counts": counts,
                },
                ensure_ascii=False,
                default=str,
            )
            + "\n"
        )
        for table_name in targets:
            rows = db.session.execute(text(f'SELECT * FROM "{table_name}"')).mappings()
            for row in rows:
                values = {}
                for key, value in row.items():
                    if isinstance(value, bytes):
                        values[key] = {
                            "encoding": "base64",
                            "value": base64.b64encode(value).decode("ascii"),
                        }
                    elif isinstance(value, (datetime.date, datetime.datetime)):
                        values[key] = value.isoformat()
                    else:
                        values[key] = value
                handle.write(
                    json.dumps(
                        {"type": "row", "table": table_name, "data": values},
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n"
                )
    os.chmod(temporary, 0o600)
    temporary.replace(snapshot)
    with snapshot.open("rb") as handle:
        snapshot_sha256 = hashlib.file_digest(handle, "sha256").hexdigest()
    for table_name in targets:
        db.session.execute(text(f'DROP TABLE IF EXISTS "{table_name}"'))
    db.session.commit()
    logging.getLogger(__name__).warning(
        "Removed superseded course-system tables after snapshot %s (%s): %s",
        snapshot,
        snapshot_sha256,
        ", ".join(targets),
    )
    return {"tables": targets, "counts": counts, "snapshot": str(snapshot), "sha256": snapshot_sha256}


def _reconcile_teaching_thread_schema():
    """Apply additive teaching metadata columns for existing installs."""

    from .db_migrations import run_additive_migrations

    return run_additive_migrations(db.session, include_postgres_fk=False)


def create_database_schema():
    """Serialize plugin DDL across CTFd and every background worker.

    All Python services import the plugin at startup. PostgreSQL's
    ``CREATE TABLE IF NOT EXISTS`` check is not atomic across concurrent
    connections, so first deployment can otherwise race while creating a
    table's implicit row type. Keep a transaction-scoped advisory lock open
    in the scoped session while ``create_all`` performs its DDL on the engine.
    Pgbouncer transaction pooling retains that backend and lock until commit.
    """

    from .db_migrations import run_additive_migrations

    if db.engine.dialect.name != "postgresql":
        db.create_all()
        run_additive_migrations(db.session, include_postgres_fk=False)
        db.session.commit()
        return

    try:
        db.session.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtextextended('aisecedu.create_database_schema', 0))"
            )
        )
        db.create_all()
        from .agent_runtime.session_events import install_session_event_capture
        install_session_event_capture()
        from .readonly_courses import install_guards
        install_guards()
        # ``create_all`` intentionally does not mutate an existing table, so
        # apply tracked additive migrations (including deferring the dual-path
        # model_invocations foreign key constraint) under the advisory lock.
        run_additive_migrations(db.session, include_postgres_fk=True)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


class DojoChallenge(BaseChallenge):
    id = "dojo"
    name = "dojo"
    templates = {
        "create": "/plugins/challenges/assets/create.html",
        "update": "/plugins/challenges/assets/update.html",
        "view": "/plugins/challenges/assets/view.html",
    }
    scripts = {
        "create": "/plugins/challenges/assets/create.js",
        "update": "/plugins/challenges/assets/update.js",
        "view": "/plugins/challenges/assets/view.js",
    }
    challenge_model = Challenges

    @classmethod
    def solve(cls, user, team, challenge, request):
        super().solve(user, team, challenge, request)

        active_dojo_challenge = get_current_dojo_challenge(user)
        dojo_challenge = (
            active_dojo_challenge
            if active_dojo_challenge and active_dojo_challenge.challenge_id == challenge.id
            else DojoChallenges.query.filter_by(challenge_id=challenge.id).first()
        )
        update_awards(
            user,
            challenge_id=challenge.id,
            dojo=dojo_challenge.dojo if dojo_challenge else None,
        )
        if dojo_challenge:
            from .learning.assessment import assess_attempt
            from .learning.evidence import record_flag_check

            try:
                learning_attempt = record_flag_check(
                    user,
                    dojo_challenge,
                    True,
                )
                assess_attempt(learning_attempt, run_model=False)
                db.session.commit()
            except Exception:
                db.session.rollback()
                logging.getLogger(__name__).exception(
                    "Failed to record deterministic learning assessment"
                )
            try:
                from .lab_environments import collect_coding_evidence
                collect_coding_evidence(user)
                db.session.commit()
            except Exception:
                db.session.rollback()
                logging.getLogger(__name__).exception("Failed to archive coding evidence")
            dojo = dojo_challenge.module.dojo
            if dojo.official or dojo.data.get("type") == "public":
                module = dojo_challenge.module
                points = challenge.value
                first_blood = (
                    len(
                        Solves.query.filter_by(challenge_id=challenge.id)
                        .with_entities(Solves.id)
                        .limit(2)
                        .all()
                    )
                    == 1
                )
                publish_challenge_solve(user, dojo_challenge, dojo, module, points, first_blood)

    @classmethod
    def fail(cls, user, team, challenge, request):
        super().fail(user, team, challenge, request)
        active_dojo_challenge = get_current_dojo_challenge(user)
        dojo_challenge = (
            active_dojo_challenge
            if active_dojo_challenge and active_dojo_challenge.challenge_id == challenge.id
            else DojoChallenges.query.filter_by(challenge_id=challenge.id).first()
        )
        if dojo_challenge:
            from .learning.evidence import record_flag_check

            try:
                record_flag_check(user, dojo_challenge, False)
                db.session.commit()
            except Exception:
                db.session.rollback()
                logging.getLogger(__name__).exception(
                    "Failed to record rejected Flag evidence"
                )


class DojoFlag(BaseFlag):
    name = "dojo"

    @staticmethod
    def compare(chal_key_obj, provided):
        current_account_id = get_current_user().account_id
        current_challenge_id = chal_key_obj.challenge_id

        try:
            account_id, challenge_id = unserialize_user_flag(provided)
        except BadSignature:
            return False

        if account_id != current_account_id:
            raise FlagException("This flag is not yours!")

        if challenge_id != current_challenge_id:
            raise FlagException("This flag is not for this challenge!")

        return True


def context_processor():
    user = get_current_user()
    student_ux_experience = student_ux_rollout(user.id) if user else None
    trace_id = get_trace_id()
    product_bootstrap = build_ui_bootstrap(
        user,
        request.full_path,
        request.args.get("mode"),
        trace_id,
        include_scopes=False,
        include_running=True,
        preferred_mode=preferred_product_mode(user, request.cookies.get("aisecedu-mode")),
    )
    product_context = product_bootstrap["data"]
    preferences = product_context["preferences"]
    account_preferences = {
        "appearance": preferences["appearance"],
        "palette": preferences["palette"],
        "reducedMotion": preferences["reducedMotion"],
    }
    available_mode_ids = {mode["id"] for mode in product_context["availableModes"]}
    raw_is_course_teacher = "teaching" in available_mode_ids
    raw_is_admin = "admin" in available_mode_ids or getattr(user, "type", None) == "admin"
    preview_active = is_preview_student_active()
    preview_mismatch = is_preview_scope_mismatch()
    is_course_teacher = False if (preview_active and not preview_mismatch) else raw_is_course_teacher
    g_dojo = getattr(g, "dojo", None)
    raw_can_manage = (
        bool(g_dojo.is_admin(user))
        if (g_dojo is not None and user is not None)
        else raw_is_course_teacher
    )
    xj_can_manage_course = False if preview_active else raw_can_manage
    shell_ctx = platform_shell_context(
        user,
        request.path,
        product_context=product_context,
        request_args=request.args,
        cookies=request.cookies,
        dojo=g_dojo,
    )
    return dict(
        current_dojo_challenge=None,
        current_dojo_custom_js=None,
        is_course_teacher=is_course_teacher,
        xj_actual_is_teacher=raw_is_course_teacher,
        xj_actual_is_admin=raw_is_admin,
        xj_can_manage_course=xj_can_manage_course,
        account_preferences=account_preferences,
        student_ux_experience=student_ux_experience,
        request_id=trace_id,
        product_context=product_context,
        product_bootstrap=product_bootstrap,
        page_metadata=page_metadata(
            request.full_path,
            dojo=getattr(request, "view_args", {}).get("dojo") if request.view_args else None,
        ),
        **shell_ctx,
    )


def register_product_error_pages(app):
    definitions = {
        400: ("INVALID_REQUEST", "请求无法处理", "提交的信息不完整或格式不正确。", "返回上一页", None),
        401: ("AUTHENTICATION_REQUIRED", "需要登录", "请先登录，再继续打开这项内容。", "前往登录", "/login"),
        403: ("FORBIDDEN", "无权查看", "你当前的账号没有查看此内容的权限。", "返回今天", "/student"),
        404: ("NOT_FOUND", "内容不存在", "这项内容可能已移动、删除，或链接已经失效。", "返回今天", "/student"),
        410: ("GONE", "内容已下线", "这项内容已停止提供，请从课程中选择其他学习内容。", "浏览课程", "/dojos"),
        409: ("CONFLICT", "内容已发生变化", "服务器上的内容已更新，请重新加载并确认后再继续。", "重新加载", None),
        422: ("VALIDATION_FAILED", "请检查输入", "部分信息没有通过校验，请修正后再次提交。", "返回上一页", None),
        429: ("RATE_LIMITED", "操作过于频繁", "请稍候片刻再试；已保存的内容不会因此丢失。", "重新加载", None),
        500: ("TEMPORARILY_UNAVAILABLE", "暂时不可用", "服务遇到了临时问题，你的已保存学习状态不会因此丢失。", "重新加载", None),
        502: ("UPSTREAM_UNAVAILABLE", "依赖服务暂不可用", "平台正在等待依赖服务恢复，请稍后重试。", "重新加载", None),
        503: ("SERVICE_UNAVAILABLE", "服务暂不可用", "平台正在恢复服务，请稍后重试。", "重新加载", None),
    }

    def handler(status):
        def render_error(_error):
            code, title, description, label, href = definitions[status]
            trace_id = get_trace_id()
            if trace_id in {None, "", "NONE", "LOCAL"}:
                trace_id = uuid.uuid4().hex
            user = get_current_user()
            if user is None:
                if status == 401:
                    safe_next = safe_internal_path(request.full_path)
                    href = f"/login?next={quote(safe_next, safe='')}" if safe_next else "/login"
                else:
                    label = "返回首页"
                    href = "/"
            elif request.path.startswith("/admin"):
                label, href = "返回平台治理", "/admin"
            elif request.path.startswith("/teacher") or (request.path.startswith("/dojo/") and "/admin" in request.path):
                label, href = "返回课程中心", "/teacher/courses"
            recovery_href = href or request.path
            if request.path.startswith("/pwncollege_api/"):
                return jsonify(
                    error_contract(
                        code,
                        description,
                        label=label,
                        href=recovery_href,
                        request_id=trace_id,
                    )
                ), status
            return render_template(
                "error.html",
                error_status=status,
                error_code=code,
                error_title=title,
                error_description=description,
                error_kicker="可以从这里恢复",
                recovery_label=label,
                recovery_href=recovery_href,
                error_request_id=trace_id,
            ), status

        return render_error

    for status in definitions:
        app.register_error_handler(status, handler(status))


def shell_context_processor():
    import CTFd.models as ctfd_models
    import CTFd.plugins.dojo_plugin.models as dojo_models
    result = dict()
    result.update(ctfd_models.__dict__.items())
    result.update(dojo_models.__dict__.items())
    return result


# TODO: CTFd should include "Date" header
def DatedEmailMessage():
    msg = EmailMessage()
    msg["Date"] = formatdate()
    return msg
import CTFd.utils.email.smtp
CTFd.utils.email.smtp.EmailMessage = DatedEmailMessage


# Patch CTFd to allow users to hide their profiles
import CTFd.schemas.users
CTFd.schemas.users.UserSchema.hidden = field_for(Users, "hidden")
CTFd.schemas.users.UserSchema.views["self"].append("hidden")


def redirect_dojo():
    if "X-Forwarded-For" in request.headers:
        parsed_url = urlparse(request.url)
        if parsed_url.netloc.split(':')[0] != DOJO_HOST:
            netloc = DOJO_HOST
            if ':' in parsed_url.netloc:
                netloc += ':' + parsed_url.netloc.split(':')[1]
            redirect_url = urlunparse((
                parsed_url.scheme,
                netloc,
                parsed_url.path,
                parsed_url.params,
                parsed_url.query,
                parsed_url.fragment,
            ))
            return redirect(redirect_url, code=301)


def handle_authorization(default_handler):
    authorization = request.headers.get("Authorization")
    if authorization and authorization.startswith("Bearer "):
        return
    default_handler()


def _register_theme_asset_fallback(app):
    """Serve canonical .js/.css assets when CTFd rewrites theme URLs to .min/.dev."""
    from werkzeug.exceptions import NotFound

    for endpoint in ("views.themes", "views.themes_beta"):
        original = app.view_functions.get(endpoint)
        if original is None:
            continue

        def _wrap(handler):
            def _themes_with_fallback(theme, path):
                try:
                    return handler(theme, path)
                except NotFound:
                    for ext in (".js", ".css"):
                        for suffix in (f".min{ext}", f".dev{ext}"):
                            if path.endswith(suffix):
                                return handler(theme, path[: -len(suffix)] + ext)
                    raise

            return _themes_with_fallback

        app.view_functions[endpoint] = _wrap(original)


def _configure_sqlalchemy_pool(app):
    options = dict(app.config.get("SQLALCHEMY_ENGINE_OPTIONS") or {})
    options["pool_pre_ping"] = SQLALCHEMY_POOL_PRE_PING
    options.setdefault("pool_recycle", SQLALCHEMY_POOL_RECYCLE)
    if db.engine.dialect.name == "postgresql":
        options.setdefault("pool_size", SQLALCHEMY_POOL_SIZE)
        options.setdefault("max_overflow", SQLALCHEMY_MAX_OVERFLOW)
        options.setdefault("pool_timeout", SQLALCHEMY_POOL_TIMEOUT)
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = options
    pool = getattr(db.engine, "pool", None)
    if pool is not None:
        if hasattr(pool, "_pre_ping"):
            pool._pre_ping = SQLALCHEMY_POOL_PRE_PING
        if hasattr(pool, "_recycle"):
            pool._recycle = SQLALCHEMY_POOL_RECYCLE


def _install_process_orm_hooks():
    from .agent_runtime.session_events import install_session_event_capture
    from .readonly_courses import install_guards

    install_session_event_capture()
    install_guards()


def load(app):
    from .learning.prepared_drafts import register_trial_completion
    register_trial_completion(app)
    submission_query_optimization.install()
    _configure_sqlalchemy_pool(app)
    if DOJO_IP_MODE:
        app.config["SESSION_COOKIE_NAME"] = (
            "aisecedu-vpn-session" if DOJO_HTTP_ENABLED else "__Host-aisecedu-session"
        )
        app.config["SESSION_COOKIE_SECURE"] = not DOJO_HTTP_ENABLED
        app.config["SESSION_COOKIE_HTTPONLY"] = True
        app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    skip_bootstrap = (
        AISECEDU_SKIP_WORKER_BOOTSTRAP
        or str(os.getenv("AISECEDU_SKIP_WORKER_BOOTSTRAP") or "").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    if skip_bootstrap:
        _install_process_orm_hooks()
    else:
        drop_removed_platform_tables()
        create_database_schema()

    init_query_timer(app)

    logging.getLogger(__name__).setLevel(logging.INFO)

    setup_logging(app)
    setup_trace_id_tracking(app)
    setup_uncaught_error_logging(app)

    app.before_request(require_account_activation)
    install_preview_guard(app)

    @app.after_request
    def publish_stat_events_after_request(response):
        record_teaching_api_response(response)
        publish_queued_events()
        ui_override = getattr(g, "xj_ui_set_cookie", None)
        if ui_override in {"v3", "v4"}:
            response.set_cookie(
                UI_OVERRIDE_COOKIE,
                sign_ui_override(ui_override),
                max_age=86400,
                httponly=True,
                samesite="Lax",
                secure=request.is_secure,
            )
        if "Cache-Control" not in response.headers:
            if request.method not in {"GET", "HEAD"}:
                response.headers["Cache-Control"] = "private, no-store"
            elif request.path.startswith("/pwncollege_api/") or response.mimetype == "text/html":
                response.headers["Cache-Control"] = "private, no-cache"
                response.vary.add("Cookie")
        return response

    app.permanent_session_lifetime = datetime.timedelta(days=180)

    CHALLENGE_CLASSES["dojo"] = DojoChallenge
    FLAG_CLASSES["dojo"] = DojoFlag

    app.view_functions["views.static_html"] = static_html_override
    app.view_functions["views.settings"] = settings_override
    app.view_functions["challenges.listing"] = dojos_override
    del app.view_functions["scoreboard.listing"]
    del app.view_functions["users.private"]
    del app.view_functions["users.public"]
    del app.view_functions["users.listing"]

    if not app.debug:
        app.before_request(redirect_dojo)

    app.register_blueprint(dojos)
    app.register_blueprint(dojo)
    app.register_blueprint(workspace)
    app.register_blueprint(sensai)
    app.register_blueprint(users)
    app.register_blueprint(course)
    app.register_blueprint(research)
    app.register_blueprint(feed)
    enable_test_routes = (
        bool(app.testing)
        or bool(app.debug)
        or str(os.getenv("DOJO_ENV") or "").strip().lower() in {"development", "test"}
        or str(os.getenv("AISECEDU_ENABLE_TEST_ROUTES") or "").strip().lower()
        in {"1", "true", "yes"}
    )
    if enable_test_routes:
        app.register_blueprint(test_error_pages)
    app.register_blueprint(learning_pages)
    app.register_blueprint(rainier_pages)
    # CTFd registers its own `/privacy` rule before plugins. Keep that stable
    # endpoint but render the 玄甲 legal recovery state so an unconfigured
    # document is not an unexplained 404.
    if "views.privacy" in app.view_functions:
        app.view_functions["views.privacy"] = app.view_functions[
            "pwncollege_learning.privacy"
        ]
    # Replace legacy admin GET surfaces whose repeated form/table IDs and
    # chart-heavy startup break accessibility and performance at scale.
    # Endpoint names remain stable, so existing bookmarks and native APIs
    # keep working.
    app.view_functions["admin.view"] = admin_overview
    app.view_functions["admin.statistics"] = admin_overview
    app.view_functions["admin.users_listing"] = admin_users
    if "admin.users_new" in app.view_functions:
        app.view_functions["admin.users_new"] = admin_users_new
    app.view_functions["admin.challenges_listing"] = admin_challenges
    if "admin.challenges_new" in app.view_functions:
        app.view_functions["admin.challenges_new"] = admin_challenges_new
    app.view_functions["admin.submissions_listing"] = admin_submissions
    app.view_functions["admin.config"] = admin_config
    app.register_blueprint(api, url_prefix="/pwncollege_api/v1")
    _register_theme_asset_fallback(app)
    register_product_error_pages(app)
    enable_agent_runtime_service_csrf_bypass(app)

    app.jinja_env.filters["markdown"] = render_markdown
    app.jinja_env.globals["xj_asset"] = xj_asset

    register_admin_plugin_menu_bar("Courses", "/admin/dojos")
    register_admin_plugin_menu_bar("Workspaces", "/admin/desktops")

    before_request_funcs = app.before_request_funcs[None]
    tokens_handler = next(func for func in before_request_funcs if func.__name__ == "tokens")
    before_request_funcs[before_request_funcs.index(tokens_handler)] = lambda: handle_authorization(tokens_handler)

    if not skip_bootstrap and os.path.basename(sys.argv[0]) != "manage.py":
        bootstrap()

    app.context_processor(context_processor)
    app.shell_context_processor(shell_context_processor)
