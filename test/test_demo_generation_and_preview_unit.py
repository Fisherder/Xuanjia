"""Unit tests for Issues #5, #6, and #7: artifact HTML preview, auto-validation, and interactive demo generation."""

import ast
import datetime
import hashlib
import html as html_lib
import importlib.util
import json
import os
import re
import sys
import uuid
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import JSON, Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "test") not in sys.path:
    sys.path.insert(0, str(ROOT / "test"))


def _load_ast_module(rel_path: str, ns: dict, *, only_names: set[str] | None = None):
    path = ROOT / rel_path
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if only_names is not None:
            name = getattr(node, "name", None)
            if name is None and isinstance(node, ast.Assign) and len(node.targets) == 1:
                name = getattr(node.targets[0], "id", None)
            if name not in only_names:
                continue
        nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), ns)
    return ns


def _load_course_policy():
    ns = {
        "os": os,
        "re": re,
        "requests_debate_candidates": lambda _p: False,
        "requests_explicit_file_delivery": lambda _p: False,
        "requests_lesson_plan_candidates": lambda _p: False,
        "ordinary_teaching_course": lambda dojo_id: dojo_id in {19, 3839952},
    }
    return _load_ast_module("dojo_plugin/agent_runtime/course_policy.py", ns)


def _load_teaching_workshop():
    cp = _load_course_policy()
    ns = {
        "hashlib": hashlib,
        "json": json,
        "os": os,
        "re": re,
        "ThreadPoolExecutor": None,
        "requests": MagicMock(),
        "config": SimpleNamespace(
            DOJO_AI_API_KEY="",
            DOJO_AI_BASE_URL="https://api.deepseek.com",
            DOJO_AI_COMPLEX_SCENE_MODEL="deepseek-v4.1-flash",
            DOJO_AI_SIMULATION_MODEL="deepseek-v4.1-flash",
            HARNESS_DEEPSEEK_MODEL="deepseek-flash",
            AGENT_RUNTIME_SERVICE_SECRET="secret",
        ),
        "ordinary_courseware": SimpleNamespace(brief=lambda prompt: ("demo", str(prompt))),
        "teacher_dsh_chat": SimpleNamespace(),
        "creation_subject": cp["creation_subject"],
        "names_cinematic_object": cp["names_cinematic_object"],
    }
    return _load_ast_module("dojo_plugin/agent_runtime/teaching_workshop.py", ns)


def _load_preview_helpers():
    tw = _load_teaching_workshop()
    ns = {
        "json": json,
        "re": re,
        "html_lib": html_lib,
        "teaching_workshop": SimpleNamespace(**tw),
    }
    return _load_ast_module(
        "dojo_plugin/api/v1/teaching_routes/artifacts.py",
        ns,
        only_names={
            "_apply_canvas_content_patch",
            "_artifact_preview_url",
            "_extract_slides_for_preview",
            "_render_slide_deck_preview_html",
            "_render_quiz_preview_html",
            "_render_structured_preview_html",
            "render_artifact_preview_html",
        },
    )


VALID_DEMO_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>安全字符串攻防：一字节之外</title></head>
<body>
  <header>
    <h1>安全字符串攻防：一字节之外</h1>
    <p>演示 strcpy 与 snprintf 在栈缓冲区边界写入中的差异与安全防护机制。</p>
  </header>
  <canvas id="stage" width="800" height="420"></canvas>
  <div>
    <button id="play-btn" type="button">播放</button>
    <button id="next-btn" type="button">下一步</button>
    <input id="step-slider" type="range" min="0" max="4" value="0">
  </div>
  <script>
    const canvas = document.getElementById('stage');
    const ctx = canvas.getContext('2d');
    let step = 0;
    function render(s) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = '#2563eb';
      ctx.fillRect(20 + s * 40, 40, 80, 60);
    }
    document.getElementById('play-btn').addEventListener('click', () => {
      step = (step + 1) % 5;
      render(step);
    });
    render(0);
  </script>
</body>
</html>"""


def test_preview_extracts_playable_html_from_all_simulation_shapes():
    helpers = _load_preview_helpers()
    render = helpers["render_artifact_preview_html"]

    legacy_threejs_content = {
        "schema": "aisecedu.global-agent.artifact.v1",
        "artifactType": "simulation",
        "renderer": "agent-runtime-stage",
        "lesson": {
            "id": "artifact_4cd97b77f0504821b3b3b57d44b99d3b",
            "title": "银行大厅里的虚拟内存：三个4GB账本与512MB金库",
            "artifacts": [
                {
                    "id": "cinematic-main",
                    "type": "simulation",
                    "content": {
                        "html": VALID_DEMO_HTML,
                        "widgetType": "visualization3d",
                        "renderingMode": "cinematic-v1",
                    },
                }
            ],
        },
    }
    out = render("simulation", "银行大厅里的虚拟内存", legacy_threejs_content)
    assert out == VALID_DEMO_HTML.strip()

    assert render("simulation", "Top HTML", {"html": VALID_DEMO_HTML}) == VALID_DEMO_HTML.strip()
    assert render("simulation", "Files HTML", {"files": {"index.html": VALID_DEMO_HTML}}) == VALID_DEMO_HTML.strip()
    assert render("simulation", "Bundle HTML", {"bundleHtml": VALID_DEMO_HTML}) == VALID_DEMO_HTML.strip()
    assert render("debate", "课堂辩论", {"lesson": {"artifacts": [{"content": {"html": VALID_DEMO_HTML}}]}}) == VALID_DEMO_HTML.strip()


def test_preview_renders_interactive_slide_deck_quiz_and_lesson_plan():
    helpers = _load_preview_helpers()
    render = helpers["render_artifact_preview_html"]

    studio_deck = {
        "lesson": {
            "artifacts": [
                {
                    "type": "slide",
                    "title": "栈帧布局",
                    "content": {
                        "studio": {
                            "page": {
                                "title": "栈帧布局与返回地址",
                                "takeaway": "理解局部变量与保存的 EIP/RIP 相对位置",
                                "speakerNotes": "提醒学生关注高地址到低地址的增长方向",
                                "visual": {
                                    "kind": "diagram",
                                    "nodes": [
                                        {"label": "局部变量 buf[16]", "detail": "低地址区域"},
                                        {"label": "Saved EBP / RIP", "detail": "溢出覆盖目标"},
                                    ],
                                },
                            }
                        }
                    },
                },
                {
                    "type": "slide",
                    "title": "边界防护",
                    "content": {
                        "elements": [
                            {"type": "text", "content": "<p>使用 snprintf 替代 strcpy</p>"},
                            {"type": "text", "content": "<p>开启 Stack Canary 与 ASLR</p>"},
                        ]
                    },
                },
            ]
        }
    }
    deck_html = render("slide-deck", "缓冲区溢出防护课件", studio_deck)
    assert "<!doctype html>" in deck_html.lower()
    assert "缓冲区溢出防护课件" in deck_html
    assert "上一页" in deck_html and "下一页" in deck_html and "讲稿" in deck_html
    assert "ArrowRight" in deck_html
    assert "栈帧布局与返回地址" in deck_html
    assert "使用 snprintf 替代 strcpy" in deck_html

    legacy_slides = {"slides": [{"title": "第一页", "bullets": ["要点A", "要点B"], "speakerNotes": "讲稿内容"}]}
    legacy_deck_html = render("slide-deck", "旧版课件", legacy_slides)
    assert "第一页" in legacy_deck_html and "要点A" in legacy_deck_html

    quiz_content = {
        "questions": [
            {
                "question": "strcpy 存在什么安全风险？",
                "options": ["不检查目标缓冲区长度", "编译速度慢"],
                "correct": 0,
                "explanation": "strcpy 仅遇空字符停止复制，极易引发缓冲区溢出。",
            }
        ]
    }
    quiz_html = render("quiz", "安全字符串小测", quiz_content)
    assert "strcpy 存在什么安全风险" in quiz_html
    assert "点击选项即时验证" in quiz_html

    plan_html = render(
        "lesson-plan",
        "内存安全教案",
        {"objectives": ["掌握栈溢出原理"], "outline": [{"heading": "导入", "summary": "真实案例分析"}]},
    )
    assert "内存安全教案" in plan_html and "掌握栈溢出原理" in plan_html


def test_canvas_patch_updates_lesson_artifact_html():
    helpers = _load_preview_helpers()
    patch_fn = helpers["_apply_canvas_content_patch"]
    original = {
        "lesson": {
            "artifacts": [
                {"id": "demo-main", "type": "simulation", "content": {"html": "<html><body>old</body></html>"}}
            ]
        }
    }
    updated, changed_file = patch_fn(original, {"filePath": "index.html", "fileContent": VALID_DEMO_HTML})
    assert changed_file == "index.html"
    assert updated["lesson"]["artifacts"][0]["content"]["html"] == VALID_DEMO_HTML


def test_validate_simulation_html_and_honest_auto_validation():
    tw = _load_teaching_workshop()
    validate_html = tw["validate_simulation_html"]
    auto_val = tw["auto_validation_for_artifact"]

    ok_res = validate_html(VALID_DEMO_HTML)
    assert ok_res["verified"] is True
    assert ok_res["status"] == "PASS"
    assert ok_res["durationMs"] >= 1
    assert all(c["passed"] for c in ok_res["checks"])

    regex_html = (
        "<!doctype html><html><body><canvas id='c'></canvas><button id='b'>Go</button>"
        "<script>let n = 0; const s = 'x'.replace(/[\"'<>()]/g, '_'); const v = (n++ / 2) + (10 / 2); "
        "document.getElementById('b').addEventListener('click', () => console.log(s, v));</script>"
        "</body></html>"
    )
    regex_res = validate_html(regex_html)
    assert regex_res["verified"] is True
    assert regex_res["status"] == "PASS"

    broken_brace = VALID_DEMO_HTML.replace("render(0);", "function broken() { if (true) { render(0);")
    bad_res = validate_html(broken_brace)
    assert bad_res["verified"] is False
    assert bad_res["status"] == "FAIL"
    assert any(c["name"] == "script_syntax" and not c["passed"] for c in bad_res["checks"])

    no_controls = "<!doctype html><html><body><h1>Static page only " + ("x" * 200) + "</h1><script>const a = 1;</script></body></html>"
    nc_res = validate_html(no_controls)
    assert nc_res["verified"] is False
    assert any(c["name"] == "interactive_controls" and not c["passed"] for c in nc_res["checks"])

    # Issue #6: Never fake PASS for blocked or unavailable sandbox reports
    blocked = auto_val(
        "coding",
        {"description": "实现安全复制"},
        sandbox_report={
            "overallStatus": "BLOCK",
            "environmentStatus": "STATIC_BLOCKED",
            "durationMs": 12,
            "stages": {"stage1": {"stage": "stage1_lint", "status": "BLOCK", "message": "缺少 Makefile"}},
        },
    )
    assert blocked["verified"] is False
    assert blocked["status"] == "FAIL"

    env_unavail = auto_val(
        "practice",
        {"description": "CTF 题目"},
        sandbox_report={
            "overallStatus": "ENVIRONMENT_UNAVAILABLE",
            "environmentStatus": "DOCKER_UNAVAILABLE",
            "durationMs": 8,
            "stages": {"stage3": {"stage": "stage3_sandbox_positive", "status": "SKIP"}},
        },
    )
    assert env_unavail["verified"] is False
    assert env_unavail["status"] == "WARN"

    plan_only_sim = auto_val("attack-defense-scene", {"outline": ["阶段1"]})
    assert plan_only_sim["verified"] is False
    assert plan_only_sim["status"] == "UNVERIFIED"


def test_detect_interactive_demo_request_handles_skills_prompts_and_plan_confirmation(monkeypatch):
    cp = _load_course_policy()
    detect = cp["detect_interactive_demo_request"]

    # Plan-first prompt should NOT prematurely execute
    turn1_prompt = "请制作一个 60 秒交互式 Three.js 三维教学演示《安全字符串攻防：一字节之外》，请先给一个生成方案"
    assert detect(turn1_prompt) is None

    # Follow-up confirmation after assistant demo plan MUST trigger interactive demo & carry forward plan
    prior_messages = [
        {"role": "user", "content": turn1_prompt},
        {
            "role": "assistant",
            "content": "## 生成方案：《安全字符串攻防：一字节之外》\n采用单文件 HTML5 + Three.js 场景，包含 4 个分镜时间轴与内存越界可视化。",
        },
    ]
    for reply in ("就按这个执行。", "按这个执行", "按这个生成", "开始生成", "确认执行", "好的，开始"):
        matched = detect(reply, prior_messages=prior_messages)
        assert matched is not None, f"Expected confirmation match for {reply!r}"
        assert matched["fromConfirmation"] is True
        assert matched["artifactType"] == "simulation"
        assert "安全字符串攻防：一字节之外" in matched["prompt"]
        assert "4 个分镜时间轴" in matched["prompt"]

    # Confirmation without a demo plan in history must NOT falsely trigger demo generation
    unrelated_prior = [
        {"role": "user", "content": "帮我总结一下课程安排"},
        {"role": "assistant", "content": "建议按第1周导论、第2周汇编的顺序安排教学。"},
    ]
    assert detect("就按这个执行。", prior_messages=unrelated_prior) is None

    # Direct skill / prompt detection
    by_skill = detect("讲解虚拟内存分页", skill="simulation")
    assert by_skill is not None and by_skill["artifactType"] == "simulation"

    by_slash = detect("/attack-defense-scene SQL注入攻防过程")
    assert by_slash is not None and by_slash["artifactType"] == "attack-defense-scene"

    by_nl = detect("请帮我生成一个互动演示，展示堆内存分配与释放")
    assert by_nl is not None and by_nl["artifactType"] == "simulation"

    # Course policy classifies & allows standalone (dojo_id=None) interactiveDemo jobs
    monkeypatch.setenv("AISECEDU_ORDINARY_PROJECTS", "true")
    standalone_payload = {"prompt": "就按这个执行。", "interactiveDemo": {"brief": "test", "title": "demo"}}
    assert cp["classify"]("agent.chat", standalone_payload) == "interactive-demo"
    standalone_job = SimpleNamespace(
        kind="agent.chat",
        dojo_id=None,
        thread_id="thread_80fd53f3f0e646ca88e95d68b444af8e",
        action_id=None,
        payload=standalone_payload,
    )
    assert cp["valid"](standalone_job) is True
    cp["require_consumer"](standalone_job, "teacherDshText")


def test_stream_build_turn_payload_routes_standalone_demo_and_confirmation_never_dsh_text():
    cp = _load_course_policy()
    tw = _load_teaching_workshop()

    prior_rows = [
        SimpleNamespace(
            role="user",
            content="请制作一个 60 秒交互式 Three.js 三维教学演示《安全字符串攻防：一字节之外》，请先给一个生成方案",
        ),
        SimpleNamespace(
            role="assistant",
            content="## 方案：《安全字符串攻防：一字节之外》\n使用单文件 HTML 三维内存网格与时间轴控件演示 strcpy 越界写入。",
        ),
    ]

    ns = {
        "HARNESS_VERSION": "v4",
        "submission_fingerprint": lambda _b: "fp",
        "scrub_payload": lambda x: x,
        "execution_mode": lambda b: b.get("executionMode") or "auto",
        "course_policy": SimpleNamespace(**cp),
        "teaching_workshop": SimpleNamespace(**tw),
        "teacher_dsh_chat": SimpleNamespace(
            PIN="teacherDshText",
            DOCUMENT_FORMATS="teacherDshDocumentFormats",
            enabled=lambda: True,
            admit=lambda *_a, **_kw: {"model": "deepseek-v4.1-flash", "formats": []},
        ),
        "_recent_thread_messages_for_intent": lambda *_a, **_kw: [
            {"role": r.role, "content": r.content} for r in prior_rows
        ],
    }
    _load_ast_module(
        "dojo_plugin/api/v1/teaching_routes/stream.py",
        ns,
        only_names={"_build_turn_job_payload"},
    )
    build_payload = ns["_build_turn_job_payload"]

    thread = SimpleNamespace(id="thread_80fd53f3", dojo_id=None, module_index=None, phase="plan", context={})
    user_msg = SimpleNamespace(id=20, content="就按这个执行。", parent_message_id=19, branch_index=0)
    asst_msg = SimpleNamespace(id=21)

    job_payload = build_payload(thread, user_msg, asst_msg, {"content": "就按这个执行。"}, [])
    assert "teacherDshText" not in job_payload
    assert job_payload["executionMode"] == "execute"
    assert job_payload["artifactType"] == "simulation"
    assert "interactiveDemo" in job_payload
    assert job_payload["interactiveDemo"]["fromConfirmation"] is True
    assert "安全字符串攻防：一字节之外" in job_payload["interactiveDemo"]["title"]
    assert "strcpy 越界写入" in job_payload["interactiveDemo"]["brief"]

    # Verify both /turns/stream and /stream-turns routes are declared in stream.py
    stream_src = (ROOT / "dojo_plugin/api/v1/teaching_routes/stream.py").read_text(encoding="utf-8")
    assert '/threads/<string:thread_id>/turns/stream' in stream_src
    assert '/threads/<string:thread_id>/stream-turns' in stream_src


def test_runtime_launch_allows_standalone_and_legacy_simulations():
    runtime_src = (ROOT / "dojo_plugin/api/v1/teaching_routes/runtime_host.py").read_text(encoding="utf-8")
    assert "当前联调站只开放已校验的教学仿真" not in runtime_src
    assert "Teaching previews are not enabled in this course" not in runtime_src
    assert "attack-defense-scene" in runtime_src
    assert "interactive-lesson" in runtime_src


def test_heartbeat_emits_live_sse_tool_progress():
    sb_spec = importlib.util.spec_from_file_location("test_stream_bus_mod", ROOT / "dojo_plugin/agent_runtime/stream_bus.py")
    stream_bus = importlib.util.module_from_spec(sb_spec)
    sb_spec.loader.exec_module(stream_bus)

    mem = stream_bus.InMemoryStreamBackend()
    stream_bus.set_stream_redis_client(mem)
    try:
        fake_pkg = ModuleType("_hb_pkg")
        fake_sb = ModuleType("_hb_pkg.stream_bus")
        fake_sb.publish_tool_progress = stream_bus.publish_tool_progress
        sys.modules["_hb_pkg"] = fake_pkg
        sys.modules["_hb_pkg.stream_bus"] = fake_sb

        job = SimpleNamespace(
            id="job_demo_1",
            thread_id="thread_demo_1",
            stage="queued",
            progress=0,
            heartbeat=None,
            lease_expires=None,
            updated=None,
            payload={
                "assistantMessageId": 88,
                "artifactType": "simulation",
                "interactiveDemo": {"artifactType": "simulation", "title": "安全字符串攻防"},
            },
        )
        events = []
        ns = {
            "__package__": "_hb_pkg",
            "datetime": datetime,
            "assert_job_lease": lambda j: j,
            "_job_cancellation_requested": lambda _j: False,
            "_runtime_job_lease_seconds": lambda _j: 120,
            "append_job_event": lambda j, st, status, msg: events.append((st, status, msg)),
            "_sync_candidate_generation_card": lambda _j: None,
            "db": SimpleNamespace(session=SimpleNamespace(commit=lambda: None)),
            "JobCanceled": RuntimeError,
        }
        _load_ast_module("dojo_plugin/agent_runtime/jobs_views.py", ns, only_names={"heartbeat"})
        ns["heartbeat"](
            job,
            stage="generating",
            progress=45,
            message="2/4 生成三维/交互演示页面",
            step_index=2,
            step_total=4,
        )

        entries, _ = stream_bus.read_stream_entries_after_offset("thread_demo_1", 0, client=mem)
        assert len(entries) == 1
        assert entries[0]["event"] == "tool.progress"
        env = entries[0]["envelope"]
        assert env["stage"] == "generating"
        assert env["progress"] == 45
        assert env["percent"] == 45
        assert env["label"] == "2/4 生成三维/交互演示页面"
        assert env["message"] == "2/4 生成三维/交互演示页面"
        assert env["stepIndex"] == 2
        assert env["stepTotal"] == 4
        assert env["artifactType"] == "simulation"
        assert env["title"] == "安全字符串攻防"
        assert env["turnMessageId"] == 88
    finally:
        stream_bus.set_stream_redis_client(None)
        sys.modules.pop("_hb_pkg.stream_bus", None)
        sys.modules.pop("_hb_pkg", None)


def test_execute_interactive_demo_turn_auto_repairs_and_persists_artifact_and_file(tmp_path, monkeypatch):
    Base = declarative_base()

    class TeachingArtifacts(Base):
        __tablename__ = "teaching_artifacts"
        id = Column(String, primary_key=True)
        owner_id = Column(Integer)
        dojo_id = Column(Integer)
        module_index = Column(Integer)
        artifact_type = Column(String)
        title = Column(String)
        status = Column(String)
        current_revision = Column(Integer, default=1)
        updated = Column(DateTime, default=datetime.datetime.utcnow)

    class TeachingArtifactRevisions(Base):
        __tablename__ = "teaching_artifact_revisions"
        id = Column(String, primary_key=True, default=lambda: "rev_" + uuid.uuid4().hex[:12])
        artifact_id = Column(String)
        revision = Column(Integer)
        parent_revision = Column(Integer)
        created_by = Column(Integer)
        source_message_id = Column(Integer)
        instruction = Column(Text)
        content = Column(JSON)
        content_hash = Column(String)
        source_refs = Column(JSON)
        validation = Column(JSON)

    class TeachingAgentThreads(Base):
        __tablename__ = "teaching_agent_threads"
        id = Column(String, primary_key=True)
        active_artifact_id = Column(String)
        active_artifact_revision = Column(Integer)

    class TeachingAgentMessages(Base):
        __tablename__ = "teaching_agent_messages"
        id = Column(Integer, primary_key=True)
        thread_id = Column(String)
        role = Column(String)
        content = Column(Text)
        artifact_revision_id = Column(String)
        metadata_json = Column(JSON)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(bind=engine))
    for cls in (TeachingArtifacts, TeachingArtifactRevisions, TeachingAgentThreads, TeachingAgentMessages):
        cls.query = session.query_property()

    thread = TeachingAgentThreads(id="thread_80fd53f3")
    asst_msg = TeachingAgentMessages(id=501, thread_id="thread_80fd53f3", role="assistant", content="", metadata_json={})
    session.add_all([thread, asst_msg])
    session.commit()

    # Load files.py standalone to verify real .html file persistence
    files_spec = importlib.util.spec_from_file_location("test_files_mod", ROOT / "dojo_plugin/agent_runtime/files.py")
    files_mod = importlib.util.module_from_spec(files_spec)
    files_spec.loader.exec_module(files_mod)
    monkeypatch.setattr(files_mod, "_storage_root", lambda: (tmp_path / "agent-files").resolve())

    # Fake module tree for relative imports inside execute_interactive_demo_turn
    pkg_root = ModuleType("_demo_exec_root")
    pkg_models = ModuleType("_demo_exec_root.models")
    pkg_models.TeachingArtifacts = TeachingArtifacts
    pkg_models.TeachingArtifactRevisions = TeachingArtifactRevisions
    pkg_models.TeachingAgentThreads = TeachingAgentThreads
    pkg_ar = ModuleType("_demo_exec_root.agent_runtime")
    pkg_art = ModuleType("_demo_exec_root.agent_runtime.artifacts")
    cards = []
    pkg_art.add_card = lambda msg, **kw: cards.append((msg.id, kw))
    pkg_art.content_hash = lambda obj: hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    pkg_files = ModuleType("_demo_exec_root.agent_runtime.files")
    pkg_files.persist_agent_deliverables = files_mod.persist_agent_deliverables
    pkg_files.public_agent_file = files_mod.public_agent_file
    pkg_jobs = ModuleType("_demo_exec_root.agent_runtime.jobs")
    pkg_jobs.JobCanceled = type("JobCanceled", (RuntimeError,), {})
    pkg_jobs.PermanentJobError = type("PermanentJobError", (ValueError,), {})
    pkg_jobs.RuntimeJobError = type("RuntimeJobError", (RuntimeError,), {"__init__": lambda self, m, category="service": RuntimeError.__init__(self, m)})
    pkg_common = ModuleType("_demo_exec_root.agent_runtime.jobs_common")
    pkg_common._agent_message_for_job = lambda _j: asst_msg
    pkg_common._job_cancellation_requested = lambda _j: False
    pkg_common.assert_job_lease = lambda j: j
    pkg_payloads = ModuleType("_demo_exec_root.agent_runtime.jobs_payloads")
    pkg_payloads._record_invocation = lambda *_a, **_kw: SimpleNamespace(artifact_revision_id=None)
    progress_log = []
    pkg_views = ModuleType("_demo_exec_root.agent_runtime.jobs_views")
    pkg_views.heartbeat = lambda j, **kw: (progress_log.append(kw), j)[1]

    fake_ctfd = ModuleType("CTFd")
    fake_ctfd_models = ModuleType("CTFd.models")
    fake_ctfd_models.db = SimpleNamespace(session=session)

    for name, mod in {
        "_demo_exec_root": pkg_root,
        "_demo_exec_root.models": pkg_models,
        "_demo_exec_root.agent_runtime": pkg_ar,
        "_demo_exec_root.agent_runtime.artifacts": pkg_art,
        "_demo_exec_root.agent_runtime.files": pkg_files,
        "_demo_exec_root.agent_runtime.jobs": pkg_jobs,
        "_demo_exec_root.agent_runtime.jobs_common": pkg_common,
        "_demo_exec_root.agent_runtime.jobs_payloads": pkg_payloads,
        "_demo_exec_root.agent_runtime.jobs_views": pkg_views,
        "CTFd": fake_ctfd,
        "CTFd.models": fake_ctfd_models,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)

    tw = _load_teaching_workshop()
    tw["__package__"] = "_demo_exec_root.agent_runtime"

    # Attempt 1 returns broken JS (unbalanced brace); Attempt 2 returns valid playable HTML
    llm_calls = []

    def fake_call_demo_llm(messages, *, job=None, timeout=(10, 180)):
        llm_calls.append(messages)
        if len(llm_calls) == 1:
            broken = VALID_DEMO_HTML.replace("render(0);", "function broken() { if (true) {")
            return f"```html\n{broken}\n```", "deepseek-v4.1-flash", "deepseek-direct", {"prompt_tokens": 100, "completion_tokens": 200, "total_tokens": 300}
        return VALID_DEMO_HTML, "deepseek-v4.1-flash", "deepseek-direct", {"prompt_tokens": 120, "completion_tokens": 220, "total_tokens": 340}

    tw["_call_demo_llm"] = fake_call_demo_llm
    exec_fn = tw["execute_interactive_demo_turn"]
    exec_fn.__globals__["__package__"] = "_demo_exec_root.agent_runtime"

    demo_spec = tw["admit_interactive_demo"](
        "原始需求：安全字符串攻防\n\n已确认的生成方案：4 个分镜演示《安全字符串攻防：一字节之外》",
        artifact_type="simulation",
        from_confirmation=True,
        dojo_id=None,
    )
    job = SimpleNamespace(
        id="job_1c8fefa2fa8d47178ba8fc2e16ec432b",
        owner_id=101,
        dojo_id=None,
        module_index=None,
        thread_id="thread_80fd53f3",
        kind="agent.chat",
        created=datetime.datetime.utcnow(),
        payload={"prompt": "就按这个执行。", "assistantMessageId": 501, tw["DEMO_PIN"]: demo_spec},
    )

    result = exec_fn(job)
    assert len(llm_calls) == 2
    stages = [entry["stage"] for entry in progress_log]
    assert stages == ["designing", "generating", "validating", "repairing", "complete"]
    assert progress_log[0]["message"].startswith("1/4")
    assert progress_log[1]["message"].startswith("2/4")
    assert progress_log[2]["message"].startswith("3/4")
    assert progress_log[-1]["message"].startswith("4/4")

    assert result["artifactId"] == "artifact_1c8fefa2fa8d47178ba8fc2e16ec432b"
    assert result["artifactType"] == "simulation"
    assert result["autoOpenCanvas"] is False
    assert result["previewUrl"] == "/pwncollege_api/v1/teaching/artifacts/artifact_1c8fefa2fa8d47178ba8fc2e16ec432b/preview?revision=1"
    assert result["autoValidation"]["verified"] is True
    assert result["autoValidation"]["status"] == "PASS"
    assert result["downloadUrl"].startswith("/pwncollege_api/v1/teaching/jobs/job_1c8fefa2fa8d47178ba8fc2e16ec432b/files/file_")
    assert len(result["deliverableFiles"]) == 1

    saved_art = TeachingArtifacts.query.filter_by(id=result["artifactId"]).first()
    assert saved_art is not None
    assert saved_art.dojo_id is None
    assert saved_art.status == "READY"
    assert saved_art.title == "安全字符串攻防：一字节之外"

    saved_rev = TeachingArtifactRevisions.query.filter_by(artifact_id=saved_art.id, revision=1).first()
    assert saved_rev is not None
    assert saved_rev.content["lesson"]["artifacts"][0]["content"]["html"] == VALID_DEMO_HTML.strip()
    assert saved_rev.validation["autoValidation"]["verified"] is True

    assert asst_msg.artifact_revision_id == saved_rev.id
    bindings = asst_msg.metadata_json["artifactBindings"]
    assert len(bindings) == 1
    assert bindings[0]["previewUrl"] == result["previewUrl"]
    assert bindings[0]["autoOpenCanvas"] is False
    assert bindings[0]["autoValidation"]["verified"] is True
    assert len(cards) == 1
