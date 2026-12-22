from __future__ import annotations

import ast
import datetime
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import sqlalchemy as sa
from flask import Flask, g, jsonify, request
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, relationship, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]


def _load_file(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _exec_file_body(rel_path: str, ns: dict):
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=rel_path)
    nodes = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), rel_path, "exec"), ns)
    return ns


def _build_sqlite_backend_fixture():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    scoped = scoped_session(SessionFactory)
    Base = declarative_base()

    class _QueryProp:
        def __get__(self, _instance, owner):
            return scoped.query(owner)

    class Model(Base):
        __abstract__ = True
        query = _QueryProp()

    db = SimpleNamespace(
        Model=Model,
        session=scoped,
        engine=engine,
        Column=sa.Column,
        Integer=sa.Integer,
        SmallInteger=sa.SmallInteger,
        BigInteger=sa.BigInteger,
        String=sa.String,
        Text=sa.Text,
        Boolean=sa.Boolean,
        Float=sa.Float,
        DateTime=sa.DateTime,
        JSON=sa.JSON,
        ForeignKey=sa.ForeignKey,
        UniqueConstraint=sa.UniqueConstraint,
        Index=sa.Index,
        relationship=relationship,
        text=sa.text,
        func=sa.func,
    )

    JSON_VAR = JSONB().with_variant(sa.JSON(), "sqlite")
    BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")

    class Users(Model):
        __tablename__ = "users"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        name = sa.Column(sa.String(64), nullable=False)
        type = sa.Column(sa.String(32), default="user", nullable=False)
        hidden = sa.Column(sa.Boolean, default=False, nullable=False)

    class Challenges(Model):
        __tablename__ = "challenges"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        name = sa.Column(sa.String(128), default="chal")

    class Solves(Model):
        __tablename__ = "solves"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        user_id = sa.Column(sa.Integer, sa.ForeignKey("users.id"), nullable=False)
        challenge_id = sa.Column(sa.Integer, sa.ForeignKey("challenges.id"), nullable=False)
        date = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class Dojos(Model):
        __tablename__ = "dojos"
        dojo_id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        id = sa.Column(sa.String(32), nullable=False)
        name = sa.Column(sa.String(128), default="")
        description = sa.Column(sa.Text, default="")
        official = sa.Column(sa.Boolean, default=True)
        password = sa.Column(sa.String(64), nullable=True)
        data = sa.Column(JSON_VAR, default=dict)

        @property
        def reference_id(self):
            return self.id

        @classmethod
        def from_id(cls, ref):
            return cls.query.filter_by(id=ref)

        def is_admin(self, user):
            if user is None:
                return False
            if getattr(user, "type", None) == "admin":
                return True
            return DojoAdmins.query.filter_by(dojo_id=self.dojo_id, user_id=user.id).first() is not None

    class DojoUsers(Model):
        __tablename__ = "dojo_users"
        dojo_id = sa.Column(sa.Integer, sa.ForeignKey("dojos.dojo_id"), primary_key=True)
        user_id = sa.Column(sa.Integer, sa.ForeignKey("users.id"), primary_key=True)

    class DojoAdmins(Model):
        __tablename__ = "dojo_admins"
        dojo_id = sa.Column(sa.Integer, sa.ForeignKey("dojos.dojo_id"), primary_key=True)
        user_id = sa.Column(sa.Integer, sa.ForeignKey("users.id"), primary_key=True)

    class DojoModules(Model):
        __tablename__ = "dojo_modules"
        dojo_id = sa.Column(sa.Integer, sa.ForeignKey("dojos.dojo_id"), primary_key=True)
        module_index = sa.Column(sa.Integer, primary_key=True)
        id = sa.Column(sa.String(64), nullable=False)
        name = sa.Column(sa.String(128), default="")
        description = sa.Column(sa.Text, default="")
        dojo = relationship("Dojos")

    class DojoResources(Model):
        __tablename__ = "dojo_resources"
        dojo_id = sa.Column(sa.Integer, sa.ForeignKey("dojos.dojo_id"), primary_key=True)
        module_index = sa.Column(sa.Integer, primary_key=True)
        resource_index = sa.Column(sa.Integer, primary_key=True)
        id = sa.Column(sa.String(64), nullable=True)
        name = sa.Column(sa.String(128), default="")

    class DojoChallenges(Model):
        __tablename__ = "dojo_challenges"
        dojo_id = sa.Column(sa.Integer, sa.ForeignKey("dojos.dojo_id"), primary_key=True)
        module_index = sa.Column(sa.Integer, primary_key=True)
        challenge_index = sa.Column(sa.Integer, primary_key=True)
        challenge_id = sa.Column(sa.Integer, sa.ForeignKey("challenges.id"), nullable=False)
        id = sa.Column(sa.String(64), nullable=False)
        name = sa.Column(sa.String(128), default="")
        description = sa.Column(sa.Text, default="")
        required = sa.Column(sa.Boolean, default=True)
        data = sa.Column(JSON_VAR, default=dict)
        dojo = relationship("Dojos")
        module = relationship(
            "DojoModules",
            primaryjoin="and_(DojoChallenges.dojo_id==DojoModules.dojo_id, DojoChallenges.module_index==DojoModules.module_index)",
            foreign_keys=[dojo_id, module_index],
            viewonly=True,
        )

        def visible(self):
            return True

    class LearningChallengeProfiles(Model):
        __tablename__ = "learning_challenge_profiles"
        challenge_id = sa.Column(sa.Integer, primary_key=True)
        hint_policy = sa.Column(JSON_VAR, default=dict)
        package = sa.Column(JSON_VAR, default=dict)

    class LearningAttempts(Model):
        __tablename__ = "learning_attempts"
        id = sa.Column(sa.String(48), primary_key=True)
        user_id = sa.Column(sa.Integer, nullable=False)
        dojo_id = sa.Column(sa.Integer, nullable=False)
        module_index = sa.Column(sa.Integer, default=0)
        challenge_index = sa.Column(sa.Integer, default=0)
        challenge_id = sa.Column(sa.Integer, nullable=False)
        mode = sa.Column(sa.String(24), default="ASSESSMENT")
        status = sa.Column(sa.String(24), default="ACTIVE")
        data = sa.Column(JSON_VAR, default=dict)
        started = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class LearningEvidenceEvents(Model):
        __tablename__ = "learning_evidence_events"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        attempt_id = sa.Column(sa.String(48), sa.ForeignKey("learning_attempts.id"), nullable=False)
        sequence = sa.Column(sa.Integer, default=1)
        event_type = sa.Column(sa.String(64), default="attempt.submitted")
        source = sa.Column(sa.String(32), default="PLATFORM")
        trust_level = sa.Column(sa.Integer, default=3)

    class LearningAssessments(Model):
        __tablename__ = "learning_assessments"
        id = sa.Column(sa.String(48), primary_key=True)
        attempt_id = sa.Column(sa.String(48), sa.ForeignKey("learning_attempts.id"), nullable=False)
        total_score = sa.Column(sa.Float, default=50.0)
        abilities = sa.Column(JSON_VAR, default=dict)

    class LearningTutorMessages(Model):
        __tablename__ = "learning_tutor_messages"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        attempt_id = sa.Column(sa.String(48), nullable=False)
        user_id = sa.Column(sa.Integer, nullable=False)
        role = sa.Column(sa.String(16), nullable=False)
        guidance_level = sa.Column(sa.Integer, default=1)
        content = sa.Column(sa.Text, default="")
        metadata_json = sa.Column("metadata", JSON_VAR, default=dict)
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class LearningGuideThreads(Model):
        __tablename__ = "learning_guide_threads"
        id = sa.Column(sa.String(48), primary_key=True)
        user_id = sa.Column(sa.Integer, nullable=False)
        title = sa.Column(sa.String(160), default="学习对话")
        status = sa.Column(sa.String(24), default="ACTIVE")
        updated = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class LearningGuideMessages(Model):
        __tablename__ = "learning_guide_messages"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        thread_id = sa.Column(sa.String(48), nullable=False)
        user_id = sa.Column(sa.Integer, nullable=False)
        role = sa.Column(sa.String(16), nullable=False)
        content = sa.Column(sa.Text, default="")
        metadata_json = sa.Column("metadata", JSON_VAR, default=dict)
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class LearningAuditEvents(Model):
        __tablename__ = "learning_audit_events"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        actor_id = sa.Column(sa.Integer)
        action = sa.Column(sa.String(80), nullable=False)
        resource_type = sa.Column(sa.String(48), nullable=False)
        resource_id = sa.Column(sa.String(128), nullable=False)
        outcome = sa.Column(sa.String(16), nullable=False)
        details = sa.Column(JSON_VAR, default=dict)
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class TeachingAgentThreads(Model):
        __tablename__ = "teaching_agent_threads"
        id = sa.Column(sa.String(48), primary_key=True)
        user_id = sa.Column(sa.Integer, nullable=False)
        title = sa.Column(sa.String(240), default="")
        updated = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class TeachingCourseProjects(Model):
        __tablename__ = "teaching_course_projects"
        id = sa.Column(sa.String(48), primary_key=True)
        owner_id = sa.Column(sa.Integer, nullable=False)
        title = sa.Column(sa.String(240), default="")
        updated = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class TeachingMaterials(Model):
        __tablename__ = "teaching_materials"
        id = sa.Column(sa.String(48), primary_key=True)
        owner_id = sa.Column(sa.Integer, nullable=False)
        title = sa.Column(sa.String(240), default="")
        updated = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class TeachingAssignments(Model):
        __tablename__ = "teaching_assignments"
        id = sa.Column(sa.String(48), primary_key=True)
        dojo_id = sa.Column(sa.Integer, nullable=False)
        title = sa.Column(sa.String(240), default="")
        status = sa.Column(sa.String(24), default="PUBLISHED")
        due_at = sa.Column(sa.DateTime, nullable=True)

    class TeachingJobs(Model):
        __tablename__ = "teaching_jobs"
        id = sa.Column(sa.String(48), primary_key=True)
        owner_id = sa.Column(sa.Integer, nullable=False)
        kind = sa.Column(sa.String(64), nullable=False)
        status = sa.Column(sa.String(24), default="QUEUED")
        thread_id = sa.Column(sa.String(48), sa.ForeignKey("teaching_agent_threads.id"), nullable=True)
        dojo_id = sa.Column(sa.Integer, nullable=True)
        module_index = sa.Column(sa.Integer, nullable=True)
        idempotency_key = sa.Column(sa.String(160), unique=True)
        payload = sa.Column(JSON_VAR, default=dict)
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    fake_ctfd = ModuleType("CTFd")
    fake_ctfd_models = ModuleType("CTFd.models")
    fake_ctfd_models.db = db
    sys.modules["CTFd"] = fake_ctfd
    sys.modules["CTFd.models"] = fake_ctfd_models
    try:
        cl = _load_file("test_coursera_learning_models", "dojo_plugin/models/coursera_learning.py")
    finally:
        sys.modules.pop("CTFd", None)
        sys.modules.pop("CTFd.models", None)

    Base.metadata.create_all(engine)
    return SimpleNamespace(
        db=db,
        engine=engine,
        session=scoped,
        Users=Users,
        Challenges=Challenges,
        Solves=Solves,
        Dojos=Dojos,
        DojoUsers=DojoUsers,
        DojoAdmins=DojoAdmins,
        DojoModules=DojoModules,
        DojoResources=DojoResources,
        DojoChallenges=DojoChallenges,
        LearningChallengeProfiles=LearningChallengeProfiles,
        LearningAttempts=LearningAttempts,
        LearningEvidenceEvents=LearningEvidenceEvents,
        LearningAssessments=LearningAssessments,
        LearningTutorMessages=LearningTutorMessages,
        LearningGuideThreads=LearningGuideThreads,
        LearningGuideMessages=LearningGuideMessages,
        LearningAuditEvents=LearningAuditEvents,
        TeachingAgentThreads=TeachingAgentThreads,
        TeachingCourseProjects=TeachingCourseProjects,
        TeachingMaterials=TeachingMaterials,
        TeachingAssignments=TeachingAssignments,
        TeachingJobs=TeachingJobs,
        LearningItemProgress=cl.LearningItemProgress,
        StudentCourseNotes=cl.StudentCourseNotes,
        LessonCheckpoints=cl.LessonCheckpoints,
        LessonCheckpointResponses=cl.LessonCheckpointResponses,
        LearningWeeklyGoals=cl.LearningWeeklyGoals,
        LessonAnchorDiscussions=cl.LessonAnchorDiscussions,
    )


def _make_fake_namespace(app: Flask, prefix: str = ""):
    class FakeNamespace:
        def route(self, rule):
            def _dec(cls):
                full_rule = f"{prefix}{rule}"
                endpoint = f"ep_{prefix.strip('/')}_{cls.__name__}"

                def _view(**kwargs):
                    inst = cls()
                    fn = getattr(inst, request.method.lower())
                    return fn(**kwargs)

                methods = [m.upper() for m in ("get", "post", "put", "patch", "delete") if hasattr(cls, m)]
                app.add_url_rule(full_rule, endpoint=endpoint, view_func=_view, methods=methods)
                return cls

            return _dec

    return FakeNamespace()


def test_ui_rollout_four_level_controls_and_asset_manifest(monkeypatch, tmp_path):
    mod = _load_file("test_ui_rollout_mod", "dojo_plugin/product/ui_rollout.py")
    monkeypatch.delenv("AISECEDU_PLATFORM_UI_VERSION", raising=False)
    monkeypatch.delenv("AISECEDU_PLATFORM_UI_PERCENT", raising=False)
    monkeypatch.delenv("AISECEDU_UI_V4_SPACES", raising=False)

    user = SimpleNamespace(id=42, type="user")
    admin = SimpleNamespace(id=1, type="admin")

    assert mod.resolve_platform_ui_version(user=user, space="learn") == "v4"

    monkeypatch.setenv("AISECEDU_PLATFORM_UI_VERSION", "v3")
    assert mod.resolve_platform_ui_version(user=user, space="learn") == "v3"
    assert mod.resolve_platform_ui_version(user=admin, space="learn", request_args={"xj_ui": "v4"}) == "v4"
    monkeypatch.setenv("AISECEDU_PLATFORM_UI_VERSION", "v4")

    monkeypatch.setenv("AISECEDU_UI_V4_SPACES", "portal,learn")
    assert mod.resolve_platform_ui_version(user=user, space="learn") == "v4"
    assert mod.resolve_platform_ui_version(user=user, space="student") == "v4"
    assert mod.resolve_platform_ui_version(user=user, space="teach") == "v3"
    monkeypatch.delenv("AISECEDU_UI_V4_SPACES", raising=False)

    bucket = mod.user_bucket_percent(42)
    assert bucket == mod.user_bucket_percent(42)
    monkeypatch.setenv("AISECEDU_PLATFORM_UI_PERCENT", str(bucket + 1))
    assert mod.resolve_platform_ui_version(user=user, space="learn") == "v4"
    monkeypatch.setenv("AISECEDU_PLATFORM_UI_PERCENT", str(bucket))
    assert mod.resolve_platform_ui_version(user=user, space="learn") == "v3"
    monkeypatch.delenv("AISECEDU_PLATFORM_UI_PERCENT", raising=False)

    app = Flask(__name__)
    app.secret_key = "rollout-secret"
    with app.app_context():
        tok = mod.sign_ui_override("v3")
        assert mod.verify_ui_override(tok) == "v3"
        assert mod.verify_ui_override("v3.badsignature") is None
        ctx = mod.platform_shell_context(
            admin,
            "/teacher/courses",
            product_context={
                "availableModes": [{"id": "learning"}, {"id": "teaching"}, {"id": "admin"}],
                "preferences": {"appearance": "dark"},
                "running": {"jobs": 0, "tasksRequiringAction": 0, "pendingApprovals": 0, "runtime": {"running": True, "href": "/workspace"}},
            },
            request_args={},
            cookies={},
        )
        assert ctx["xj_ui_version"] == "v4"
        assert ctx["xj_space"] == "teach"
        assert ctx["xj_spine_mode"] == "global-teach"
        assert ctx["xj_scene"] == "teacher_studio"
        assert [sp["id"] for sp in ctx["xj_available_spaces"]] == ["learn", "teach", "govern"]
        assert [sp["href"] for sp in ctx["xj_available_spaces"]] == ["/student", "/teacher/courses", "/admin"]
        assert ctx["resolved_theme"] == "dark"
        assert ctx["xj_live_summary"]["runtime"]["running"] is True
        assert ctx["xj_shell_context"]["space"] == "teach"

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "manifest.json").write_text(
        json.dumps({"platform-shell.js": "dist/platform-shell-abcdef123456.js"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "_dist_dir", lambda: dist_dir)
    mod._MANIFEST_CACHE.update({"path": None, "mtime": None, "data": {}})
    assert mod.xj_asset("platform-shell.js") == "/themes/dojo_theme/static/dist/platform-shell-abcdef123456.js"
    assert mod.xj_asset("missing.css") == "/themes/dojo_theme/static/dist/missing.css"


def test_preview_guard_blocks_writes_with_zero_db_delta_and_audits_student():
    fx = _build_sqlite_backend_fixture()
    teacher = fx.Users(name="prof", type="user")
    student = fx.Users(name="stu", type="user")
    dojo = fx.Dojos(id="sec101", name="安全导论")
    fx.session.add_all([teacher, student, dojo])
    fx.session.flush()
    fx.session.add(fx.DojoAdmins(dojo_id=dojo.dojo_id, user_id=teacher.id))
    fx.session.commit()

    current = {"user": teacher}
    app = Flask(__name__)
    app.secret_key = "preview-secret"

    ns = {
        "__name__": "test_preview_guard",
        "hashlib": __import__("hashlib"),
        "hmac": __import__("hmac"),
        "logging": __import__("logging"),
        "os": os,
        "time": time,
        "current_app": app,
        "g": g,
        "has_app_context": lambda: True,
        "jsonify": jsonify,
        "request": request,
        "db": fx.db,
        "get_current_user": lambda: current["user"],
        "LearningAuditEvents": fx.LearningAuditEvents,
        "teacher_mode_available": lambda u: fx.DojoAdmins.query.filter_by(user_id=u.id).first() is not None,
    }
    _exec_file_body("dojo_plugin/product/preview_guard.py", ns)
    ns["install_preview_guard"](app)

    @app.route("/pwncollege_api/v1/learning/resume-state", methods=["PATCH"])
    def _write_progress():
        fx.session.add(
            fx.LearningItemProgress(
                user_id=current["user"].id,
                dojo_id=dojo.dojo_id,
                module_index=0,
                item_type="resource",
                item_id="r1",
                status="COMPLETED",
            )
        )
        fx.session.commit()
        return jsonify({"success": True, "persisted": True})

    @app.route("/pwncollege_api/v1/rainier/submit", methods=["POST"])
    def _rainier_submit():
        return jsonify({"success": True})

    @app.route("/api/v1/challenges/attempt", methods=["POST"])
    def _flag_attempt():
        return jsonify({"success": True})

    @app.route("/pwncollege_api/v1/learning/tutor/turns/stream", methods=["POST"])
    def _tutor_stream_preview():
        from flask import Response
        return Response("event: session.meta\ndata: {\"previewMode\":true}\n\n", status=200, mimetype="text/event-stream")

    @app.route("/student", methods=["GET"])
    def _student_page():
        return jsonify({"preview": ns["is_preview_student_active"]()})

    client = app.test_client()

    res_enter = client.get("/student?preview=student")
    assert res_enter.status_code == 200
    assert res_enter.get_json()["preview"] is True
    assert "xj_preview=" in (res_enter.headers.get("Set-Cookie") or "")

    res_cookie = client.get("/student")
    assert res_cookie.get_json()["preview"] is True

    res_sse_preview = client.post("/pwncollege_api/v1/learning/tutor/turns/stream")
    assert res_sse_preview.status_code == 200
    assert res_sse_preview.mimetype == "text/event-stream"
    assert "event: session.meta" in res_sse_preview.get_data(as_text=True)

    res_exit = client.get("/student?preview=exit")
    assert res_exit.status_code == 200
    assert res_exit.get_json()["preview"] is False
    assert "xj_preview=;" in (res_exit.headers.get("Set-Cookie") or "") or "Max-Age=0" in (res_exit.headers.get("Set-Cookie") or "")

    res_after_exit = client.get("/student")
    assert res_after_exit.get_json()["preview"] is False

    res_prog = client.patch("/pwncollege_api/v1/learning/resume-state", headers={"X-XJ-Preview": "student"})
    assert res_prog.status_code == 200
    body_prog = res_prog.get_json()
    assert body_prog["preview"] is True
    assert body_prog["persisted"] is False
    assert fx.LearningItemProgress.query.count() == 0

    res_flag = client.post("/api/v1/challenges/attempt", headers={"X-XJ-Preview": "student"})
    assert res_flag.status_code == 200
    assert res_flag.get_json()["persisted"] is False

    res_rainier = client.post("/pwncollege_api/v1/rainier/submit", headers={"X-XJ-Preview": "student"})
    assert res_rainier.status_code == 409
    assert res_rainier.get_json()["errorCode"] == "PREVIEW_WRITE_BLOCKED"

    current["user"] = student
    res_stu = client.patch("/pwncollege_api/v1/learning/resume-state", headers={"X-XJ-Preview": "student"})
    assert res_stu.status_code == 200
    assert res_stu.get_json()["persisted"] is True
    assert fx.LearningAuditEvents.query.filter_by(actor_id=student.id, action="preview.student.denied").count() == 1


def test_student_streaming_sse_zero_idle_db_thread_id_none_safety_guard_and_fast_stop():
    fx = _build_sqlite_backend_fixture()
    sb = _load_file("test_sb_student_sse", "dojo_plugin/agent_runtime/stream_bus.py")
    backend = sb.InMemoryStreamBackend()
    sb.set_stream_redis_client(backend)

    call_log: list[str] = []
    real_remove = fx.db.session.remove

    def tracked_remove():
        call_log.append("db.session.remove")
        real_remove()

    fx.db.session.remove = tracked_remove
    orig_xread = sb.xread_stream_entries

    def tracked_xread(*args, **kwargs):
        call_log.append("redis.xread")
        return orig_xread(*args, **kwargs)

    student = fx.Users(name="stu_sse", type="user")
    dojo = fx.Dojos(id="pwn101", name="二进制安全")
    chal = fx.Challenges(name="bof1")
    fx.session.add_all([student, dojo, chal])
    fx.session.flush()
    attempt = fx.LearningAttempts(
        id="att_sse_1",
        user_id=student.id,
        dojo_id=dojo.dojo_id,
        module_index=0,
        challenge_index=0,
        challenge_id=chal.id,
        mode="EXAM",
    )
    profile = fx.LearningChallengeProfiles(
        challenge_id=chal.id,
        hint_policy={"examMode": True},
        package={"referenceSolution": "payload = b'A'*64 + p64(0x401234) + sendline_secret_exploit_step"},
    )
    g_thread = fx.LearningGuideThreads(id="guide_1", user_id=student.id, title="复盘计划")
    fx.session.add_all([attempt, profile, g_thread])
    fx.session.commit()

    tutor_stream_ns = {
        "__name__": "test_learning_tutor_stream",
        "datetime": datetime,
        "hashlib": __import__("hashlib"),
        "json": json,
        "logging": __import__("logging"),
        "re": __import__("re"),
        "time": time,
        "uuid": __import__("uuid"),
        "Iterable": __import__("typing").Iterable,
        "Iterator": __import__("typing").Iterator,
        "requests": SimpleNamespace(),
        "Users": fx.Users,
        "db": fx.db,
        "clear_fast_job_cancel": sb.clear_fast_job_cancel,
        "force_close_http_response": sb.force_close_http_response,
        "is_fast_job_canceled": sb.is_fast_job_canceled,
        "publish_message_delta": sb.publish_message_delta,
        "publish_message_done": sb.publish_message_done,
        "publish_reasoning_done": sb.publish_reasoning_done,
        "publish_reasoning_start": sb.publish_reasoning_start,
        "publish_stream_aborted": sb.publish_stream_aborted,
        "publish_stream_error": sb.publish_stream_error,
        "watch_fast_cancel": sb.watch_fast_cancel,
        "DOJO_AI_API_KEY": "",
        "DOJO_AI_BASE_URL": "",
        "DOJO_AI_ENABLED": False,
        "DOJO_AI_TIMEOUT_SECONDS": 30,
        "HARNESS_DEEPSEEK_MODEL": "deepseek-chat",
        "LearningAttempts": fx.LearningAttempts,
        "LearningChallengeProfiles": fx.LearningChallengeProfiles,
        "LearningEvidenceEvents": fx.LearningEvidenceEvents,
        "LearningGuideMessages": fx.LearningGuideMessages,
        "LearningGuideThreads": fx.LearningGuideThreads,
        "LearningTutorMessages": fx.LearningTutorMessages,
        "get_http_session": lambda: None,
        "release_db_session": tracked_remove,
        "attempt_agent_context": lambda *_a, **_k: {"course": "二进制", "unit": "栈溢出", "exercise": "bof1", "objectives": [], "publicHints": []},
        "learning_profile_context": lambda *_a, **_k: {"summary": {}, "skills": [], "recommendations": []},
        "redact_text": lambda v, limit=2000: str(v or "")[:limit],
        "verify_evidence_chain": lambda _e: True,
        "tutor_model_input": lambda q, l, o: {"question": q, "lesson": l, "observations": o},
        "tutor_observations": lambda _e, _v: [],
        "tutor_offline_hint": lambda q, _o: f"先检查输入长度边界，思考为什么返回地址会被覆盖（针对：{q}）。",
    }
    _exec_file_body("dojo_plugin/learning/tutor_stream.py", tutor_stream_ns)

    try:
        assert tutor_stream_ns["clamp_hint_level"]("H4", high_stakes=True) == 1
        assert tutor_stream_ns["clamp_hint_level"]("H3", high_stakes=False) == 3

        guard = tutor_stream_ns["StreamingSafetyGuard"](
            window_size=160,
            safety_reference="payload = b'A'*64 + p64(0x401234) + sendline_secret_exploit_step",
        )
        ok1, _ = guard.check_delta("先检查一下栈帧分布，")
        assert ok1 is True
        ok2, _ = guard.check_delta("真实密钥是 pwn.college{top_secret_dynamic_flag_999}")
        assert ok2 is False
        assert guard.tripped is True
        assert guard.reason == "SAFETY_REDACTION"

        guard_sol = tutor_stream_ns["StreamingSafetyGuard"](
            window_size=160,
            safety_reference="payload = b'A'*64 + p64(0x401234) + sendline_secret_exploit_step",
        )
        ok_s, _ = guard_sol.check_delta("你可以直接运行 payload = b'A'*64 + p64(0x401234) + sendline_secret_exploit_step")
        assert ok_s is False
        assert guard_sol.reason == "SAFETY_REDACTION"

        enqueued_records = []
        published_outbox_kwargs = []

        def fake_enqueue_job(**kwargs):
            enqueued_records.append(kwargs)
            assert kwargs["thread_id"] is None
            job = fx.TeachingJobs(
                id=f"job_{len(enqueued_records)}",
                owner_id=kwargs["owner_id"],
                kind=kwargs["kind"],
                status="RUNNING",
                thread_id=kwargs["thread_id"],
                dojo_id=kwargs.get("dojo_id"),
                module_index=kwargs.get("module_index"),
                idempotency_key=kwargs["idempotency_key"],
                payload=kwargs["payload"],
            )
            fx.session.add(job)
            fx.session.flush()
            return job, True

        def fake_publish_outbox(**kwargs):
            assert "job_id" in kwargs
            published_outbox_kwargs.append(kwargs)

        def fake_cancel_job(job, _uid):
            job.status = "CANCELED"
            return job

        app = Flask(__name__)
        app.secret_key = "sse-route-secret"
        learning_ns = _make_fake_namespace(app, "/pwncollege_api/v1/learning")
        route_ns = {
            "__name__": "test_learning_routes_tutor_stream",
            "datetime": datetime,
            "hashlib": __import__("hashlib"),
            "re": __import__("re"),
            "time": time,
            "uuid": __import__("uuid"),
            "Response": __import__("flask").Response,
            "abort": __import__("flask").abort,
            "request": request,
            "stream_with_context": __import__("flask").stream_with_context,
            "Resource": object,
            "db": fx.db,
            "authed_only": lambda fn: fn,
            "get_current_user": lambda: student,
            "cancel_job": fake_cancel_job,
            "enqueue_job": fake_enqueue_job,
            "publish_pending_outbox": fake_publish_outbox,
            "freeze_input": lambda _j: None,
            "CONTROL_CANCEL_EVENT": sb.CONTROL_CANCEL_EVENT,
            "TERMINAL_SSE_EVENTS": sb.TERMINAL_SSE_EVENTS,
            "current_stream_tail_cursor": sb.current_stream_tail_cursor,
            "format_event_id": sb.format_event_id,
            "format_sse_frame": sb.format_sse_frame,
            "format_sse_ping": sb.format_sse_ping,
            "parse_last_event_id": sb.parse_last_event_id,
            "read_stream_entries_after_offset": sb.read_stream_entries_after_offset,
            "request_fast_job_cancel": sb.request_fast_job_cancel,
            "set_thread_session_sequence": sb.set_thread_session_sequence,
            "utc_iso_now": sb.utc_iso_now,
            "xread_stream_entries": tracked_xread,
            "check_ai_rate_limit": lambda *_a: (True, None),
            "redact_text": lambda v, limit=500: str(v or "")[:limit],
            "resolve_tutor_illustration": lambda *_a: None,
            "HINT_LADDER": tutor_stream_ns["HINT_LADDER"],
            "STREAM_KIND_GUIDE": tutor_stream_ns["STREAM_KIND_GUIDE"],
            "STREAM_KIND_TUTOR": tutor_stream_ns["STREAM_KIND_TUTOR"],
            "clamp_hint_level": tutor_stream_ns["clamp_hint_level"],
            "guide_stream_thread_key": tutor_stream_ns["guide_stream_thread_key"],
            "is_high_stakes_attempt": tutor_stream_ns["is_high_stakes_attempt"],
            "tutor_stream_thread_key": tutor_stream_ns["tutor_stream_thread_key"],
            "LearningChallengeProfiles": fx.LearningChallengeProfiles,
            "LearningGuideMessages": fx.LearningGuideMessages,
            "LearningGuideThreads": fx.LearningGuideThreads,
            "LearningTutorMessages": fx.LearningTutorMessages,
            "TeachingJobs": fx.TeachingJobs,
            "is_preview_student_active": lambda: False,
            "learning_namespace": learning_ns,
            "_current_tutor_attempt": lambda _u: fx.LearningAttempts.query.get("att_sse_1"),
            "_guide_thread_or_404": lambda tid, _u: fx.LearningGuideThreads.query.get(tid),
        }
        _exec_file_body("dojo_plugin/api/v1/learning_routes/tutor_stream.py", route_ns)
        route_ns["SSE_XREAD_BLOCK_MS"] = 20
        route_ns["SSE_LEASE_DURATION_SECONDS"] = 0.08

        client = app.test_client()
        resp = client.post(
            "/pwncollege_api/v1/learning/tutor/turns/stream",
            json={"question": "为什么会段错误？", "attemptId": "att_sse_1", "hintLevel": "H4"},
        )
        raw_sse = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert "event: session.meta" in raw_sse
        assert '"hintLevel":"H1"' in raw_sse
        assert '"highStakes":true' in raw_sse
        assert enqueued_records[0]["thread_id"] is None
        assert enqueued_records[0]["payload"]["streamThreadId"] == "stu-tutor:att_sse_1"
        assert published_outbox_kwargs == [{"job_id": "job_1"}]
        assert "db.session.remove" in call_log
        assert "redis.xread" in call_log
        assert call_log.index("db.session.remove") < call_log.index("redis.xread")

        job_obj = fx.TeachingJobs.query.get("job_1")
        out_redacted = tutor_stream_ns["execute_tutor_stream_job"](
            job_obj,
            chunk_provider=lambda _m, _p: iter(["先看栈帧，答案是 ", "pwn.college{leak_flag_123}"]),
            redis_client=backend,
        )
        assert out_redacted["redacted"] is True
        assert out_redacted["status"] == "ABORTED"
        entries, _ = sb.read_stream_entries_after_offset("stu-tutor:att_sse_1", 0)
        assert any(e["event"] == "stream.aborted" and e["envelope"].get("reason") == "SAFETY_REDACTION" for e in entries)

        resume_resp = client.get(
            "/pwncollege_api/v1/learning/tutor/stream?attemptId=att_sse_1",
            headers={"Last-Event-ID": "1:1"},
        )
        assert resume_resp.status_code == 200
        assert "stream.aborted" in resume_resp.get_data(as_text=True)

        t0 = time.monotonic()
        stop_resp = client.post("/pwncollege_api/v1/learning/tutor/stop", json={"attemptId": "att_sse_1"})
        elapsed_ms = (time.monotonic() - t0) * 1000
        assert stop_resp.status_code == 200
        assert stop_resp.get_json()["status"] == "ABORTED"
        assert elapsed_ms < 100
        assert sb.is_fast_job_canceled("job_1", client=backend) is True

        g_resp = client.post(
            "/pwncollege_api/v1/learning/guide/threads/guide_1/turns/stream",
            json={"question": "帮我制定本周练习节奏"},
        )
        assert g_resp.status_code == 200
        assert "event: session.meta" in g_resp.get_data(as_text=True)
        assert enqueued_records[1]["thread_id"] is None
        assert enqueued_records[1]["payload"]["streamThreadId"] == "stu-guide:guide_1"
        assert published_outbox_kwargs[1] == {"job_id": "job_2"}

        guide_job = fx.TeachingJobs.query.get("job_2")
        guide_out = tutor_stream_ns["execute_guide_stream_job"](guide_job, redis_client=backend)
        assert guide_out["status"] == "COMPLETED"
        g_entries, _ = sb.read_stream_entries_after_offset("stu-guide:guide_1", 0)
        assert any(e["event"] == "message.done" for e in g_entries)

        g_stop = client.post("/pwncollege_api/v1/learning/guide/threads/guide_1/stop", json={})
        assert g_stop.status_code == 200
        assert g_stop.get_json()["status"] == "ABORTED"
    finally:
        sb.set_stream_redis_client(None)


def test_coursera_apis_omnibox_prewarm_and_cohort_analytics(monkeypatch):
    fx = _build_sqlite_backend_fixture()
    teacher = fx.Users(name="prof_c", type="user")
    student = fx.Users(name="stu_c", type="user")
    other_student = fx.Users(name="stu_other", type="user")
    admin = fx.Users(name="root_admin", type="admin")
    dojo = fx.Dojos(id="websec", name="Web 安全实战", description="SQL 注入与 XSS", official=True)
    chal1 = fx.Challenges(name="sqli-1")
    chal2 = fx.Challenges(name="xss-1")
    fx.session.add_all([teacher, student, other_student, admin, dojo, chal1, chal2])
    fx.session.flush()

    fx.session.add_all(
        [
            fx.DojoAdmins(dojo_id=dojo.dojo_id, user_id=teacher.id),
            fx.DojoUsers(dojo_id=dojo.dojo_id, user_id=student.id),
            fx.DojoModules(dojo_id=dojo.dojo_id, module_index=0, id="m0-sqli", name="SQL 注入基础"),
            fx.DojoResources(dojo_id=dojo.dojo_id, module_index=0, resource_index=0, id="slide-1", name="注入原理课件"),
            fx.DojoChallenges(dojo_id=dojo.dojo_id, module_index=0, challenge_index=0, challenge_id=chal1.id, id="sqli-1", name="SQLi Lab 1", required=True),
            fx.DojoChallenges(dojo_id=dojo.dojo_id, module_index=0, challenge_index=1, challenge_id=chal2.id, id="xss-1", name="XSS Lab 1", required=True),
            fx.Solves(user_id=student.id, challenge_id=chal1.id),
            fx.LearningChallengeProfiles(challenge_id=chal1.id),
            fx.LessonCheckpoints(
                id="chk_1",
                dojo_id=dojo.dojo_id,
                module_index=0,
                item_id="slide-1",
                anchor_ref="slide:3",
                question_json={"prompt": "参数化查询为何防注入？", "correctOption": "B", "explanation": "代码与数据分离"},
                rubric_skill_tags_json=["input_validation"],
                author_id=teacher.id,
            ),
            fx.TeachingAgentThreads(id="thr_secret", user_id=teacher.id, title="教师机密SQL注入教案"),
            fx.TeachingCourseProjects(id="proj_secret", owner_id=teacher.id, title="教师SQL项目"),
            fx.TeachingMaterials(id="mat_secret", owner_id=teacher.id, title="教师SQL内部题解"),
            fx.TeachingAssignments(id="asgn_1", dojo_id=dojo.dojo_id, title="期中实验", status="PUBLISHED"),
            fx.LearningAttempts(id="att_p1", user_id=student.id, dojo_id=dojo.dojo_id, module_index=0, challenge_index=0, challenge_id=chal1.id),
            fx.LearningEvidenceEvents(attempt_id="att_p1", sequence=1, trust_level=3),
            fx.LearningAssessments(id="asm_1", attempt_id="att_p1", total_score=45.0, abilities={"evidence_verification": 38.0, "root_cause": 72.0}),
        ]
    )
    fx.session.commit()

    current = {"user": student}
    swr_calls = {"syllabus": 0, "bottlenecks": 0}

    def fake_singleflight(key, _ttl, fn):
        if "syllabus" in key:
            swr_calls["syllabus"] += 1
        elif "bottlenecks" in key:
            swr_calls["bottlenecks"] += 1
        return fn()

    app = Flask(__name__)
    learning_ns = _make_fake_namespace(app, "/pwncollege_api/v1/learning")
    omnibox_ns = _make_fake_namespace(app, "/pwncollege_api/v1/omnibox")
    teaching_ns = _make_fake_namespace(app, "/pwncollege_api/v1/teaching")
    workspace_ns = _make_fake_namespace(app, "/pwncollege_api/v1/workspace")

    coursera_ns = {
        "__name__": "test_coursera_api",
        "datetime": datetime,
        "hashlib": __import__("hashlib"),
        "json": json,
        "re": __import__("re"),
        "quote": __import__("urllib.parse").parse.quote,
        "abort": __import__("flask").abort,
        "request": request,
        "Resource": object,
        "func": sa.func,
        "or_": sa.or_,
        "text": sa.text,
        "Solves": fx.Solves,
        "Users": fx.Users,
        "db": fx.db,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: current["user"],
        "redact_text": lambda v, limit=8000: str(v or "")[:limit],
        "scrub_payload": lambda v: v,
        "is_supported_exercise": lambda _c: True,
        "DojoAdmins": fx.DojoAdmins,
        "DojoChallenges": fx.DojoChallenges,
        "DojoModules": fx.DojoModules,
        "DojoResources": fx.DojoResources,
        "DojoUsers": fx.DojoUsers,
        "Dojos": fx.Dojos,
        "LearningAttempts": fx.LearningAttempts,
        "LearningEvidenceEvents": fx.LearningEvidenceEvents,
        "LearningItemProgress": fx.LearningItemProgress,
        "LearningWeeklyGoals": fx.LearningWeeklyGoals,
        "LessonAnchorDiscussions": fx.LessonAnchorDiscussions,
        "LessonCheckpointResponses": fx.LessonCheckpointResponses,
        "LessonCheckpoints": fx.LessonCheckpoints,
        "StudentCourseNotes": fx.StudentCourseNotes,
        "is_preview_student_active": lambda: False,
        "preview_write_payload": lambda extra=None: {"success": True, "preview": True, "persisted": False, **(extra or {})},
        "get_current_container": lambda _u: None,
        "get_redis": lambda **_k: (_ for _ in ()).throw(RuntimeError("no-redis")),
        "singleflight_swr": fake_singleflight,
        "learning_namespace": learning_ns,
    }
    coursera_src = (ROOT / "dojo_plugin/api/v1/learning_routes/coursera_api.py").read_text(encoding="utf-8")
    coursera_src = coursera_src.replace("from ....models import LearningAttempts", "pass")
    coursera_tree = ast.parse(coursera_src, filename="coursera_api.py")
    coursera_nodes = [n for n in coursera_tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(ast.Module(body=coursera_nodes, type_ignores=[]), "coursera_api.py", "exec"), coursera_ns)

    omnibox_env = {
        "__name__": "test_omnibox_api",
        "quote": __import__("urllib.parse").parse.quote,
        "request": request,
        "Namespace": lambda *_a, **_k: omnibox_ns,
        "Resource": object,
        "or_": sa.or_,
        "text": sa.text,
        "db": fx.db,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: current["user"],
        "is_retired_exercise": lambda _c: False,
        "DojoAdmins": fx.DojoAdmins,
        "DojoChallenges": fx.DojoChallenges,
        "DojoModules": fx.DojoModules,
        "DojoUsers": fx.DojoUsers,
        "Dojos": fx.Dojos,
        "StudentCourseNotes": fx.StudentCourseNotes,
        "TeachingAgentThreads": fx.TeachingAgentThreads,
        "TeachingCourseProjects": fx.TeachingCourseProjects,
        "TeachingMaterials": fx.TeachingMaterials,
        "teacher_mode_available": lambda u: fx.DojoAdmins.query.filter_by(user_id=u.id).first() is not None,
    }
    _exec_file_body("dojo_plugin/api/v1/omnibox.py", omnibox_env)

    cohort_env = {
        "__name__": "test_cohort_analytics",
        "datetime": datetime,
        "defaultdict": __import__("collections").defaultdict,
        "quote": __import__("urllib.parse").parse.quote,
        "urlencode": __import__("urllib.parse").parse.urlencode,
        "Resource": object,
        "func": sa.func,
        "db": fx.db,
        "authed_only": lambda fn: fn,
        "DojoChallenges": fx.DojoChallenges,
        "DojoModules": fx.DojoModules,
        "DojoResources": fx.DojoResources,
        "Dojos": fx.Dojos,
        "LearningAssessments": fx.LearningAssessments,
        "LearningAttempts": fx.LearningAttempts,
        "LearningChallengeProfiles": fx.LearningChallengeProfiles,
        "LearningItemProgress": fx.LearningItemProgress,
        "LessonCheckpointResponses": fx.LessonCheckpointResponses,
        "LessonCheckpoints": fx.LessonCheckpoints,
        "TeachingAssignments": fx.TeachingAssignments,
        "singleflight_swr": fake_singleflight,
        "teaching_namespace": teaching_ns,
        "ScopeError": PermissionError,
        "_current_user": lambda: current["user"],
        "_require_teacher": lambda u: None if (u.type == "admin" or fx.DojoAdmins.query.filter_by(user_id=u.id).first()) else (_ for _ in ()).throw(PermissionError("forbidden")),
    }
    _exec_file_body("dojo_plugin/api/v1/teaching_routes/cohort_analytics.py", cohort_env)

    class _FakeNotFound(Exception):
        pass

    class _FakeContainers:
        def __init__(self):
            self.created = 0

        def get(self, _name):
            raise _FakeNotFound()

    fake_docker_client = SimpleNamespace(containers=_FakeContainers())
    prewarm_state = {"enabled": True, "load_count": 2, "spawned": 0}

    prewarm_env = {
        "__name__": "test_prewarm_api",
        "logging": __import__("logging"),
        "os": os,
        "threading": __import__("threading"),
        "time": time,
        "docker": SimpleNamespace(errors=SimpleNamespace(NotFound=_FakeNotFound, DockerException=Exception)),
        "request": request,
        "Resource": object,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: current["user"],
        "DojoChallenges": fx.DojoChallenges,
        "DojoModules": fx.DojoModules,
        "Dojos": fx.Dojos,
        "is_preview_student_active": lambda: False,
        "preview_write_payload": lambda extra=None: {"success": True, "preview": True, "persisted": False, **(extra or {})},
        "get_all_containers": lambda: [object()] * prewarm_state["load_count"],
        "get_current_container": lambda _u: None,
        "user_docker_client": lambda _u: fake_docker_client,
        "get_redis": lambda **_k: (_ for _ in ()).throw(RuntimeError("no-redis")),
        "PREWARM_TTL_SECONDS": 1200,
        "create_warm_container": lambda *_a, **_k: None,
        "is_prewarm_match": lambda *_a, **_k: False,
        "prewarm_enabled": lambda: prewarm_state["enabled"],
        "remove_warm_container": lambda *_a, **_k: False,
        "warm_container_name": lambda u: f"warm_user_{u.id}",
    }
    prewarm_src = (ROOT / "dojo_plugin/api/v1/workspace_prewarm_api.py").read_text(encoding="utf-8")
    prewarm_src = prewarm_src.replace("from .docker import start_challenge", "start_challenge = lambda *_a, **_k: None")
    prewarm_tree = ast.parse(prewarm_src, filename="workspace_prewarm_api.py")
    prewarm_nodes = [n for n in prewarm_tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(ast.Module(body=prewarm_nodes, type_ignores=[]), "workspace_prewarm_api.py", "exec"), prewarm_env)
    prewarm_env["_spawn_prewarm_async"] = lambda *_a, **_k: prewarm_state.__setitem__("spawned", prewarm_state["spawned"] + 1)
    prewarm_env["register_workspace_prewarm_route"](workspace_ns)

    client = app.test_client()

    r_patch = client.patch(
        "/pwncollege_api/v1/learning/resume-state",
        data=json.dumps({"dojo": "websec", "moduleIndex": 0, "itemType": "resource", "itemId": "slide-1", "progressPct": 45, "timeSpentDeltaSec": 720, "resumeCursor": {"slidePage": 3}}),
        content_type="text/plain",
    )
    assert r_patch.status_code == 200
    assert r_patch.get_json()["item"]["resumeCursor"]["slidePage"] == 3

    r_get = client.get("/pwncollege_api/v1/learning/resume-state")
    assert r_get.status_code == 200
    assert r_get.get_json()["nextItem"]["itemId"] == "slide-1"

    r_chal_forge = client.patch(
        "/pwncollege_api/v1/learning/resume-state",
        json={"dojo": "websec", "moduleIndex": 0, "itemType": "challenge", "itemId": "xss-1", "status": "COMPLETED", "progressPct": 100},
    )
    assert r_chal_forge.status_code == 200
    assert r_chal_forge.get_json()["item"]["status"] == "IN_PROGRESS"
    assert r_chal_forge.get_json()["item"]["progressPct"] <= 90

    r_syl = client.get("/pwncollege_api/v1/learning/syllabus-progress/websec")
    assert r_syl.status_code == 200
    syl_body = r_syl.get_json()
    assert swr_calls["syllabus"] == 1
    assert syl_body["totalCount"] == 3
    assert any(g["itemId"] == "xss-1" for g in syl_body["gaps"])

    r_note = client.post(
        "/pwncollege_api/v1/learning/notes",
        json={"dojo": "websec", "moduleIndex": 0, "itemId": "slide-1", "anchorRef": "slide:3", "quotedText": "参数化查询", "noteMarkdown": "SQL 预编译隔离数据与指令", "isFlashcard": True},
    )
    assert r_note.status_code == 201
    note_id = r_note.get_json()["note"]["id"]
    r_rev = client.post(f"/pwncollege_api/v1/learning/notes/{note_id}/review", json={"quality": 5})
    assert r_rev.status_code == 200
    assert r_rev.get_json()["note"]["srsIntervalDays"] == 1
    assert r_rev.get_json()["note"]["srsRepetitions"] == 1

    current["user"] = other_student
    assert client.patch(f"/pwncollege_api/v1/learning/notes/{note_id}", json={"noteMarkdown": "tamper"}).status_code == 404
    current["user"] = student

    r_chk_bad = client.post("/pwncollege_api/v1/learning/checkpoints/chk_1/submit", json={"selectedOption": "A"})
    assert r_chk_bad.status_code == 200
    assert r_chk_bad.get_json()["isCorrect"] is False
    r_chk_ok = client.post("/pwncollege_api/v1/learning/checkpoints/chk_1/submit", json={"selectedOption": "B"})
    assert r_chk_ok.status_code == 200
    assert r_chk_ok.get_json()["isCorrect"] is True

    r_goal = client.put(
        "/pwncollege_api/v1/learning/weekly-goals",
        json={"targetMinutesPerWeek": 240, "softDeadlines": {"m0": "2026-12-20T00:00:00Z"}, "resetDeadlines": True, "shiftDays": 7},
    )
    assert r_goal.status_code == 200
    assert r_goal.get_json()["softDeadlinesOnly"] is True
    assert r_goal.get_json()["goal"]["softDeadlines"]["m0"].startswith("2026-12-27")

    r_spoiler = client.post(
        "/pwncollege_api/v1/learning/discussions",
        json={"dojo": "websec", "moduleIndex": 0, "itemId": "sqli-1", "bodyMarkdown": "答案是 pwn.college{spoiler_flag}"},
    )
    assert r_spoiler.status_code == 422
    assert r_spoiler.get_json()["errorCode"] == "SPOILER_BLOCKED"

    r_disc = client.post(
        "/pwncollege_api/v1/learning/discussions",
        json={"dojo": "websec", "moduleIndex": 0, "itemId": "sqli-1", "bodyMarkdown": "请问如何观察报错回显？"},
    )
    assert r_disc.status_code == 201
    disc_id = r_disc.get_json()["discussion"]["id"]
    assert client.patch(f"/pwncollege_api/v1/learning/discussions/{disc_id}", json={"isPinnedByTeacher": True}).status_code == 403
    current["user"] = teacher
    assert client.patch(f"/pwncollege_api/v1/learning/discussions/{disc_id}", json={"isPinnedByTeacher": True, "isResolved": True}).status_code == 200

    current["user"] = student
    r_omni_stu = client.get("/pwncollege_api/v1/omnibox/search?q=SQL")
    assert r_omni_stu.status_code == 200
    stu_groups = {grp["kind"] for grp in r_omni_stu.get_json()["groups"]}
    assert "threads" not in stu_groups
    assert "admin" not in stu_groups
    assert "教师机密" not in r_omni_stu.get_data(as_text=True)

    current["user"] = teacher
    r_omni_tch = client.get("/pwncollege_api/v1/omnibox/search?q=SQL")
    assert "threads" in {grp["kind"] for grp in r_omni_tch.get_json()["groups"]}

    current["user"] = admin
    r_omni_adm = client.get("/pwncollege_api/v1/omnibox/search?q=")
    assert "admin" in {grp["kind"] for grp in r_omni_adm.get_json()["groups"]}

    current["user"] = student
    prewarm_env["reset_local_prewarm_rate_limits"]()
    r_pw1 = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "websec", "module": "m0-sqli", "challenge": "sqli-1"})
    assert r_pw1.status_code == 202
    assert r_pw1.get_json()["state"] == "PREWARMING"
    assert prewarm_state["spawned"] == 1

    r_pw2 = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "websec", "module": "m0-sqli", "challenge": "sqli-1"})
    assert r_pw2.get_json()["state"] == "RATE_LIMITED"

    prewarm_state["load_count"] = 60
    r_pw_load = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "websec", "module": "m0-sqli", "challenge": "sqli-1"})
    assert r_pw_load.get_json()["state"] == "SKIPPED_LOAD"

    prewarm_state["enabled"] = False
    r_pw_off = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "websec", "module": "m0-sqli", "challenge": "sqli-1"})
    assert r_pw_off.get_json()["state"] == "DISABLED"

    r_port = client.get(f"/pwncollege_api/v1/learning/portfolio/{student.id}")
    assert r_port.status_code == 200
    assert r_port.get_json()["portfolio"]["badges"][0]["tier"] == "Bronze"

    assert client.get("/pwncollege_api/v1/teaching/cohort-bottlenecks/websec").status_code == 403
    current["user"] = teacher
    r_bn = client.get("/pwncollege_api/v1/teaching/cohort-bottlenecks/websec")
    assert r_bn.status_code == 200
    bn_body = r_bn.get_json()
    assert bn_body["anonymized"] is True
    assert len(bn_body["clusters"]) >= 1
    assert "intent=remediate_cluster" in bn_body["clusters"][0]["deepLinkToTeacher"]
    assert "bottleneck=" in bn_body["clusters"][0]["deepLinkToTeacher"]
    assert student.name not in r_bn.get_data(as_text=True)

    r_health = client.get("/pwncollege_api/v1/teaching/course-health/websec")
    assert r_health.status_code == 200
    assert len(r_health.get_json()["checks"]) == 6

    priv_dojo = fx.Dojos(id="privsec", name="私有保密课", official=False, password="secret", data={"type": "private"})
    fx.session.add(priv_dojo)
    fx.session.flush()
    fx.session.add_all(
        [
            fx.DojoAdmins(dojo_id=priv_dojo.dojo_id, user_id=teacher.id),
            fx.LessonCheckpoints(
                id="chk_priv",
                dojo_id=priv_dojo.dojo_id,
                module_index=0,
                item_id="p1",
                question_json={"prompt": "内部考题", "correctOption": "A"},
                author_id=teacher.id,
            ),
            fx.LessonAnchorDiscussions(
                id="disc_priv",
                dojo_id=priv_dojo.dojo_id,
                module_index=0,
                item_id="p1",
                author_id=teacher.id,
                author_role="teacher",
                body_markdown="内部课程讨论",
            ),
        ]
    )
    fx.session.commit()

    current["user"] = other_student
    assert client.get("/pwncollege_api/v1/learning/checkpoints/chk_priv/submit").status_code == 403
    assert client.post("/pwncollege_api/v1/learning/checkpoints/chk_priv/submit", json={"selectedOption": "A"}).status_code == 403
    assert client.patch("/pwncollege_api/v1/learning/discussions/disc_priv", json={"action": "upvote"}).status_code == 403

    current["user"] = student
    assert client.post("/pwncollege_api/v1/learning/notes", json={"dojo": "websec", "moduleIndex": "bad", "noteMarkdown": "x"}).status_code == 400
    assert client.put("/pwncollege_api/v1/learning/weekly-goals", json={"targetMinutesPerWeek": "bad"}).status_code == 400
    assert client.get("/pwncollege_api/v1/learning/discussions?dojo=websec&moduleIndex=bad").status_code == 400
    assert client.post("/pwncollege_api/v1/learning/discussions", json={"dojo": "websec", "moduleIndex": "bad", "bodyMarkdown": "hi"}).status_code == 400


def test_resolve_unified_shell_context_entity_first_beats_highest_role():
    mod = _load_file("test_ui_rollout_v5_ctx", "dojo_plugin/product/ui_rollout.py")
    admin = SimpleNamespace(id=1, type="admin")
    teacher = SimpleNamespace(id=2, type="user")
    prod_admin = {"availableModes": [{"id": "learning"}, {"id": "teaching"}, {"id": "admin"}]}
    prod_teacher = {"availableModes": [{"id": "learning"}, {"id": "teaching"}]}

    app = Flask(__name__)
    with app.app_context():
        for entity_path, expected_spine, expected_depth in (
            ("/ollydbg-practice~003a97d0", "course-spine", "D1"),
            ("/dojo/ollydbg-practice~003a97d0/learning", "course-spine", "D1"),
            ("/dojo/ollydbg-practice~003a97d0/course", "course-spine", "D1"),
            ("/ollydbg-practice~003a97d0/reverse-debugging", "module-player", "D2"),
            ("/learn/ollydbg-practice~003a97d0/reverse-debugging", "module-player", "D2"),
            ("/workspace", "lab-focus", "D2"),
            ("/guide", "guide-chat", "D2"),
            ("/dojos", "global-learn", "D0"),
        ):
            ctx = mod.resolve_unified_shell_context(admin, entity_path, product_context=prod_admin, request_args={}, cookies={})
            assert ctx["space"] == "learn", f"{entity_path} must stay in learn space for admin"
            assert ctx["spineMode"] == expected_spine
            assert ctx["depth"] == expected_depth
            nav_labels = [item["label"] for item in ctx["navigation"]]
            assert "平台概览" not in nav_labels
            assert "用户与权限" not in nav_labels

        course_from_admin = mod.resolve_unified_shell_context(
            admin,
            "/ollydbg-practice~003a97d0",
            product_context=prod_admin,
            request_args={"from": "/admin/dojos"},
            cookies={},
        )
        assert course_from_admin["backAnchor"] == {"href": "/admin/dojos", "label": "返回课程治理"}
        assert course_from_admin["courseSpine"]["dojoRef"] == "ollydbg-practice~003a97d0"
        assert course_from_admin["courseSpine"]["returnTo"] == "/admin/dojos"

        open_redirect = mod.resolve_unified_shell_context(
            teacher,
            "/ollydbg-practice~003a97d0",
            product_context=prod_teacher,
            request_args={"from": "//evil.example/steal"},
            cookies={},
        )
        assert open_redirect["backAnchor"]["href"] == "/dojos?tab=mine"

        studio_ctx = mod.resolve_unified_shell_context(
            admin,
            "/teacher/courses",
            product_context=prod_admin,
            request_args={"dojo": "sec101", "tab": "questions"},
            cookies={},
        )
        assert studio_ctx["space"] == "teach"
        assert studio_ctx["spineMode"] == "course-studio"
        assert studio_ctx["depth"] == "D1"
        assert studio_ctx["activeNavKey"] == "questions"

        spa_ctx = mod.resolve_unified_shell_context(
            teacher,
            "/teacher",
            product_context=prod_teacher,
            request_args={"returnTo": "/sec101/mod1", "originTitle": "第一章"},
            cookies={},
        )
        assert spa_ctx["space"] == "teach"
        assert spa_ctx["spineMode"] == "cocreate-spa"
        assert spa_ctx["shellLayout"] == "spa"
        assert spa_ctx["backAnchor"] == {"href": "/sec101/mod1", "label": "返回 第一章"}

        auth_ctx = mod.resolve_unified_shell_context(None, "/login", request_args={"next": "/student"}, cookies={})
        assert auth_ctx["space"] == "portal"
        assert auth_ctx["spineMode"] == "focused-minimal"
        assert auth_ctx["shellLayout"] == "focused-minimal"

        gov_ctx = mod.resolve_unified_shell_context(admin, "/admin/users", product_context=prod_admin, request_args={}, cookies={})
        assert gov_ctx["space"] == "govern"
        assert gov_ctx["spineMode"] == "global-govern"
        assert gov_ctx["activeNavKey"] == "users"
        assert len(gov_ctx["navigation"]) == 7

        anon_dojos = mod.resolve_unified_shell_context(None, "/dojos", request_args={}, cookies={})
        assert anon_dojos["space"] == "portal"
        assert anon_dojos["spineMode"] == "global-portal"
        assert anon_dojos["availableSpaces"] == [{"id": "portal", "label": "公开门户", "href": "/dojos", "shortcut": ""}]


def test_preview_domain_isolation_409_and_session_preview_api():
    from flask import make_response

    fx = _build_sqlite_backend_fixture()
    teacher = fx.Users(name="prof_iso", type="user")
    student = fx.Users(name="stu_iso", type="user")
    dojo = fx.Dojos(id="sec202", name="逆向工程")
    fx.session.add_all([teacher, student, dojo])
    fx.session.flush()
    fx.session.add(fx.DojoAdmins(dojo_id=dojo.dojo_id, user_id=teacher.id))
    fx.session.commit()

    current = {"user": teacher}
    app = Flask(__name__)
    app.secret_key = "preview-isolation-secret"

    pg_ns = {
        "__name__": "test_preview_guard_v5",
        "hashlib": __import__("hashlib"),
        "hmac": __import__("hmac"),
        "logging": __import__("logging"),
        "os": os,
        "time": time,
        "current_app": app,
        "g": g,
        "has_app_context": lambda: True,
        "jsonify": jsonify,
        "request": request,
        "db": fx.db,
        "get_current_user": lambda: current["user"],
        "LearningAuditEvents": fx.LearningAuditEvents,
        "teacher_mode_available": lambda u: fx.DojoAdmins.query.filter_by(user_id=u.id).first() is not None,
    }
    _exec_file_body("dojo_plugin/product/preview_guard.py", pg_ns)
    pg_ns["install_preview_guard"](app)

    session_ns = _make_fake_namespace(app, "/pwncollege_api/v1/session")
    sp_ns = {
        "__name__": "test_session_preview_api",
        "g": g,
        "jsonify": jsonify,
        "make_response": make_response,
        "request": request,
        "Namespace": lambda *_a, **_k: session_ns,
        "Resource": object,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: current["user"],
        "PREVIEW_TTL_SECONDS": pg_ns["PREVIEW_TTL_SECONDS"],
        "SESSION_PREVIEW_ENDPOINT": pg_ns["SESSION_PREVIEW_ENDPOINT"],
        "_audit_denied_preview": pg_ns["_audit_denied_preview"],
        "apply_preview_cookie": pg_ns["apply_preview_cookie"],
        "can_use_student_preview": pg_ns["can_use_student_preview"],
        "clear_preview_cookie": pg_ns["clear_preview_cookie"],
        "is_preview_scope_mismatch": pg_ns["is_preview_scope_mismatch"],
        "is_preview_student_active": pg_ns["is_preview_student_active"],
        "safe_preview_return_href": pg_ns["safe_preview_return_href"],
    }
    _exec_file_body("dojo_plugin/api/v1/session_preview.py", sp_ns)

    @app.route("/teacher", methods=["GET"])
    def _teacher_get():
        return jsonify({"preview": pg_ns["is_preview_student_active"](), "mismatch": pg_ns["is_preview_scope_mismatch"]()})

    @app.route("/pwncollege_api/v1/teaching/courses", methods=["POST"])
    def _teacher_save():
        return jsonify({"success": True, "saved": True})

    @app.route("/sec202", methods=["GET"])
    def _course_page():
        return jsonify({"canManage": pg_ns["effective_can_manage"](True), "preview": pg_ns["is_student_preview"]()})

    client = app.test_client()

    enter_resp = client.post("/pwncollege_api/v1/session/preview", json={"active": True, "returnHref": "/teacher/courses"})
    assert enter_resp.status_code == 200
    assert enter_resp.get_json()["active"] is True
    assert "xj_preview=" in (enter_resp.headers.get("Set-Cookie") or "")

    course_resp = client.get("/sec202")
    assert course_resp.status_code == 200
    assert course_resp.get_json() == {"canManage": False, "preview": True}

    teacher_get = client.get("/teacher")
    assert teacher_get.status_code == 200
    assert teacher_get.get_json() == {"preview": True, "mismatch": True}
    assert teacher_get.headers.get("X-XJ-Preview-Scope-Mismatch") == "1"

    teacher_write = client.post("/pwncollege_api/v1/teaching/courses", json={"title": "新课"})
    assert teacher_write.status_code == 409
    mismatch_body = teacher_write.get_json()
    assert mismatch_body["error"] == "PREVIEW_SCOPE_MISMATCH"
    assert mismatch_body["exit_endpoint"] == "/pwncollege_api/v1/session/preview"

    exit_resp = client.post("/pwncollege_api/v1/session/preview", json={"active": False, "returnHref": "/teacher/courses"})
    assert exit_resp.status_code == 200
    assert exit_resp.get_json()["active"] is False

    teacher_write_after = client.post("/pwncollege_api/v1/teaching/courses", json={"title": "新课"})
    assert teacher_write_after.status_code == 200
    assert teacher_write_after.get_json()["saved"] is True

    current["user"] = student
    denied_resp = client.post("/pwncollege_api/v1/session/preview", json={"active": True})
    assert denied_resp.status_code == 403
    assert denied_resp.get_json()["errorCode"] == "PREVIEW_FORBIDDEN"


def test_course_zero_404_and_route_308_convergence():
    from flask import Blueprint, abort, redirect
    from urllib.parse import urlencode

    app = Flask(__name__)
    course_ns = {
        "__name__": "test_course_zero_404",
        "collections": __import__("collections"),
        "datetime": datetime,
        "math": __import__("math"),
        "re": __import__("re"),
        "urlencode": urlencode,
        "Blueprint": Blueprint,
        "Response": __import__("flask").Response,
        "redirect": redirect,
        "render_template": lambda tpl, **kw: {"template": tpl, **kw},
        "request": request,
        "abort": abort,
        "stream_with_context": __import__("flask").stream_with_context,
        "and_": lambda *a: a,
        "cast": lambda *a: a,
        "db": SimpleNamespace(),
        "Challenges": object,
        "Solves": object,
        "Users": SimpleNamespace(query=SimpleNamespace(filter_by=lambda **k: SimpleNamespace(first_or_404=lambda: SimpleNamespace(id=1, name="u")))),
        "get_config": lambda *_a: None,
        "get_current_user": lambda: SimpleNamespace(id=1, name="teacher", type="admin"),
        "is_admin": lambda: True,
        "authed_only": lambda fn: fn,
        "admins_only": lambda fn: fn,
        "ratelimit": lambda **_k: (lambda fn: fn),
        "DojoUsers": object,
        "DojoStudents": SimpleNamespace(query=SimpleNamespace(filter_by=lambda **k: SimpleNamespace(first=lambda: None))),
        "is_preview_student_active": lambda: False,
        "preview_write_payload": lambda extra=None: {"success": True, "preview": True, "persisted": False, **(extra or {})},
        "dojo_route": lambda fn: fn,
    }
    _exec_file_body("dojo_plugin/pages/course.py", course_ns)

    plain_dojo = SimpleNamespace(reference_id="sec-plain", course=None, is_admin=lambda _u=None: True)
    with app.test_request_context("/dojo/sec-plain/course?from=/teacher/courses"):
        resp = course_ns["view_course"](plain_dojo)
        assert resp.status_code == 308
        assert resp.headers["Location"] == "/sec-plain?view=resources&from=%2Fteacher%2Fcourses"

    with app.test_request_context("/dojo/sec-plain/admin/grades"):
        grades_resp = course_ns["view_all_grades"](plain_dojo)
        assert grades_resp.status_code == 308
        assert grades_resp.headers["Location"] == "/teacher/courses?dojo=sec-plain&tab=grades"

    init_src = (ROOT / "dojo_plugin/__init__.py").read_text(encoding="utf-8")
    assert "include_running=True" in init_src
    assert "xj_can_manage_course=xj_can_manage_course" in init_src
    learning_src = (ROOT / "dojo_plugin/pages/learning.py").read_text(encoding="utf-8")
    assert '@learning.route("/teacher/courses/<dojo>")' in learning_src
    assert 'return redirect(f"/student?{query}" if query else "/student", code=308)' in learning_src


def test_capabilities_entity_first_mode_and_passive_running_runtime():
    from urllib.parse import quote, unquote

    ui_mod = _load_file("test_ui_rollout_for_caps", "dojo_plugin/product/ui_rollout.py")
    contracts_mod = _load_file("test_contracts_for_caps", "dojo_plugin/product/contracts.py")
    fake_container = SimpleNamespace(
        id="cid-99",
        status="running",
        labels={
            "dojo.dojo_id": "pwn101",
            "dojo.module_id": "stack",
            "dojo.challenge_id": "bof1",
            "dojo.dojo_name": "二进制安全",
            "dojo.challenge_name": "栈溢出入门",
            "dojo.expires_at": "2026-12-18T00:00:00Z",
        },
    )
    fake_redis = SimpleNamespace(get=lambda _k: None, set=lambda *_a, **_k: True, delete=lambda *_a: 0)
    fake_query = SimpleNamespace(filter=lambda *_a, **_k: SimpleNamespace(count=lambda: 0))

    caps_ns = {
        "__name__": "test_capabilities_v5",
        "json": json,
        "quote": quote,
        "unquote": unquote,
        "event": SimpleNamespace(listen=lambda *_a, **_k: None, listens_for=lambda *_a, **_k: (lambda fn: fn)),
        "Session": object,
        "db": SimpleNamespace(session=SimpleNamespace(info={})),
        "success_envelope": contracts_mod.success_envelope,
        "normalize_space_id": ui_mod.normalize_space_id,
        "resolve_unified_shell_context": ui_mod.resolve_unified_shell_context,
        "UI_RUNNING_CACHE_TTL": 5,
        "UI_USER_META_CACHE_TTL": 30,
        "DojoAdmins": object,
        "DojoUsers": object,
        "Dojos": object,
        "UserAccountPreferences": object,
        "TeachingAgentActions": SimpleNamespace(query=fake_query, actor_id=0, status=SimpleNamespace(in_=lambda _v: True)),
        "TeachingJobs": SimpleNamespace(query=fake_query, owner_id=0, status=SimpleNamespace(in_=lambda _v: True)),
        "get_redis": lambda **_k: fake_redis,
    }
    _exec_file_body("dojo_plugin/product/capabilities.py", caps_ns)
    caps_ns["_passive_running_container"] = lambda _u: {
        "running": True,
        "dojoId": fake_container.labels["dojo.dojo_id"],
        "moduleId": fake_container.labels["dojo.module_id"],
        "challengeId": fake_container.labels["dojo.challenge_id"],
        "dojoName": fake_container.labels["dojo.dojo_name"],
        "challengeName": fake_container.labels["dojo.challenge_name"],
        "expiresAt": fake_container.labels["dojo.expires_at"],
        "href": "/workspace",
    }

    admin = SimpleNamespace(id=1, name="admin", type="admin")
    allowed = ["learning", "teaching", "admin"]
    assert caps_ns["current_product_mode"]("/ollydbg/reverse", admin, allowed_mode_ids=allowed) == "learning"
    assert caps_ns["current_product_mode"]("/learn/ollydbg/reverse", admin, allowed_mode_ids=allowed) == "learning"
    assert caps_ns["current_product_mode"]("/dojo/ollydbg/learning", admin, allowed_mode_ids=allowed) == "learning"
    assert caps_ns["current_product_mode"]("/workspace", admin, allowed_mode_ids=allowed) == "learning"
    assert caps_ns["current_product_mode"]("/dojos", admin, allowed_mode_ids=allowed) == "learning"
    assert caps_ns["current_product_mode"]("/teacher/courses", admin, allowed_mode_ids=allowed) == "teaching"
    assert caps_ns["current_product_mode"]("/admin/users", admin, allowed_mode_ids=allowed) == "admin"

    assert caps_ns["MODE_DEFINITIONS"]["teaching"]["href"] == "/teacher/courses"
    modes = caps_ns["available_modes"](admin, allowed)
    assert [m["href"] for m in modes] == ["/student", "/teacher/courses", "/admin"]

    running = caps_ns["_running_summary"](admin, "learning")
    assert running["runtimeState"] == "running"
    assert running["runtime"]["running"] is True
    assert running["runtime"]["challengeName"] == "栈溢出入门"
    assert running["runtime"]["href"] == "/workspace"
