"""Unit tests for Stage 4 DSH dual-driver client, model router table, and ordinary_common."""

import ast
import hashlib
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "dojo_plugin/agent_runtime"


def _load_standalone(name):
    spec = importlib.util.spec_from_file_location(f"stage4_{name}", RUNTIME / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_ast(name, ns):
    path = RUNTIME / f"{name}.py"
    nodes = [
        node for node in ast.parse(path.read_text()).body
        if not isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), ns)


def test_dsh_client_connection_driver_and_plugin_discovery(monkeypatch):
    client = _load_standalone("dsh_client")

    monkeypatch.delenv("HARNESS_INTERNAL_URL", raising=False)
    monkeypatch.delenv("HARNESS_SERVICE_SECRET", raising=False)
    monkeypatch.delenv("HARNESS_DEEPSEEK_MODEL", raising=False)
    monkeypatch.delenv("DSH_LLM_DRIVER", raising=False)

    assert client.active_driver() == {
        "driver": "compat-direct",
        "urlConfigured": False,
        "model": None,
        "dshDriver": "deepseek-api-key",
    }
    with pytest.raises(ValueError, match="DSH"):
        client.dsh_connection()
    offline = client.list_dsh_plugins()
    assert offline["available"] is False
    assert offline["activeDriver"] == "compat-direct"

    monkeypatch.setenv("HARNESS_INTERNAL_URL", "http://deepseek-harness:3081/")
    monkeypatch.setenv("HARNESS_SERVICE_SECRET", "fixture-secret")
    monkeypatch.setenv("HARNESS_DEEPSEEK_MODEL", "deepseek-flash")
    monkeypatch.setenv("DSH_LLM_DRIVER", "deepseek-retry")

    assert client.dsh_connection() == ("http://deepseek-harness:3081", "fixture-secret", "deepseek-flash")
    assert client.active_driver() == {
        "driver": "official-dsh",
        "urlConfigured": True,
        "model": "deepseek-flash",
        "dshDriver": "deepseek-retry",
    }

    assert client.extract_usage_counts(
        {"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "extra": 1}}
    ) == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert client.is_measured_usage({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}) is True
    assert client.is_measured_usage({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 99}) is False
    assert client.is_measured_usage({"prompt_tokens": 0, "completion_tokens": 5, "total_tokens": 5}) is False

    seen = {}

    class FakeSession:
        def __init__(self):
            self.trust_env = True
            self.verify = False

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def get(self, url, **kwargs):
            seen["url"] = url
            seen["kwargs"] = kwargs
            seen["trust_env"] = self.trust_env
            resp = MagicMock()
            resp.__enter__.return_value = resp
            resp.status_code = 200
            resp.headers = {"content-type": "application/json"}
            resp.json.return_value = {
                "driver": "deepseek-retry",
                "model": "deepseek-flash",
                "hostPlugins": [{"id": "llm-retry", "kind": "driver-middleware"}],
                "profiles": [{"id": "default-text", "kind": "builtin"}],
            }
            return resp

    plugins = client.list_dsh_plugins(session_cls=FakeSession)
    assert seen["url"] == "http://deepseek-harness:3081/v1/plugins"
    assert seen["kwargs"]["headers"]["Authorization"] == "Bearer fixture-secret"
    assert seen["kwargs"]["allow_redirects"] is False
    assert seen["trust_env"] is False
    assert plugins["available"] is True
    assert plugins["activeDriver"] == "official-dsh"
    assert plugins["driver"] == "deepseek-retry"
    assert plugins["profiles"][0]["id"] == "default-text"


def test_model_router_table_and_strict_validation():
    ns = {
        "hashlib": hashlib,
        "json": json,
        "re": re,
        "config": SimpleNamespace(
            HARNESS_DEEPSEEK_MODEL="deepseek-flash",
            DOJO_AI_COMPLEX_SCENE_MODEL="deepseek-v4-flash",
            DOJO_AI_AUTHORING_PLAN_MODEL="deepseek-v4",
        ),
    }
    _load_ast("model_router", ns)
    route_model = ns["route_model"]
    validate_actual_model = ns["validate_actual_model"]

    cases = [
        ("agent.chat", {"chatBackend": "upstream"}, ns["UPSTREAM_TEACHER_ROUTE"], "deepseek-flash", True),
        ("artifact.materialize", {"ordinaryDebate": {"model": "m-debate"}}, ns["UPSTREAM_DEBATE_ROUTE"], "m-debate", True),
        ("candidate.generate", {"ordinaryCandidateModel": "m-cand", "generationReason": "teacher_requested_ordinary_debate"}, ns["UPSTREAM_DEBATE_CANDIDATE_ROUTE"], "m-cand", True),
        ("candidate.generate", {"ordinaryCandidateModel": "m-lp-cand"}, ns["UPSTREAM_LESSON_CANDIDATE_ROUTE"], "m-lp-cand", True),
        ("material.enrich", {"ordinaryTeachingPin": {"model": "m-teach"}}, ns["UPSTREAM_ORDINARY_TEACHING_ROUTE"], "m-teach", False),
        ("artifact.materialize", {"ordinaryLessonPlan": {"model": "m-lp"}}, ns["UPSTREAM_LESSON_PLAN_ROUTE"], "m-lp", True),
        ("artifact.revise", {"ordinaryLessonPlanRevisionModel": "m-lp-rev"}, ns["UPSTREAM_LESSON_PLAN_REVISION_ROUTE"], "m-lp-rev", True),
        ("artifact.revise", {"ordinarySlideNotes": {"model": "m-notes"}}, ns["UPSTREAM_SLIDE_NOTES_ROUTE"], "m-notes", True),
        ("artifact.revise", {"revisionBackend": "ordinary-slide-notes"}, ns["UPSTREAM_SLIDE_NOTES_ROUTE"], None, True),
        ("artifact.revise", {"ordinaryDeckRevision": {"model": "m-deck"}}, ns["UPSTREAM_DECK_REVISION_ROUTE"], "m-deck", True),
        ("artifact.revise", {"ordinarySlideLayout": {"model": "m-layout"}}, ns["UPSTREAM_SLIDE_LAYOUT_ROUTE"], "m-layout", True),
    ]
    for kind, payload, expected_route, expected_model, strict in cases:
        routed = route_model(kind, prompt="普通请求", payload=payload, allow_degraded=True)
        assert routed["route"] == expected_route
        assert routed["required_model"] == expected_model
        assert routed["actual_model"] == expected_model
        assert routed["allow_degraded"] is False
        if strict and expected_model:
            assert validate_actual_model(routed, expected_model) is routed
            with pytest.raises(ValueError, match="Harness"):
                validate_actual_model(routed, "wrong-model")
        elif strict and expected_model is None:
            with pytest.raises(ValueError, match="Harness"):
                validate_actual_model(routed, "any-model")


def test_ordinary_common_helpers():
    class CustomError(ValueError):
        pass

    ScopeError = type("ScopeError", (ValueError,), {})
    users_query = MagicMock()
    users_query.populate_existing.return_value.first.return_value = SimpleNamespace(id=7)
    threads_query = MagicMock()
    threads_query.populate_existing.return_value.first.return_value = SimpleNamespace(id="thr-1")
    artifact_content = {"type": "debate", "title": "演示"}
    digest = hashlib.sha256(
        json.dumps(artifact_content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    art_obj = SimpleNamespace(id="art-1", current_revision=2)
    rev_obj = SimpleNamespace(id="rev-2", content=artifact_content, content_hash=digest)

    art_query = MagicMock()
    art_query.with_for_update.return_value.populate_existing.return_value.first.return_value = art_obj
    rev_query = MagicMock()
    rev_query.populate_existing.return_value.first.return_value = rev_obj

    ns = {
        "re": re,
        "Users": SimpleNamespace(query=SimpleNamespace(filter_by=MagicMock(return_value=users_query))),
        "TeachingAgentThreads": SimpleNamespace(query=SimpleNamespace(filter_by=MagicMock(return_value=threads_query))),
        "TeachingArtifacts": SimpleNamespace(query=SimpleNamespace(filter_by=MagicMock(return_value=art_query))),
        "TeachingArtifactRevisions": SimpleNamespace(query=SimpleNamespace(filter_by=MagicMock(return_value=rev_query))),
        "content_hash": lambda data: hashlib.sha256(
            json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "ScopeError": ScopeError,
        "build_scope": MagicMock(),
        "ordinary_teaching_course": lambda dojo_id: dojo_id == 19,
    }
    _load_ast("ordinary_common", ns)

    owner = ns["require_ordinary_teacher_scope"](
        7, 19, 0, "thr-1", error_cls=CustomError, error_message="bad-scope",
    )
    assert owner.id == 7

    with pytest.raises(CustomError, match="bad-scope"):
        ns["require_ordinary_teacher_scope"](
            7, 999, 0, "thr-1", error_cls=CustomError, error_message="bad-scope",
        )

    art, rev = ns["load_verified_artifact_revision"](
        "art-1", "debate", 7, 19, 0, 2, error_cls=CustomError, error_message="bad-art", lock=True,
    )
    assert art is art_obj and rev is rev_obj
    art_query.with_for_update.assert_called_once()

    valid_refs = [
        {"type": "material", "id": "m1", "revisionId": "r1", "sha256": "a" * 64, "extra": "strip"},
    ]
    assert ns["validate_material_source_refs"](valid_refs) == [
        {"type": "material", "id": "m1", "revisionId": "r1", "sha256": "a" * 64},
    ]
    with pytest.raises(CustomError, match="bad-refs"):
        ns["validate_material_source_refs"](
            [valid_refs[0], valid_refs[0]], error_cls=CustomError, error_message="bad-refs",
        )


def test_dsh_plugins_route_handles_scope_error_with_403():
    from _source_tree import parse_module_tree

    teaching_path = ROOT / "dojo_plugin/api/v1/teaching.py"
    tree = parse_module_tree("dojo_plugin/api/v1/teaching.py")
    target_cls = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "DshPluginsResource"
    )
    get_fn = next(
        node for node in target_cls.body
        if isinstance(node, ast.FunctionDef) and node.name == "get"
    )
    ScopeError = type("ScopeError", (ValueError,), {})
    ns = {
        "Resource": object,
        "authed_only": lambda fn: fn,
        "_current_user": lambda: SimpleNamespace(id=79, type="user"),
        "_require_teacher": MagicMock(side_effect=ScopeError("Teacher permission required")),
        "_error": lambda exc, status=400, *, code="INVALID_REQUEST": (
            {"success": False, "errorCode": code, "errors": [str(exc)]},
            status,
        ),
        "_ok": lambda data=None, status=200: ({"success": True, "data": data or {}}, status),
        "ScopeError": ScopeError,
    }
    mod = ast.fix_missing_locations(
        ast.Module(
            body=[
                ast.FunctionDef(
                    name=get_fn.name,
                    args=get_fn.args,
                    body=get_fn.body,
                    decorator_list=[],
                    returns=get_fn.returns,
                )
            ],
            type_ignores=[],
        )
    )
    exec(compile(mod, str(teaching_path), "exec"), ns)
    payload, status = ns["get"](object())
    assert status == 403
    assert payload["success"] is False
    assert payload["errorCode"] == "FORBIDDEN"
