from __future__ import annotations

import base64
import datetime
import importlib
import importlib.util
import io
import json
import pathlib
import sys
import types
import zipfile
from contextlib import contextmanager

import flask
import pytest
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, create_engine, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker
from sqlalchemy.types import JSON


ROOT = pathlib.Path(__file__).resolve().parents[1]
JSON_SQLITE = JSONB().with_variant(JSON(), "sqlite")


def _build_synthetic_qdb_html(students: list[tuple[int, str, str]]) -> bytes:
    header_tr = (
        "<tr><td>序号</td><td>学号</td><td>姓名</td>"
        + "".join("<td>\u3000</td>" for _ in range(10))
        + "<td>折合</td><td>期中</td><td>期末</td><td>总评</td><td>备注</td><td>状态</td><td>标记</td></tr>"
    )
    sub_header_tr = (
        "<tr>"
        + "".join("<td>\u3000</td>" for _ in range(10))
        + "<td>折合</td><td>期中</td><td>期末</td></tr>"
    )
    meta_tr = "<tr><td>学期</td><td>2026-2027-1</td><td>课程</td><td>软件安全</td><td>教师</td><td>张老师</td><td>班级</td><td>2024级网安1班</td></tr>"
    title_tr = "<tr><td colspan='20'>示例高校平时成绩登记表</td></tr>"

    def _student_tr(seq: int, sid: str, name: str) -> str:
        empty_cells = "".join("<td>\u3000</td>" for _ in range(17))
        return f"<tr><td>{seq}</td><td>{sid}</td><td>{name}</td>{empty_cells}</tr>"

    page1 = students[:2]
    page2 = students[2:]
    rows = [
        title_tr,
        "<tr><td>说明</td></tr>",
        meta_tr,
        header_tr,
        "<tr><td>分组</td></tr>",
        sub_header_tr,
        *[_student_tr(seq, sid, name) for seq, sid, name in page1],
        sub_header_tr,
        *[_student_tr(seq, sid, name) for seq, sid, name in page2],
        "<tr><td>应考人数</td><td>缺考人数</td><td>90-100</td><td>80-89</td><td>70-79</td><td>60-69</td><td>0-59</td><td>平均分</td></tr>",
        "<tr><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td><td>0</td></tr>",
    ]
    html_doc = (
        '<html xmlns:x="urn:schemas-microsoft-com:office:excel"><head>'
        "<style>@page { mso-footer-data: '&L任课教师签字：________&R打印日期'; }</style>"
        "</head><body><table>"
        + "\n".join(rows)
        + "</table></body></html>"
    )
    return html_doc.encode("utf-8")


def _build_zip_bytes(entries: list[tuple[str, bytes, dict | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data, opts in entries:
            opts = opts or {}
            info = zipfile.ZipInfo(name)
            if opts.get("gbk"):
                info.filename = name.encode("gb18030").decode("cp437")
                info.flag_bits &= ~0x800
            if opts.get("external_attr") is not None:
                info.external_attr = int(opts["external_attr"])
            zf.writestr(info, data)
    return buf.getvalue()


def _load_db_migrations():
    spec = importlib.util.spec_from_file_location("aisecedu_db_migrations_gb", ROOT / "dojo_plugin" / "db_migrations.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _ensure_grading_pkg():
    if "dojo_plugin" not in sys.modules:
        pkg = types.ModuleType("dojo_plugin")
        pkg.__path__ = [str(ROOT / "dojo_plugin")]
        sys.modules["dojo_plugin"] = pkg
    return importlib.import_module("dojo_plugin.grading")


@contextmanager
def _flask_ledger_harness(tmp_path: pathlib.Path):
    saved_modules = dict(sys.modules)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    session_factory = scoped_session(sessionmaker(bind=engine))
    Base = declarative_base()
    Base.query = session_factory.query_property()

    state = {"user": None, "preview_student": False}

    class FakeUser(Base):
        __tablename__ = "users"
        id = Column(Integer, primary_key=True)
        name = Column(String(128), nullable=False)
        email = Column(String(128), default="")
        type = Column(String(32), default="user")

    class FakeDojos(Base):
        __tablename__ = "dojos"
        dojo_id = Column(Integer, primary_key=True)
        id = Column(String(64), nullable=False)
        name = Column(String(128), nullable=False)
        official = Column(Boolean, default=False)

        @property
        def reference_id(self):
            return self.id if self.official else f"{self.id}~{self.dojo_id & 0xFFFFFFFF:08x}"

        @classmethod
        def from_id(cls, ref):
            if "~" in ref:
                slug, hex_id = ref.split("~", 1)
                did = int.from_bytes(bytes.fromhex(hex_id.rjust(8, "0")), "big", signed=True)
                return cls.query.filter_by(id=slug, dojo_id=did)
            return cls.query.filter_by(id=ref)

    class FakeDojoUsers(Base):
        __tablename__ = "dojo_users"
        dojo_id = Column(Integer, primary_key=True)
        user_id = Column(Integer, primary_key=True)
        type = Column(String(32), default="member")

    class FakeDojoAdmins(Base):
        __tablename__ = "dojo_admins_view"
        dojo_id = Column(Integer, primary_key=True)
        user_id = Column(Integer, primary_key=True)

    class FakeDojoModules(Base):
        __tablename__ = "dojo_modules"
        dojo_id = Column(Integer, primary_key=True)
        module_index = Column(Integer, primary_key=True)
        id = Column(String(64), default="mod")
        name = Column(String(128), default="章节一")

    class FakeDojoChallenges(Base):
        __tablename__ = "dojo_challenges"
        dojo_id = Column(Integer, primary_key=True)
        module_index = Column(Integer, primary_key=True)
        challenge_index = Column(Integer, primary_key=True)
        challenge_id = Column(Integer, nullable=False)
        id = Column(String(64), default="chal")
        name = Column(String(128), default="挑战")
        data = Column(JSON_SQLITE, default=dict)

    class FakeTeachingMaterials(Base):
        __tablename__ = "teaching_materials"
        id = Column(String(48), primary_key=True, default=lambda: f"mat_{datetime.datetime.utcnow().timestamp():.6f}".replace(".", ""))
        owner_id = Column(Integer, nullable=False)
        dojo_id = Column(Integer)
        title = Column(String(240), nullable=False)
        filename = Column(String(512), nullable=False)
        mime_type = Column(String(160), nullable=False)
        size = Column(Integer, nullable=False)
        sha256 = Column(String(64), nullable=False)
        storage_key = Column(String(1024), nullable=False, unique=True)
        status = Column(String(24), default="UPLOADED", nullable=False)
        metadata_json = Column("metadata", JSON_SQLITE, default=dict, nullable=False)
        created = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)
        updated = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)

    class FakeTeachingArtifacts(Base):
        __tablename__ = "teaching_artifacts"
        id = Column(String(48), primary_key=True)
        owner_id = Column(Integer, nullable=False)
        dojo_id = Column(Integer)
        artifact_type = Column(String(48), nullable=False)
        title = Column(String(240), nullable=False)
        status = Column(String(24), default="DRAFT", nullable=False)
        current_revision = Column(Integer, default=1, nullable=False)
        created = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)
        updated = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)

    class FakeTeachingArtifactRevisions(Base):
        __tablename__ = "teaching_artifact_revisions"
        id = Column(String(48), primary_key=True)
        artifact_id = Column(String(48), ForeignKey("teaching_artifacts.id"), nullable=False)
        revision = Column(Integer, nullable=False)
        content = Column(JSON_SQLITE, default=dict, nullable=False)
        content_hash = Column(String(64), default="", nullable=False)
        created = Column(DateTime, default=datetime.datetime.utcnow, nullable=False)

    class FakeLearningAttempts(Base):
        __tablename__ = "learning_attempts"
        id = Column(String(48), primary_key=True)
        user_id = Column(Integer, nullable=False)
        challenge_id = Column(Integer, nullable=False)
        status = Column(String(24), default="COMPLETED")
        objective_score = Column(Integer, default=100)
        process_score = Column(Integer, default=100)
        total_score = Column(Integer, default=100)
        started = Column(DateTime, default=datetime.datetime.utcnow)
        submitted = Column(DateTime)
        completed = Column(DateTime)

    class FakeLearningAppeals(Base):
        __tablename__ = "learning_appeals"
        id = Column(Integer, primary_key=True)
        assessment_id = Column(String(48))
        user_id = Column(Integer)
        reason = Column(Text)
        status = Column(String(24))

    class FakeLearningAuditEvents(Base):
        __tablename__ = "learning_audit_events"
        id = Column(Integer, primary_key=True)
        actor_id = Column(Integer)
        action = Column(String(64))
        resource_type = Column(String(64))
        resource_id = Column(String(64))
        outcome = Column(String(24))
        details = Column(JSON_SQLITE)

    class FakeResource:
        pass

    class FakeNamespace:
        def __init__(self, name, description="", prefix=""):
            self.name = name
            self.description = description
            self.prefix = prefix
            self.routes = []

        def route(self, rule):
            def _dec(cls):
                self.routes.append((rule, cls))
                return cls
            return _dec

    fake_db = types.SimpleNamespace(Model=Base, session=session_factory)
    ctfd_pkg = types.ModuleType("CTFd")
    ctfd_models = types.ModuleType("CTFd.models")
    ctfd_models.db = fake_db
    ctfd_utils = types.ModuleType("CTFd.utils")
    ctfd_dec = types.ModuleType("CTFd.utils.decorators")
    ctfd_dec.authed_only = lambda fn: fn
    ctfd_user = types.ModuleType("CTFd.utils.user")
    ctfd_user.get_current_user = lambda: state["user"]

    restx_mod = types.ModuleType("flask_restx")
    restx_mod.Namespace = FakeNamespace
    restx_mod.Resource = FakeResource

    for mod_name in list(sys.modules):
        if mod_name == "dojo_plugin" or mod_name.startswith("dojo_plugin."):
            del sys.modules[mod_name]

    sys.modules["CTFd"] = ctfd_pkg
    sys.modules["CTFd.models"] = ctfd_models
    sys.modules["CTFd.utils"] = ctfd_utils
    sys.modules["CTFd.utils.decorators"] = ctfd_dec
    sys.modules["CTFd.utils.user"] = ctfd_user
    sys.modules["flask_restx"] = restx_mod

    dp_pkg = types.ModuleType("dojo_plugin")
    dp_pkg.__path__ = [str(ROOT / "dojo_plugin")]
    sys.modules["dojo_plugin"] = dp_pkg

    dp_config = types.ModuleType("dojo_plugin.config")
    dp_config.AGENT_RUNTIME_STORAGE_ROOT = tmp_path / "storage"
    sys.modules["dojo_plugin.config"] = dp_config

    dp_models = types.ModuleType("dojo_plugin.models")
    dp_models.DojoAdmins = FakeDojoAdmins
    dp_models.DojoChallenges = FakeDojoChallenges
    dp_models.DojoModules = FakeDojoModules
    dp_models.DojoUsers = FakeDojoUsers
    dp_models.Dojos = FakeDojos
    dp_models.LearningAppeals = FakeLearningAppeals
    dp_models.LearningAttempts = FakeLearningAttempts
    dp_models.LearningAuditEvents = FakeLearningAuditEvents
    dp_models.TeachingArtifactRevisions = FakeTeachingArtifactRevisions
    dp_models.TeachingArtifacts = FakeTeachingArtifacts
    dp_models.TeachingMaterials = FakeTeachingMaterials
    sys.modules["dojo_plugin.models"] = dp_models

    dp_product = types.ModuleType("dojo_plugin.product")
    dp_preview = types.ModuleType("dojo_plugin.product.preview_guard")
    dp_preview.is_preview_student_active = lambda: state["preview_student"]
    sys.modules["dojo_plugin.product"] = dp_product
    sys.modules["dojo_plugin.product.preview_guard"] = dp_preview

    dp_agent = types.ModuleType("dojo_plugin.agent_runtime")
    dp_agent_jobs = types.ModuleType("dojo_plugin.agent_runtime.jobs")
    dp_agent_jobs.enqueue_job = lambda *a, **k: types.SimpleNamespace(id="job_1")
    dp_agent_jobs.publish_pending_outbox = lambda: None
    sys.modules["dojo_plugin.agent_runtime"] = dp_agent
    sys.modules["dojo_plugin.agent_runtime.jobs"] = dp_agent_jobs

    dp_api = types.ModuleType("dojo_plugin.api")
    dp_api.__path__ = [str(ROOT / "dojo_plugin" / "api")]
    dp_api_v1 = types.ModuleType("dojo_plugin.api.v1")
    dp_api_v1.__path__ = [str(ROOT / "dojo_plugin" / "api" / "v1")]
    dp_tr = types.ModuleType("dojo_plugin.api.v1.teaching_routes")
    dp_tr.__path__ = [str(ROOT / "dojo_plugin" / "api" / "v1" / "teaching_routes")]
    sys.modules["dojo_plugin.api"] = dp_api
    sys.modules["dojo_plugin.api.v1"] = dp_api_v1
    sys.modules["dojo_plugin.api.v1.teaching_routes"] = dp_tr

    teaching_ns = FakeNamespace("teaching", prefix="/pwncollege_api/v1/teaching")
    dp_tr_ns = types.ModuleType("dojo_plugin.api.v1.teaching_routes._namespace")
    dp_tr_ns.teaching_namespace = teaching_ns
    sys.modules["dojo_plugin.api.v1.teaching_routes._namespace"] = dp_tr_ns

    dp_tr_core = types.ModuleType("dojo_plugin.api.v1.teaching_routes.helpers_core")
    dp_tr_core._safe_material_filename = lambda name: pathlib.Path(name).name.replace(" ", "_")
    dp_tr_core._teacher_dojos = lambda user: (
        FakeDojos.query.all()
        if getattr(user, "type", None) == "admin"
        else FakeDojos.query.filter(
            FakeDojos.dojo_id.in_([r.dojo_id for r in FakeDojoAdmins.query.filter_by(user_id=user.id).all()])
        ).all()
    )
    sys.modules["dojo_plugin.api.v1.teaching_routes.helpers_core"] = dp_tr_core

    grading_models = importlib.import_module("dojo_plugin.grading.models")
    gradebook_mod = importlib.import_module("dojo_plugin.api.v1.teaching_routes.grading_gradebook")
    grading_api_mod = importlib.import_module("dojo_plugin.api.v1.grading")

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for ddl in (
            "CREATE TABLE IF NOT EXISTS submissions (id INTEGER PRIMARY KEY, user_id INTEGER, challenge_id INTEGER, type VARCHAR(32), date TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS learning_assessments (id VARCHAR(48) PRIMARY KEY, attempt_id VARCHAR(48), revision INTEGER, total_score REAL, source VARCHAR(32), status VARCHAR(24), created TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS learning_evidence_events (id INTEGER PRIMARY KEY, attempt_id VARCHAR(48))",
        ):
            conn.execute(text(ddl))

    app = flask.Flask(__name__)

    def _mount(ns, prefix: str):
        for idx, (rule, cls) in enumerate(ns.routes):
            full_rule = prefix + rule
            methods = [m.upper() for m in ("get", "post", "patch", "put", "delete") if hasattr(cls, m)]

            def _make_view(resource_cls):
                def _view(**kwargs):
                    inst = resource_cls()
                    handler = getattr(inst, flask.request.method.lower())
                    res = handler(**kwargs)
                    if isinstance(res, flask.Response):
                        return res
                    if isinstance(res, tuple):
                        body, status = res[0], res[1]
                        return flask.jsonify(body), status
                    return flask.jsonify(res)
                return _view

            app.add_url_rule(full_rule, endpoint=f"{ns.name}_{idx}_{cls.__name__}", view_func=_make_view(cls), methods=methods)

    _mount(teaching_ns, "/pwncollege_api/v1/teaching")
    _mount(grading_api_mod.grading_namespace, "/pwncollege_api/v1/grading")

    try:
        yield types.SimpleNamespace(
            app=app,
            client=app.test_client(),
            session=session_factory,
            engine=engine,
            state=state,
            models=types.SimpleNamespace(
                Users=FakeUser,
                Dojos=FakeDojos,
                DojoUsers=FakeDojoUsers,
                DojoAdmins=FakeDojoAdmins,
                DojoModules=FakeDojoModules,
                DojoChallenges=FakeDojoChallenges,
                TeachingMaterials=FakeTeachingMaterials,
                TeachingArtifacts=FakeTeachingArtifacts,
                TeachingArtifactRevisions=FakeTeachingArtifactRevisions,
                LearningAttempts=FakeLearningAttempts,
                CourseRosterStudents=grading_models.CourseRosterStudents,
                CourseGradeColumns=grading_models.CourseGradeColumns,
                CourseGradeEntries=grading_models.CourseGradeEntries,
                GradingGradebookTemplates=grading_models.GradingGradebookTemplates,
                GradingBatchImports=grading_models.GradingBatchImports,
                GradingBatchItems=grading_models.GradingBatchItems,
            ),
            grading_models=grading_models,
            gradebook_mod=gradebook_mod,
            grading_api_mod=grading_api_mod,
        )
    finally:
        session_factory.remove()
        engine.dispose()
        sys.modules.clear()
        sys.modules.update(saved_modules)


def test_migration_0022_sqlite_and_postgres_ddl_additive_guards():
    db_mig = _load_db_migrations()
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        for ddl in (
            "CREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(64), email VARCHAR(128))",
            "CREATE TABLE dojos (dojo_id INTEGER PRIMARY KEY, id VARCHAR(32))",
            "CREATE TABLE dojo_users (dojo_id INTEGER, user_id INTEGER, type VARCHAR(32))",
            "CREATE TABLE dojo_challenges (dojo_id INTEGER, challenge_id INTEGER, id VARCHAR(64))",
            "CREATE TABLE teaching_materials (id VARCHAR(48) PRIMARY KEY, dojo_id INTEGER)",
            "CREATE TABLE submissions (id INTEGER PRIMARY KEY, user_id INTEGER, challenge_id INTEGER, type VARCHAR(32), date TIMESTAMP)",
        ):
            conn.execute(text(ddl))

    from sqlalchemy.orm import Session

    with Session(engine) as session:
        applied = db_mig.run_additive_migrations(session, include_postgres_fk=False)
        session.commit()
        assert "0022_course_gradebook_ledger" in applied
        assert db_mig.run_additive_migrations(session, include_postgres_fk=False) == []

    tables = set(inspect(engine).get_table_names())
    assert {"course_roster_students", "course_grade_columns", "course_grade_entries"} <= tables

    col_meta = {c["name"]: c for c in inspect(engine).get_columns("course_grade_columns")}
    assert "published_to_students" in col_meta
    assert "published_at" in col_meta
    assert col_meta["published_to_students"]["nullable"] is False

    mig_0022 = next(m for m in db_mig.ADDITIVE_MIGRATIONS if m.version == "0022_course_gradebook_ledger")
    pg_stmts = mig_0022.statements_fn(None, None, "postgresql")
    assert any("JSONB" in s and "course_roster_students" in s for s in pg_stmts)
    assert any("published_to_students BOOLEAN NOT NULL DEFAULT FALSE" in s for s in pg_stmts)
    for stmt in pg_stmts:
        db_mig.assert_additive_sql(stmt)


def test_gradebook_ledger_end_to_end_routes_isolation_and_exports(tmp_path):
    with _flask_ledger_harness(tmp_path) as h:
        M = h.models
        s = h.session

        teacher = M.Users(id=10, name="teacher1", email="t@example.edu", type="user")
        stu_a = M.Users(id=101, name="2024211801", email="2024211801@example.edu", type="user")
        stu_b = M.Users(id=102, name="2024211802", email="2024211802@example.edu", type="user")
        stu_c = M.Users(id=103, name="2024211803", email="2024211803@example.edu", type="user")
        dojo = M.Dojos(dojo_id=3839952, id="software-security", name="软件安全", official=False)
        s.add_all([teacher, stu_a, stu_b, stu_c, dojo])
        s.add(M.DojoAdmins(dojo_id=3839952, user_id=10))
        s.add_all([
            M.DojoUsers(dojo_id=3839952, user_id=101, type="member"),
            M.DojoUsers(dojo_id=3839952, user_id=102, type="member"),
            M.DojoUsers(dojo_id=3839952, user_id=103, type="student"),
            M.DojoModules(dojo_id=3839952, module_index=0, id="lab1", name="实验一"),
            M.DojoChallenges(dojo_id=3839952, module_index=0, challenge_index=0, challenge_id=1459, id="ollydbg-auth", name="OllyDbg 逆向"),
            M.DojoChallenges(dojo_id=3839952, module_index=0, challenge_index=1, challenge_id=1507, id="stack-ret", name="栈溢出返回"),
        ])
        s.execute(text("INSERT INTO submissions (id, user_id, challenge_id, type, date) VALUES (1, 101, 1459, 'correct', '2026-10-10 12:00:00')"))
        s.execute(text("INSERT INTO submissions (id, user_id, challenge_id, type, date) VALUES (2, 101, 1507, 'correct', '2026-10-12 12:00:00')"))
        s.execute(text("INSERT INTO submissions (id, user_id, challenge_id, type, date) VALUES (3, 102, 1459, 'incorrect', '2026-10-11 10:00:00')"))
        s.add(M.LearningAttempts(id="att_1", user_id=101, challenge_id=1459, status="COMPLETED", total_score=100))
        s.execute(text("INSERT INTO learning_assessments (id, attempt_id, revision, total_score, source, status, created) VALUES ('ass_1', 'att_1', 1, 98.0, 'CODING_RUBRIC', 'GRADED', '2026-10-10 12:05:00')"))
        s.commit()

        qdb_bytes = _build_synthetic_qdb_html([
            (1, "2024211801", "张三"),
            (2, "2024211802", "李四"),
            (3, "2024211803", "王五"),
        ])

        h.state["user"] = teacher
        h.state["preview_student"] = True
        assert h.client.get("/pwncollege_api/v1/teaching/gradebook/courses").status_code == 403
        assert h.client.get("/pwncollege_api/v1/teaching/gradebook?dojo=3839952").status_code == 403
        h.state["preview_student"] = False
        assert h.client.get("/pwncollege_api/v1/teaching/gradebook?dojo=3839952&preview=student").status_code == 403

        resp_import = h.client.post(
            "/pwncollege_api/v1/teaching/gradebook/import-roster",
            data={"dojo": "3839952", "file": (io.BytesIO(qdb_bytes), "qdb.xls")},
            content_type="multipart/form-data",
        )
        assert resp_import.status_code == 200
        imp_json = resp_import.get_json()
        assert imp_json["studentCount"] == 3
        assert imp_json["matchedPlatformCount"] == 3
        assert imp_json["format"] == "excel_html"

        sheet_content = {
            "schemaVersion": "grade-sheet.v1",
            "title": "软件安全批改成绩单",
            "dojoId": 3839952,
            "savedToGradebook": False,
            "columns": [
                {"key": "lab1:base", "groupKey": "lab1", "groupTitle": "第一次实验", "title": "基础题", "minScore": 70, "maxScore": 100, "weight": 0.6, "linkedChallengeId": 1459, "qdbColIndex": 3},
                {"key": "lab1:thinking", "groupKey": "lab1", "groupTitle": "第一次实验", "title": "思考题", "minScore": 0, "maxScore": 100, "weight": 0.4, "linkedChallengeId": 1459, "qdbColIndex": 4},
                {"key": "midterm", "groupKey": "midterm", "groupTitle": "期中报告", "title": "总分", "minScore": 0, "maxScore": 100, "weight": 1.0, "qdbColIndex": 5},
            ],
            "rows": [
                {
                    "studentNumber": "2024211801",
                    "studentName": "张三",
                    "rosterStatus": "IN_ROSTER",
                    "scores": {"lab1:base": 94, "lab1:thinking": 100, "midterm": 92},
                    "statuses": {"lab1:base": "DRAFT", "lab1:thinking": "DRAFT", "midterm": "DRAFT"},
                    "attention": {"flag": "", "note": ""},
                    "comment": "实验步骤完整，平台已通关。",
                    "files": [{"name": "2024211801-张三-实验1.docx", "words": 3200, "images": 8, "excerpt": "OllyDbg 单步调试成功"}],
                },
                {
                    "studentNumber": "2024211802",
                    "studentName": "李四",
                    "rosterStatus": "IN_ROSTER",
                    "scores": {"lab1:base": 85, "lab1:thinking": 55, "midterm": None},
                    "statuses": {"lab1:base": "DRAFT", "lab1:thinking": "DRAFT", "midterm": "MISSING"},
                    "attention": {"flag": "PLATFORM_MISMATCH", "note": "报告提及已完成实验，但平台暂无本题通关记录，请复核"},
                    "comment": "基础报告较完整，但平台无通关记录。",
                    "files": [{"name": "2024211802-李四-实验1.docx", "words": 1500, "images": 3, "excerpt": "声称拿到 flag"}],
                },
                {
                    "studentNumber": "2024219999",
                    "studentName": "册外生",
                    "rosterStatus": "ROSTER_UNMATCHED_ORPHAN",
                    "scores": {"lab1:base": 88, "lab1:thinking": 70, "midterm": None},
                    "statuses": {"lab1:base": "DRAFT", "lab1:thinking": "DRAFT", "midterm": "MISSING"},
                    "attention": {"flag": "ORPHAN", "note": "册外提交，请核实补录"},
                    "comment": "补交作业。",
                    "files": [],
                },
            ],
        }
        art = M.TeachingArtifacts(id="art_gs1", owner_id=10, dojo_id=3839952, artifact_type="grade-sheet", title="软件安全批改成绩单", current_revision=1)
        rev = M.TeachingArtifactRevisions(id="rev_gs1", artifact_id="art_gs1", revision=1, content=sheet_content, content_hash="abc")
        s.add_all([art, rev])
        s.commit()

        resp_commit = h.client.post(
            "/pwncollege_api/v1/teaching/gradebook/commit-artifact",
            json={"artifactId": "art_gs1", "revision": 1},
        )
        assert resp_commit.status_code == 200
        cj = resp_commit.get_json()
        assert cj["savedToGradebook"] is True
        assert cj["columnsUpserted"] == 3
        assert cj["publishedColumnCount"] == 0
        s.expire_all()
        assert M.TeachingArtifactRevisions.query.filter_by(id="rev_gs1").first().content["savedToGradebook"] is True

        resp_gb = h.client.get("/pwncollege_api/v1/teaching/gradebook?dojo=3839952")
        assert resp_gb.status_code == 200
        gb = resp_gb.get_json()
        assert len(gb["columns"]) == 3
        assert len(gb["columnGroups"]) == 2
        assert all(c["publishedToStudents"] is False for c in gb["columns"])
        by_sid = {row["studentNumber"]: row for row in gb["students"]}
        assert by_sid["2024211801"]["platformProgress"]["solved"] == 2
        assert by_sid["2024211801"]["platformProgress"]["total"] == 2
        assert by_sid["2024219999"]["isOrphan"] is True

        col_lab1_think = next(c for c in gb["columns"] if c["columnKey"] == "lab1:thinking")
        resp_patch = h.client.patch(
            "/pwncollege_api/v1/teaching/gradebook/entries",
            json={
                "dojo": "3839952",
                "updates": [
                    {"columnId": col_lab1_think["id"], "studentNumber": "2024211802", "score": 60, "comment": "已核实，补交平台通关验证"},
                ],
            },
        )
        assert resp_patch.status_code == 200
        pj = resp_patch.get_json()
        assert pj["updatedCount"] == 1
        assert pj["entries"][0]["score"] == 60.0
        assert pj["entries"][0]["status"] == "CONFIRMED"
        assert pj["entries"][0]["updatedBy"] == 10

        resp_detail = h.client.get("/pwncollege_api/v1/teaching/gradebook/students/2024211801?dojo=3839952")
        assert resp_detail.status_code == 200
        dj = resp_detail.get_json()
        assert dj["student"]["studentName"] == "张三"
        assert len(dj["assignments"]) == 2
        assert dj["assignments"][0]["columns"][0]["submissionFiles"][0]["excerpt"] == "OllyDbg 单步调试成功"
        assert len(dj["platformChallenges"]) == 2
        assert dj["platformChallenges"][0]["solved"] is True
        assert dj["platformChallenges"][0]["assessments"][0]["totalScore"] == 98.0

        h.state["user"] = stu_a
        resp_my_empty = h.client.get(f"/pwncollege_api/v1/grading/courses/{dojo.reference_id}/my-grades")
        assert resp_my_empty.status_code == 200
        my_empty = resp_my_empty.get_json()
        assert my_empty["columns"] == []
        assert my_empty["entries"] == []

        h.state["user"] = teacher
        resp_pub = h.client.post(
            "/pwncollege_api/v1/teaching/gradebook/publish",
            json={"dojo": "3839952", "groupKeys": ["lab1"], "published": True},
        )
        assert resp_pub.status_code == 200
        assert resp_pub.get_json()["updatedCount"] == 2

        resp_recommit = h.client.post(
            "/pwncollege_api/v1/teaching/gradebook/commit-artifact",
            json={"artifactId": "art_gs1", "revision": 1},
        )
        assert resp_recommit.status_code == 200
        assert resp_recommit.get_json()["publishedColumnCount"] == 2

        h.state["user"] = stu_a
        resp_my_a = h.client.get(f"/pwncollege_api/v1/grading/courses/{dojo.reference_id}/my-grades")
        my_a = resp_my_a.get_json()
        assert [c["columnKey"] for c in my_a["columns"]] == ["lab1:base", "lab1:thinking"]
        assert "midterm" not in json.dumps(my_a, ensure_ascii=False)
        assert "2024211802" not in json.dumps(my_a, ensure_ascii=False)
        assert "李四" not in json.dumps(my_a, ensure_ascii=False)
        assert "attentionFlag" not in json.dumps(my_a, ensure_ascii=False)
        assert my_a["entries"][0]["score"] == 94.0
        assert my_a["entries"][1]["score"] == 100.0
        assert my_a["averageScore"] == 97.0

        h.state["user"] = stu_b
        resp_my_b = h.client.get("/pwncollege_api/v1/grading/courses/3839952/my-grades")
        my_b = resp_my_b.get_json()
        assert my_b["student"]["studentNumber"] == "2024211802"
        assert "attentionNote" not in json.dumps(my_b, ensure_ascii=False)
        assert "张三" not in json.dumps(my_b, ensure_ascii=False)

        h.state["user"] = teacher
        resp_unpub = h.client.post(
            "/pwncollege_api/v1/teaching/gradebook/publish",
            json={"dojo": "3839952", "all": True, "published": False},
        )
        assert resp_unpub.status_code == 200
        h.state["user"] = stu_a
        assert h.client.get("/pwncollege_api/v1/grading/courses/3839952/my-grades").get_json()["columns"] == []

        h.state["user"] = teacher
        resp_courses = h.client.get("/pwncollege_api/v1/teaching/gradebook/courses")
        assert resp_courses.status_code == 200
        courses = resp_courses.get_json()["courses"]
        assert len(courses) == 1
        assert courses[0]["columnCount"] == 3
        assert courses[0]["publishedColumnCount"] == 0
        assert courses[0]["hasTemplate"] is True

        resp_xls = h.client.get("/pwncollege_api/v1/teaching/gradebook/export?dojo=3839952&format=xls&fillSummary=1")
        assert resp_xls.status_code == 200
        xls_html = resp_xls.data.decode("utf-8")
        assert "@page" in xls_html
        assert xls_html.count("实1基") == 2
        assert xls_html.count("实1思") == 2
        assert "<td>94</td>" in xls_html
        assert "<td>100</td>" in xls_html

        resp_xlsx = h.client.get("/pwncollege_api/v1/teaching/gradebook/export?dojo=3839952&format=xlsx")
        assert resp_xlsx.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp_xlsx.data)) as zf:
            wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
            assert "成绩总表" in wb_xml
            assert "各次作业分项与评语明细" in wb_xml
            assert "册外与需关注记录" in wb_xml

        resp_csv = h.client.get("/pwncollege_api/v1/teaching/gradebook/export?dojo=3839952&format=csv&artifactId=art_gs1")
        assert resp_csv.status_code == 200
        assert resp_csv.data.startswith(b"\xef\xbb\xbf")
        csv_text = resp_csv.data.decode("utf-8-sig")
        assert "第一次实验-基础题" in csv_text
        assert "期中报告" in csv_text


def test_staged_uploads_fast_scan_classification_and_zip_slip_guard(tmp_path):
    with _flask_ledger_harness(tmp_path) as h:
        M = h.models
        s = h.session
        teacher = M.Users(id=20, name="teacher2", email="t2@example.edu", type="user")
        dojo = M.Dojos(dojo_id=3839952, id="software-security", name="软件安全")
        s.add_all([teacher, dojo, M.DojoAdmins(dojo_id=3839952, user_id=20)])
        s.commit()

        h.state["user"] = teacher
        submissions_zip = _build_zip_bytes([
            ("__MACOSX/._junk", b"junk", None),
            ("2024211801-张三/实验一报告.docx", b"fake-docx", {"gbk": True}),
            ("2024211802-李四/实验一报告.docx", b"fake-docx", {"gbk": True}),
            ("2024211803-王五/code.c", b"int main(){}", {"gbk": True}),
        ])
        resp_sub = h.client.post(
            "/pwncollege_api/v1/teaching/grading/uploads/stage",
            data={"dojoId": "3839952", "file": (io.BytesIO(submissions_zip), "第一次实验作业-20261213.zip")},
            content_type="multipart/form-data",
        )
        assert resp_sub.status_code == 200
        sj = resp_sub.get_json()
        assert sj["kind"] == "student_submissions_archive"
        assert sj["unitCount"] == 3
        assert sj["studentCount"] == 3
        assert sj["inferredAssignmentKey"] == "lab1"
        assert len(sj["rosterPreview"]) == 3
        mat = M.TeachingMaterials.query.filter_by(id=sj["materialId"]).first()
        assert mat.metadata_json["gradingUploadKind"] == "student_submissions_archive"
        assert pathlib.Path(mat.metadata_json["stagedPath"]).is_file()

        ctf_zip = _build_zip_bytes([
            ("pwn-lab/Dockerfile", b"FROM ubuntu:22.04\n", None),
            ("pwn-lab/Makefile", b"all:\n\tgcc main.c\n", None),
            ("pwn-lab/challenge.yml", b"name: demo\n", None),
            ("pwn-lab/main.c", b"int main(){return 0;}\n", None),
        ])
        resp_ctf = h.client.post(
            "/pwncollege_api/v1/teaching/grading/uploads/stage",
            data={"dojoId": "3839952", "file": (io.BytesIO(ctf_zip), "bof_challenge.zip")},
            content_type="multipart/form-data",
        )
        assert resp_ctf.status_code == 200
        assert resp_ctf.get_json()["kind"] == "ctf_package"

        qdb_bytes = _build_synthetic_qdb_html([(1, "2024211801", "张三"), (2, "2024211802", "李四")])
        resp_gb = h.client.post(
            "/pwncollege_api/v1/teaching/grading/uploads/stage",
            data={"dojoId": "3839952", "file": (io.BytesIO(qdb_bytes), "qdb.xls")},
            content_type="multipart/form-data",
        )
        assert resp_gb.status_code == 200
        gbj = resp_gb.get_json()
        assert gbj["kind"] == "gradebook_sheet"
        assert gbj["studentCount"] == 2

        zip_slip = _build_zip_bytes([("../../etc/passwd", b"root:x:0:0", None)])
        resp_slip = h.client.post(
            "/pwncollege_api/v1/teaching/grading/uploads/stage",
            data={"file": (io.BytesIO(zip_slip), "evil.zip")},
            content_type="multipart/form-data",
        )
        assert resp_slip.status_code == 400
        assert resp_slip.get_json()["errorCode"] == "ARCHIVE_ZIP_SLIP"

        symlink_zip = _build_zip_bytes([("2024211801-张三/link", b"/etc/passwd", {"external_attr": 0o120777 << 16})])
        resp_sym = h.client.post(
            "/pwncollege_api/v1/teaching/grading/uploads/stage",
            data={"file": (io.BytesIO(symlink_zip), "symlink.zip")},
            content_type="multipart/form-data",
        )
        assert resp_sym.status_code == 400
        assert resp_sym.get_json()["errorCode"] == "ARCHIVE_SYMLINK_FORBIDDEN"

        h.state["preview_student"] = True
        resp_forbidden = h.client.post(
            "/pwncollege_api/v1/teaching/grading/uploads/stage",
            data={"file": (io.BytesIO(qdb_bytes), "qdb.xls")},
            content_type="multipart/form-data",
        )
        assert resp_forbidden.status_code == 403


def test_backfill_legacy_batch_to_ledger_and_xlsx_roster_roundtrip(tmp_path):
    _ensure_grading_pkg()
    from dojo_plugin.grading.gradebook_roundtrip import export_ledger_xlsx, parse_gradebook

    xlsx_bytes = export_ledger_xlsx(
        [{"id": "c1", "columnKey": "hw1", "groupKey": "hw1", "groupTitle": "作业一", "title": "总分"}],
        [
            {"seqNo": 1, "studentNumber": "2024211801", "studentName": "张三", "scores": {"c1": 95}},
            {"seqNo": 2, "studentNumber": "2024211802", "studentName": "李四", "scores": {"c1": 88}},
        ],
    )
    parsed_xlsx = parse_gradebook(xlsx_bytes, "roster.xlsx")
    assert parsed_xlsx["format"] == "xlsx"
    assert parsed_xlsx["studentCount"] == 2
    assert parsed_xlsx["students"][0]["studentId"] == "2024211801"
    assert parsed_xlsx["students"][0]["name"] == "张三"

    with _flask_ledger_harness(tmp_path) as h:
        M = h.models
        s = h.session
        s.add_all([
            M.Users(id=101, name="2024211801", email="2024211801@example.edu"),
            M.Dojos(dojo_id=3839952, id="software-security", name="软件安全"),
            M.DojoUsers(dojo_id=3839952, user_id=101, type="member"),
        ])
        qdb_bytes = _build_synthetic_qdb_html([
            (1, "2024211801", "张三"),
            (2, "2024211802", "李四"),
        ])
        tpl = M.GradingGradebookTemplates(
            id="gbk_legacy",
            dojo_id=3839952,
            filename="qdb.xls",
            file_format="excel_html",
            raw_sha256="deadbeef",
            raw_content_b64=base64.b64encode(qdb_bytes).decode("ascii"),
            roster_json=[
                {"seq": 1, "studentId": "2024211801", "name": "张三"},
                {"seq": 2, "studentId": "2024211802", "name": "李四"},
            ],
            column_mapping_json={},
        )
        batch = M.GradingBatchImports(
            id="gbatch_lab1",
            dojo_id=3839952,
            assignment_key="lab1",
            challenge_id=1459,
            archive_filename="lab1.zip",
            archive_sha256="cafebabe",
            status="COMPLETED",
        )
        s.add_all([tpl, batch])
        s.add_all([
            M.GradingBatchItems(
                batch_id="gbatch_lab1",
                student_id_str="2024211801",
                student_name="张三",
                matched_user_id=101,
                roster_status="IN_ROSTER",
                preflight_flag="OK",
                extracted_manifest_json={"fileCount": 2, "wordCount": 3100, "totalImagesCount": 7, "filenames": ["report.docx", "poc.py"]},
                platform_evidence_json={"platformSolved": True, "correctSubmissions": 1},
                base_score=95.0,
                base_status="GRADED",
                thinking_score=100.0,
                thinking_status="GRADED",
                ai_summary="步骤清晰，平台已验证通过。",
            ),
            M.GradingBatchItems(
                batch_id="gbatch_lab1",
                student_id_str="2024211802",
                student_name="李四",
                roster_status="IN_ROSTER_ABSENT",
                preflight_flag="ABSENT",
                extracted_manifest_json={"fileCount": 0},
                platform_evidence_json={"platformSolved": False},
                base_score=0.0,
                base_status="ABSENT",
                thinking_score=0.0,
                thinking_status="ABSENT",
                ai_summary="离线包缺交",
            ),
            M.GradingBatchItems(
                batch_id="gbatch_lab1",
                student_id_str="2024219000",
                student_name="王册外",
                roster_status="ROSTER_UNMATCHED_ORPHAN",
                preflight_flag="PLATFORM_CLAIM_MISMATCH",
                extracted_manifest_json={"fileCount": 1, "wordCount": 1200, "totalImagesCount": 2},
                platform_evidence_json={"platformSolved": False},
                base_score=84.0,
                base_status="TEACHER_OVERRIDDEN",
                thinking_score=50.0,
                thinking_status="GRADED",
                ai_summary="报告声称通过但平台无记录",
            ),
        ])
        s.commit()

        res1 = h.grading_models.backfill_legacy_batch_to_ledger(s, 3839952, updated_by=10)
        s.commit()
        assert res1["batchesProcessed"] == 1
        assert res1["columnsUpserted"] == 2
        assert res1["entriesUpserted"] == 6

        res2 = h.grading_models.backfill_legacy_batch_to_ledger(s, 3839952, updated_by=10)
        s.commit()
        assert res2["entriesUpserted"] == 6
        assert M.CourseGradeColumns.query.filter_by(dojo_id=3839952).count() == 2
        assert M.CourseGradeEntries.query.filter_by(dojo_id=3839952).count() == 6
        assert M.CourseRosterStudents.query.filter_by(dojo_id=3839952).count() == 3

        ledger = h.grading_models.fetch_course_gradebook(s, 3839952)
        assert all(c["publishedToStudents"] is False for c in ledger["columns"])
        assert [c["qdbColIndex"] for c in ledger["columns"]] == [3, 4]
        by_sid = {row["studentNumber"]: row for row in ledger["students"]}
        col_base_id = ledger["columns"][0]["id"]
        assert by_sid["2024211801"]["scores"][col_base_id] == 95.0
        assert by_sid["2024211802"]["entries"][col_base_id]["status"] == "MISSING"
        assert by_sid["2024211802"]["scores"][col_base_id] is None
        assert by_sid["2024219000"]["isOrphan"] is True
        assert by_sid["2024219000"]["entries"][col_base_id]["status"] == "CONFIRMED"
        assert "平台暂无本题通关记录" in by_sid["2024219000"]["entries"][col_base_id]["attentionNote"]


def test_cross_course_export_idor_and_email_prefix_collision_blocked(tmp_path):
    with _flask_ledger_harness(tmp_path) as h:
        M = h.models
        s = h.session

        t1 = M.Users(id=10, name="teacher1", email="t1@example.edu", type="user")
        t2 = M.Users(id=20, name="teacher2", email="t2@example.edu", type="user")
        victim = M.Users(id=101, name="2024211801", email="2024211801@example.edu", type="user")
        attacker = M.Users(id=999, name="attacker", email="2024211801@other.example", type="user")
        unlinked_stu = M.Users(id=102, name="2024211802", email="2024211802@example.edu", type="user")
        course_a = M.Dojos(dojo_id=3839952, id="course-a", name="课程A")
        course_b = M.Dojos(dojo_id=9999999, id="course-b", name="课程B")
        s.add_all([t1, t2, victim, attacker, unlinked_stu, course_a, course_b])
        s.add_all([
            M.DojoAdmins(dojo_id=3839952, user_id=10),
            M.DojoAdmins(dojo_id=9999999, user_id=20),
            M.DojoUsers(dojo_id=3839952, user_id=101, type="member"),
        ])

        qdb_b = _build_synthetic_qdb_html([(1, "2024999999", "机密学生")])
        tpl_b = M.GradingGradebookTemplates(
            id="gbk_course_b",
            dojo_id=9999999,
            filename="qdb_b.xls",
            file_format="excel_html",
            raw_sha256="b" * 64,
            raw_content_b64=base64.b64encode(qdb_b).decode("ascii"),
            roster_json=[{"seq": 1, "studentId": "2024999999", "name": "机密学生"}],
            column_mapping_json={},
        )
        art_t1 = M.TeachingArtifacts(id="art_t1", owner_id=10, dojo_id=3839952, artifact_type="grade-sheet", title="T1成绩单", current_revision=1)
        rev_t1 = M.TeachingArtifactRevisions(
            id="rev_t1",
            artifact_id="art_t1",
            revision=1,
            content={"columns": [{"key": "lab1:base", "title": "基础题"}], "rows": []},
            content_hash="h1",
        )
        art_t1_evil_gb = M.TeachingArtifacts(id="art_t1_gb", owner_id=10, dojo_id=None, artifact_type="grade-sheet", title="T1无课成绩单", current_revision=1)
        rev_t1_evil_gb = M.TeachingArtifactRevisions(
            id="rev_t1_gb",
            artifact_id="art_t1_gb",
            revision=1,
            content={"gradebookId": "gbk_course_b", "columns": [{"key": "lab1:base", "title": "基础题"}], "rows": []},
            content_hash="h2",
        )
        s.add_all([tpl_b, art_t1, rev_t1, art_t1_evil_gb, rev_t1_evil_gb])

        col_pub = M.CourseGradeColumns(
            id="gcol_pub1",
            dojo_id=3839952,
            group_key="lab1",
            group_title="第一次实验",
            column_key="lab1:base",
            title="基础题",
            published_to_students=True,
        )
        s.add(col_pub)
        s.add_all([
            M.CourseRosterStudents(dojo_id=3839952, seq_no=1, student_number="2024211801", student_name="受害者张三", matched_user_id=101, roster_source="GRADEBOOK_IMPORT"),
            M.CourseRosterStudents(dojo_id=3839952, seq_no=2, student_number="2024211802", student_name="未绑定李四", matched_user_id=None, roster_source="GRADEBOOK_IMPORT"),
            M.CourseGradeEntries(id="gent_v", dojo_id=3839952, column_id="gcol_pub1", student_number="2024211801", student_name="受害者张三", user_id=101, score=94.0, status="CONFIRMED", comment="仅受害者可见评语"),
            M.CourseGradeEntries(id="gent_u", dojo_id=3839952, column_id="gcol_pub1", student_number="2024211802", student_name="未绑定李四", user_id=None, score=88.0, status="CONFIRMED", comment="未绑定账号本人可见"),
        ])
        s.commit()

        h.state["user"] = t1
        resp_idor_dojo = h.client.get("/pwncollege_api/v1/teaching/gradebook/export?artifactId=art_t1&dojo=9999999&format=xls")
        assert resp_idor_dojo.status_code == 403
        assert "机密学生" not in resp_idor_dojo.data.decode("utf-8", errors="ignore")

        resp_idor_tpl = h.client.get("/pwncollege_api/v1/teaching/gradebook/export?artifactId=art_t1_gb&format=xls")
        assert resp_idor_tpl.status_code == 403
        assert "机密学生" not in resp_idor_tpl.data.decode("utf-8", errors="ignore")

        resp_missing_dojo = h.client.get("/pwncollege_api/v1/teaching/gradebook/export?artifactId=art_t1&dojo=nonexistent-course&format=xls")
        assert resp_missing_dojo.status_code == 404

        h.state["user"] = attacker
        resp_att = h.client.get("/pwncollege_api/v1/grading/courses/3839952/my-grades")
        assert resp_att.status_code == 200
        att_json = resp_att.get_json()
        assert att_json["student"]["studentName"] != "受害者张三"
        assert att_json["entries"][0]["score"] is None
        assert att_json["entries"][0]["status"] == "MISSING"
        assert "仅受害者可见评语" not in json.dumps(att_json, ensure_ascii=False)
        assert "受害者张三" not in json.dumps(att_json, ensure_ascii=False)

        h.state["user"] = victim
        resp_vic = h.client.get("/pwncollege_api/v1/grading/courses/3839952/my-grades")
        assert resp_vic.status_code == 200
        vic_json = resp_vic.get_json()
        assert vic_json["entries"][0]["score"] == 94.0
        assert vic_json["entries"][0]["comment"] == "仅受害者可见评语"

        h.state["user"] = unlinked_stu
        resp_unl = h.client.get("/pwncollege_api/v1/grading/courses/3839952/my-grades")
        assert resp_unl.status_code == 200
        unl_json = resp_unl.get_json()
        assert unl_json["student"]["studentName"] == "未绑定李四"
        assert unl_json["entries"][0]["score"] == 88.0
        assert unl_json["entries"][0]["comment"] == "未绑定账号本人可见"
