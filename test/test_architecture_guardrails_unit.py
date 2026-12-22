"""Unit tests for Stage 5 architecture guardrails and facade monkeypatch propagation."""

import importlib.util
import json
from pathlib import Path
import sys
import types

import pytest


ROOT = Path(__file__).resolve().parents[1]
GUARDRAILS_PATH = ROOT / "ops/team/check_architecture_guardrails.py"
FACADE_PATH = ROOT / "dojo_plugin/_facade.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_real_repository_passes_all_architecture_guardrails():
    guardrails = _load("check_architecture_guardrails_unit", GUARDRAILS_PATH)
    assert guardrails.run_all() == []


def test_guardrails_reject_oversized_file_retired_refs_dsh_bypass_and_bad_imports(tmp_path):
    guardrails = _load("check_architecture_guardrails_neg", GUARDRAILS_PATH)
    (tmp_path / "dojo_plugin/api/v1/teaching_routes").mkdir(parents=True)
    (tmp_path / "dojo_plugin/agent_runtime").mkdir(parents=True)
    cfg = tmp_path / "ratchet.json"
    cfg.write_text(
        json.dumps(
            {
                "maxLines": 10,
                "roots": ["dojo_plugin"],
                "extensions": [".py"],
                "exceptions": {},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "dojo_plugin/api/v1/teaching_routes/bad.py").write_text(
        "\n".join(["x = 1"] * 12) + "\nfrom ...nonexistent_mod import boom\n",
        encoding="utf-8",
    )
    (tmp_path / "dojo_plugin/agent_runtime/bypass.py").write_text(
        'URL = "/v1/plugins"\nLEGACY = "ordinary-classroom-contract"\n',
        encoding="utf-8",
    )

    size_failures = guardrails.check_file_size_ratchet(tmp_path, cfg)
    assert any("10-line ceiling" in msg for msg in size_failures)

    import_failures = guardrails.check_relative_imports(tmp_path / "dojo_plugin")
    assert any("nonexistent_mod" in msg for msg in import_failures)

    retired_failures = guardrails.check_retired_references(tmp_path)
    assert any("ordinary-classroom-contract" in msg for msg in retired_failures)

    dsh_failures = guardrails.check_dsh_transport_boundary(tmp_path)
    assert any("bypass.py" in msg for msg in dsh_failures)


def test_facade_proxy_propagates_and_restores_monkeypatches(tmp_path, monkeypatch):
    facade_mod = _load("dojo_facade_helper", FACADE_PATH)
    pkg_dir = tmp_path / "synthetic_facade_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "sub_a.py").write_text("FLAG = 'orig'\ndef read_flag():\n    return FLAG\n", encoding="utf-8")
    (pkg_dir / "sub_b.py").write_text("from .sub_a import FLAG\ndef other():\n    return FLAG\n", encoding="utf-8")

    monkeypatch.syspath_prepend(str(tmp_path))
    sub_a = importlib.import_module("synthetic_facade_pkg.sub_a")
    sub_b = importlib.import_module("synthetic_facade_pkg.sub_b")
    proxy_mod = types.ModuleType("synthetic_facade_pkg.facade")
    proxy_mod.FLAG = sub_a.FLAG
    proxy_mod.read_flag = sub_a.read_flag
    monkeypatch.setitem(sys.modules, "synthetic_facade_pkg.facade", proxy_mod)
    facade_mod.install_facade_proxy("synthetic_facade_pkg.facade", (sub_a, sub_b))

    with monkeypatch.context() as ctx:
        ctx.setattr(proxy_mod, "FLAG", "patched")
        assert sub_a.read_flag() == "patched"
        assert sub_b.other() == "patched"

    assert sub_a.read_flag() == "orig"
    assert sub_b.other() == "orig"
