from __future__ import annotations

import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import datetime
import hashlib
import hmac
import importlib.util
import json
import os
import pathlib
from pathlib import Path
import re
import sys
import time
import types
from types import SimpleNamespace

from flask import Flask, abort, request, session
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import declarative_base, relationship, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]


def _load_file(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _exec_file_body(rel_path: str, ns: dict, *, replace: tuple[tuple[str, str], ...] = ()):
    source = (ROOT / rel_path).read_text(encoding="utf-8")
    for old, new in replace:
        source = source.replace(old, new)
    tree = ast.parse(source, filename=rel_path)
    nodes = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), rel_path, "exec"), ns)
    return ns


def _make_fake_namespace(app: Flask, prefix: str = ""):
    class FakeNamespace:
        def doc(self, **_kwargs):
            return lambda fn: fn

        def route(self, rule):
            def _dec(cls):
                full_rule = f"{prefix}{rule}"
                endpoint = f"ep_{prefix.strip('/').replace('/', '_')}_{cls.__name__}_{abs(hash(full_rule)) % 100000}"

                def _view(**kwargs):
                    inst = cls()
                    fn = getattr(inst, request.method.lower())
                    return fn(**kwargs)

                methods = [m.upper() for m in ("get", "post", "put", "patch", "delete") if hasattr(cls, m)]
                app.add_url_rule(full_rule, endpoint=endpoint, view_func=_view, methods=methods)
                return cls

            return _dec

    return FakeNamespace()


class _FakeDockerException(Exception):
    pass


class _FakeNotFound(_FakeDockerException):
    pass


def _fake_docker_module():
    return SimpleNamespace(errors=SimpleNamespace(DockerException=_FakeDockerException, NotFound=_FakeNotFound))


def test_win11_probe_handles_plain_pid_and_structured_json_and_lifecycle_fields(tmp_path):
    lifecycle_ns = {
        "__name__": "test_workspace_lifecycle",
        "json": json,
        "logging": __import__("logging"),
        "os": os,
        "re": re,
        "threading": __import__("threading"),
        "time": time,
        "uuid": __import__("uuid"),
        "ThreadPoolExecutor": ThreadPoolExecutor,
        "redis": SimpleNamespace(RedisError=Exception),
        "current_app": SimpleNamespace(),
        "g": SimpleNamespace(),
        "has_app_context": lambda: False,
        "request": SimpleNamespace(),
        "session": {},
        "create_warm_container": lambda *_a, **_k: None,
        "get_workspace_redis": lambda **_k: SimpleNamespace(get=lambda _k: None, setex=lambda *_a: True),
        "prewarm_enabled": lambda: True,
    }
    _exec_file_body("dojo_plugin/workspace_lifecycle.py", lifecycle_ns)
    probe_code = lifecycle_ns["PROBE"]

    def _run_probe(state_dir: Path, proc_dir: Path) -> dict:
        real_path = Path

        def _mapped_path(raw):
            s = str(raw)
            if s == "/var/lib/windows-lab":
                return state_dir
            if s.startswith("/proc/"):
                return proc_dir / s[len("/proc/"):]
            if s == "/usr/local/lib/windows-lab/layout-preserve-guest.py":
                return state_dir / "layout-preserve-guest.py"
            if s == "/run/dojo/var/environment-check/result.json":
                return state_dir / "env-check-result.json"
            return real_path(raw)

        captured = []
        fake_pathlib = SimpleNamespace(Path=_mapped_path)
        env = {"__builtins__": {**__builtins__, "print": lambda v: captured.append(v)}}
        orig_pathlib = sys.modules["pathlib"]
        sys.modules["pathlib"] = fake_pathlib
        try:
            exec(compile(probe_code, "<win11_probe>", "exec"), env)
        finally:
            sys.modules["pathlib"] = orig_pathlib
        return json.loads(captured[-1])

    state_win11 = tmp_path / "win11"
    proc_dir = tmp_path / "proc"
    state_win11.mkdir()
    proc_dir.mkdir()
    (proc_dir / "4242").mkdir()
    (state_win11 / "started").write_text("4242", encoding="utf-8")
    (state_win11 / "ready.json").write_text(json.dumps({"ok": True, "message": "ready"}), encoding="utf-8")
    assert _run_probe(state_win11, proc_dir) == {"ready": True}

    (state_win11 / "started").write_text(json.dumps({"pid": 4242, "started_at": time.time() - 5}), encoding="utf-8")
    (state_win11 / "ready.json").write_text(json.dumps({"ready": True, "status": "READY"}), encoding="utf-8")
    assert _run_probe(state_win11, proc_dir) == {"ready": True}

    (state_win11 / "started").write_text("99999", encoding="utf-8")
    assert _run_probe(state_win11, proc_dir) == {"ready": False}

    win11_container = SimpleNamespace(
        id="abcdef1234567890",
        status="running",
        labels={
            "dojo.runtime_environment": "windows",
            "dojo.clipboard_policy": "flag_only",
            "dojo.challenge_id": "rev-1",
            "dojo.dojo_id": "win-course",
            "dojo.module_id": "m1",
        },
        exec_run=lambda *_a, **_k: SimpleNamespace(exit_code=0, output=b'{"ready": true}'),
    )
    assert lifecycle_ns["normalize_lifecycle_runtime_env"](win11_container) == "windows11"
    assert lifecycle_ns["resolve_clipboard_policy"](win11_container) == "flag_only"

    w2k_container = SimpleNamespace(id="123456abcdef", status="running", labels={"dojo.runtime_environment": "windows2000", "dojo.exam_mode": "true"})
    assert lifecycle_ns["normalize_lifecycle_runtime_env"](w2k_container) == "windows2000"
    assert lifecycle_ns["resolve_clipboard_policy"](w2k_container) == "locked"

    linux_container = SimpleNamespace(id="1234567890ab", status="running", labels={"dojo.runtime_environment": "linux"})
    assert lifecycle_ns["normalize_lifecycle_runtime_env"](linux_container) == "linux"
    assert lifecycle_ns["resolve_clipboard_policy"](linux_container) == "bidirectional"

    fake_redis_store = {}
    lifecycle_ns["client"] = lambda: SimpleNamespace(
        get=lambda k: fake_redis_store.get(k),
        setex=lambda k, _ttl, v: fake_redis_store.__setitem__(k, v),
    )
    lifecycle_ns["_checkpoint_count"] = lambda _u, _c: 2
    fake_pkg = types.ModuleType("test_lc_pkg")
    fake_pkg.utils = SimpleNamespace(get_current_container=lambda _u: win11_container)
    fake_pkg.runtime_profiles = SimpleNamespace(
        container_runtime_profile=lambda _c: SimpleNamespace(id="windows", family="windows")
    )
    sys.modules["test_lc_pkg"] = fake_pkg
    sys.modules["test_lc_pkg.utils"] = fake_pkg.utils
    sys.modules["test_lc_pkg.runtime_profiles"] = fake_pkg.runtime_profiles
    try:
        lifecycle_ns["__package__"] = "test_lc_pkg"
        status = lifecycle_ns["runtime_status"](SimpleNamespace(id=7))
        assert status["phase"] == "ready"
        assert status["runtimeEnv"] == "windows11"
        assert status["clipboardPolicy"] == "flag_only"
        assert status["checkpointCount"] == 2
    finally:
        for mod_name in ("test_lc_pkg", "test_lc_pkg.utils", "test_lc_pkg.runtime_profiles"):
            sys.modules.pop(mod_name, None)


def test_prewarm_default_watermarks_slug_and_numeric_id_and_golden_fadvise(monkeypatch, tmp_path):
    prewarm_ns = {
        "__name__": "test_workspace_prewarm",
        "OrderedDict": __import__("collections").OrderedDict,
        "datetime": datetime,
        "hashlib": hashlib,
        "io": __import__("io"),
        "logging": __import__("logging"),
        "os": os,
        "pathlib": pathlib,
        "shutil": __import__("shutil"),
        "tarfile": __import__("tarfile"),
        "threading": __import__("threading"),
        "docker": _fake_docker_module(),
        "redis": SimpleNamespace(ConnectionPool=SimpleNamespace(), Redis=SimpleNamespace()),
        "current_app": SimpleNamespace(config={}),
        "has_app_context": lambda: False,
    }
    _exec_file_body("dojo_plugin/workspace_prewarm.py", prewarm_ns)

    monkeypatch.delenv("DOJO_WORKSPACE_PREWARM_ENABLED", raising=False)
    assert prewarm_ns["prewarm_enabled"](metrics={"cpuRatio": 0.2, "ramRatio": 0.3, "diskFreeRatio": 0.5}) is True
    assert prewarm_ns["prewarm_enabled"](metrics={"cpuRatio": 0.80, "ramRatio": 0.3, "diskFreeRatio": 0.5}) is False
    assert prewarm_ns["prewarm_enabled"](metrics={"cpuRatio": 0.2, "ramRatio": 0.85, "diskFreeRatio": 0.5}) is False
    assert prewarm_ns["prewarm_enabled"](metrics={"cpuRatio": 0.2, "ramRatio": 0.3, "diskFreeRatio": 0.12}) is False

    monkeypatch.setenv("DOJO_WORKSPACE_PREWARM_ENABLED", "0")
    assert prewarm_ns["prewarm_enabled"](metrics={"cpuRatio": 0.1, "ramRatio": 0.1, "diskFreeRatio": 0.9}) is False
    monkeypatch.setenv("DOJO_WORKSPACE_PREWARM_ENABLED", "1")

    golden_dir = tmp_path / "golden" / "windows11"
    golden_dir.mkdir(parents=True)
    (golden_dir / "vm.ram").write_bytes(b"R" * 2048)
    (golden_dir / "course-seed.qcow2").write_bytes(b"Q" * 1024)

    advised_calls = []
    monkeypatch.setattr(os, "posix_fadvise", lambda fd, offset, length, advice: advised_calls.append((offset, length, advice)), raising=False)
    monkeypatch.setattr(os, "POSIX_FADV_WILLNEED", 3, raising=False)
    golden_res = prewarm_ns["prewarm_windows_golden_cache"]("windows11", golden_root=tmp_path / "golden")
    assert golden_res["ok"] is True
    assert golden_res["method"] == "posix_fadvise"
    assert golden_res["warmedBytes"] == 3072
    assert len(advised_calls) == 2

    user = SimpleNamespace(id=11)
    challenge = SimpleNamespace(id="chal-1", dojo=SimpleNamespace(reference_id="d1"), module=SimpleNamespace(id="m1"), data={})
    renamed = []

    class _FakeZygote:
        def __init__(self):
            self.status = "paused"
            self.labels = {
                "dojo.warm_pool": "l1_zygote",
                "dojo.prewarm_expires_at": prewarm_ns["prewarm_expires_at"](ttl_seconds=600),
            }

        def rename(self, name):
            renamed.append(name)

        def unpause(self):
            self.status = "running"

    fake_zygote = _FakeZygote()
    fake_client = SimpleNamespace(
        containers=SimpleNamespace(
            get=lambda _n: (_ for _ in ()).throw(_FakeNotFound()),
            list=lambda **_k: [fake_zygote],
        )
    )
    mounts_dir = tmp_path / "mounts"
    mounts_dir.mkdir()
    monkeypatch.setenv("DOJO_HOST_CPU_RATIO", "0.1")
    monkeypatch.setenv("DOJO_HOST_RAM_RATIO", "0.2")
    monkeypatch.setenv("DOJO_HOST_DISK_FREE_RATIO", "0.8")
    claimed, mode = prewarm_ns["claim_l1_zygote_or_fallback"](
        fake_client, user, challenge, False, start_fn=lambda *_a: "cold", mounts_root=mounts_dir
    )
    assert claimed is fake_zygote
    assert mode == "l1_zygote"
    assert renamed == ["user_11"]

    fallback, fb_mode = prewarm_ns["claim_l1_zygote_or_fallback"](
        fake_client, user, challenge, False, start_fn=lambda *_a: "cold_container", mounts_root=tmp_path / "no-such-mounts"
    )
    assert fallback == "cold_container"
    assert fb_mode == "degraded_cold"

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    scoped = scoped_session(sessionmaker(bind=engine, expire_on_commit=False))
    Base = declarative_base()

    class _QP:
        def __get__(self, _i, owner):
            return scoped.query(owner)

    class Model(Base):
        __abstract__ = True
        query = _QP()

    class Dojos(Model):
        __tablename__ = "dojos"
        dojo_id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        id = sa.Column(sa.String(32), nullable=False)

        @classmethod
        def from_id(cls, ref):
            return cls.query.filter_by(id=ref)

    class DojoModules(Model):
        __tablename__ = "dojo_modules"
        dojo_id = sa.Column(sa.Integer, primary_key=True)
        module_index = sa.Column(sa.Integer, primary_key=True)
        id = sa.Column(sa.String(64), nullable=False)

    class DojoChallenges(Model):
        __tablename__ = "dojo_challenges"
        dojo_id = sa.Column(sa.Integer, primary_key=True)
        module_index = sa.Column(sa.Integer, primary_key=True)
        challenge_index = sa.Column(sa.Integer, primary_key=True)
        challenge_id = sa.Column(sa.Integer, nullable=False)
        id = sa.Column(sa.String(64), nullable=False)
        data = sa.Column(JSONB().with_variant(sa.JSON(), "sqlite"), default=dict)

    Base.metadata.create_all(engine)
    dojo = Dojos(id="rev101")
    scoped.add(dojo)
    scoped.flush()
    scoped.add(DojoModules(dojo_id=dojo.dojo_id, module_index=0, id="m0"))
    scoped.add(DojoChallenges(dojo_id=dojo.dojo_id, module_index=0, challenge_index=0, challenge_id=777, id="crackme-1", data={}))
    scoped.add(DojoChallenges(dojo_id=dojo.dojo_id, module_index=0, challenge_index=1, challenge_id=778, id="win-lab", data={"runtimeEnvironment": "windows11"}))
    scoped.commit()

    app = Flask(__name__)
    ws_ns = _make_fake_namespace(app, "/pwncollege_api/v1/workspace")
    spawned = []
    api_env = {
        "__name__": "test_prewarm_api_1000x",
        "logging": __import__("logging"),
        "os": os,
        "threading": __import__("threading"),
        "time": time,
        "docker": _fake_docker_module(),
        "request": request,
        "Resource": object,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: SimpleNamespace(id=5),
        "DojoChallenges": DojoChallenges,
        "DojoModules": DojoModules,
        "Dojos": Dojos,
        "is_preview_student_active": lambda: False,
        "preview_write_payload": lambda extra=None: {"success": True, **(extra or {})},
        "get_all_containers": lambda: [],
        "get_current_container": lambda _u: None,
        "user_docker_client": lambda _u: SimpleNamespace(containers=SimpleNamespace(get=lambda _n: (_ for _ in ()).throw(_FakeNotFound()))),
        "get_redis": lambda **_k: (_ for _ in ()).throw(RuntimeError("no-redis")),
        "PREWARM_TTL_SECONDS": 1200,
        "create_warm_container": lambda *_a, **_k: None,
        "host_resources_allow_prewarm": lambda: (True, {"reason": "OK"}),
        "is_prewarm_match": lambda *_a, **_k: False,
        "prewarm_enabled": lambda: True,
        "prewarm_windows_golden_cache": lambda runtime_env="windows11": {"ok": True, "runtimeEnv": runtime_env, "method": "posix_fadvise"},
        "remove_warm_container": lambda *_a, **_k: False,
        "warm_container_name": lambda u: f"warm_user_{u.id}",
    }
    _exec_file_body(
        "dojo_plugin/api/v1/workspace_prewarm_api.py",
        api_env,
        replace=(("from .docker import start_challenge", "start_challenge = lambda *_a, **_k: None"),),
    )
    api_env["_spawn_prewarm_async"] = lambda *_a, **_k: spawned.append(_a[2].id)
    api_env["register_workspace_prewarm_route"](ws_ns)
    client = app.test_client()

    r_slug = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "rev101", "module": "m0", "challenge": "crackme-1"})
    assert r_slug.status_code == 202
    assert spawned == ["crackme-1"]

    api_env["reset_local_prewarm_rate_limits"]()
    r_num = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "rev101", "module": "m0", "challengeId": 777})
    assert r_num.status_code == 202
    assert spawned == ["crackme-1", "crackme-1"]

    api_env["reset_local_prewarm_rate_limits"]()
    r_win = client.post("/pwncollege_api/v1/workspace/prewarm", json={"dojo": "rev101", "module": "m0", "challengeId": "778"})
    assert r_win.status_code == 202
    assert r_win.get_json()["strategy"] == "windows_golden_fadvise"


def test_workspace_tokens_datetime_fix_and_one_time_capability_tokens():
    app = Flask(__name__)
    tok_ns = _make_fake_namespace(app, "/pwncollege_api/v1/workspace_tokens")
    created_expirations = []

    class _FakeModelSchema:
        def __init__(self, only=None, many=False):
            self.only = only
            self.many = many

        def dump(self, obj):
            if self.many:
                return SimpleNamespace(errors={}, data=[])
            return SimpleNamespace(errors={}, data={"id": 1, "expiration": str(obj.expiration), "value": obj.value})

    env = {
        "__name__": "test_workspace_tokens",
        "base64": base64,
        "datetime": datetime,
        "hashlib": hashlib,
        "hmac": hmac,
        "json": json,
        "os": os,
        "secrets": __import__("secrets"),
        "threading": __import__("threading"),
        "time": time,
        "request": request,
        "Namespace": lambda *_a, **_k: tok_ns,
        "Resource": object,
        "ma": SimpleNamespace(ModelSchema=_FakeModelSchema),
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: SimpleNamespace(id=9),
        "WorkspaceTokens": SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_k: [])),
        "generate_workspace_token": lambda user, expiration=None: (
            created_expirations.append(expiration),
            SimpleNamespace(id=1, expiration=expiration, value="tok_abc"),
        )[1],
    }
    _exec_file_body("dojo_plugin/api/v1/workspace_tokens.py", env)

    client = app.test_client()
    r_ok = client.post("/pwncollege_api/v1/workspace_tokens", json={"expiration": "2027-05-01"})
    assert r_ok.status_code == 200
    assert created_expirations == [datetime.datetime(2027, 5, 1, 0, 0)]

    r_bad = client.post("/pwncollege_api/v1/workspace_tokens", json={"expiration": "not-a-date"})
    assert r_bad.status_code == 400

    env["reset_local_capability_tokens"]()
    issued = env["issue_desktop_capability_token"](
        user_id=9,
        container_id="aabbccddeeff9999",
        service="desktop",
        clipboard_policy="guest_to_host_only",
        exam_mode=False,
        ttl_seconds=60,
        secret="unit-test-secret",
    )
    assert len(issued["jti"]) == 64
    assert issued["token"].startswith("cap1.")

    verified = env["verify_desktop_capability_token"](
        issued["token"],
        expected_container_id="aabbccddeeff",
        expected_user_id=9,
        secret="unit-test-secret",
    )
    assert verified["clipboardPolicy"] == "guest_to_host_only"
    assert verified["containerId"] == "aabbccddeeff"

    with pytest.raises(ValueError, match="CAPABILITY_TOKEN_REPLAYED"):
        env["verify_desktop_capability_token"](issued["token"], secret="unit-test-secret")

    with pytest.raises(ValueError, match="INVALID_TOKEN_SIGNATURE"):
        env["verify_desktop_capability_token"](issued["token"] + "x", secret="unit-test-secret")

    claim = env["sign_workspace_policy_claim"](
        container_id="aabbccddeeff",
        clipboard_policy="bidirectional",
        exam_mode=True,
        secret="unit-test-secret",
    )
    parsed_claim = env["verify_workspace_policy_claim"](claim, expected_container_id="aabbccddeeff", secret="unit-test-secret")
    assert parsed_claim["examMode"] is True
    assert parsed_claim["clipboardPolicy"] == "locked"


def test_workspace_no_plaintext_vnc_password_4tier_clipboard_and_exam_filebridge_403(monkeypatch):
    tok_env = {
        "__name__": "test_tok_for_ws",
        "base64": base64,
        "datetime": datetime,
        "hashlib": hashlib,
        "hmac": hmac,
        "json": json,
        "os": os,
        "secrets": __import__("secrets"),
        "threading": __import__("threading"),
        "time": time,
        "request": request,
        "Namespace": lambda *_a, **_k: SimpleNamespace(route=lambda _r: (lambda c: c), doc=lambda **_k: (lambda f: f)),
        "Resource": object,
        "ma": SimpleNamespace(ModelSchema=object),
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: SimpleNamespace(id=1),
        "WorkspaceTokens": object,
        "generate_workspace_token": lambda *_a, **_k: None,
    }
    _exec_file_body("dojo_plugin/api/v1/workspace_tokens.py", tok_env)

    app = Flask(__name__)
    app.secret_key = "ws-test-secret"
    ws_ns = _make_fake_namespace(app, "/pwncollege_api/v1/workspace")
    contracts = _load_file("test_rd_contracts", "dojo_plugin/product/contracts.py")

    state = {
        "user": SimpleNamespace(id=3, name="learner", type="user"),
        "container": SimpleNamespace(
            id="11223344556677889900",
            status="running",
            labels={"dojo.challenge_id": "lab1", "dojo.dojo_id": "sec", "dojo.module_id": "m1", "dojo.clipboard_policy": "bidirectional"},
            attrs={"Created": "2026-12-20T00:00:00Z"},
        ),
    }

    def _forward_workspace(service, signature, message, service_path="", include_host=True, **kwargs):
        from urllib.parse import urlencode
        q = f"?{urlencode(kwargs)}" if kwargs else ""
        return f"https://ws.local/workspace/{message}/{signature}/6080/{service_path}{q}"

    fake_pkg = types.ModuleType("test_ws_pkg")
    fake_pkg.agent_runtime = SimpleNamespace(
        guest_input=SimpleNamespace(type_text_in_guest=lambda _c, text, clipboard_policy=None: {"ok": True, "exitCode": 0, "backend": "linux-xdotool"}),
        guest_clipboard=SimpleNamespace(
            read_guest_clipboard=lambda _c, clipboard_policy=None: {"available": True, "text": "hello", "backend": "x11"},
            write_guest_clipboard=lambda _c, text, clipboard_policy=None: {"ok": True, "exitCode": 0, "bytes": len(text.encode()), "backend": "x11", "pasteChord": "paste"},
            verified_flag=lambda _c: "pwn.college{verified_demo_flag}",
            clipboard_capabilities=lambda _c: {"available": True, "backend": "x11", "maxBytes": 262144},
            clipboard_keymap=lambda _c, _b: {"copyChord": "copy", "pasteChord": "paste"},
        ),
        guest_display=SimpleNamespace(resize_guest_display=lambda _c, w, h, exact=False, scale_factor=1.0, dpi=None: {"supported": True, "width": w, "height": h, "dpi": dpi or 96, "backend": "linux-xrandr"}),
    )
    sys.modules["test_ws_pkg"] = fake_pkg
    sys.modules["test_ws_pkg.agent_runtime"] = fake_pkg.agent_runtime
    sys.modules["test_ws_pkg.agent_runtime.guest_input"] = fake_pkg.agent_runtime.guest_input
    sys.modules["test_ws_pkg.agent_runtime.guest_clipboard"] = fake_pkg.agent_runtime.guest_clipboard
    sys.modules["test_ws_pkg.agent_runtime.guest_display"] = fake_pkg.agent_runtime.guest_display

    ws_env = {
        "__name__": "test_ws_pkg.api.v1.workspace",
        "__package__": "test_ws_pkg.api.v1",
        "hmac": hmac,
        "logging": __import__("logging"),
        "os": os,
        "hashlib": hashlib,
        "base64": base64,
        "datetime": datetime,
        "re": re,
        "uuid": __import__("uuid"),
        "docker": _fake_docker_module(),
        "Namespace": lambda *_a, **_k: ws_ns,
        "Resource": object,
        "abort": abort,
        "request": request,
        "session": session,
        "or_": lambda *a: a,
        "Users": SimpleNamespace(),
        "db": SimpleNamespace(),
        "get_current_user": lambda: state["user"],
        "is_admin": lambda: False,
        "admins_only": lambda fn: fn,
        "authed_only": lambda fn: fn,
        "LearningAttempts": object,
        "LearningAuditEvents": object,
        "TeachingArtifacts": object,
        "DojoAdmins": object,
        "artifact_for_viewer": lambda *_a: None,
        "current_artifact_revision": lambda *_a: None,
        "ScopeError": Exception,
        "build_scope": lambda *_a, **_k: None,
        "error_envelope": contracts.error_envelope,
        "success_envelope": contracts.success_envelope,
        "get_current_container": lambda _u: state["container"],
        "container_password": lambda _c, _svc, *_a: "secretpw1234",
        "user_node": lambda _u: None,
        "publish_stat_event": lambda *_a: None,
        "get_trace_id": lambda: "trace-1",
        "start_on_demand_service": lambda *_a: True,
        "reset_home": lambda *_a: None,
        "forward_workspace": _forward_workspace,
        "forward_port": lambda **_k: "https://ws.local/port",
        "forward_short_port": lambda **_k: ("https://ws.local/w", "https://ws.local/w"),
        "_challenge_for_running_container": lambda _u: None,
        "get_current_dojo_challenge": lambda: None,
        "WORKSPACE_SECRET": "ws-hmac-secret",
        "WORKSPACE_SESSION_SECONDS": 3600,
        "container_runtime_profile": lambda _c: SimpleNamespace(id="linux", desktop_resize="remote"),
        "coding_workspace_options": lambda *_a, **_k: {},
        "normalize_lifecycle_runtime_env": lambda _c: "linux",
        "resolve_clipboard_policy": lambda c, user=None: (c.labels or {}).get("dojo.clipboard_policy", "bidirectional"),
        "issue_desktop_capability_token": tok_env["issue_desktop_capability_token"],
        "sign_workspace_policy_claim": tok_env["sign_workspace_policy_claim"],
        "verify_workspace_policy_claim": tok_env["verify_workspace_policy_claim"],
        "register_api": lambda _ns: None,
        "coding_workspace_folder": lambda _u: "/home/hacker",
        "register_workspace_prewarm_route": lambda _ns: None,
        "register_workspace_checkpoints_routes": lambda _ns: None,
        "register_workspace_environment_check_route": lambda _ns: None,
    }
    try:
        _exec_file_body(
            "dojo_plugin/api/v1/workspace.py",
            ws_env,
            replace=(
                ("from ...lab_environments import register_api, coding_workspace_folder", "pass"),
                ("from .workspace_prewarm_api import register_workspace_prewarm_route", "pass"),
                ("from .workspace_checkpoints import register_workspace_checkpoints_routes", "pass"),
                ("from .grading import register_workspace_environment_check_route", "pass"),
            ),
        )
        client = app.test_client()

        monkeypatch.delenv("DOJO_WORKSPACE_LEGACY_VNC_PASSWORD_URL", raising=False)
        for svc in ("desktop", "desktop-windows"):
            r = client.get(f"/pwncollege_api/v1/workspace?service={svc}")
            assert r.status_code == 200
            body = r.get_json()
            assert "password=" not in body["iframe_src"]
            assert "cap=cap1." in body["iframe_src"]
            assert body["desktop_capability"]["token"].startswith("cap1.")
            assert body["vnc_password"] == "secretpw"

        monkeypatch.setenv("DOJO_WORKSPACE_LEGACY_VNC_PASSWORD_URL", "1")
        r_legacy = client.get("/pwncollege_api/v1/workspace?service=desktop")
        assert "password=secretpw" in r_legacy.get_json()["iframe_src"]
        monkeypatch.delenv("DOJO_WORKSPACE_LEGACY_VNC_PASSWORD_URL", raising=False)

        assert client.post("/pwncollege_api/v1/workspace/clipboard", json={"text": "abc"}).status_code == 200
        assert client.get("/pwncollege_api/v1/workspace/clipboard").status_code == 200
        assert client.post("/pwncollege_api/v1/workspace/type-text", json={"text": "abc"}).status_code == 200

        state["container"].labels["dojo.clipboard_policy"] = "guest_to_host_only"
        assert client.post("/pwncollege_api/v1/workspace/clipboard", json={"text": "abc"}).status_code == 403
        assert client.post("/pwncollege_api/v1/workspace/type-text", json={"text": "abc"}).status_code == 403
        assert client.get("/pwncollege_api/v1/workspace/clipboard").status_code == 200

        state["container"].labels["dojo.clipboard_policy"] = "flag_only"
        assert client.post("/pwncollege_api/v1/workspace/clipboard", json={"text": "abc"}).status_code == 403
        assert client.post("/pwncollege_api/v1/workspace/type-text", json={"text": "abc"}).status_code == 403
        assert client.get("/pwncollege_api/v1/workspace/clipboard").status_code == 403
        r_flag = client.get("/pwncollege_api/v1/workspace/clipboard?flag_only=1")
        assert r_flag.status_code == 200
        assert r_flag.get_json()["data"]["flag"] == "pwn.college{verified_demo_flag}"

        state["container"].labels["dojo.clipboard_policy"] = "locked"
        assert client.post("/pwncollege_api/v1/workspace/clipboard", json={"text": "abc"}).status_code == 403
        assert client.get("/pwncollege_api/v1/workspace/clipboard").status_code == 403
        assert client.get("/pwncollege_api/v1/workspace/clipboard?flag_only=1").status_code == 403
        assert client.post("/pwncollege_api/v1/workspace/type-text", json={"text": "abc"}).status_code == 403

        r_fb_exam = client.get("/pwncollege_api/v1/workspace/policy/filebridge-auth")
        assert r_fb_exam.status_code == 403
        assert r_fb_exam.get_json()["error"]["code"] == "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY"

        exam_claim = tok_env["sign_workspace_policy_claim"](
            container_id="112233445566", clipboard_policy="locked", exam_mode=True, secret="ws-hmac-secret"
        )
        r_fb_claim_exam = client.get(
            "/pwncollege_api/v1/workspace/policy/filebridge-auth",
            headers={"X-Workspace-Policy-Claim": exam_claim, "X-Original-URI": "/w/112233445566/6085/files/tree"},
        )
        assert r_fb_claim_exam.status_code == 403
        assert r_fb_claim_exam.get_json()["error"]["code"] == "FILE_BRIDGE_BLOCKED_BY_EXAM_POLICY"

        normal_claim = tok_env["sign_workspace_policy_claim"](
            container_id="112233445566", clipboard_policy="bidirectional", exam_mode=False, secret="ws-hmac-secret"
        )
        r_fb_ok = client.get(
            "/pwncollege_api/v1/workspace/policy/filebridge-auth",
            headers={"X-Workspace-Policy-Claim": normal_claim, "X-Original-URI": "/w/112233445566/6085/files/tree"},
        )
        assert r_fb_ok.status_code == 200
        assert r_fb_ok.get_json()["data"]["allowed"] is True
    finally:
        for mod_name in list(sys.modules):
            if mod_name == "test_ws_pkg" or mod_name.startswith("test_ws_pkg."):
                sys.modules.pop(mod_name, None)


def test_workspace_checkpoints_fifo_3_slots_exam_403_protected_paths_and_utc_sync():
    app = Flask(__name__)
    ws_ns = _make_fake_namespace(app, "/pwncollege_api/v1/workspace")
    contracts = _load_file("test_rd_contracts_chk", "dojo_plugin/product/contracts.py")

    exec_log = []
    container = SimpleNamespace(
        id="fedcba9876543210",
        status="running",
        labels={"dojo.dojo_id": "d1", "dojo.module_id": "m1", "dojo.challenge_id": "c1", "dojo.runtime_environment": "linux"},
        exec_run=lambda cmd, user="0", demux=False: (exec_log.append(cmd), (0, b"btrfs\n"))[1],
    )
    user = SimpleNamespace(id=21)

    chk_env = {
        "__name__": "test_workspace_checkpoints",
        "datetime": datetime,
        "json": json,
        "logging": __import__("logging"),
        "os": os,
        "pathlib": pathlib,
        "re": re,
        "shutil": __import__("shutil"),
        "threading": __import__("threading"),
        "time": time,
        "uuid": __import__("uuid"),
        "request": request,
        "Resource": object,
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: user,
        "error_envelope": contracts.error_envelope,
        "success_envelope": contracts.success_envelope,
        "get_current_container": lambda _u: container,
        "normalize_lifecycle_runtime_env": lambda c: "windows11" if c.labels.get("dojo.runtime_environment") == "windows" else "linux",
        "resolve_clipboard_policy": lambda c, user=None: (c.labels or {}).get("dojo.clipboard_policy", "bidirectional"),
        "collect_host_resource_metrics": lambda: {"diskFreeRatio": 0.5},
        "get_workspace_redis": lambda **_k: (_ for _ in ()).throw(RuntimeError("no-redis")),
    }
    _exec_file_body("dojo_plugin/api/v1/workspace_checkpoints.py", chk_env)
    chk_env["reset_local_checkpoint_store"]()
    chk_env["register_workspace_checkpoints_routes"](ws_ns)

    with pytest.raises(ValueError, match="CHECKPOINT_PROTECTED_PATH_FORBIDDEN"):
        chk_env["_assert_safe_snapshot_target"]("/flag")
    with pytest.raises(ValueError, match="CHECKPOINT_PROTECTED_PATH_FORBIDDEN"):
        chk_env["_assert_safe_snapshot_target"]("/challenge/run")

    client = app.test_client()
    ids = []
    for idx in range(1, 5):
        resp = client.post("/pwncollege_api/v1/workspace/checkpoints", json={"label": f"cp-{idx}"})
        assert resp.status_code == 201
        data = resp.get_json()["data"]
        ids.append(data["id"])
        assert data["quotaLimit"] == 3
        assert data["ttlSeconds"] == 7 * 86400
        if idx < 4:
            assert data["quotaUsed"] == idx
            assert data["evictedIds"] == []
        else:
            assert data["quotaUsed"] == 3
            assert data["evictedIds"] == [ids[0]]

    listing = client.get("/pwncollege_api/v1/workspace/checkpoints").get_json()["data"]
    assert [c["id"] for c in listing["checkpoints"]] == ids[1:]
    assert chk_env["count_user_checkpoints"](user, container) == 3

    restore_resp = client.post(f"/pwncollege_api/v1/workspace/checkpoints/{ids[2]}/restore")
    assert restore_resp.status_code == 200
    restore_body = restore_resp.get_json()["data"]
    assert restore_body["restored"] is True
    assert restore_body["clockSynced"] is True
    assert restore_body["authoritativeUtc"].endswith("Z")
    assert "/flag" in restore_body["protectedPathsUntouched"]
    assert "/challenge" in restore_body["protectedPathsUntouched"]

    del_resp = client.delete(f"/pwncollege_api/v1/workspace/checkpoints/{ids[1]}")
    assert del_resp.status_code == 200
    assert del_resp.get_json()["data"]["quotaUsed"] == 2

    container.labels["dojo.exam_mode"] = "true"
    assert client.post("/pwncollege_api/v1/workspace/checkpoints", json={"label": "exam"}).status_code == 403
    assert client.post(f"/pwncollege_api/v1/workspace/checkpoints/{ids[2]}/restore").status_code == 403

    container.labels.pop("dojo.exam_mode", None)
    body_low, code_low = chk_env["create_user_checkpoint"](user, container, disk_metrics={"diskFreeRatio": 0.10})
    assert code_low == 409
    assert body_low["error"]["code"] == "DISK_LOW_WATERMARK"


def test_guest_display_unicode_input_and_clipboard_backends():
    disp_env = {
        "__name__": "test_guest_display",
        "base64": base64,
        "hashlib": hashlib,
        "io": __import__("io"),
        "json": json,
        "Path": Path,
        "tarfile": __import__("tarfile"),
        "docker": _fake_docker_module(),
        "__file__": str(ROOT / "dojo_plugin/agent_runtime/guest_display.py"),
    }
    _exec_file_body("dojo_plugin/agent_runtime/guest_display.py", disp_env)

    linux_c = SimpleNamespace(
        labels={"dojo.runtime_environment": "linux"},
        exec_run=lambda cmd, user="0", demux=False: (0, b'{"applied":true,"width":1920,"height":1080,"dpi":192}'),
    )
    res_linux = disp_env["resize_guest_display"](linux_c, 1921, 1081, scale_factor=2.0)
    assert res_linux["supported"] is True
    assert res_linux["backend"] == "linux-xrandr"
    assert res_linux["width"] == 1920
    assert res_linux["dpi"] == 192

    win11_c = SimpleNamespace(
        labels={"dojo.runtime_environment": "windows"},
        exec_run=lambda cmd, user="0", demux=False: (0, b'{"ok":true,"width":1600,"height":900,"dpi":144}'),
    )
    res_win11 = disp_env["resize_guest_display"](win11_c, 1600, 900, scale_factor=1.5)
    assert res_win11["supported"] is True
    assert res_win11["backend"] == "win11-virtio-gpu"
    assert res_win11["dpi"] == 144

    inp_env = {
        "__name__": "test_guest_input",
        "base64": base64,
        "json": json,
        "docker": _fake_docker_module(),
    }
    _exec_file_body("dojo_plugin/agent_runtime/guest_input.py", inp_env)
    assert "VkKeyScanA" not in inp_env["GUEST_TYPING_SCRIPT"]
    assert "SendInput" in inp_env["GUEST_TYPING_SCRIPT"]
    assert "KEYEVENTF_UNICODE" in inp_env["GUEST_TYPING_SCRIPT"]
    assert inp_env["MAX_TEXT_LENGTH"] == 4096

    def _make_input_container(backend_tag: str, policy: str = "bidirectional"):
        calls = []

        def _exec_run(cmd, user="0", demux=False):
            calls.append((cmd, user))
            if cmd[:2] == ["/bin/sh", "-c"]:
                return 0, (backend_tag + "\n").encode()
            return 0, b'{"ok": true, "exitCode": 0}'

        return SimpleNamespace(labels={"dojo.clipboard_policy": policy}, exec_run=_exec_run), calls

    c_lnx, _ = _make_input_container("linux")
    assert inp_env["type_text_in_guest"](c_lnx, "断点：0x00401014！")["backend"] == "linux-xdotool"

    c_w11, _ = _make_input_container("win11")
    assert inp_env["type_text_in_guest"](c_w11, "中文注入测试")["backend"] == "win11-sendinput-unicode"

    c_w2k, _ = _make_input_container("win2k")
    assert inp_env["type_text_in_guest"](c_w2k, "OllyDbg 断点")["backend"] == "win2k-sendinput-unicode"

    with pytest.raises(ValueError, match="NUL"):
        inp_env["type_text_in_guest"](c_w11, "abc\x00def")
    with pytest.raises(ValueError, match="4096"):
        inp_env["type_text_in_guest"](c_w11, "A" * 4097)
    with pytest.raises(PermissionError):
        inp_env["type_text_in_guest"](c_w11, "blocked", clipboard_policy="guest_to_host_only")

    clip_env = {
        "__name__": "test_guest_clipboard",
        "base64": base64,
        "io": __import__("io"),
        "hashlib": hashlib,
        "Path": Path,
        "json": json,
        "re": re,
        "tarfile": __import__("tarfile"),
        "threading": __import__("threading"),
        "time": time,
        "uuid": __import__("uuid"),
        "docker": _fake_docker_module(),
        "__file__": str(ROOT / "dojo_plugin/agent_runtime/guest_clipboard.py"),
    }
    _exec_file_body("dojo_plugin/agent_runtime/guest_clipboard.py", clip_env)

    w11_clip_calls = []

    def _w11_clip_exec(cmd, user="0", demux=False):
        w11_clip_calls.append(cmd)
        if cmd[:2] == ["/bin/sh", "-c"]:
            return 0, b"win11-agent\n"
        return 0, b'{"ok": true, "available": true, "text": "hello\\r\\nworld"}'

    w11_clip_c = SimpleNamespace(id="abcd12345678", labels={}, exec_run=_w11_clip_exec)
    read_res = clip_env["read_guest_clipboard"](w11_clip_c)
    assert read_res == {"available": True, "text": "hello\nworld", "backend": "win11-agent"}
    assert len(w11_clip_calls) == 2

    kasm_calls = []

    def _kasm_exec(cmd, user="0", demux=False):
        kasm_calls.append(cmd)
        if cmd[:2] == ["/bin/sh", "-c"] and "kasmvnc" in cmd[2]:
            return 0, b"kasmvnc\n"
        if cmd[:2] == ["/bin/sh", "-c"] and "active-window" in cmd[2]:
            return 0, b"WM_CLASS = xfce4-terminal\n"
        return 0, b'{"ok": true}'

    kasm_c = SimpleNamespace(id="deadbeefcafe", labels={}, exec_run=_kasm_exec)
    write_res = clip_env["write_guest_clipboard"](kasm_c, "ls -la")
    assert write_res["backend"] == "kasmvnc"
    assert write_res["pasteChord"] == "paste-terminal"
    assert len(kasm_calls) <= 3

    with pytest.raises(PermissionError):
        clip_env["read_guest_clipboard"](w11_clip_c, clipboard_policy="locked")
    with pytest.raises(PermissionError):
        clip_env["write_guest_clipboard"](w11_clip_c, "nope", clipboard_policy="flag_only")


def test_simulation_trust_l3_hmac_evidence_anti_forgery_and_snapshot_rollback(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    scoped = scoped_session(sessionmaker(bind=engine, expire_on_commit=False))
    Base = declarative_base()

    class _QP:
        def __get__(self, _i, owner):
            return scoped.query(owner)

    class Model(Base):
        __abstract__ = True
        query = _QP()

    JSON_VAR = JSONB().with_variant(sa.JSON(), "sqlite")
    BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")

    class Users(Model):
        __tablename__ = "users"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        name = sa.Column(sa.String(64), default="stu")
        type = sa.Column(sa.String(32), default="user")

    class Solves(Model):
        __tablename__ = "solves"
        id = sa.Column(sa.Integer, primary_key=True, autoincrement=True)
        user_id = sa.Column(sa.Integer)
        team_id = sa.Column(sa.Integer, nullable=True)
        challenge_id = sa.Column(sa.Integer)
        ip = sa.Column(sa.String(64), default="127.0.0.1")
        provided = sa.Column(sa.String(128), default="")

    class LearningChallengeProfiles(Model):
        __tablename__ = "learning_challenge_profiles"
        challenge_id = sa.Column(sa.Integer, primary_key=True)
        hint_policy = sa.Column(JSON_VAR, default=dict)

    class LearningAttempts(Model):
        __tablename__ = "learning_attempts"
        id = sa.Column(sa.String(48), primary_key=True)
        user_id = sa.Column(sa.Integer)
        dojo_id = sa.Column(sa.Integer, default=1)
        module_index = sa.Column(sa.Integer, default=0)
        challenge_index = sa.Column(sa.Integer, default=0)
        challenge_id = sa.Column(sa.Integer, default=100)
        epoch = sa.Column(sa.Integer, default=1)
        mode = sa.Column(sa.String(24), default="PRACTICE")
        status = sa.Column(sa.String(24), default="ACTIVE")
        data = sa.Column(JSON_VAR, default=dict)
        started = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)
        submitted = sa.Column(sa.DateTime, nullable=True)
        completed = sa.Column(sa.DateTime, nullable=True)
        user = relationship("Users", primaryjoin="LearningAttempts.user_id==Users.id", foreign_keys=[user_id], viewonly=True)

    class LearningEvidenceEvents(Model):
        __tablename__ = "learning_evidence_events"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        attempt_id = sa.Column(sa.String(48))
        event_type = sa.Column(sa.String(64))
        payload = sa.Column(JSON_VAR, default=dict)
        source = sa.Column(sa.String(32))
        trust_level = sa.Column(sa.Integer)

    class LearningSimulationRuns(Model):
        __tablename__ = "learning_simulation_runs"
        id = sa.Column(sa.String(48), primary_key=True, default=lambda: "run_hybrid_1")
        attempt_id = sa.Column(sa.String(48), sa.ForeignKey("learning_attempts.id"))
        user_id = sa.Column(sa.Integer)
        dojo_id = sa.Column(sa.Integer, default=1)
        module_index = sa.Column(sa.Integer, default=0)
        challenge_index = sa.Column(sa.Integer, default=0)
        challenge_id = sa.Column(sa.Integer, default=100)
        scenario_version = sa.Column(sa.String(32), default="1")
        scenario_digest = sa.Column(sa.String(64), default="d" * 64)
        seed = sa.Column(sa.Integer, default=42)
        status = sa.Column(sa.String(32), default="ACTIVE")
        turn = sa.Column(sa.Integer, default=0)
        public_state = sa.Column(JSON_VAR, default=dict)
        private_state = sa.Column(JSON_VAR, default=dict)
        objective_state = sa.Column(JSON_VAR, default=list)
        metadata_json = sa.Column(JSON_VAR, default=dict)
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)
        updated = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)
        completed = sa.Column(sa.DateTime, nullable=True)
        attempt = relationship("LearningAttempts")

    class LearningSimulationEvents(Model):
        __tablename__ = "learning_simulation_events"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        run_id = sa.Column(sa.String(48))
        sequence = sa.Column(sa.Integer)
        event_type = sa.Column(sa.String(64))
        action_id = sa.Column(sa.String(64), nullable=True)
        actor = sa.Column(sa.String(32))
        request_json = sa.Column(JSON_VAR, default=dict)
        transition = sa.Column(JSON_VAR, default=dict)
        observation = sa.Column(JSON_VAR, default=dict)
        previous_hash = sa.Column(sa.String(64))
        event_hash = sa.Column(sa.String(64))
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    class LearningSimulationSnapshots(Model):
        __tablename__ = "learning_simulation_snapshots"
        id = sa.Column(BIGINT_PK, primary_key=True, autoincrement=True)
        run_id = sa.Column(sa.String(48))
        sequence = sa.Column(sa.Integer)
        public_state = sa.Column(JSON_VAR, default=dict)
        private_state = sa.Column(JSON_VAR, default=dict)
        objective_state = sa.Column(JSON_VAR, default=list)
        state_hash = sa.Column(sa.String(64))
        created = sa.Column(sa.DateTime, default=datetime.datetime.utcnow)

    Base.metadata.create_all(engine)

    user = Users(name="stu_sim")
    scoped.add(user)
    scoped.flush()
    attempt = LearningAttempts(id="att_sim_1", user_id=user.id, challenge_id=100, mode="PRACTICE")
    profile = LearningChallengeProfiles(challenge_id=100, hint_policy={})
    scoped.add_all([attempt, profile])
    scoped.commit()

    ev_ns = {
        "__name__": "test_sim_evidence_mod",
        "datetime": datetime,
        "hashlib": hashlib,
        "json": json,
        "re": re,
        "db": SimpleNamespace(session=scoped),
        "LearningEvidenceEvents": LearningEvidenceEvents,
    }
    _exec_file_body("dojo_plugin/learning/evidence.py", ev_ns)
    ev_mod = SimpleNamespace(
        canonical_json=ev_ns["canonical_json"],
        redact_text=ev_ns["redact_text"],
        scrub_payload=ev_ns["scrub_payload"],
    )
    sim_core_ns = {
        "__name__": "test_sim_core",
        "copy": __import__("copy"),
        "datetime": datetime,
        "hashlib": hashlib,
        "json": json,
        "logging": __import__("logging"),
        "re": re,
        "canonical_json": ev_mod.canonical_json,
        "redact_text": ev_mod.redact_text,
        "scrub_payload": ev_mod.scrub_payload,
        "LearningChallengeProfiles": LearningChallengeProfiles,
        "DOMAIN_LAB_BLUEPRINTS": {},
        "DOMAIN_SCENARIO_PRESETS": {},
    }
    _exec_file_body("dojo_plugin/learning/simulation_core.py", sim_core_ns)

    sim_eng_ns = {
        "__name__": "test_sim_engine",
        "copy": __import__("copy"),
        "hashlib": hashlib,
        "json": json,
        "re": re,
        "DOJO_AI_SIMULATION_MODEL": "deepseek",
        "canonical_json": ev_mod.canonical_json,
        "redact_text": ev_mod.redact_text,
        "scrub_payload": ev_mod.scrub_payload,
        "call_ai_json": lambda *_a, **_k: None,
        **{k: v for k, v in sim_core_ns.items() if not k.startswith("__")},
    }
    _exec_file_body("dojo_plugin/learning/simulation_engine.py", sim_eng_ns)

    scenario = sim_core_ns["prepare_scenario"](
        {
            "schemaVersion": "dojo-simulation/1.0",
            "version": "1",
            "title": "Hybrid Buffer Patch",
            "description": "Patch vulnerable service in real VM",
            "maxTurns": 6,
            "completionPolicy": "BOTH",
            "initialState": {
                "public": {"patched": False, "nodes": [{"id": "app", "status": "vulnerable"}]},
                "private": {"secretKey": "never-leak-me"},
            },
            "objectives": [
                {
                    "id": "obj_patch",
                    "label": "漏洞已修复",
                    "weight": 100,
                    "required": True,
                    "conditions": [{"path": "/public/patched", "operator": "eq", "value": True}],
                }
            ],
            "actions": [
                {
                    "id": "inspect",
                    "label": "检查节点",
                    "effects": [{"op": "set", "path": "/public/inspected", "value": True}],
                }
            ],
            "views": [{"id": "v1", "type": "state", "title": "状态", "path": "/public/nodes"}],
        }
    )

    fake_challenge = SimpleNamespace(
        id="hybrid-1",
        challenge_id=100,
        name="Hybrid Patch",
        dojo_id=1,
        module_index=0,
        challenge_index=0,
        dojo=SimpleNamespace(reference_id="sec", is_admin=lambda _u: False),
        module=SimpleNamespace(id="m0"),
    )

    recorded_evidence = []

    def _append_evidence(att, event_type, payload, *, source="SIMULATION", trust_level=3):
        row = LearningEvidenceEvents(
            attempt_id=att.id, event_type=event_type, payload=payload, source=source, trust_level=trust_level
        )
        scoped.add(row)
        recorded_evidence.append((event_type, source, trust_level))

    db_obj = SimpleNamespace(session=scoped)
    rt_ns = {
        "__name__": "test_sim_runtime",
        "copy": __import__("copy"),
        "datetime": datetime,
        "hashlib": hashlib,
        "hmac": hmac,
        "json": json,
        "logging": __import__("logging"),
        "math": __import__("math"),
        "os": os,
        "re": re,
        "threading": __import__("threading"),
        "time": time,
        "db": db_obj,
        "DOJO_AI_SIMULATION_MODEL": "deepseek",
        "DojoChallenges": SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_k: SimpleNamespace(first=lambda: fake_challenge))),
        "LearningChallengeProfiles": LearningChallengeProfiles,
        "LearningEvidenceEvents": LearningEvidenceEvents,
        "LearningSimulationEvents": LearningSimulationEvents,
        "LearningSimulationRuns": LearningSimulationRuns,
        "LearningSimulationSnapshots": LearningSimulationSnapshots,
        "append_evidence": _append_evidence,
        "canonical_json": ev_mod.canonical_json,
        "redact_text": ev_mod.redact_text,
        "scrub_payload": ev_mod.scrub_payload,
        **{k: v for k, v in sim_core_ns.items() if not k.startswith("__")},
        **{k: v for k, v in sim_eng_ns.items() if not k.startswith("__")},
    }
    _exec_file_body("dojo_plugin/learning/simulation_runtime.py", rt_ns)
    rt_ns["challenge_scenario"] = lambda *_a, **_k: scenario
    rt_ns["challenge_exercise_mode"] = lambda *_a, **_k: "HYBRID"

    run = rt_ns["start_simulation_run"](user, fake_challenge, attempt)
    scoped.commit()

    rt_ns["perform_simulation_action"](run, action_id="inspect", parameters={}, expected_turn=0)
    scoped.commit()
    assert run.turn == 1

    app = Flask(__name__)
    sim_ns = _make_fake_namespace(app, "/pwncollege_api/v1/simulations")
    api_ns = {
        "__name__": "test_sim_api",
        "logging": __import__("logging"),
        "abort": abort,
        "request": request,
        "Namespace": lambda *_a, **_k: sim_ns,
        "Resource": object,
        "Solves": Solves,
        "db": db_obj,
        "authed_only": lambda fn: fn,
        "ratelimit": lambda **_k: (lambda fn: fn),
        "get_current_user": lambda: user,
        "get_ip": lambda req=None: "127.0.0.1",
        "assess_attempt": lambda *_a, **_k: None,
        "SimulationError": rt_ns["SimulationError"],
        "current_simulation_run": rt_ns["current_simulation_run"],
        "mark_simulation_solved": rt_ns["mark_simulation_solved"],
        "perform_simulation_action": rt_ns["perform_simulation_action"],
        "replay_simulation_run": rt_ns["replay_simulation_run"],
        "simulation_run_challenge": rt_ns["simulation_run_challenge"],
        "simulation_run_view": rt_ns["simulation_run_view"],
        "get_simulation_snapshot_at_turn": rt_ns["get_simulation_snapshot_at_turn"],
        "rollback_simulation_to_turn": rt_ns["rollback_simulation_to_turn"],
        "submit_container_evidence_action": rt_ns["submit_container_evidence_action"],
        "LearningSimulationRuns": SimpleNamespace(query=SimpleNamespace(get_or_404=lambda rid: LearningSimulationRuns.query.get(rid) or abort(404))),
    }
    _exec_file_body("dojo_plugin/api/v1/simulation.py", api_ns)

    client = app.test_client()
    host_secret = "isolated-host-control-plane-key-256bit"
    monkeypatch.setenv("DOJO_HOST_EVIDENCE_SECRET", host_secret)
    rt_ns["reset_host_evidence_nonces"]()

    r_forged = client.post(
        "/pwncollege_api/v1/simulations/runs/run_hybrid_1/evidence",
        json={"evidenceType": "binary_patched", "payload": {"publicPatches": {"/public/patched": True}, "flagVerified": True}},
    )
    assert r_forged.status_code == 403

    r_bad_sig = client.post(
        "/pwncollege_api/v1/simulations/runs/run_hybrid_1/evidence",
        headers={
            "X-Host-Evidence-Signature": "0" * 64,
            "X-Host-Evidence-Timestamp": str(int(time.time())),
            "X-Host-Evidence-Nonce": "nonce-forged-1234",
        },
        json={"evidenceType": "binary_patched", "payload": {"publicPatches": {"/public/patched": True}}},
    )
    assert r_bad_sig.status_code == 403

    r_snap0 = client.get("/pwncollege_api/v1/simulations/runs/run_hybrid_1/snapshots/0")
    assert r_snap0.status_code == 200
    snap0_body = r_snap0.get_json()["snapshot"]
    assert snap0_body["integrityValid"] is True
    assert "privateState" not in snap0_body
    assert "never-leak-me" not in r_snap0.get_data(as_text=True)

    r_rb = client.post("/pwncollege_api/v1/simulations/runs/run_hybrid_1/snapshots/0/rollback", json={"reason": "retry"})
    assert r_rb.status_code == 200
    assert r_rb.get_json()["turn"] == 0

    profile.hint_policy = {"examMode": True}
    scoped.commit()
    r_rb_exam = client.post("/pwncollege_api/v1/simulations/runs/run_hybrid_1/snapshots/0/rollback")
    assert r_rb_exam.status_code == 403
    assert r_rb_exam.get_json()["code"] == "ROLLBACK_DISABLED_IN_EXAM"

    profile.hint_policy = {}
    scoped.commit()

    now_ts = int(time.time())
    nonce = "host-grader-nonce-998877"
    ev_payload = {"publicPatches": {"/public/patched": True}, "flagVerified": True}
    valid_sig = rt_ns["sign_host_evidence_payload"](
        run_id="run_hybrid_1",
        evidence_type="binary_patched",
        payload=ev_payload,
        timestamp=now_ts,
        nonce=nonce,
        secret=host_secret,
    )
    r_valid = client.post(
        "/pwncollege_api/v1/simulations/runs/run_hybrid_1/evidence",
        headers={
            "X-Host-Evidence-Signature": valid_sig,
            "X-Host-Evidence-Timestamp": str(now_ts),
            "X-Host-Evidence-Nonce": nonce,
        },
        json={"evidenceType": "binary_patched", "payload": ev_payload},
    )
    assert r_valid.status_code == 200
    valid_body = r_valid.get_json()
    assert valid_body["trustLevel"] == 3
    assert valid_body["runStatus"] == "COMPLETED"
    assert valid_body["completed"] is True
    assert rt_ns["verify_simulation_event_chain"]("run_hybrid_1")["valid"] is True

    r_replay = client.post(
        "/pwncollege_api/v1/simulations/runs/run_hybrid_1/evidence",
        headers={
            "X-Host-Evidence-Signature": valid_sig,
            "X-Host-Evidence-Timestamp": str(now_ts),
            "X-Host-Evidence-Nonce": nonce,
        },
        json={"evidenceType": "binary_patched", "payload": ev_payload},
    )
    assert r_replay.status_code == 403


def test_tutor_stream_lab_context_flag_stripping_size_cap_and_exam_visual_block():
    sb = _load_file("test_sb_1000x_tutor", "dojo_plugin/agent_runtime/stream_bus.py")
    backend = sb.InMemoryStreamBackend()
    sb.set_stream_redis_client(backend)

    app = Flask(__name__)
    learning_ns = _make_fake_namespace(app, "/pwncollege_api/v1/learning")
    enqueued = []
    added_rows = []
    current_attempt = SimpleNamespace(id="att_vis_1", dojo_id=1, module_index=0, challenge_id=50, mode="PRACTICE", data={})
    current_profile = SimpleNamespace(challenge_id=50, hint_policy={})

    class _FakeMsg:
        _seq = 0

        def __init__(self, **kwargs):
            type(self)._seq += 1
            self.id = type(self)._seq
            for k, v in kwargs.items():
                setattr(self, k, v)

    def _fake_enqueue(**kwargs):
        enqueued.append(kwargs)
        return SimpleNamespace(id=f"job_{len(enqueued)}", payload=kwargs["payload"]), True

    route_ns = {
        "__name__": "test_tutor_stream_labctx",
        "datetime": datetime,
        "hashlib": hashlib,
        "re": re,
        "time": time,
        "uuid": __import__("uuid"),
        "Response": __import__("flask").Response,
        "abort": abort,
        "request": request,
        "stream_with_context": __import__("flask").stream_with_context,
        "Resource": object,
        "db": SimpleNamespace(
            session=SimpleNamespace(
                add_all=lambda rows: added_rows.extend(rows),
                flush=lambda: None,
                commit=lambda: None,
                rollback=lambda: None,
                remove=lambda: None,
            )
        ),
        "authed_only": lambda fn: fn,
        "get_current_user": lambda: SimpleNamespace(id=12),
        "cancel_job": lambda j, _u: j,
        "enqueue_job": _fake_enqueue,
        "publish_pending_outbox": lambda **_k: None,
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
        "xread_stream_entries": lambda *_a, **_k: ([], "0-0"),
        "check_ai_rate_limit": lambda *_a: (True, None),
        "redact_text": lambda v, limit=500: str(v or "")[:limit],
        "resolve_tutor_illustration": lambda *_a: None,
        "HINT_LADDER": {i: {"code": f"H{i}"} for i in range(5)},
        "STREAM_KIND_GUIDE": "learning.guide.stream",
        "STREAM_KIND_TUTOR": "learning.tutor.stream",
        "clamp_hint_level": lambda req, high_stakes=False: min(1 if high_stakes else 4, int(str(req or "H1").lstrip("H"))),
        "guide_stream_thread_key": lambda tid: f"stu-guide:{tid}",
        "is_high_stakes_attempt": lambda att, prof=None: att.mode == "EXAM" or bool((prof.hint_policy or {}).get("examMode")),
        "tutor_stream_thread_key": lambda aid: f"stu-tutor:{aid}",
        "LearningChallengeProfiles": SimpleNamespace(query=SimpleNamespace(get=lambda _cid: current_profile)),
        "LearningGuideMessages": _FakeMsg,
        "LearningGuideThreads": SimpleNamespace(),
        "LearningTutorMessages": _FakeMsg,
        "TeachingJobs": SimpleNamespace(),
        "is_preview_student_active": lambda: False,
        "learning_namespace": learning_ns,
        "_current_tutor_attempt": lambda _u: current_attempt,
        "_guide_thread_or_404": lambda *_a: None,
    }
    _exec_file_body("dojo_plugin/api/v1/learning_routes/tutor_stream.py", route_ns)
    route_ns["SSE_XREAD_BLOCK_MS"] = 5
    route_ns["SSE_LEASE_DURATION_SECONDS"] = 0.02

    try:
        client = app.test_client()
        tiny_webp = "data:image/webp;base64," + base64.b64encode(b"RIFF\x00\x00\x00\x00WEBPVP8 ").decode("ascii")
        r_ok = client.post(
            "/pwncollege_api/v1/learning/tutor/turns/stream",
            json={
                "question": "这段汇编为什么跳转失败？",
                "attemptId": "att_vis_1",
                "hintLevel": "H3",
                "labContext": {
                    "screenshotDataUrl": tiny_webp,
                    "terminalTail": "output line\npwn.college{top_secret_flag_12345}\nsegfault",
                    "failedCheckSummary": "expected flag pwn.college{other_secret} mismatch",
                    "simulationTurn": 2,
                    "activeRuntimeTab": "desktop",
                    "privateState": {"shouldBeIgnored": True},
                },
            },
        )
        assert r_ok.status_code == 200
        job_ctx = enqueued[0]["payload"]["labContext"]
        assert job_ctx["screenshotDataUrl"] == tiny_webp
        assert job_ctx["visualBlocked"] is False
        assert "top_secret_flag_12345" not in job_ctx["terminalTail"]
        assert "[REDACTED_FLAG]" in job_ctx["terminalTail"]
        assert "other_secret" not in job_ctx["failedCheckSummary"]
        assert job_ctx["simulationTurn"] == 2
        assert "privateState" not in job_ctx

        oversized_shot = "data:image/png;base64," + base64.b64encode(b"X" * (260 * 1024)).decode("ascii")
        r_big = client.post(
            "/pwncollege_api/v1/learning/tutor/turns/stream",
            json={
                "question": "截屏太大测试",
                "attemptId": "att_vis_1",
                "labContext": {"screenshotDataUrl": oversized_shot},
            },
        )
        assert r_big.status_code == 400

        r_exam = client.post(
            "/pwncollege_api/v1/learning/tutor/turns/stream",
            json={
                "question": "帮我看看这张图",
                "attemptId": "att_vis_1",
                "hintLevel": "H4",
                "isHighStakesExam": True,
                "labContext": {
                    "screenshotDataUrl": tiny_webp,
                    "terminalTail": "Segmentation fault",
                    "simulationTurn": 3,
                },
            },
        )
        assert r_exam.status_code == 200
        raw_sse = r_exam.get_data(as_text=True)
        assert '"hintLevel":"H1"' in raw_sse
        assert '"visualBlocked":true' in raw_sse
        exam_ctx = enqueued[1]["payload"]["labContext"]
        assert "screenshotDataUrl" not in exam_ctx
        assert exam_ctx["visualBlocked"] is True
        assert exam_ctx["visualBlockReason"] == "HIGH_STAKES_EXAM_POLICY"
    finally:
        sb.set_stream_redis_client(None)
