from __future__ import annotations

import ast
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
from types import ModuleType, SimpleNamespace

from flask import Flask
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, relationship, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool


ROOT = Path(__file__).resolve().parents[1]
_FIXTURE_COUNTER = 0


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _build_sqlite_orm_fixture():
    global _FIXTURE_COUNTER
    _FIXTURE_COUNTER += 1
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base = declarative_base()
    session_factory = sessionmaker(bind=engine)
    scoped = scoped_session(session_factory)
    Base.query = scoped.query_property()

    _engine = engine

    class _FakeDB:
        Model = Base
        Column = staticmethod(sa.Column)
        Integer = sa.Integer
        BigInteger = sa.BigInteger
        String = sa.String
        Text = sa.Text
        Boolean = sa.Boolean
        DateTime = sa.DateTime
        Float = sa.Float
        JSON = sa.JSON
        ForeignKey = staticmethod(sa.ForeignKey)
        UniqueConstraint = staticmethod(sa.UniqueConstraint)
        Index = staticmethod(sa.Index)
        relationship = staticmethod(relationship)
        text = staticmethod(sa.text)
        session = scoped
        engine = _engine

    class Users(Base):
        __tablename__ = "users"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        name = sa.Column(sa.String(128), nullable=False)
        type = sa.Column(sa.String(32), default="user")
        banned = sa.Column(sa.Boolean, default=False)

    class Dojos(Base):
        __tablename__ = "dojos"
        dojo_id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        id = sa.Column(sa.String(64), nullable=False)
        name = sa.Column(sa.String(128))
        official = sa.Column(sa.Boolean, default=False)

    class DojoAdmins(Base):
        __tablename__ = "dojo_admins"
        dojo_id = sa.Column(sa.Integer, sa.ForeignKey("dojos.dojo_id"), primary_key=True)
        user_id = sa.Column(sa.Integer, sa.ForeignKey("users.id"), primary_key=True)

    class Challenges(Base):
        __tablename__ = "challenges"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)

    class LearningAuthoringJobs(Base):
        __tablename__ = "learning_authoring_jobs"
        id = sa.Column(sa.String(48), primary_key=True)

    class LearningDrafts(Base):
        __tablename__ = "learning_drafts"
        id = sa.Column(sa.String(48), primary_key=True)

    ctfd_pkg = ModuleType("CTFd")
    ctfd_models = ModuleType("CTFd.models")
    ctfd_models.db = _FakeDB()
    ctfd_models.Users = Users
    ctfd_models.Challenges = Challenges

    saved_ctfd = sys.modules.get("CTFd")
    saved_ctfd_models = sys.modules.get("CTFd.models")
    sys.modules["CTFd"] = ctfd_pkg
    sys.modules["CTFd.models"] = ctfd_models
    try:
        global_agent = _load_module(
            f"_test_global_agent_{_FIXTURE_COUNTER}",
            "dojo_plugin/models/global_agent.py",
        )
    finally:
        if saved_ctfd is None:
            sys.modules.pop("CTFd", None)
        else:
            sys.modules["CTFd"] = saved_ctfd
        if saved_ctfd_models is None:
            sys.modules.pop("CTFd.models", None)
        else:
            sys.modules["CTFd.models"] = saved_ctfd_models

    Base.metadata.create_all(engine)
    sa.orm.configure_mappers()
    return SimpleNamespace(
        engine=engine,
        Base=Base,
        db=ctfd_models.db,
        session=scoped,
        Users=Users,
        Dojos=Dojos,
        DojoAdmins=DojoAdmins,
        Challenges=Challenges,
        LearningAuthoringJobs=LearningAuthoringJobs,
        LearningDrafts=LearningDrafts,
        global_agent=global_agent,
    )


def _extract_model_inputs_helpers(db_obj, models_ns):
    path = ROOT / "dojo_plugin/agent_runtime/model_inputs.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    selected = [
        node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    ns = {
        "db": db_obj,
        "TeachingAgentEventOutbox": models_ns.TeachingAgentEventOutbox,
        "TeachingAgentThreads": models_ns.TeachingAgentThreads,
        "_copy": lambda value: json.loads(json.dumps(value, ensure_ascii=False)),
        "_digest": lambda value: hashlib.sha256(
            json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec"), ns)
    return ns


def _extract_session_events_helpers(db_obj, models_ns):
    path = ROOT / "dojo_plugin/agent_runtime/session_events.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    selected = [
        node
        for node in tree.body
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_CAPTURE_FUNCTIONS" for t in node.targets)
        )
        or (
            isinstance(node, ast.FunctionDef)
            and node.name
            in {
                "_snapshot_message_rows",
                "fold_session_message_events",
                "project_session_events",
                "session_history_complete",
                "session_history_origin",
                "session_history_replayable",
                "append_message_checkpoint",
                "replay_session_messages",
            }
        )
    ]
    ns = {
        "datetime": datetime,
        "hashlib": hashlib,
        "json": json,
        "SimpleNamespace": SimpleNamespace,
        "func": sa.func,
        "text": sa.text,
        "db": db_obj,
        "TeachingAgentEventOutbox": models_ns.TeachingAgentEventOutbox,
        "TeachingAgentMessages": models_ns.TeachingAgentMessages,
        "TeachingAgentSessionEvents": models_ns.TeachingAgentSessionEvents,
        "TeachingAgentThreads": models_ns.TeachingAgentThreads,
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec"), ns)
    return ns


def test_global_agent_models_create_all_on_sqlite_with_all_v4_columns_and_synonyms():
    fx = _build_sqlite_orm_fixture()
    ga = fx.global_agent
    insp = inspect(fx.engine)
    tables = set(insp.get_table_names())
    assert {
        "teaching_course_projects",
        "teaching_agent_threads",
        "teaching_agent_messages",
        "teaching_artifact_revisions",
        "user_account_preferences",
    } <= tables

    user = fx.Users(name="prof_zhang", type="admin")
    dojo = fx.Dojos(id="sec-101", name="软件安全")
    fx.session.add_all([user, dojo])
    fx.session.flush()

    project = ga.TeachingCourseProjects(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
        title="软件安全",
        custom_instructions="所有编程题强制使用 Makefile 检查入口",
        pinned_material_ids=["material_aaa"],
        icon_color="emerald",
    )
    fx.session.add(project)
    fx.session.flush()
    assert project.accent_color == "emerald"

    thread = ga.TeachingAgentThreads(
        user_id=user.id,
        dojo_id=dojo.dojo_id,
        project_id=project.id,
        title="safe-copy 设计",
    )
    fx.session.add(thread)
    fx.session.flush()

    m1 = ga.TeachingAgentMessages(
        thread_id=thread.id,
        user_id=user.id,
        role="user",
        content="设计 safe-copy 编程题",
        context_pills_json=[{"kind": "course", "id": str(dojo.dojo_id), "label": "软件安全"}],
    )
    fx.session.add(m1)
    fx.session.flush()
    assert m1.id >= 1
    assert m1.branch_index == 0
    assert m1.status == "COMPLETED"

    artifact = ga.TeachingArtifacts(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
        artifact_type="coding",
        title="safe-copy",
    )
    fx.session.add(artifact)
    fx.session.flush()

    rev = ga.TeachingArtifactRevisions(
        artifact_id=artifact.id,
        revision=1,
        source_message_id=m1.id,
        content={"files": {"safe_copy.c": "int main(){return 0;}"}},
        content_hash="a" * 64,
        diff_summary={"linesAdded": 10},
        lint_report_json={"status": "PASS"},
        sandbox_verify_report_json={"status": "PASS"},
        published_target={"dojoId": dojo.dojo_id, "moduleIndex": 0},
    )
    fx.session.add(rev)
    fx.session.flush()
    assert rev.revision_number == 1
    assert rev.content_payload == rev.content

    m2 = ga.TeachingAgentMessages(
        thread_id=thread.id,
        user_id=user.id,
        parent_message_id=m1.id,
        branch_index=0,
        role="assistant",
        status="COMPLETED",
        content="已生成 safe-copy",
        reasoning_trace_json={"durationSec": 4.2, "steps": []},
        tool_calls_json=[{"callId": "tc_1", "tool": "authoring_standards.resolve"}],
        artifact_revision_id=rev.id,
    )
    fx.session.add(m2)
    fx.session.flush()

    prefs = ga.UserAccountPreferences(
        user_id=user.id,
        shortcuts_json={"newChat": "Mod+Shift+O"},
    )
    fx.session.add(prefs)
    fx.session.commit()

    loaded_prefs = fx.session.query(ga.UserAccountPreferences).filter_by(user_id=user.id).one()
    assert loaded_prefs.shortcuts_json == {"newChat": "Mod+Shift+O"}

    duplicate_proj = ga.TeachingCourseProjects(owner_id=user.id, dojo_id=dojo.dojo_id, title="dup")
    fx.session.add(duplicate_proj)
    with pytest.raises(sa.exc.IntegrityError):
        fx.session.flush()
    fx.session.rollback()


def test_session_events_trigger_and_dag_fold_preserve_all_tree_fields_and_v1_v2_anchors():
    fx = _build_sqlite_orm_fixture()
    ga = fx.global_agent
    se = _extract_session_events_helpers(fx.db, ga)

    capture_sql = "\n".join(se["_CAPTURE_FUNCTIONS"])
    assert "NEW.thread_id IS NOT DISTINCT FROM OLD.thread_id" in capture_sql
    for col in (
        "parent_message_id",
        "branch_index",
        "status",
        "reasoning_trace_json",
        "tool_calls_json",
        "context_pills_json",
        "artifact_revision_id",
    ):
        assert f"NEW.{col} IS NOT DISTINCT FROM OLD.{col}" in capture_sql
    for key in (
        "'parentMessageId'",
        "'branchIndex'",
        "'status'",
        "'reasoningTrace'",
        "'toolCalls'",
        "'contextPills'",
        "'artifactRevisionId'",
    ):
        assert key in capture_sql

    v1_messages = [
        {
            "messageId": 1,
            "role": "user",
            "content": "旧版 v1 根消息",
            "metadata": {},
            "created": "2026-12-16T01:00:00Z",
        }
    ]
    v1_digest = hashlib.sha256(
        json.dumps(v1_messages, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    v1_baseline = SimpleNamespace(
        sequence=1,
        event_type="thread.baseline",
        payload={
            "schemaVersion": 1,
            "source": "legacy-relational",
            "sourceDigest": v1_digest,
            "messages": v1_messages,
        },
    )
    child_created = SimpleNamespace(
        sequence=2,
        event_type="message.created",
        payload={
            "messageId": 2,
            "parentMessageId": 1,
            "branchIndex": 1,
            "role": "assistant",
            "status": "ABORTED",
            "content": "已输出一半的 Markdown 前缀",
            "reasoningTrace": {"durationSec": 2.1, "rawThinkingText": "解析锁定规范"},
            "toolCalls": [{"callId": "tc_1", "tool": "standards.resolve"}],
            "contextPills": [{"kind": "standard", "id": "coding", "locked": True}],
            "artifactRevisionId": "revision_99",
            "metadata": {"jobId": "job_1"},
            "created": "2026-12-16T01:00:05Z",
        },
    )
    folded = se["fold_session_message_events"]([v1_baseline, child_created])
    assert [m.id for m in folded] == [1, 2]
    assert folded[0].parent_message_id is None
    assert folded[0].branch_index == 0
    assert folded[0].status == "COMPLETED"
    assert folded[1].parent_message_id == 1
    assert folded[1].branch_index == 1
    assert folded[1].status == "ABORTED"
    assert folded[1].reasoning_trace_json["rawThinkingText"] == "解析锁定规范"
    assert folded[1].tool_calls_json == [{"callId": "tc_1", "tool": "standards.resolve"}]
    assert folded[1].context_pills_json == [{"kind": "standard", "id": "coding", "locked": True}]
    assert folded[1].artifact_revision_id == "revision_99"

    user = fx.Users(name="t_replay", type="admin")
    fx.session.add(user)
    fx.session.flush()
    thread = ga.TeachingAgentThreads(user_id=user.id, title="replay thread")
    fx.session.add(thread)
    fx.session.flush()
    fx.session.add(
        ga.TeachingAgentEventOutbox(
            thread_id=thread.id,
            event_type="thread.created",
            payload={"threadId": thread.id},
        )
    )
    fx.session.flush()
    proj = se["project_session_events"](thread.id)
    cp_seq = se["append_message_checkpoint"](
        thread.id,
        folded,
        source_through_sequence=proj["lastSequence"],
    )
    assert cp_seq == proj["lastSequence"] + 1
    cp_row = (
        fx.session.query(ga.TeachingAgentSessionEvents)
        .filter_by(thread_id=thread.id, event_type="projection.checkpoint")
        .one()
    )
    assert cp_row.payload["schemaVersion"] == 2
    replayed = se["replay_session_messages"](thread.id)
    assert [(m.id, m.parent_message_id, m.branch_index, m.status, m.artifact_revision_id) for m in replayed] == [
        (1, None, 0, "COMPLETED", None),
        (2, 1, 1, "ABORTED", "revision_99"),
    ]


def test_migrate_workbench_v4_dag_backfills_linear_revives_superseded_and_prewarms_projects():
    fx = _build_sqlite_orm_fixture()
    ga = fx.global_agent
    se = _extract_session_events_helpers(fx.db, ga)
    mig = _load_module("migrate_workbench_v4_dag_test", "dojo_plugin/scripts/migrate_workbench_v4_dag.py")

    deps = {
        "db": fx.db,
        "append_message_checkpoint": se["append_message_checkpoint"],
        "project_session_events": se["project_session_events"],
        "session_history_replayable": se["session_history_replayable"],
        "ConversationCards": ga.ConversationCards,
        "DojoAdmins": fx.DojoAdmins,
        "Dojos": fx.Dojos,
        "TeachingAgentMessages": ga.TeachingAgentMessages,
        "TeachingAgentThreads": ga.TeachingAgentThreads,
        "TeachingArtifactRevisions": ga.TeachingArtifactRevisions,
        "TeachingCourseProjects": ga.TeachingCourseProjects,
        "teaching_id": ga.teaching_id,
    }

    teacher = fx.Users(name="prof_dag", type="user")
    dojo = fx.Dojos(id="sec-dag", name="网络安全实训")
    fx.session.add_all([teacher, dojo])
    fx.session.flush()
    fx.session.add(fx.DojoAdmins(dojo_id=dojo.dojo_id, user_id=teacher.id))

    thread = ga.TeachingAgentThreads(user_id=teacher.id, dojo_id=dojo.dojo_id, title="原会话")
    fx.session.add(thread)
    fx.session.flush()
    fx.session.add(
        ga.TeachingAgentEventOutbox(
            thread_id=thread.id,
            event_type="thread.created",
            payload={"threadId": thread.id},
        )
    )

    m1 = ga.TeachingAgentMessages(thread_id=thread.id, user_id=teacher.id, role="user", content="第1轮提问")
    m2 = ga.TeachingAgentMessages(thread_id=thread.id, user_id=teacher.id, role="assistant", content="第1轮答复")
    fx.session.add_all([m1, m2])
    fx.session.flush()

    archive = ga.TeachingAgentThreads(
        user_id=teacher.id,
        dojo_id=dojo.dojo_id,
        title=thread.title,
        status="SUPERSEDED",
        context={"sourceThreadId": thread.id, "replacedMessageId": 0},
    )
    fx.session.add(archive)
    fx.session.flush()

    m3_old = ga.TeachingAgentMessages(thread_id=archive.id, user_id=teacher.id, role="user", content="旧分支提问")
    m4_old = ga.TeachingAgentMessages(thread_id=archive.id, user_id=teacher.id, role="assistant", content="旧分支答复")
    fx.session.add_all([m3_old, m4_old])
    fx.session.flush()
    archive.context = {"sourceThreadId": thread.id, "replacedMessageId": m3_old.id}

    m5_new = ga.TeachingAgentMessages(thread_id=thread.id, user_id=teacher.id, role="user", content="编辑后新提问")
    m6_new = ga.TeachingAgentMessages(thread_id=thread.id, user_id=teacher.id, role="assistant", content="编辑后新答复")
    fx.session.add_all([m5_new, m6_new])
    fx.session.commit()

    first = mig.run_all_backfills(session=fx.session, batch_size=500, deps=deps)
    assert first["linearThreadsBackfilled"] == 1
    assert first["linearMessagesLinked"] == 3
    assert first["supersededThreadsRevived"] == 1
    assert first["supersededMessagesRestored"] == 2
    assert first["projectsCreated"] == 1
    assert first["threadsLinkedToProjects"] == 1
    assert first["checkpointsWritten"] >= 2

    msgs = (
        fx.session.query(ga.TeachingAgentMessages)
        .filter_by(thread_id=thread.id)
        .order_by(ga.TeachingAgentMessages.id.asc())
        .all()
    )
    by_id = {m.id: m for m in msgs}
    assert set(by_id) == {m1.id, m2.id, m3_old.id, m4_old.id, m5_new.id, m6_new.id}
    assert by_id[m1.id].parent_message_id is None
    assert by_id[m2.id].parent_message_id == m1.id
    assert by_id[m3_old.id].parent_message_id == m2.id
    assert by_id[m3_old.id].branch_index == 0
    assert by_id[m4_old.id].parent_message_id == m3_old.id
    assert by_id[m5_new.id].parent_message_id == m2.id
    assert by_id[m5_new.id].branch_index == 1
    assert by_id[m6_new.id].parent_message_id == m5_new.id

    reloaded_thread = fx.session.query(ga.TeachingAgentThreads).filter_by(id=thread.id).one()
    assert reloaded_thread.active_leaf_message_id == m6_new.id
    assert reloaded_thread.project_id is not None

    cp_rows = (
        fx.session.query(ga.TeachingAgentSessionEvents)
        .filter_by(thread_id=thread.id, event_type="projection.checkpoint")
        .order_by(ga.TeachingAgentSessionEvents.sequence.desc())
        .all()
    )
    assert cp_rows and cp_rows[0].payload["schemaVersion"] == 2
    assert len(cp_rows[0].payload["messages"]) == 6

    second = mig.run_all_backfills(session=fx.session, batch_size=500, deps=deps)
    assert second["linearThreadsBackfilled"] == 0
    assert second["supersededThreadsRevived"] == 0
    assert second["projectsCreated"] == 0
    assert second["threadsLinkedToProjects"] == 0


def test_incremental_answer_unwrapper_handles_chunked_json_escapes_fences_nested_and_markdown():
    sb = _load_module("stream_bus_unwrapper_test", "dojo_plugin/agent_runtime/stream_bus.py")

    raw_json = (
        '```json\n'
        '{"document": {"sections": [{"title": "s1"}]}, '
        '"tags": ["a", "b"], '
        '"answer": "## 漏洞原理\\n使用 \\"strcpy\\" 导致栈溢出\\nEmoji: \\uD83D\\uDE00 \\u4e2d\\u6587", '
        '"proposal": null}\n```'
    )
    unwrapper = sb.IncrementalAnswerUnwrapper()
    emitted = []
    for i in range(0, len(raw_json), 2):
        piece = unwrapper.feed(raw_json[i : i + 2])
        if piece:
            emitted.append(piece)
    tail = unwrapper.finalize()
    if tail:
        emitted.append(tail)
    expected = '## 漏洞原理\n使用 "strcpy" 导致栈溢出\nEmoji: 😀 中文'
    assert "".join(emitted) == expected
    assert unwrapper.answer_text == expected
    assert unwrapper.raw_text == raw_json

    nested_turn = json.dumps(
        {
            "text": json.dumps({"answer": "分层规范已生效\n- 禁止手输答案", "proposal": None}, ensure_ascii=False),
            "model": "deepseek-v4.1-flash",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
        ensure_ascii=False,
    )
    nested_unwrapper = sb.IncrementalAnswerUnwrapper(allow_outer_text_wrapper=True)
    nested_out = "".join(nested_unwrapper.feed(nested_turn[i : i + 3]) for i in range(0, len(nested_turn), 3))
    nested_out += nested_unwrapper.finalize()
    assert nested_out == "分层规范已生效\n- 禁止手输答案"

    plain_md = "```python\ndef safe_copy(dst, src):\n    return src[:len(dst)]\n```\n说明完毕"
    md_unwrapper = sb.IncrementalAnswerUnwrapper()
    md_out = "".join(md_unwrapper.feed(plain_md[i : i + 4]) for i in range(0, len(plain_md), 4))
    md_out += md_unwrapper.finalize()
    assert md_out == plain_md


def test_stream_bus_all_17_events_and_reasoning_unblocked_with_1_5s_commit_throttle():
    sb = _load_module("stream_bus_17_test", "dojo_plugin/agent_runtime/stream_bus.py")
    backend = sb.InMemoryStreamBackend()
    sb.set_stream_redis_client(backend)
    try:
        assert len(sb.SSE_EVENT_TYPES) == 17
        for ev in sorted(sb.SSE_EVENT_TYPES):
            rec = sb.publish_stream_event("thr_17", ev, {"k": ev}, run_id="job_17", turn_message_id=7, session_seq=3)
            assert rec is not None
            assert rec["event"] == ev
            assert rec["eventId"].startswith("3:")
        replayed, _ = sb.read_stream_entries_after_offset("thr_17", 0)
        assert {item["event"] for item in replayed} == sb.SSE_EVENT_TYPES

        path = ROOT / "dojo_plugin/agent_runtime/jobs_payloads.py"
        src = path.read_text(encoding="utf-8")
        assert "hidden_reasoning_items" not in src
        tree = ast.parse(src)
        selected = [
            node
            for node in tree.body
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(t, ast.Name)
                    and t.id
                    in {
                        "AGENT_RUN_PROTOCOL",
                        "AGENT_RUN_EVENT_TYPES",
                        "DELTA_FLUSH_INTERVAL_SECONDS",
                        "DB_COMMIT_FLUSH_INTERVAL_SECONDS",
                    }
                    for t in node.targets
                )
            )
            or (
                isinstance(node, ast.FunctionDef)
                and node.name
                in {
                    "_agent_run_event_lines",
                    "_record_agent_run_progress",
                    "_refresh_agent_run_control",
                    "_merge_delta_events",
                    "_consume_agent_run_stream",
                }
            )
        ]

        commits = {"count": 0}
        job_events = []
        JobCanceled = type("JobCanceled", (RuntimeError,), {})
        RuntimeJobError = type("RuntimeJobError", (RuntimeError,), {})

        ns = {
            "datetime": datetime,
            "json": json,
            "time": time,
            "JobCanceled": JobCanceled,
            "RuntimeJobError": RuntimeJobError,
            "_safe_error": lambda s, limit=6000: str(s)[:limit],
            "assert_job_lease": lambda j: j,
            "_job_cancellation_requested": lambda _j: False,
            "_runtime_job_lease_seconds": lambda _j: 300,
            "append_job_event": lambda j, stage, status, msg, detail=None: job_events.append((stage, msg, detail)),
            "db": SimpleNamespace(session=SimpleNamespace(commit=lambda: commits.__setitem__("count", commits["count"] + 1))),
            "IncrementalAnswerUnwrapper": sb.IncrementalAnswerUnwrapper,
            "force_close_http_response": sb.force_close_http_response,
            "get_live_turn_accumulator": sb.get_live_turn_accumulator,
            "is_fast_job_canceled": sb.is_fast_job_canceled,
            "project_agent_run_event_to_stream": sb.project_agent_run_event_to_stream,
            "watch_fast_cancel": sb.watch_fast_cancel,
        }
        exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec"), ns)

        def _ndjson_line(seq, ev_type, extra=None):
            ev = {
                "protocol": "aisecedu.agent-run.v1",
                "runId": "run_r1",
                "seq": seq,
                "time": time.time(),
                "type": ev_type,
                **(extra or {}),
            }
            return (json.dumps({"protocol": "aisecedu.agent-run.v1", "event": ev}, ensure_ascii=False) + "\n").encode("utf-8")

        lines = [
            _ndjson_line(0, "run.started"),
            _ndjson_line(1, "item.started", {"item": {"id": "rs_1", "kind": "reasoning", "title": "解析课程规范"}}),
            *[_ndjson_line(2 + i, "item.delta", {"itemId": "rs_1", "delta": f"思考片段{i} "}) for i in range(6)],
            _ndjson_line(8, "item.completed", {"item": {"id": "rs_1", "kind": "reasoning"}}),
            _ndjson_line(9, "item.started", {"item": {"id": "msg_1", "kind": "message"}}),
            *[_ndjson_line(10 + i, "item.delta", {"itemId": "msg_1", "delta": chunk}) for i, chunk in enumerate(['{"ans', 'wer": "你好', '\\n世界"}'])],
            _ndjson_line(13, "item.completed", {"item": {"id": "msg_1", "kind": "message"}}),
            _ndjson_line(14, "run.completed", {"result": {"success": True, "result": {"answer": "你好\n世界"}}}),
        ]

        class FakeResponse:
            def __init__(self, chunks):
                self._chunks = chunks
                self.closed = False

            def iter_content(self, chunk_size=1024):
                yield from self._chunks

            def close(self):
                self.closed = True

        job = SimpleNamespace(id="job_rs", thread_id="thr_rs", payload={"assistantMessageId": 42}, heartbeat=None)
        res = ns["_consume_agent_run_stream"](FakeResponse(lines), job)
        assert res["success"] is True

        entries, _ = sb.read_stream_entries_after_offset("thr_rs", 0)
        ev_names = [e["event"] for e in entries]
        assert "reasoning.start" in ev_names
        assert ev_names.count("reasoning.delta") == 6
        assert "reasoning.done" in ev_names
        assert "".join(e["envelope"]["delta"] for e in entries if e["event"] == "message.delta") == "你好\n世界"

        acc = sb.pop_live_turn_accumulator("job_rs")
        assert acc is not None
        assert "思考片段0" in acc.raw_thinking_text
        assert acc.streamed_markdown == "你好\n世界"
        # 6 reasoning deltas + 3 message deltas in <50ms must NOT commit per delta (only stage transitions commit).
        assert commits["count"] <= 9
    finally:
        sb.set_stream_redis_client(None)


def test_sse_routes_zero_idle_db_conn_last_event_id_resume_and_sub_100ms_fast_stop():
    fx = _build_sqlite_orm_fixture()
    ga = fx.global_agent
    se = _extract_session_events_helpers(fx.db, ga)
    mi = _extract_model_inputs_helpers(fx.db, ga)
    sb = _load_module("stream_bus_route_test", "dojo_plugin/agent_runtime/stream_bus.py")
    backend = sb.InMemoryStreamBackend()
    sb.set_stream_redis_client(backend)

    call_log = []
    real_remove = fx.db.session.remove

    def tracked_remove():
        call_log.append("db.session.remove")
        real_remove()

    fx.db.session.remove = tracked_remove
    orig_xread = sb.xread_stream_entries

    def tracked_xread(*args, **kwargs):
        call_log.append("redis.xread")
        return orig_xread(*args, **kwargs)

    user = fx.Users(name="prof_sse", type="admin")
    dojo = fx.Dojos(id="sec-sse", name="系统安全")
    fx.session.add_all([user, dojo])
    fx.session.flush()
    thread = ga.TeachingAgentThreads(user_id=user.id, dojo_id=dojo.dojo_id, title="新教学对话")
    fx.session.add(thread)
    fx.session.flush()
    fx.session.add(
        ga.TeachingAgentEventOutbox(
            thread_id=thread.id,
            event_type="thread.created",
            payload={"threadId": thread.id},
        )
    )
    fx.session.commit()
    thread_id = thread.id
    user_id = user.id
    dojo_id = dojo.dojo_id

    stream_path = ROOT / "dojo_plugin/api/v1/teaching_routes/stream.py"
    stream_tree = ast.parse(stream_path.read_text(encoding="utf-8"))
    stream_nodes = [
        node for node in stream_tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))
    ]

    app = Flask(__name__)
    app.secret_key = "test-secret"
    routes_ns = {}

    class FakeNamespace:
        def route(self, rule):
            def _dec(cls):
                endpoint = f"ep_{cls.__name__}"

                def _view(**kwargs):
                    inst = cls()
                    from flask import request as flask_req

                    fn = getattr(inst, flask_req.method.lower())
                    return fn(**kwargs)

                methods = [m.upper() for m in ("get", "post", "patch", "delete") if hasattr(cls, m)]
                app.add_url_rule(rule, endpoint=endpoint, view_func=_view, methods=methods)
                return cls

            return _dec

    ScopeError = type("ScopeError", (ValueError,), {})

    def fake_enqueue_job(
        *,
        owner_id,
        kind,
        idempotency_key,
        payload,
        dojo_id=None,
        module_index=None,
        thread_id=None,
        priority=100,
        publish=False,
        commit=False,
    ):
        job = ga.TeachingJobs(
            owner_id=owner_id,
            kind=kind,
            status="RUNNING",
            stage="streaming",
            progress=10,
            priority=priority,
            idempotency_key=idempotency_key,
            payload=payload,
            dojo_id=dojo_id,
            module_index=module_index,
            thread_id=thread_id,
        )
        fx.db.session.add(job)
        fx.db.session.flush()
        return job, True

    def fake_cancel_job(job, uid):
        job.status = "CANCEL_REQUESTED" if job.status == "RUNNING" else "CANCELED"
        job.canceled = datetime.datetime.utcnow()
        fx.db.session.flush()
        return job

    def fake_agent_msg_for_job(job):
        msgs = (
            fx.db.session.query(ga.TeachingAgentMessages)
            .filter_by(thread_id=job.thread_id, role="assistant")
            .order_by(ga.TeachingAgentMessages.id.desc())
            .all()
        )
        return next((m for m in msgs if (m.metadata_json or {}).get("jobId") == job.id), None)

    def fake_publish_outbox(*, job_id=None):
        call_log.append("publish_pending_outbox")
        return 1

    from flask import Response, request as flask_request, session as flask_session, stream_with_context

    stream_scope = {
        "__name__": "test_stream_routes",
        "datetime": datetime,
        "hashlib": hashlib,
        "hmac": __import__("hmac"),
        "logging": __import__("logging"),
        "time": time,
        "Response": Response,
        "request": flask_request,
        "flask_session": flask_session,
        "stream_with_context": stream_with_context,
        "Resource": object,
        "func": sa.func,
        "db": fx.db,
        "authed_only": lambda fn: fn,
        "config": SimpleNamespace(HARNESS_DEEPSEEK_MODEL="deepseek-v4.1-flash"),
        "HARNESS_VERSION": 1,
        "submission_fingerprint": lambda b: hashlib.sha256(json.dumps(b, sort_keys=True).encode()).hexdigest(),
        "_agent_message_for_job": fake_agent_msg_for_job,
        "cancel_job": fake_cancel_job,
        "enqueue_job": fake_enqueue_job,
        "freeze_input": mi["freeze_input"],
        "publish_pending_outbox": fake_publish_outbox,
        "ScopeError": ScopeError,
        "build_scope": lambda u, role="teacher", dojo_id=None, module_index=None: SimpleNamespace(dojo_id=dojo_id, module_index=module_index),
        "project_session_events": se["project_session_events"],
        "session_history_replayable": se["session_history_replayable"],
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
        "teacher_dsh_chat": SimpleNamespace(
            PIN="teacherDshText",
            DOCUMENT_FORMATS="teacherDshDocumentFormats",
            enabled=lambda: True,
            admit=lambda _thread, _body, _mode: {"model": "deepseek-v4.1-flash", "formats": []},
        ),
        "execution_mode": lambda b: str(b.get("executionMode") or "auto"),
        "scrub_payload": lambda x: x,
        "TeachingAgentMessages": ga.TeachingAgentMessages,
        "TeachingAgentSessionEvents": ga.TeachingAgentSessionEvents,
        "TeachingAgentThreads": ga.TeachingAgentThreads,
        "TeachingCourseProjects": ga.TeachingCourseProjects,
        "TeachingJobs": ga.TeachingJobs,
        "DEFAULT_THREAD_TITLES": {"新教学对话"},
        "MAX_MESSAGE_CHARS": 16000,
        "_body": lambda: flask_request.get_json(silent=True) or {},
        "_error": lambda msg, status=400, *, code="INVALID_REQUEST": ({"success": False, "errorCode": code, "errors": [str(msg)]}, status),
        "_ok": lambda data=None, status=200: ({"success": True, "data": data or {}}, status),
        "_thread_for_owner": lambda tid, u: fx.db.session.query(ga.TeachingAgentThreads).filter_by(id=tid, user_id=u.id).one(),
        "_thread_title_from_message": lambda s: s[:32],
        "_current_user": lambda: fx.db.session.query(fx.Users).filter_by(id=user_id).one(),
        "_require_teacher": lambda u: u,
        "_supplied_idempotency": lambda uid, scope, raw: f"{scope}:{uid}:{raw or time.time_ns()}",
    }
    exec(compile(ast.Module(body=stream_nodes, type_ignores=[]), str(stream_path), "exec"), stream_scope)
    stream_scope["SSE_XREAD_BLOCK_MS"] = 100
    stream_scope["register_stream_routes"](FakeNamespace())

    try:
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["nonce"] = "csrf-ok-123"

        bad_csrf = client.post(
            f"/threads/{thread_id}/turns/stream",
            json={"content": "无 CSRF 请求"},
        )
        assert bad_csrf.status_code == 403

        def _worker_sim():
            time.sleep(0.03)
            job_row = fx.session.query(ga.TeachingJobs).filter_by(thread_id=thread_id).order_by(ga.TeachingJobs.created.desc()).first()
            sb.publish_reasoning_start(thread_id, "rt_1", "规划教案", run_id=job_row.id)
            sb.publish_reasoning_delta(thread_id, "rt_1", "分析知识点", run_id=job_row.id)
            sb.publish_reasoning_done(thread_id, "rt_1", 1200, run_id=job_row.id)
            sb.publish_message_delta(thread_id, "第一段", run_id=job_row.id)
            sb.publish_message_delta(thread_id, "第二段", run_id=job_row.id)
            sb.publish_message_done(thread_id, {"status": "COMPLETED", "finalContentSha256": "0" * 64}, run_id=job_row.id)

        t = threading.Thread(target=_worker_sim, daemon=True)
        t.start()
        resp = client.post(
            f"/threads/{thread_id}/turns/stream",
            headers={"CSRF-Token": "csrf-ok-123", "Idempotency-Key": "idem-turn-1"},
            json={"content": "请设计栈溢出教案"},
        )
        raw_sse = resp.get_data(as_text=True)
        t.join(timeout=2)

        assert resp.status_code == 200
        assert resp.headers["X-Accel-Buffering"] == "no"
        assert "event: session.meta" in raw_sse
        assert "event: reasoning.delta" in raw_sse
        assert "event: message.delta" in raw_sse
        assert "event: message.done" in raw_sse

        assert "publish_pending_outbox" in call_log
        assert "db.session.remove" in call_log
        assert "redis.xread" in call_log
        assert call_log.index("db.session.remove") < call_log.index("redis.xread")

        # Regression 1: POST /threads/<id>/turns/stream persists model.input so accepted_input(job) is non-None.
        first_job = fx.session.query(ga.TeachingJobs).filter_by(thread_id=thread_id).one()
        admitted = mi["accepted_input"](first_job)
        assert admitted is not None
        assert admitted["payload"]["teacherDshText"] == "deepseek-v4.1-flash"
        assert admitted["payload"]["prompt"] == "请设计栈溢出教案"

        # Rich v4 turns (materials / skills / learningPattern / canvasPatchRequest) bypass DSH text pin
        # and forward all TurnStreamRequestBody fields, while material-only turns default to ask mode.
        t_rich = threading.Thread(target=lambda: (
            time.sleep(0.025),
            sb.publish_message_done(
                thread_id,
                {"status": "COMPLETED", "finalContentSha256": "2" * 64},
                run_id=fx.session.query(ga.TeachingJobs).filter_by(thread_id=thread_id).order_by(ga.TeachingJobs.created.desc()).first().id,
            ),
        ), daemon=True)
        t_rich.start()
        rich_resp = client.post(
            f"/threads/{thread_id}/turns/stream",
            headers={"CSRF-Token": "csrf-ok-123", "Idempotency-Key": "idem-rich-v4"},
            json={
                "content": "结合教材改写这段函数",
                "sourceRefs": [{"type": "material", "id": "material_abc"}],
                "skills": ["coding", "sandbox-verify"],
                "learningPattern": "process-inquiry",
                "candidateMode": "single",
                "candidateCount": 1,
                "regenerateStrategy": "more_concise",
                "canvasPatchRequest": {"artifactId": "artifact_1", "filePath": "safe_copy.c", "startLine": 10, "endLine": 20},
            },
        )
        _ = rich_resp.get_data(as_text=True)
        t_rich.join(timeout=2)
        rich_job = fx.session.query(ga.TeachingJobs).filter_by(idempotency_key=f"thread-turn-stream:{user_id}:idem-rich-v4").one()
        rich_admitted = mi["accepted_input"](rich_job)
        assert rich_admitted is not None
        rp = rich_admitted["payload"]
        assert "teacherDshText" not in rp
        assert rp["chatBackend"] == "upstream"
        assert rp["skills"] == ["coding", "sandbox-verify"]
        assert rp["learningPattern"] == "process-inquiry"
        assert rp["candidateMode"] == "single"
        assert rp["candidateCount"] == 1
        assert rp["regenerateStrategy"] == "more_concise"
        assert rp["canvasPatchRequest"]["artifactId"] == "artifact_1"

        t_mat_ask = threading.Thread(target=lambda: (
            time.sleep(0.025),
            sb.publish_message_done(
                thread_id,
                {"status": "COMPLETED", "finalContentSha256": "3" * 64},
                run_id=fx.session.query(ga.TeachingJobs).filter_by(thread_id=thread_id).order_by(ga.TeachingJobs.created.desc()).first().id,
            ),
        ), daemon=True)
        t_mat_ask.start()
        mat_ask_resp = client.post(
            f"/threads/{thread_id}/turns/stream",
            headers={"CSRF-Token": "csrf-ok-123", "Idempotency-Key": "idem-mat-ask"},
            json={
                "content": "这份讲义第3页讲了什么？",
                "sourceRefs": [{"type": "material", "id": "material_abc"}],
                "materialQuestion": True,
            },
        )
        _ = mat_ask_resp.get_data(as_text=True)
        t_mat_ask.join(timeout=2)
        mat_ask_job = fx.session.query(ga.TeachingJobs).filter_by(idempotency_key=f"thread-turn-stream:{user_id}:idem-mat-ask").one()
        assert mat_ask_job.payload["executionMode"] == "ask"
        assert mat_ask_job.payload["materialQuestion"] is True
        assert "teacherDshText" not in mat_ask_job.payload

        # Re-entry with identical Idempotency-Key returns resumed:true without creating a second job.
        resumed_resp = client.post(
            f"/threads/{thread_id}/turns/stream",
            headers={"CSRF-Token": "csrf-ok-123", "Idempotency-Key": "idem-turn-1"},
            json={"content": "请设计栈溢出教案"},
        )
        resumed_text = resumed_resp.get_data(as_text=True)
        assert '"resumed":true' in resumed_text
        assert fx.session.query(ga.TeachingJobs).filter_by(thread_id=thread_id).count() == 3

        # Last-Event-ID resume skips offsets <= 4 and delivers only offsets > 4 without duplicates.
        resume_get = client.get(
            f"/threads/{thread_id}/stream",
            headers={"Last-Event-ID": "1:4"},
        )
        resume_body = resume_get.get_data(as_text=True)
        assert "第一段" not in resume_body
        assert "第二段" in resume_body
        assert "event: message.done" in resume_body

        # <100ms fast cancel + Regression 2: POST /stop with {"runId": running_job.id}
        # stops ONLY running_job and does NOT cancel a sibling QUEUED job on the same thread.
        closed_evt = threading.Event()
        partial_chunks = [b'{"answer": "Hello ', b'World ', b'Slow1 ', b'Slow2 ', b'Slow3"}']

        class SlowHttpResponse:
            def __init__(self):
                self.closed = False

            def iter_content(self, chunk_size=256):
                for idx, chunk in enumerate(partial_chunks):
                    if self.closed:
                        break
                    yield chunk
                    if idx >= 1:
                        time.sleep(0.02)

            def close(self):
                self.closed = True
                closed_evt.set()

        slow_resp = SlowHttpResponse()
        job_active = fx.session.query(ga.TeachingJobs).filter_by(idempotency_key=f"thread-turn-stream:{user_id}:idem-turn-1").one()
        queued_sibling = ga.TeachingJobs(
            owner_id=user_id,
            kind="agent.chat",
            status="QUEUED",
            stage="queued",
            progress=0,
            priority=80,
            idempotency_key=f"thread-turn-stream:{user_id}:queued-sibling",
            payload={"prompt": "排队补充要求"},
            dojo_id=dojo_id,
            thread_id=thread_id,
        )
        fx.session.add(queued_sibling)
        fx.session.commit()
        running_job_id = job_active.id
        queued_sibling_id = queued_sibling.id
        asst_msg = (
            fx.session.query(ga.TeachingAgentMessages)
            .filter_by(thread_id=thread_id, role="assistant")
            .order_by(ga.TeachingAgentMessages.id.asc())
            .first()
        )
        asst_msg_id = asst_msg.id
        cancel_raised = []

        def _consume_worker():
            try:
                sb.consume_cancellable_http_text(slow_resp, job=job_active, chunk_size=32)
            except sb.FastCancelTriggered:
                cancel_raised.append(time.monotonic())

        worker_thread = threading.Thread(target=_consume_worker, daemon=True)
        worker_thread.start()
        time.sleep(0.015)

        t0 = time.monotonic()
        stop_resp = client.post(
            f"/threads/{thread_id}/stop",
            headers={"CSRF-Token": "csrf-ok-123"},
            json={"runId": running_job_id},
        )
        assert stop_resp.status_code == 200
        stop_json = stop_resp.get_json()
        assert stop_json["data"]["stoppedJobIds"] == [running_job_id]
        assert closed_evt.wait(timeout=0.1) is True
        worker_thread.join(timeout=0.2)
        elapsed_ms = (cancel_raised[0] - t0) * 1000.0
        assert elapsed_ms < 100.0
        assert slow_resp.closed is True

        reloaded_running = fx.session.query(ga.TeachingJobs).filter_by(id=running_job_id).one()
        reloaded_queued = fx.session.query(ga.TeachingJobs).filter_by(id=queued_sibling_id).one()
        assert reloaded_running.status == "CANCEL_REQUESTED"
        assert reloaded_queued.status == "QUEUED"

        acc = sb.pop_live_turn_accumulator(running_job_id)
        assert acc is not None
        assert acc.streamed_markdown.startswith("Hello ")
        asst_row = fx.session.query(ga.TeachingAgentMessages).filter_by(id=asst_msg_id).one()
        asst_row.content = acc.streamed_markdown
        asst_row.status = "ABORTED"
        fx.session.commit()
        persisted = fx.session.query(ga.TeachingAgentMessages).filter_by(id=asst_msg_id).one()
        assert persisted.status == "ABORTED"
        assert persisted.content.startswith("Hello ")

        worker_src = (ROOT / "dojo_plugin/agent_runtime/jobs_worker.py").read_text(encoding="utf-8")
        assert "联调项目包含已保存的课程资料" not in worker_src

        # Verify DAG edit-and-branch (parentMessageId=None -> root sibling branchIndex=1)
        # and regenerate (parentMessageId=user_msg.id, regenerate=True -> assistant sibling branchIndex=1).
        def _finish_latest_job():
            time.sleep(0.025)
            latest_job = fx.session.query(ga.TeachingJobs).filter_by(thread_id=thread_id).order_by(ga.TeachingJobs.created.desc()).first()
            sb.publish_message_delta(thread_id, "新分支内容", run_id=latest_job.id)
            sb.publish_message_done(thread_id, {"status": "COMPLETED", "finalContentSha256": "1" * 64}, run_id=latest_job.id)

        t_edit = threading.Thread(target=_finish_latest_job, daemon=True)
        t_edit.start()
        edit_resp = client.post(
            f"/threads/{thread_id}/turns/stream",
            headers={"CSRF-Token": "csrf-ok-123", "Idempotency-Key": "idem-branch-edit"},
            json={"content": "编辑后的根问题", "parentMessageId": None},
        )
        edit_sse = edit_resp.get_data(as_text=True)
        t_edit.join(timeout=2)
        assert '"branchIndex":1' in edit_sse
        assert '"siblingCount":2' in edit_sse

        root_users = (
            fx.session.query(ga.TeachingAgentMessages)
            .filter_by(thread_id=thread_id, role="user")
            .filter(ga.TeachingAgentMessages.parent_message_id.is_(None))
            .order_by(ga.TeachingAgentMessages.branch_index.asc())
            .all()
        )
        assert len(root_users) == 2
        assert [u.branch_index for u in root_users] == [0, 1]
        branch1_user_id = root_users[1].id

        t_regen = threading.Thread(target=_finish_latest_job, daemon=True)
        t_regen.start()
        regen_resp = client.post(
            f"/threads/{thread_id}/turns/stream",
            headers={"CSRF-Token": "csrf-ok-123", "Idempotency-Key": "idem-branch-regen"},
            json={"parentMessageId": branch1_user_id, "regenerate": True},
        )
        regen_sse = regen_resp.get_data(as_text=True)
        t_regen.join(timeout=2)
        assert '"branchIndex":1' in regen_sse
        assert '"siblingCount":2' in regen_sse
        asst_children = (
            fx.session.query(ga.TeachingAgentMessages)
            .filter_by(thread_id=thread_id, parent_message_id=branch1_user_id, role="assistant")
            .order_by(ga.TeachingAgentMessages.branch_index.asc())
            .all()
        )
        assert [a.branch_index for a in asst_children] == [0, 1]

        # Verify lease rollover emits stream.reconnect cleanly.
        stream_scope["SSE_LEASE_DURATION_SECONDS"] = 0.08
        rollover_frames = list(
            stream_scope["_tail_live_sse_stream"](
                thread_id=thread_id,
                run_id="job_long_running",
                turn_message_id=asst_children[-1].id,
                initial_session_seq=5,
                initial_redis_cursor="$",
                initial_offset=10,
                pre_frames=[],
                should_tail=True,
                block_ms=30,
                ping_interval=15.0,
                lease_duration=0.06,
            )
        )
        assert any("event: stream.reconnect" in frame and '"resumeEventId":"5:10"' in frame for frame in rollover_frames)
    finally:
        sb.set_stream_redis_client(None)
