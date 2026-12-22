from __future__ import annotations

import ast
import datetime
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, request


ROOT = Path(__file__).resolve().parents[1]


def _exec_file_body(rel_path: str, ns: dict) -> None:
    src = (ROOT / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=rel_path)
    nodes = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), rel_path, "exec"), ns)


def _load_tutor_stream_helpers() -> dict:
    ns = {
        "__name__": "test_tutor_stream_helpers",
        "datetime": datetime,
        "hashlib": __import__("hashlib"),
        "json": __import__("json"),
        "logging": __import__("logging"),
        "re": __import__("re"),
        "time": __import__("time"),
        "uuid": __import__("uuid"),
        "Iterable": object,
        "Iterator": object,
        "requests": SimpleNamespace(),
        "Users": SimpleNamespace(),
        "db": SimpleNamespace(session=SimpleNamespace(commit=lambda: None)),
        "clear_fast_job_cancel": lambda *_a, **_k: None,
        "force_close_http_response": lambda *_a, **_k: None,
        "is_fast_job_canceled": lambda *_a, **_k: False,
        "publish_message_delta": lambda *_a, **_k: None,
        "publish_message_done": lambda *_a, **_k: None,
        "publish_reasoning_done": lambda *_a, **_k: None,
        "publish_reasoning_start": lambda *_a, **_k: None,
        "publish_stream_aborted": lambda *_a, **_k: None,
        "publish_stream_error": lambda *_a, **_k: None,
        "watch_fast_cancel": lambda *_a, **_k: None,
        "DOJO_AI_API_KEY": "",
        "DOJO_AI_BASE_URL": "",
        "DOJO_AI_ENABLED": False,
        "DOJO_AI_TIMEOUT_SECONDS": 30,
        "HARNESS_DEEPSEEK_MODEL": "deepseek-chat",
        "LearningAttempts": SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_k: SimpleNamespace(count=lambda: 1))),
        "LearningChallengeProfiles": SimpleNamespace(),
        "LearningEvidenceEvents": SimpleNamespace(),
        "LearningGuideMessages": SimpleNamespace(),
        "LearningGuideThreads": SimpleNamespace(),
        "LearningTutorMessages": SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_k: SimpleNamespace(count=lambda: 0))),
        "get_http_session": lambda: None,
        "release_db_session": lambda: None,
        "attempt_agent_context": lambda *_a, **_k: {},
        "learning_profile_context": lambda *_a, **_k: {},
        "redact_text": lambda v, limit=500: str(v or "")[:limit],
        "verify_evidence_chain": lambda _e: True,
        "tutor_model_input": lambda q, l, o: {"question": q},
        "tutor_observations": lambda *_a, **_k: [],
        "tutor_offline_hint": lambda *_a, **_k: "hint",
        "tutor_progress_count": lambda events, verified: len(events) if verified else 0,
    }
    _exec_file_body("dojo_plugin/learning/tutor_stream.py", ns)
    return ns


def test_adaptive_hint_depth_scales_with_turns_failures_and_time():
    ns = _load_tutor_stream_helpers()
    compute = ns["compute_adaptive_hint_level"]
    attempt = SimpleNamespace(id="att_1", user_id=7, challenge_id=1459, mode="PRACTICE", data={})

    assert compute(attempt, prior_turns=0, failed_attempts=0, elapsed_minutes=2) == 0
    assert compute(attempt, prior_turns=1, failed_attempts=0, elapsed_minutes=2) == 1
    assert compute(attempt, prior_turns=0, failed_attempts=0, elapsed_minutes=2, has_diagnostic=True) == 1
    assert compute(attempt, prior_turns=2, failed_attempts=1, elapsed_minutes=10) == 2
    assert compute(attempt, prior_turns=3, failed_attempts=2, elapsed_minutes=20) == 4
    assert compute(attempt, prior_turns=6, failed_attempts=5, elapsed_minutes=60) == 4

    exam_attempt = SimpleNamespace(id="att_exam", user_id=7, challenge_id=1459, mode="EXAM", data={})
    assert compute(exam_attempt, prior_turns=6, failed_attempts=5, elapsed_minutes=60) == 1
    assert compute(attempt, prior_turns=6, failed_attempts=5, elapsed_minutes=60, high_stakes=True) == 1


def test_resolve_adaptive_hint_level_handles_auto_and_explicit():
    ns = _load_tutor_stream_helpers()
    resolve = ns["resolve_adaptive_hint_level"]
    attempt = SimpleNamespace(
        id="att_2",
        user_id=7,
        challenge_id=1459,
        mode="PRACTICE",
        data={},
        started=datetime.datetime.utcnow() - datetime.timedelta(minutes=20),
    )

    assert resolve("auto", attempt, events=[object(), object()], verified=True) == 1
    assert resolve(None, attempt, has_diagnostic=True) == 1
    assert resolve("H3", attempt) == 3
    assert resolve("H4", attempt, high_stakes=True) == 1


def test_legacy_tutor_route_allows_metadata_and_blocks_raw_images():
    src = (ROOT / "dojo_plugin/api/v1/learning_routes/student_and_tutor.py").read_text(encoding="utf-8")
    assert '"guidanceLevel"' in src
    assert '"hintLevel"' in src
    assert '"dojo"' in src
    assert '"image"' not in src.split("allowed_keys = {")[1].split("}")[0]


def test_grading_preflight_distinguishes_flag_vs_workspace_coding():
    challenges_by_id: dict[int, SimpleNamespace] = {}
    rubrics_by_id: dict[int, SimpleNamespace] = {}

    class _FakeChalQuery:
        @staticmethod
        def filter_by(challenge_id=None, **_kwargs):
            return SimpleNamespace(first=lambda: challenges_by_id.get(challenge_id))

    class _FakeNamespace:
        def route(self, *_a, **_k):
            return lambda cls: cls

    ns = {
        "__name__": "test_grading_preflight",
        "hashlib": __import__("hashlib"),
        "json": __import__("json"),
        "Response": object,
        "request": SimpleNamespace(args={}),
        "stream_with_context": lambda x: x,
        "Namespace": lambda *_a, **_k: _FakeNamespace(),
        "Resource": object,
        "db": SimpleNamespace(session=SimpleNamespace()),
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: SimpleNamespace(id=1, type="user"),
        "enqueue_job": lambda *_a, **_k: None,
        "publish_pending_outbox": lambda *_a, **_k: None,
        "preflight_workspace_artifacts": lambda _root, spec: {
            "artifacts": [
                {"relativePath": item["relative_path"], "state": "missing"}
                for item in (spec.get("collect_paths") or [])
            ],
            "requiredCount": len(spec.get("collect_paths") or []),
            "runtime": spec.get("runtime", "linux_container"),
        },
        "sign_evidence_bundle": lambda _b: "sig",
        "fetch_student_published_grades": lambda *_a, **_k: [],
        "GradingMaterialAnchors": SimpleNamespace(),
        "GradingRubricVersions": SimpleNamespace(),
        "GradingRuns": SimpleNamespace(),
        "grading_id": lambda p: f"{p}_1",
        "normalize_disclosure_mode": lambda m: m or "IMMEDIATE_COACHING",
        "project_report_for_disclosure": lambda r, *_a, **_k: r,
        "build_appeal_record": lambda *_a, **_k: {},
        "execute_grading_run_pipeline": lambda *_a, **_k: {},
        "format_grading_sse_frame": lambda *_a, **_k: "",
        "publish_grading_stage_event": lambda *_a, **_k: None,
        "read_grading_run_events": lambda *_a, **_k: [],
        "DojoAdmins": SimpleNamespace(),
        "DojoChallenges": SimpleNamespace(query=_FakeChalQuery()),
        "Dojos": SimpleNamespace(),
        "LearningAppeals": SimpleNamespace(),
        "LearningAttempts": SimpleNamespace(),
        "LearningAuditEvents": SimpleNamespace(),
        "is_preview_student_active": lambda: False,
    }
    _exec_file_body("dojo_plugin/api/v1/grading.py", ns)
    ns["_active_rubric_for_challenge"] = lambda cid: rubrics_by_id.get(cid)

    challenges_by_id[1459] = SimpleNamespace(
        challenge_id=1459,
        module=SimpleNamespace(id="reverse-debugging"),
        data={"runtime_environment": "windows2000"},
    )
    rubrics_by_id[1459] = SimpleNamespace(
        id="rubv_win_flag",
        scoring_mode="SINGLE_TRACK",
        disclosure_mode="IMMEDIATE_COACHING",
        dsl_json={"harvest_spec": {"runtime": "windows_vm", "collect_paths": []}},
    )

    win_flag = ns["_preflight_payload"](None, 1459)
    assert win_flag["challengeSubmissionMode"] == "flag"
    assert win_flag["supportsWorkspaceHarvest"] is False
    assert win_flag["supportsFlagFastTrack"] is True

    challenges_by_id[1508] = SimpleNamespace(
        challenge_id=1508,
        module=SimpleNamespace(id="secure-coding"),
        data={"runtime_environment": "linux"},
    )
    rubrics_by_id[1508] = SimpleNamespace(
        id="rubv_coding",
        scoring_mode="DUAL_TRACK",
        disclosure_mode="IMMEDIATE_COACHING",
        dsl_json={"harvest_spec": {"runtime": "linux_container", "collect_paths": []}},
    )

    coding_lab = ns["_preflight_payload"](None, 1508)
    assert coding_lab["challengeSubmissionMode"] == "workspace_coding"
    assert coding_lab["supportsWorkspaceHarvest"] is True
    assert coding_lab["supportsFlagFastTrack"] is True

    challenges_by_id[2001] = SimpleNamespace(
        challenge_id=2001,
        module=SimpleNamespace(id="pwn-intro"),
        data={"runtime_environment": "linux"},
    )
    rubrics_by_id[2001] = None
    linux_flag = ns["_preflight_payload"](None, 2001)
    assert linux_flag["challengeSubmissionMode"] == "flag"
    assert linux_flag["supportsWorkspaceHarvest"] is False

    challenges_by_id[2002] = SimpleNamespace(
        challenge_id=2002,
        module=SimpleNamespace(id="custom-lab"),
        data={"runtime_environment": "linux"},
    )
    rubrics_by_id[2002] = SimpleNamespace(
        id="rubv_collect",
        scoring_mode="SINGLE_TRACK",
        disclosure_mode="IMMEDIATE_COACHING",
        dsl_json={"harvest_spec": {"collect_paths": [{"id": "c1", "relative_path": "solution.c"}]}},
    )
    harvest_lab = ns["_preflight_payload"](None, 2002)
    assert harvest_lab["challengeSubmissionMode"] == "workspace_coding"
    assert harvest_lab["supportsWorkspaceHarvest"] is True


def test_coursera_resume_state_and_syllabus_unify_resource_ids_without_500():
    app = Flask(__name__)

    class _StrictResourceQuery:
        def __init__(self, rows):
            self._rows = list(rows)

        def filter_by(self, **kwargs):
            if "id" in kwargs:
                raise RuntimeError("Entity DojoResources has no property 'id'")
            matched = [
                r for r in self._rows if all(getattr(r, k, None) == v for k, v in kwargs.items())
            ]
            return _StrictResourceQuery(matched)

        def order_by(self, *_args):
            return _StrictResourceQuery(sorted(self._rows, key=lambda r: (r.module_index, r.resource_index)))

        def all(self):
            return list(self._rows)

        def first(self):
            return self._rows[0] if self._rows else None

    class _SimpleQuery:
        def __init__(self, rows):
            self._rows = rows

        def filter_by(self, **kwargs):
            matched = [
                r for r in self._rows if all(getattr(r, k, None) == v for k, v in kwargs.items())
            ]
            return _SimpleQuery(matched)

        def filter(self, *_args):
            return self

        def order_by(self, *_args):
            return self

        def group_by(self, *_args):
            return self

        def all(self):
            return list(self._rows)

        def first(self):
            return self._rows[0] if self._rows else None

        def scalar(self):
            return 0

    dojo_obj = SimpleNamespace(
        dojo_id=3839952,
        reference_id="ollydbg-practice~003a97d0",
        id="ollydbg-practice",
        name="软件安全实践",
        official=True,
        password=None,
        data={},
        is_admin=lambda _u: False,
    )
    module_obj = SimpleNamespace(dojo_id=3839952, module_index=0, id="reverse-debugging", name="逆向调试")
    res_rows = [
        SimpleNamespace(dojo_id=3839952, module_index=0, resource_index=0, type="markdown", name="OllyDbg 导学"),
        SimpleNamespace(dojo_id=3839952, module_index=0, resource_index=1, type="lecture", name="汇编讲义"),
    ]
    chal_rows = [
        SimpleNamespace(
            dojo_id=3839952,
            module_index=0,
            challenge_index=0,
            id="ollydbg-auth",
            name="第一次实验：Ollydbg程序分析",
            challenge_id=1459,
            required=True,
        )
    ]
    progress_rows: list = []

    class _FakeCol:
        def desc(self):
            return self

        def __ge__(self, _other):
            return True

        def __eq__(self, _other):
            return True

    class _FakeProgress:
        user_id = _FakeCol()
        dojo_id = _FakeCol()
        module_index = _FakeCol()
        item_type = _FakeCol()
        item_id = _FakeCol()
        time_spent_sec = _FakeCol()
        last_accessed_at = _FakeCol()
        query = _SimpleQuery(progress_rows)

        def __init__(self, **kwargs):
            self.id = len(progress_rows) + 1
            for k, v in kwargs.items():
                setattr(self, k, v)

    class _FakeDojos:
        dojo_id = SimpleNamespace()
        query = _SimpleQuery([dojo_obj])

        @staticmethod
        def from_id(ref):
            return _SimpleQuery([dojo_obj] if ref == dojo_obj.reference_id else [])

    class _FakeDojoModules:
        module_index = SimpleNamespace()
        query = _SimpleQuery([module_obj])

    class _FakeDojoResources:
        module_index = SimpleNamespace()
        resource_index = SimpleNamespace()
        query = _StrictResourceQuery(res_rows)

    class _FakeDojoChallenges:
        module_index = SimpleNamespace()
        challenge_index = SimpleNamespace()
        query = _SimpleQuery(chal_rows)

    class _FakeEmptyModel:
        id = SimpleNamespace()
        user_id = SimpleNamespace()
        dojo_id = SimpleNamespace(is_=lambda _x: True)
        module_index = SimpleNamespace()
        item_id = SimpleNamespace()
        archived_at = SimpleNamespace(is_=lambda _x: True)
        challenge_id = SimpleNamespace(in_=lambda _x: True)
        query = _SimpleQuery([])

    registered_routes = {}

    class _FakeLearningNs:
        def route(self, path):
            def _dec(cls):
                registered_routes[path] = cls
                return cls

            return _dec

    fake_user = SimpleNamespace(id=42, type="user")
    fake_db = SimpleNamespace(
        session=SimpleNamespace(
            add=lambda row: progress_rows.append(row),
            commit=lambda: None,
            rollback=lambda: None,
            query=lambda *_a: _SimpleQuery([]),
        )
    )

    ns = {
        "__name__": "test_coursera_api",
        "datetime": datetime,
        "hashlib": __import__("hashlib"),
        "json": __import__("json"),
        "re": __import__("re"),
        "quote": __import__("urllib.parse").parse.quote,
        "abort": lambda code: (_ for _ in ()).throw(RuntimeError(f"abort {code}")),
        "request": request,
        "Resource": object,
        "func": SimpleNamespace(coalesce=lambda *a: None, sum=lambda *a: None, count=lambda *a: None),
        "or_": lambda *a: None,
        "text": lambda s: s,
        "Solves": _FakeEmptyModel,
        "Users": _FakeEmptyModel,
        "db": fake_db,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: fake_user,
        "redact_text": lambda v, limit=500: str(v or "")[:limit],
        "scrub_payload": lambda v: v,
        "is_supported_exercise": lambda _c: True,
        "DojoAdmins": _FakeEmptyModel,
        "DojoChallenges": _FakeDojoChallenges,
        "DojoModules": _FakeDojoModules,
        "DojoResources": _FakeDojoResources,
        "DojoUsers": _FakeEmptyModel,
        "Dojos": _FakeDojos,
        "LearningEvidenceEvents": _FakeEmptyModel,
        "LearningItemProgress": _FakeProgress,
        "LearningWeeklyGoals": _FakeEmptyModel,
        "LessonAnchorDiscussions": _FakeEmptyModel,
        "LessonCheckpointResponses": _FakeEmptyModel,
        "LessonCheckpoints": _FakeEmptyModel,
        "StudentCourseNotes": _FakeEmptyModel,
        "is_preview_student_active": lambda: False,
        "preview_write_payload": lambda extra=None: {"success": True, **(extra or {})},
        "get_current_container": lambda _u: None,
        "get_redis": lambda **_k: (_ for _ in ()).throw(RuntimeError("no-redis")),
        "singleflight_swr": lambda _key, _ttl, fn: fn(),
        "learning_namespace": _FakeLearningNs(),
    }
    _exec_file_body("dojo_plugin/api/v1/learning_routes/coursera_api.py", ns)

    resume_res = registered_routes["/resume-state"]()
    syllabus_res = registered_routes["/syllabus-progress/<string:dojo>"]()

    with app.test_request_context(
        "/pwncollege_api/v1/learning/resume-state",
        method="PATCH",
        json={
            "dojo": "ollydbg-practice~003a97d0",
            "moduleIndex": 0,
            "itemType": "resource",
            "itemId": "resource-1",
            "status": "COMPLETED",
        },
    ):
        patch_out = resume_res.patch()
        assert patch_out["success"] is True
        assert patch_out["item"]["itemId"] == "res-0"
        assert patch_out["item"]["status"] == "COMPLETED"

    with app.test_request_context("/pwncollege_api/v1/learning/resume-state", method="GET"):
        get_out = resume_res.get()
        assert get_out["success"] is True
        assert get_out["nextItem"]["itemId"] == "res-0"
        assert get_out["nextItem"]["title"] == "OllyDbg 导学"
        assert get_out["nextItem"]["href"] == "/learn/ollydbg-practice~003a97d0/reverse-debugging/resource/res-0"

    with app.test_request_context(
        "/pwncollege_api/v1/learning/resume-state",
        method="PATCH",
        json={
            "dojo": "ollydbg-practice~003a97d0",
            "moduleIndex": 0,
            "itemType": "slide",
            "itemId": "res-1",
            "status": "COMPLETED",
        },
    ):
        slide_out = resume_res.patch()
        assert slide_out["success"] is True
        assert slide_out["item"]["itemId"] == "res-1"

    with app.test_request_context("/pwncollege_api/v1/learning/syllabus-progress/ollydbg-practice~003a97d0"):
        syl_out = syllabus_res.get("ollydbg-practice~003a97d0")
        assert syl_out["success"] is True
        items = syl_out["modules"][0]["items"]
        by_id = {it["itemId"]: it for it in items}
        assert by_id["res-0"]["status"] == "COMPLETED"
        assert by_id["res-1"]["status"] == "COMPLETED"
        assert syl_out["completedCount"] == 2


def test_learn_three_segment_route_not_shadowed_and_module_ssr_contracts():
    learning_src = (ROOT / "dojo_plugin/pages/learning.py").read_text(encoding="utf-8")
    dojo_src = (ROOT / "dojo_plugin/pages/dojo.py").read_text(encoding="utf-8")
    module_html = (ROOT / "dojo_theme/templates/module.html").read_text(encoding="utf-8")
    primitives_css = (ROOT / "packages/xuanjia-ui-kernel/styles/primitives.css").read_text(encoding="utf-8")

    assert '@learning.route("/learn/<dojo>/<module>")' in learning_src
    assert 'defaults={"item_type": None, "item_id": None}' not in learning_src
    assert "active_item_id=resolved_id" in learning_src

    assert 'if dojo == "learn" and subpath is not None:' in dojo_src
    assert "LearningItemProgress.query.filter_by" in dojo_src
    assert "resource_progress=resource_progress" in dojo_src

    assert "module.id == 'secure-coding'" in module_html
    assert "module.id == 'reverse-debugging'" not in module_html
    assert "'res-' ~ item.resource_index" in module_html
    assert "resource_progress" in module_html
    assert 'data-state="{{ res_state }}"' in module_html
    assert "xj_icon('check'" in module_html

    assert ".xj-status-ring.is-done" in primitives_css
    assert ".xj-status-ring.is-partial" in primitives_css


def test_frontend_player_fixes_contracts():
    tutor_src = (ROOT / "services/platform-shell/src/player/TutorDrawer.tsx").read_text(encoding="utf-8")
    spatial_src = (ROOT / "services/platform-shell/src/player/SpatialLabLayout.tsx").read_text(encoding="utf-8")
    grader_src = (ROOT / "services/platform-shell/src/player/GraderConsole.tsx").read_text(encoding="utf-8")
    deck_src = (ROOT / "services/platform-shell/src/player/UnifiedRuntimeDeck.tsx").read_text(encoding="utf-8")
    player_src = (ROOT / "services/platform-shell/src/player/UnifiedLearningPlayer.tsx").read_text(encoding="utf-8")

    assert "苏格拉底提示阶梯" not in tutor_src
    assert "未能采集到实验现场数据" not in tutor_src
    assert "hintLevel: 'auto'" in tutor_src
    assert "canShowAttachBar" in tutor_src

    assert "position: 'absolute'" in spatial_src
    assert "hidden={mode === 'ReadingOnly'}" in spatial_src

    assert "工作区核验" not in grader_src
    assert "一键采集并核验" not in grader_src
    assert "提交代码检查" in grader_src
    assert "检查并提交" in grader_src
    assert "challengeSubmissionMode" in grader_src

    assert "{ id: 'grader', label: '提交', title: '提交与判题', icon: ShieldCheck }" in deck_src
    assert "data-tab={t.id}" in deck_src
    assert 'data-testid="runtime-collapse-lab-btn"' in deck_src

    assert "黑曜石工作台就绪" not in player_src
    assert 'data-testid="player-collapse-lab"' in player_src
    assert 'data-testid="player-expand-lab"' in player_src
    assert "ring.dataset.state = nextState" in player_src
