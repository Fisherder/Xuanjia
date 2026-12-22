"""Unit tests for Stage 6B authorization and transport security boundaries."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from flask import Flask
import pytest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "test") not in sys.path:
    sys.path.insert(0, str(ROOT / "test"))

SCOPE_HELPERS = {
    "_require_teacher",
    "_require_admin",
    "dojo_for_user",
    "artifact_for_user",
    "thread_for_user",
    "job_for_user",
    "material_for_user",
    "self_workspace_for_user",
    "workspace_for_user",
    "course_for_user",
    "candidate_set_for_user",
    "require_teacher",
    "ScopeError",
}


def _load_standalone(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_all_teaching_and_learning_route_handlers_catch_scope_error():
    uncaught: list[str] = []
    for rel_dir in ("dojo_plugin/api/v1/teaching_routes", "dojo_plugin/api/v1/learning_routes"):
        for path in sorted((ROOT / rel_dir).glob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                for item in node.body:
                    if not isinstance(item, ast.FunctionDef):
                        continue
                    if item.name not in {"get", "post", "put", "patch", "delete"}:
                        continue
                    fn_src = ast.get_source_segment(source, item) or ""
                    if not any(helper in fn_src for helper in SCOPE_HELPERS):
                        continue
                    catches_scope = any(
                        isinstance(handler, ast.ExceptHandler)
                        and (
                            handler.type is None
                            or "ScopeError" in (ast.get_source_segment(source, handler.type) or "")
                        )
                        for handler in ast.walk(item)
                    )
                    if not catches_scope:
                        uncaught.append(f"{rel_dir}/{path.name}:{item.lineno} {node.name}.{item.name}")
    assert uncaught == []


def test_artifacts_get_returns_403_on_scope_error():
    candidates_path = ROOT / "dojo_plugin/api/v1/teaching_routes/candidates.py"
    source = candidates_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    target_cls = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "Artifacts"
    )
    get_fn = next(
        node for node in target_cls.body
        if isinstance(node, ast.FunctionDef) and node.name == "get"
    )
    ScopeError = type("ScopeError", (ValueError,), {})

    class FakeQuery:
        def filter(self, *args, **kwargs):
            return self

        def order_by(self, *args, **kwargs):
            return self

        def limit(self, *args, **kwargs):
            return self

        def all(self):
            return []

    class FakeArtifactsModel:
        owner_id = MagicMock()
        status = MagicMock()
        dojo_id = MagicMock()
        updated = MagicMock()
        query = FakeQuery()

    flask_app = Flask(__name__)

    def make_ns(*, dojo_exc=None, teacher_exc=None):
        return {
            "authed_only": lambda fn: fn,
            "_current_user": lambda: SimpleNamespace(id=79, type="user"),
            "TeachingArtifacts": FakeArtifactsModel,
            "dojo_for_user": MagicMock(side_effect=dojo_exc) if dojo_exc else MagicMock(),
            "_require_teacher": MagicMock(side_effect=teacher_exc) if teacher_exc else MagicMock(),
            "project_collection_view": MagicMock(side_effect=AssertionError("should not reach view")),
            "artifact_view": lambda row, include_content=False: {},
            "_ok": lambda data=None, status=200: ({"success": True, "data": data or {}}, status),
            "_error": lambda exc, status=400, *, code="INVALID_REQUEST": (
                {"success": False, "errorCode": code, "errors": [str(exc)]},
                status,
            ),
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

    with flask_app.test_request_context("/pwncollege_api/v1/teaching/artifacts?scope=projects"):
        from flask import request

        ns = make_ns(teacher_exc=ScopeError("Teacher permission required"))
        ns["request"] = request
        exec(compile(mod, str(candidates_path), "exec"), ns)
        payload, status = ns["get"](object())
        assert status == 403
        assert payload["errorCode"] == "FORBIDDEN"

    with flask_app.test_request_context("/pwncollege_api/v1/teaching/artifacts?dojoId=12"):
        from flask import request

        ns = make_ns(dojo_exc=ScopeError("Not course teacher"))
        ns["request"] = request
        exec(compile(mod, str(candidates_path), "exec"), ns)
        payload, status = ns["get"](object())
        assert status == 403
        assert payload["errorCode"] == "FORBIDDEN"


def test_rainier_launch_returns_403_on_scope_error():
    rainier_path = ROOT / "dojo_plugin/pages/rainier.py"
    source = rainier_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    launch_fn = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "launch"
    )
    ScopeError = type("ScopeError", (ValueError,), {})
    ContractError = type("ContractError", (ValueError,), {})
    IntegrityError = type("IntegrityError", (Exception,), {})
    DeliveryUncertain = type("DeliveryUncertain", (RuntimeError,), {})

    class FakeCache:
        def get(self, _key):
            return json.dumps(
                {
                    "appId": "app-1",
                    "expId": "99",
                    "host": "https://api.vr-mooc.com",
                    "sequenceCode": "seq123",
                }
            )

        def delete(self, _key):
            return None

    fake_db = SimpleNamespace(session=SimpleNamespace(rollback=MagicMock(), commit=MagicMock()))
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret"

    from flask import current_app, make_response, redirect, request, session

    ns = {
        "json": json,
        "secrets": __import__("secrets"),
        "redis": SimpleNamespace(from_url=lambda _url: FakeCache()),
        "current_app": current_app,
        "make_response": make_response,
        "redirect": redirect,
        "render_template": lambda tpl, **kw: f"{tpl}:{kw.get('error')}",
        "request": request,
        "session": session,
        "db": fake_db,
        "get_current_user": lambda: SimpleNamespace(id=5, name="student"),
        "applications": lambda: {"app-1": {"enabled": True, "host": "https://api.vr-mooc.com"}},
        "launch_parameters": lambda values, _apps: {
            "appId": "app-1",
            "expId": "99",
            "host": "https://api.vr-mooc.com",
            "sequenceCode": "seq123",
        },
        "create_session": MagicMock(side_effect=ScopeError("Not enrolled in course")),
        "private_response": lambda val: make_response(val),
        "ScopeError": ScopeError,
        "ContractError": ContractError,
        "IntegrityError": IntegrityError,
        "DeliveryUncertain": DeliveryUncertain,
    }
    mod = ast.fix_missing_locations(
        ast.Module(
            body=[
                ast.FunctionDef(
                    name=launch_fn.name,
                    args=launch_fn.args,
                    body=launch_fn.body,
                    decorator_list=[],
                    returns=launch_fn.returns,
                )
            ],
            type_ignores=[],
        )
    )
    exec(compile(mod, str(rainier_path), "exec"), ns)

    flask_app.config["REDIS_URL"] = "redis://localhost:6379/0"
    with flask_app.test_request_context("/integrations/rainier/launch", method="POST"):
        session["rainier_pending"] = "nonce-1"
        resp = ns["launch"]()
        assert resp.status_code == 403
        assert "Not enrolled in course" in resp.get_data(as_text=True)
        fake_db.session.rollback.assert_called_once()


def test_rainier_and_dsh_transport_and_plugin_allowlist_guards():
    # Validate Rainier contracts without CTFd package import.
    contracts = _load_standalone("rainier_contracts", ROOT / "dojo_plugin/rainier/contracts.py")
    assert contracts.origin("HTTPS://API.VR-MOOC.COM:443/") == "https://api.vr-mooc.com"
    for bad in ("http://api.vr-mooc.com", "https://api.vr-mooc.com/path", "https://user@api.vr-mooc.com", "https://api.vr-mooc.com:8443"):
        with pytest.raises(contracts.ContractError):
            contracts.origin(bad)

    client_src = (ROOT / "dojo_plugin/rainier/client.py").read_text(encoding="utf-8")
    assert "trust_env = False" in client_src
    assert "allow_redirects=False" in client_src

    dsh_client_src = (ROOT / "dojo_plugin/agent_runtime/dsh_client.py").read_text(encoding="utf-8")
    assert "trust_env = False" in dsh_client_src
    assert '"allow_redirects": False' in dsh_client_src

    plugin_host_src = (ROOT / "services/deepseek-harness/plugin-host.mjs").read_text(encoding="utf-8")
    assert "ALLOWED_PACKAGE_RE = /^@deepseek-ai\\/dsh-[a-z0-9-]+$/" in plugin_host_src
    assert "ALLOWED_LOCAL_PLUGIN_RE = /^\\.\\/plugins\\/[a-z0-9][a-z0-9_-]*\\.mjs$/" in plugin_host_src
    assert "trimmed.includes('..')" in plugin_host_src
