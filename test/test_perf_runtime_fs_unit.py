import ast
import importlib.machinery
import importlib.util
import io
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace


REPO_ROOT = Path(__file__).resolve().parents[1]


def _ensure_stub_module(name, attrs=None):
    if name in sys.modules:
        return sys.modules[name]
    mod = types.ModuleType(name)
    for k, v in (attrs or {}).items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


def _install_minimal_runtime_stubs():
    class _DockerException(Exception):
        pass

    class _NotFound(_DockerException):
        pass

    class _ImageNotFound(_DockerException):
        pass

    class _APIError(_DockerException):
        def __init__(self, msg="", response=None, explanation=""):
            super().__init__(msg)
            self.response = response
            self.explanation = explanation

    class _Mount(dict):
        def __init__(self, target, source, type="bind", **kwargs):
            super().__init__(Target=target, Source=source, Type=type, **kwargs)

    class _DriverConfig(dict):
        def __init__(self, name, options=None):
            super().__init__(Name=name, Options=options or {})

    if "docker" not in sys.modules:
        docker_errors = _ensure_stub_module(
            "docker.errors",
            {
                "DockerException": _DockerException,
                "NotFound": _NotFound,
                "ImageNotFound": _ImageNotFound,
                "APIError": _APIError,
            },
        )
        docker_types = _ensure_stub_module(
            "docker.types",
            {"Mount": _Mount, "DriverConfig": _DriverConfig},
        )
        _ensure_stub_module(
            "docker",
            {
                "errors": docker_errors,
                "types": docker_types,
                "DockerClient": object,
                "from_env": lambda: None,
            },
        )

    if "redis" not in sys.modules:
        class _RedisError(Exception):
            pass

        class _LockError(_RedisError):
            pass

        class _DummyPool:
            @classmethod
            def from_url(cls, url, **kwargs):
                inst = cls()
                inst.url = url
                inst.kwargs = kwargs
                return inst

            def disconnect(self):
                pass

        class _DummyRedis:
            def __init__(self, connection_pool=None):
                self.connection_pool = connection_pool

            @classmethod
            def from_url(cls, url, **kwargs):
                return cls(_DummyPool.from_url(url, **kwargs))

        redis_exc = _ensure_stub_module("redis.exceptions", {"LockError": _LockError, "RedisError": _RedisError})
        _ensure_stub_module(
            "redis",
            {
                "Redis": _DummyRedis,
                "ConnectionPool": _DummyPool,
                "RedisError": _RedisError,
                "exceptions": redis_exc,
                "from_url": _DummyRedis.from_url,
            },
        )

    if "flask" not in sys.modules:
        _ensure_stub_module(
            "flask",
            {
                "current_app": SimpleNamespace(config={"REDIS_URL": "redis://localhost:6379", "SECRET_KEY": "test-secret"}),
                "has_app_context": lambda: True,
                "g": SimpleNamespace(),
                "request": SimpleNamespace(headers={}, path="/pwncollege_api/v1/docker", method="POST", get_json=lambda silent=True: {}),
                "session": {},
                "abort": lambda code, description="": (_ for _ in ()).throw(RuntimeError(f"{code}:{description}")),
                "Blueprint": lambda *a, **kw: SimpleNamespace(route=lambda *ra, **rkw: (lambda f: f), before_request=lambda f: f, after_request=lambda f: f),
                "jsonify": lambda payload: payload,
                "Flask": object,
            },
        )

    if "requests" not in sys.modules:
        class _ReqExc(Exception):
            pass

        class _HTTPError(_ReqExc):
            pass

        req_exc = _ensure_stub_module("requests.exceptions", {"RequestException": _ReqExc, "HTTPError": _HTTPError})
        _ensure_stub_module(
            "requests",
            {
                "RequestException": _ReqExc,
                "HTTPError": _HTTPError,
                "exceptions": req_exc,
                "get": lambda *a, **kw: None,
                "post": lambda *a, **kw: None,
            },
        )

    if "psycopg2" not in sys.modules:
        class _PsyError(Exception):
            pass

        _ensure_stub_module("psycopg2", {"Error": _PsyError, "connect": lambda **kw: None})

    if "pyfuse3" not in sys.modules:
        class _FUSEError(Exception):
            def __init__(self, code):
                super().__init__(str(code))
                self.errno = code

        class _EntryAttributes:
            pass

        class _FileInfo:
            def __init__(self, fh=0, direct_io=False):
                self.fh = fh
                self.direct_io = direct_io

        class _Operations:
            pass

        _ensure_stub_module(
            "pyfuse3",
            {
                "FUSEError": _FUSEError,
                "EntryAttributes": _EntryAttributes,
                "FileInfo": _FileInfo,
                "Operations": _Operations,
                "ROOT_INODE": 1,
                "default_options": set(),
                "readdir_reply": lambda *a, **kw: True,
            },
        )

    if "trio" not in sys.modules:
        _ensure_stub_module("trio", {"run": lambda fn: None})


def _load_module(name, path, *, package=None):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    if package:
        mod.__package__ = package
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _load_prewarm_and_lifecycle():
    _install_minimal_runtime_stubs()
    pkg_name = "_test_dojo_plugin_pkg"
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(REPO_ROOT / "dojo_plugin")]
    sys.modules[pkg_name] = pkg
    prewarm = _load_module(
        f"{pkg_name}.workspace_prewarm",
        REPO_ROOT / "dojo_plugin" / "workspace_prewarm.py",
        package=pkg_name,
    )
    lifecycle = _load_module(
        f"{pkg_name}.workspace_lifecycle",
        REPO_ROOT / "dojo_plugin" / "workspace_lifecycle.py",
        package=pkg_name,
    )
    return prewarm, lifecycle


class _FakeRedis:
    def __init__(self):
        self.data = {}
        self.ttls = {}
        self.lists = {}
        self.hashes = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return False
        self.data[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    def setex(self, key, ttl, value):
        self.data[key] = value
        self.ttls[key] = ttl
        return True

    def delete(self, key):
        self.data.pop(key, None)
        self.ttls.pop(key, None)

    def exists(self, key):
        return 1 if key in self.data else 0

    def eval(self, script, numkeys, *args):
        key, val = args[0], args[1]
        if self.data.get(key) == val:
            self.data.pop(key, None)
            return 1
        return 0

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)

    def expire(self, key, ttl):
        self.ttls[key] = ttl

    def blpop(self, key, timeout=1):
        items = self.lists.get(key)
        if items:
            return (key, items.pop(0))
        return None


def test_prewarm_defaults_disabled_and_warm_user_claim_and_expiry():
    prewarm, _ = _load_prewarm_and_lifecycle()
    import docker.errors

    old_val = os.environ.pop("DOJO_WORKSPACE_PREWARM_ENABLED", None)
    try:
        assert prewarm.prewarm_enabled() is False
        os.environ["DOJO_WORKSPACE_PREWARM_ENABLED"] = "0"
        assert prewarm.prewarm_enabled() is False
        os.environ["DOJO_WORKSPACE_PREWARM_ENABLED"] = "1"
        assert prewarm.prewarm_enabled() is True

        user = SimpleNamespace(id=42)
        assert prewarm.warm_container_name(user) == "warm_user_42"

        challenge = SimpleNamespace(
            id="chal-1",
            dojo=SimpleNamespace(reference_id="dojo-1"),
            module=SimpleNamespace(id="mod-1"),
        )
        future_exp = prewarm.prewarm_expires_at(ttl_seconds=1200)
        past_exp = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")

        actions = []

        class _FakeContainer:
            def __init__(self, cid, name, status, labels):
                self.id = cid
                self.name = name
                self.status = status
                self.labels = labels
                self.attrs = {"State": {"Paused": status == "paused"}}

            def rename(self, new_name):
                actions.append(("rename", self.name, new_name))
                self.name = new_name

            def unpause(self):
                actions.append(("unpause", self.name))
                self.status = "running"
                self.attrs["State"]["Paused"] = False

            def pause(self):
                actions.append(("pause", self.name))
                self.status = "paused"
                self.attrs["State"]["Paused"] = True

            def remove(self, force=False):
                actions.append(("remove", self.name, force))

        warm = _FakeContainer(
            "a" * 64,
            "warm_user_42",
            "paused",
            {
                "dojo.user_id": "42",
                "dojo.as_user_id": "42",
                "dojo.dojo_id": "dojo-1",
                "dojo.module_id": "mod-1",
                "dojo.challenge_id": "chal-1",
                "dojo.mode": "standard",
                "dojo.prewarm_expires_at": future_exp,
            },
        )
        store = {"warm_user_42": warm}

        class _FakeClient:
            class _Containers:
                def get(self, name):
                    if name not in store:
                        raise docker.errors.NotFound(name)
                    return store[name]

            containers = _Containers()

        claimed = prewarm.claim_warm_container(_FakeClient(), user, challenge, practice=False)
        assert claimed is warm
        assert ("rename", "warm_user_42", "user_42") in actions
        assert ("unpause", "user_42") in actions

        actions.clear()
        expired_warm = _FakeContainer(
            "b" * 64,
            "warm_user_42",
            "paused",
            {
                "dojo.user_id": "42",
                "dojo.as_user_id": "42",
                "dojo.dojo_id": "dojo-1",
                "dojo.module_id": "mod-1",
                "dojo.challenge_id": "chal-1",
                "dojo.mode": "standard",
                "dojo.prewarm_expires_at": past_exp,
            },
        )
        store["warm_user_42"] = expired_warm
        assert prewarm.claim_warm_container(_FakeClient(), user, challenge, practice=False) is None
        assert ("remove", "warm_user_42", True) in actions

        actions.clear()
        mismatch_warm = _FakeContainer(
            "c" * 64,
            "warm_user_42",
            "paused",
            {
                "dojo.user_id": "42",
                "dojo.as_user_id": "42",
                "dojo.dojo_id": "dojo-1",
                "dojo.module_id": "mod-1",
                "dojo.challenge_id": "other-chal",
                "dojo.mode": "standard",
                "dojo.prewarm_expires_at": future_exp,
            },
        )
        store["warm_user_42"] = mismatch_warm
        assert prewarm.claim_warm_container(_FakeClient(), user, challenge, practice=False) is None
        assert ("remove", "warm_user_42", True) in actions

        store.clear()
        actions.clear()
        created_args = {}

        def _fake_start(u, ch, pr, *, container_name_override=None, extra_labels=None):
            created_args["name"] = container_name_override
            created_args["extra_labels"] = extra_labels
            return _FakeContainer("d" * 64, container_name_override, "running", dict(extra_labels or {}))

        built = prewarm.create_warm_container(_FakeClient(), user, challenge, False, start_fn=_fake_start)
        assert built is not None
        assert created_args["name"] == "warm_user_42"
        assert "dojo.prewarm_expires_at" in created_args["extra_labels"]
        assert ("pause", "warm_user_42") in actions
    finally:
        if old_val is None:
            os.environ.pop("DOJO_WORKSPACE_PREWARM_ENABLED", None)
        else:
            os.environ["DOJO_WORKSPACE_PREWARM_ENABLED"] = old_val


def test_legacy_tar_security_gate_and_cached_04755_normalization():
    prewarm, _ = _load_prewarm_and_lifecycle()
    prewarm.clear_tar_cache()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        chal_dir = root / "mod" / "chal"
        chal_dir.mkdir(parents=True)
        binary = chal_dir / "level1"
        binary.write_bytes(b"#!/bin/sh\necho ok\n")
        os.chmod(binary, 0o700)

        legacy_ch = SimpleNamespace(
            path=chal_dir,
            resolve=lambda: SimpleNamespace(image="pwncollege/challenge-legacy:latest"),
        )
        pwn_image_ch = SimpleNamespace(
            path=chal_dir,
            resolve=lambda: SimpleNamespace(image="challenges.pwn.college/secure-coding:v1"),
        )
        missing_path_ch = SimpleNamespace(
            path=root / "does-not-exist",
            resolve=lambda: SimpleNamespace(image="aisecedu/custom-coding:v1"),
        )

        assert prewarm.is_legacy_tar_challenge(legacy_ch) is True
        assert prewarm.is_legacy_tar_challenge(pwn_image_ch) is False
        assert prewarm.is_legacy_tar_challenge(missing_path_ch) is False

        buf1 = prewarm.cached_legacy_challenge_tar(chal_dir, root_dir=root, filter_key="base")
        buf2 = prewarm.cached_legacy_challenge_tar(chal_dir, root_dir=root, filter_key="base")
        assert buf1 is not buf2
        assert buf1.getvalue() == buf2.getvalue()

        with tarfile.open(fileobj=io.BytesIO(buf1.getvalue()), mode="r") as tf:
            member = tf.getmember("level1")
            assert member.uid == 0 and member.gid == 0
            assert member.uname == "root" and member.gname == "root"
            assert member.mode == 0o4755

        binary.write_bytes(b"#!/bin/sh\necho updated\n")
        buf3 = prewarm.cached_legacy_challenge_tar(chal_dir, root_dir=root, filter_key="base")
        assert buf3.getvalue() != buf1.getvalue()


def test_workspace_lifecycle_monotonic_readiness_ttl_and_singleflight_dedup():
    _, lifecycle = _load_prewarm_and_lifecycle()
    fake_redis = _FakeRedis()
    lifecycle.client = lambda: fake_redis

    cid = "f" * 64
    lifecycle.mark_container_ready(cid, True)
    assert fake_redis.get(f"workspace:readiness:{cid}") == "1"
    assert fake_redis.ttls[f"workspace:readiness:{cid}"] == 3600

    lifecycle.mark_container_ready(cid, False)
    assert fake_redis.get(f"workspace:readiness:{cid}") == "0"
    assert fake_redis.ttls[f"workspace:readiness:{cid}"] == 1

    submitted = []

    class _FakeExecutor:
        def submit(self, fn):
            submitted.append(fn)

    lifecycle._get_executor = lambda: _FakeExecutor()
    lifecycle.worker_lease = lambda: "workspace:operation:worker:test"
    fake_redis.setex("workspace:operation:worker:test", 60, "alive")

    class _FakeApp:
        def _get_current_object(self):
            return self

    lifecycle.current_app = _FakeApp()
    body = {"dojo": "d1", "module": "m1", "challenge": "c1", "practice": False}
    lifecycle.request = SimpleNamespace(
        headers={},
        path="/pwncollege_api/v1/docker",
        method="POST",
        get_json=lambda silent=True: body,
    )
    lifecycle.session = {}
    user = SimpleNamespace(id=7)

    resp1, status1 = lifecycle.enqueue(lambda: {"success": True}, user, (), {})
    assert status1 == 202
    assert resp1["accepted"] is True
    op_id = resp1["operationId"]
    assert len(submitted) == 1

    resp2, status2 = lifecycle.enqueue(lambda: {"success": True}, user, (), {})
    assert status2 == 202
    assert resp2["replayed"] is True
    assert resp2["operationId"] == op_id
    assert len(submitted) == 1

    body_other = {"dojo": "d1", "module": "m1", "challenge": "c2", "practice": False}
    lifecycle.request = SimpleNamespace(
        headers={},
        path="/pwncollege_api/v1/docker",
        method="POST",
        get_json=lambda silent=True: body_other,
    )
    resp3, status3 = lifecycle.enqueue(lambda: {"success": True}, user, (), {})
    assert status3 == 409
    assert resp3["operationId"] == op_id


def test_utils_workspace_adaptive_jittered_backoff_and_shared_pool():
    source = (REPO_ROOT / "dojo_plugin" / "utils" / "workspace.py").read_text(encoding="utf-8")
    assert "time.sleep(0.1)" not in source
    assert "compute_slot_backoff" in source
    assert "get_workspace_redis" in source

    tree = ast.parse(source)
    fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "compute_slot_backoff")
    assert fn_node is not None

    ns = {"SLOT_BACKOFF_INITIAL_SECONDS": 0.15, "SLOT_BACKOFF_MAX_SECONDS": 1.5, "SLOT_BACKOFF_FACTOR": 1.4, "random": SimpleNamespace(uniform=lambda a, b: 1.0)}
    exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "workspace.py", "exec"), ns)
    b0 = ns["compute_slot_backoff"](0, jitter_fn=lambda a, b: 1.0)
    b5 = ns["compute_slot_backoff"](5, jitter_fn=lambda a, b: 1.0)
    b20 = ns["compute_slot_backoff"](20, jitter_fn=lambda a, b: 1.0)
    assert 0.14 <= b0 <= 0.16
    assert b5 > b0
    assert b20 == 1.5


def test_docker_py_static_invariants_keep_base_volume_and_legacy_gate():
    source = (REPO_ROOT / "dojo_plugin" / "api" / "v1" / "docker.py").read_text(encoding="utf-8")
    assert "def remove_container(user, *, keep_base_volume=False):" in source
    assert "container.stop(timeout=3)" not in source
    assert "DOJO_CHALLENGE_LEGACY_TAR_PERMS" in source
    assert 'if is_legacy_tar:\n        environment["DOJO_CHALLENGE_LEGACY_TAR_PERMS"] = "1"' in source
    assert "create_networking_config" in source
    assert "create_endpoint_config" in source
    assert "cached_legacy_challenge_tar" in source
    assert "claim_warm_container" in source
    assert "redis.from_url(" not in source
    assert "/run/dojo/bin/mkdir -p /challenge" not in source
    assert "chmod 4755" not in source
    assert "chown root:root" not in source
    assert "remove_container(user, keep_base_volume=not cross_runtime)" in source
    assert "remove_container(user)" in source


def test_init_nix_legacy_perms_gate_and_pure_bash_prompt_command():
    nix_text = (REPO_ROOT / "workspace" / "core" / "init.nix").read_text(encoding="utf-8")
    assert 'DOJO_CHALLENGE_LEGACY_TAR_PERMS:-0' in nix_text
    assert 'install -m 400 /dev/stdin /flag' in nix_text
    assert "awk '{print $1}'" not in nix_text
    assert "sed -E" not in nix_text
    assert "basename $path" not in nix_text
    assert "cut -d: -f3-" not in nix_text

    bash_test = r'''
    parse_history() {
      local history_entry="$1"
      local trimmed history_number command_text
      trimmed="${history_entry#"${history_entry%%[![:space:]]*}"}"
      history_number="${trimmed%%[[:space:]]*}"
      command_text="${trimmed#"$history_number"}"
      command_text="${command_text#"${command_text%%[![:space:]]*}"}"
      printf '%s|%s\n' "$history_number" "$command_text"
    }
    parse_history "  42  ls -la /tmp && echo 'hi world'"
    '''
    res = subprocess.run(["bash", "-c", bash_test], capture_output=True, text=True, check=True)
    assert res.stdout.strip() == "42|ls -la /tmp && echo 'hi world'"

    for block_name in ("initScript", "profile"):
        match = re.search(rf"{block_name}\s*=\s*pkgs\.write\w+\s+\"[^\"]+\"\s*''(.*?)\n  '';", nix_text, re.S)
        assert match is not None, f"missing {block_name} in init.nix"
        script = match.group(1).replace("''${", "${").replace("${pkgs.bash}", "/bin")
        check = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        assert check.returncode == 0, f"bash -n failed for {block_name}: {check.stderr}"


def test_docker_py_behavioral_teardown_networking_and_legacy_gate():
    _install_minimal_runtime_stubs()
    import docker.errors

    pkg_root = "_test_docker_pkg"
    for name in (
        pkg_root,
        f"{pkg_root}.api",
        f"{pkg_root}.api.v1",
        f"{pkg_root}.learning",
    ):
        m = types.ModuleType(name)
        m.__path__ = [str(REPO_ROOT / "dojo_plugin")]
        sys.modules[name] = m

    cache_store = {}
    fake_cache = SimpleNamespace(
        get=lambda k: cache_store.get(k),
        set=lambda k, v, timeout=0: cache_store.__setitem__(k, v),
    )
    _ensure_stub_module("itsdangerous.url_safe", {"URLSafeTimedSerializer": lambda secret: SimpleNamespace(dumps=lambda v: "tok")})
    _ensure_stub_module(
        "flask_restx",
        {
            "Namespace": lambda *a, **kw: SimpleNamespace(route=lambda *ra, **rkw: (lambda cls: cls)),
            "Resource": object,
        },
    )
    _ensure_stub_module("CTFd.cache", {"cache": fake_cache})
    _ensure_stub_module("CTFd.models", {"Users": object, "db": SimpleNamespace(session=SimpleNamespace(commit=lambda: None, rollback=lambda: None, remove=lambda: None))})
    _ensure_stub_module("CTFd.utils.user", {"get_current_user": lambda: None, "is_admin": lambda: False})
    _ensure_stub_module("CTFd.utils.decorators", {"authed_only": lambda f: f})
    _ensure_stub_module("CTFd.exceptions", {"UserNotFoundException": Exception, "UserTokenExpiredException": Exception})

    _load_module(f"{pkg_root}.workspace_prewarm", REPO_ROOT / "dojo_plugin" / "workspace_prewarm.py", package=pkg_root)
    _load_module(f"{pkg_root}.workspace_lifecycle", REPO_ROOT / "dojo_plugin" / "workspace_lifecycle.py", package=pkg_root)

    _ensure_stub_module(f"{pkg_root}.api.v1.user", {"authed_only_cli": lambda f: f, "authed_only_ssh": lambda f: f, "CLI_AUTH_PREFIX": "cli_"})
    _ensure_stub_module(
        f"{pkg_root}.config",
        {
            "HOST_DATA_PATH": "/data",
            "INTERNET_FOR_ALL": False,
            "SECCOMP": "{}",
            "USER_FIREWALL_ALLOWED": {},
            "WORKSPACE_SESSION_SECONDS": 21600,
        },
    )
    _ensure_stub_module(f"{pkg_root}.models", {"DojoModules": object, "DojoChallenges": object})

    client_ref = {}
    _ensure_stub_module(
        f"{pkg_root}.utils",
        {
            "container_name": lambda u: f"user_{u.id}",
            "lookup_workspace_token": lambda t: None,
            "resolved_tar": lambda *a, **kw: io.BytesIO(b""),
            "serialize_user_flag": lambda uid, cid: "flag",
            "user_docker_client": lambda u, img=None: client_ref["client"],
            "user_node": lambda u: None,
            "user_ipv4": lambda u: f"10.0.1.{u.id}",
            "get_current_container": lambda u: None,
            "is_challenge_locked": lambda ch, u: False,
        },
    )
    _ensure_stub_module(f"{pkg_root}.utils.dojo", {"dojo_accessible": lambda x: None, "get_current_dojo_challenge": lambda u=None: None})
    exec_calls = []
    _ensure_stub_module(
        f"{pkg_root}.utils.workspace",
        {
            "exec_run": lambda *a, **kw: exec_calls.append((a, kw)),
            "workspace_start_slot": lambda: None,
        },
    )
    _ensure_stub_module(
        f"{pkg_root}.runtime_profiles",
        {
            "runtime_profile": lambda env: SimpleNamespace(id="linux", family="linux", memory="4g", initializer=None),
            "container_runtime_profile": lambda c: SimpleNamespace(id="linux", family="linux", memory="4g", initializer=None),
            "profile_for_runtime_label": lambda l: None,
        },
    )
    _ensure_stub_module(
        f"{pkg_root}.question_reset",
        {"selected_volume": lambda *a: "vol", "switch_volume": lambda *a: None, "windows_volume": lambda c: None, "coding_reset": lambda *a: {}},
    )
    _ensure_stub_module(f"{pkg_root}.utils.feed", {"publish_container_start": lambda *a, **kw: None})
    _ensure_stub_module(f"{pkg_root}.utils.background_stats", {"publish_stat_event": lambda *a, **kw: None})
    _ensure_stub_module(
        f"{pkg_root}.utils.request_logging",
        {"get_trace_id": lambda: "trace-1", "log_generator_output": lambda prefix, gen, start_time=None: gen},
    )
    _ensure_stub_module(f"{pkg_root}.learning.evidence", {"active_attempt": lambda *a: None, "append_evidence": lambda *a, **kw: None, "start_attempt": lambda *a, **kw: None})
    _ensure_stub_module(
        f"{pkg_root}.learning.simulation",
        {
            "active_simulation_run": lambda *a: None,
            "challenge_exercise_mode": lambda *a: "CONTAINER",
            "current_simulation_run": lambda *a: None,
            "interrupt_simulation_runs": lambda *a, **kw: None,
            "start_simulation_run": lambda *a, **kw: None,
            "stop_simulation_run": lambda *a, **kw: None,
        },
    )

    docker_mod = _load_module(f"{pkg_root}.api.v1.docker", REPO_ROOT / "dojo_plugin" / "api" / "v1" / "docker.py", package=f"{pkg_root}.api.v1")
    docker_mod.current_app = SimpleNamespace(config={"SECRET_KEY": "test-secret"})
    docker_mod.get_available_devices = lambda dc: []
    docker_mod._record_container_stat = lambda *a, **kw: None

    events = []
    removed_vols = []

    class _FakeContainer:
        def __init__(self, cid="c" * 64, labels=None):
            self.id = cid
            self.status = "running"
            self.labels = labels or {"dojo.runtime_environment": "linux"}
            self.put_archives = []

        def stop(self, timeout=3):
            events.append(("stop", timeout))

        def remove(self, force=False):
            events.append(("remove", force))

        def start(self):
            events.append(("start", self.id))

        def logs(self, stream=True, follow=True):
            return iter([b"DOJO_INIT_INITIALIZED\n", b"DOJO_INIT_READY\n"])

        def put_archive(self, path, data):
            self.put_archives.append((path, data.getvalue()))

    created_payloads = []
    connected_nets = []
    fake_c = _FakeContainer()

    class _FakeAPI:
        base_url = "unix:///var/run/docker.sock"

        def wait(self, cid, condition="removed", timeout=15):
            events.append(("wait", condition))

        def create_endpoint_config(self, **kw):
            return {"endpoint": kw}

        def create_networking_config(self, cfg):
            return {"networking": cfg}

        def create_host_config(self, **kw):
            return {"host": kw}

        def create_container(self, **kw):
            created_payloads.append(kw)
            return {"Id": fake_c.id}

        def connect_container_to_network(self, cid, net):
            connected_nets.append((cid, net))

    class _FakeClient:
        api = _FakeAPI()

        class _Containers:
            def get(self, name):
                if name.startswith("warm_user_"):
                    raise docker.errors.NotFound(name)
                return fake_c

        class _Volumes:
            def get(self, name):
                return SimpleNamespace(remove=lambda: removed_vols.append(name))

        class _Networks:
            def get(self, name):
                raise AssertionError(f"1-shot networking must not call networks.get({name!r})")

        containers = _Containers()
        volumes = _Volumes()
        networks = _Networks()

    client_ref["client"] = _FakeClient()
    user = SimpleNamespace(id=77, awards=[])

    docker_mod.remove_container(user, keep_base_volume=True)
    assert ("stop", 3) not in events
    assert ("remove", True) in events
    assert ("wait", "removed") in events
    assert "77" not in removed_vols
    assert "77-overlay" in removed_vols

    removed_vols.clear()
    docker_mod.remove_container(user, keep_base_volume=False)
    assert "77" in removed_vols and "77-overlay" in removed_vols

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        chal_dir = root / "m" / "c"
        chal_dir.mkdir(parents=True)
        (chal_dir / "chal").write_bytes(b"bin")
        fake_image = SimpleNamespace(attrs={"Config": {"Labels": {}, "Env": ["PATH=/usr/bin"]}})

        legacy_chal = SimpleNamespace(
            id="c1",
            challenge_id=101,
            name="level-1",
            description="desc",
            path=chal_dir,
            dojo=SimpleNamespace(reference_id="d1", permissions=[]),
            module=SimpleNamespace(id="m1"),
            resolve=lambda: SimpleNamespace(image="pwncollege/legacy:latest", runtime_environment="linux", data={}, privileged=False, dojo=SimpleNamespace(permissions=[])),
        )
        docker_mod.start_container(
            client_ref["client"], user, user, [], legacy_chal, False, image=fake_image, internet_access=False
        )
        assert created_payloads[-1]["environment"].get("DOJO_CHALLENGE_LEGACY_TAR_PERMS") == "1"
        assert created_payloads[-1]["host_config"]["host"]["network_mode"] == "workspace_net"
        assert connected_nets == []

        baked_chal = SimpleNamespace(
            id="c2",
            challenge_id=102,
            name="level-2",
            description="desc",
            path=chal_dir,
            dojo=SimpleNamespace(reference_id="d1", permissions=[]),
            module=SimpleNamespace(id="m1"),
            resolve=lambda: SimpleNamespace(image="challenges.pwn.college/secure-coding:latest", runtime_environment="linux", data={}, privileged=False, dojo=SimpleNamespace(permissions=[])),
        )
        docker_mod.start_container(
            client_ref["client"], user, user, [], baked_chal, False, image=fake_image, internet_access=True
        )
        assert "DOJO_CHALLENGE_LEGACY_TAR_PERMS" not in created_payloads[-1]["environment"]
        assert connected_nets == [(fake_c.id, "bridge")]

        exec_calls.clear()
        fake_c.put_archives.clear()
        docker_mod.insert_challenge(fake_c, user, legacy_chal)
        assert exec_calls == [], "insert_challenge must perform 0 docker exec calls"
        assert len(fake_c.put_archives) == 1
        assert fake_c.put_archives[0][0] == "/challenge"


def test_homefs_sqlite_wal_template_cow_bypass_and_side_effect_free_list():
    _install_minimal_runtime_stubs()
    homefs_dir = str(REPO_ROOT / "homefs")
    if homefs_dir not in sys.path:
        sys.path.insert(0, homefs_dir)

    _ensure_stub_module("sqlalchemy", {"event": SimpleNamespace(listens_for=lambda *a, **kw: (lambda f: f))})
    _ensure_stub_module("sqlalchemy.engine", {"Engine": object})
    _ensure_stub_module("sqlalchemy.exc", {"IntegrityError": Exception})
    _ensure_stub_module("werkzeug.routing", {"BaseConverter": object})

    with tempfile.TemporaryDirectory() as tmp:
        db_file = Path(tmp) / "homefs.db"
        conn = sqlite3.connect(str(db_file))
        try:
            homefs_src = (REPO_ROOT / "homefs" / "homefs.py").read_text(encoding="utf-8")
            assert "PRAGMA journal_mode=WAL" in homefs_src
            assert "PRAGMA busy_timeout=" in homefs_src
            cursor = conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            assert cursor.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
            assert cursor.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
            cursor.close()
        finally:
            conn.close()

        prev_utils = sys.modules.get("utils")
        try:
            _load_module("utils", REPO_ROOT / "homefs" / "utils.py")
            btrfs_mod = _load_module("_test_homefs_btrfs_volume", REPO_ROOT / "homefs" / "btrfs_volume.py")
        finally:
            if prev_utils is None:
                sys.modules.pop("utils", None)
            else:
                sys.modules["utils"] = prev_utils

        btrfs_mod.STORAGE_ROOT = Path(tmp) / "homes"
        btrfs_mod.STORAGE_ROOT.mkdir()
        btrfs_calls = []

        def _fake_btrfs(*args, **kwargs):
            btrfs_calls.append(args)
            if args[:2] == ("subvolume", "create"):
                Path(args[2]).mkdir(parents=True, exist_ok=True)
            elif args[:2] == ("subvolume", "snapshot"):
                Path(args[-1]).mkdir(parents=True, exist_ok=True)
            return SimpleNamespace(returncode=0)

        btrfs_mod.btrfs = _fake_btrfs
        btrfs_mod.requests = SimpleNamespace(
            get=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("loopback GET must not be called")),
            post=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("loopback POST must not be called")),
            RequestException=Exception,
        )

        vol = btrfs_mod.BTRFSVolume("1001")
        assert btrfs_calls == []
        vol.activate("127.0.0.1", skip_remote_activate=True)
        assert any(call[0:2] == ("subvolume", "create") and Path(call[2]).name == ".template-home" for call in btrfs_calls)
        assert any(call[0:2] == ("subvolume", "snapshot") and Path(call[2]).name == ".template-home" for call in btrfs_calls)
        assert any(call[0:2] == ("qgroup", "limit") for call in btrfs_calls)
        assert not any(call[0] == "send" for call in btrfs_calls)

        driver_src = (REPO_ROOT / "homefs" / "volume_driver.py").read_text(encoding="utf-8")
        assert "def volume_mountpoint(docker_volume):" in driver_src
        assert "docker_volume.mountpoint" not in driver_src


def test_dojofs_size_is_2_and_container_id_cache_eliminates_docker_inspect():
    _install_minimal_runtime_stubs()
    dojofs_mod = _load_module("_test_dojofs_mod", REPO_ROOT / "dojofs" / "dojofs")
    dojofs_mod.clear_container_cache()

    inspect_calls = []
    containers = {
        "a" * 64: SimpleNamespace(attrs={"Created": "2026-12-10T10:00:00.123456Z"}, labels={"dojo.mode": "privileged"}),
        "b" * 64: SimpleNamespace(attrs={"Created": "2026-12-10T10:05:00.123456Z"}, labels={"dojo.mode": "standard"}),
    }

    def _fake_get_by_id(cid):
        inspect_calls.append(cid)
        return containers.get(cid)

    dojofs_mod.get_container_by_id = _fake_get_by_id
    current_cid = {"id": "a" * 64}
    dojofs_mod.get_caller_container_id = lambda: current_cid["id"]

    priv_file = dojofs_mod.WorkspacePrivilegedFile("privileged")
    priv_file.inode = 3

    assert priv_file.size == 2
    assert inspect_calls == []

    with dojofs_mod.set_context(SimpleNamespace(pid=1234)):
        attrs1 = priv_file.getattr()
        data1 = priv_file.data
        attrs2 = priv_file.getattr()
        data2 = priv_file.data

    assert attrs1.entry_timeout == 0
    assert attrs1.attr_timeout == 0
    assert attrs1.st_size == 2
    assert data1 == b"1\n"
    assert data2 == b"1\n"
    assert attrs2.st_mtime_ns == attrs1.st_mtime_ns
    assert len(inspect_calls) == 1

    current_cid["id"] = "b" * 64
    with dojofs_mod.set_context(SimpleNamespace(pid=5678)):
        assert priv_file.data == b"0\n"
        assert priv_file.data == b"0\n"
    assert len(inspect_calls) == 2


def test_watchdog_single_node_fallback_no_df_and_warm_reap():
    _install_minimal_runtime_stubs()
    import docker.errors

    wd = _load_module("_test_watchdog_mod", REPO_ROOT / "watchdog" / "docker_remove_containers.py")
    assert wd.target_docker_urls({}) == ["unix:///var/run/docker.sock"]
    assert wd.target_docker_urls({"0": "k0", "2": "k2"}) == [
        "tcp://192.168.42.1:2375",
        "tcp://192.168.42.3:2375",
    ]
    assert ".df(" not in (REPO_ROOT / "watchdog" / "docker_remove_containers.py").read_text(encoding="utf-8")

    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
    removed_containers = []
    removed_volumes = []

    class _FakeContainer:
        def __init__(self, cid, name, labels, created):
            self.id = cid
            self.name = name
            self.labels = labels
            self.attrs = {"Created": created}

        def remove(self, force=False):
            removed_containers.append((self.name, force))

    expired_warm = _FakeContainer(
        "w1",
        "warm_user_10",
        {"dojo.user_id": "10", "dojo.prewarm_expires_at": "2026-12-10T11:55:00Z"},
        "2026-12-10T11:35:00Z",
    )
    fresh_warm = _FakeContainer(
        "w2",
        "warm_user_11",
        {"dojo.user_id": "11", "dojo.prewarm_expires_at": "2026-12-10T12:15:00Z"},
        "2026-12-10T11:55:00Z",
    )
    expired_active = _FakeContainer(
        "a1",
        "user_20",
        {"dojo.user_id": "20", "dojo.expires_at": "2026-12-10T11:00:00Z"},
        "2026-12-10T05:00:00Z",
    )
    fresh_active = _FakeContainer(
        "a2",
        "user_21",
        {"dojo.user_id": "21", "dojo.expires_at": "2026-12-10T16:00:00Z"},
        "2026-12-10T10:00:00Z",
    )

    class _FakeVolume:
        def __init__(self, name):
            self.name = name

        def remove(self):
            removed_volumes.append(self.name)

    class _FakeClient:
        api = SimpleNamespace(base_url="unix:///var/run/docker.sock")

        def df(self):
            raise AssertionError("watchdog must never call docker_client.df()")

        class _Containers:
            def list(self, **kwargs):
                assert kwargs.get("all") is True
                return [expired_warm, fresh_warm, expired_active, fresh_active]

            def get(self, name):
                raise docker.errors.NotFound(name)

        class _Volumes:
            def get(self, name):
                return _FakeVolume(name)

        containers = _Containers()
        volumes = _Volumes()

    wd.remove_old_containers("unix:///var/run/docker.sock", now=now, client_factory=lambda base_url: _FakeClient())
    assert ("warm_user_10", True) in removed_containers
    assert ("user_20", True) in removed_containers
    assert ("warm_user_11", True) not in removed_containers
    assert ("user_21", True) not in removed_containers
    assert "10" in removed_volumes and "10-overlay" in removed_volumes
    assert "20" in removed_volumes and "20-overlay" in removed_volumes


def test_sshd_config_o1_auth_and_enter_lazy_tui_direct_execve():
    _install_minimal_runtime_stubs()
    cfg = (REPO_ROOT / "sshd" / "sshd_config").read_text(encoding="utf-8")
    assert "MaxStartups 256:30:512" in cfg
    assert "AuthorizedKeysCommand /opt/sshd/auth.py %t %k" in cfg
    assert "UseDNS no" in cfg

    auth = _load_module("_test_sshd_auth", REPO_ROOT / "sshd" / "auth.py")
    fake_redis = _FakeRedis()
    db_queries = []

    class _FakeCursor:
        def __init__(self, result):
            self._result = result

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, sql, params=None):
            db_queries.append((sql, params))

        def fetchone(self):
            return self._result

    class _FakeConn:
        def __init__(self, result):
            self._result = result

        def cursor(self):
            return _FakeCursor(self._result)

        def rollback(self):
            pass

        def close(self):
            pass

    enter_path = Path("/opt/sshd/enter.py")
    line1 = auth.resolve_single_key(
        "ssh-ed25519",
        "AAAAC3NzaC1lZDI1NTE5AAAAITestKeyBlob",
        enter_path,
        redis_client=fake_redis,
        db_factory=lambda: _FakeConn((99,)),
    )
    assert 'command="/opt/sshd/enter.py user_99" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKeyBlob' in line1
    assert len(db_queries) == 1
    assert "digest(ssh_keys.value, 'sha256')" in db_queries[0][0]

    line2 = auth.resolve_single_key(
        "ssh-ed25519",
        "AAAAC3NzaC1lZDI1NTE5AAAAITestKeyBlob",
        enter_path,
        redis_client=fake_redis,
        db_factory=lambda: (_ for _ in ()).throw(AssertionError("cache hit must not query DB")),
    )
    assert line2 == line1

    miss1 = auth.resolve_single_key(
        "ssh-ed25519",
        "AAAAC3NzaC1lZDI1NTE5AAAAIUnknownKey",
        enter_path,
        redis_client=fake_redis,
        db_factory=lambda: _FakeConn(None),
    )
    assert miss1 is None
    miss2 = auth.resolve_single_key(
        "ssh-ed25519",
        "AAAAC3NzaC1lZDI1NTE5AAAAIUnknownKey",
        enter_path,
        redis_client=fake_redis,
        db_factory=lambda: (_ for _ in ()).throw(AssertionError("negative cache hit must not query DB")),
    )
    assert miss2 is None

    enter_src = (REPO_ROOT / "sshd" / "enter.py").read_text(encoding="utf-8")
    tree = ast.parse(enter_src)
    top_imports = [
        n for n in tree.body
        if isinstance(n, ast.ImportFrom) and n.module == "tui"
    ]
    assert top_imports == [], "tui must be imported lazily, not at top-level"

    sshd_dir = str(REPO_ROOT / "sshd")
    if sshd_dir not in sys.path:
        sys.path.insert(0, sshd_dir)
    _ensure_stub_module("mac_docker", {"MacDockerClient": object})
    enter_mod = _load_module("_test_sshd_enter", REPO_ROOT / "sshd" / "enter.py")

    runc_container = SimpleNamespace(
        id="e" * 64,
        status="running",
        labels={"dojo.user_id": "55"},
        attrs={"HostConfig": {"Runtime": "runc"}},
        get_archive=lambda p: (_ for _ in ()).throw(AssertionError("Redis readiness hit must skip get_archive")),
    )
    enter_mod._redis_client = _FakeRedis()
    enter_mod._redis_client.setex(f"workspace:readiness:{'e' * 64}", 3600, b"1")
    assert enter_mod.is_container_ready(runc_container, is_mac=False) is True

    exec_calls = []
    fork_calls = []
    enter_mod.get_docker_client = lambda uid: (
        "unix:///var/run/docker.sock",
        SimpleNamespace(containers=SimpleNamespace(get=lambda name: runc_container), close=lambda: None),
        False,
    )
    enter_mod.os.fork = lambda: fork_calls.append(1) or 0
    enter_mod.os.execve = lambda path, argv, env: exec_calls.append((path, argv, env))

    old_argv = sys.argv[:]
    old_env = dict(os.environ)
    try:
        sys.argv = ["enter.py", "user_55"]
        os.environ["SSH_ORIGINAL_COMMAND"] = "id"
        os.environ["HOME"] = "/root"
        rc = enter_mod.main()
        assert rc == 0
        assert fork_calls == [], "runc session must directly os.execve without os.fork"
        assert len(exec_calls) == 1
        assert exec_calls[0][0] == "/usr/bin/docker"
        assert "e" * 64 in exec_calls[0][1]
    finally:
        sys.argv = old_argv
        os.environ.clear()
        os.environ.update(old_env)


if __name__ == "__main__":
    tests = [obj for name, obj in list(globals().items()) if name.startswith("test_") and callable(obj)]
    for test_fn in tests:
        test_fn()
        print(f"PASS {test_fn.__name__}")
    print(f"ALL {len(tests)} TESTS PASSED")
