"""Comprehensive unit tests for backend, ORM, PostgreSQL & Redis 1000x optimizations."""

from __future__ import annotations

from contextlib import contextmanager
import ast
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock


ROOT = Path(__file__).resolve().parents[1]


class _FakePipeline:
    def __init__(self, store):
        self._store = store
        self._ops = []

    def __getattr__(self, name):
        def _record(*args, **kwargs):
            self._ops.append((name, args, kwargs))
            return self

        return _record

    def execute(self):
        results = []
        for name, args, kwargs in self._ops:
            results.append(getattr(self._store, name)(*args, **kwargs))
        self._ops.clear()
        return results


class _FakeRedis:
    def __init__(self):
        self.kv = {}
        self.hashes = {}
        self.zsets = {}
        self.streams = []
        self.published = []
        self.calls = []
        self.xautoclaim_batches = []
        self.pending_counts = {}

    def pipeline(self):
        return _FakePipeline(self)

    def get(self, key):
        self.calls.append(("get", key))
        return self.kv.get(key)

    def set(self, key, value, ex=None, nx=False):
        self.calls.append(("set", key, ex, nx))
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    def delete(self, *keys):
        self.calls.append(("delete", keys))
        deleted = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                deleted += 1
            if key in self.hashes:
                del self.hashes[key]
                deleted += 1
        return deleted

    def incr(self, key):
        self.calls.append(("incr", key))
        val = int(self.kv.get(key) or "0") + 1
        self.kv[key] = str(val)
        return val

    def hset(self, key, mapping=None):
        self.calls.append(("hset", key))
        bucket = self.hashes.setdefault(key, {})
        for field, val in (mapping or {}).items():
            bucket[str(field)] = str(val)
        return len(mapping or {})

    def hget(self, key, field):
        self.calls.append(("hget", key, str(field)))
        return self.hashes.get(key, {}).get(str(field))

    def hmget(self, key, fields):
        self.calls.append(("hmget", key, tuple(fields)))
        bucket = self.hashes.get(key, {})
        return [bucket.get(str(field)) for field in fields]

    def zadd(self, key, mapping):
        self.calls.append(("zadd", key))
        bucket = self.zsets.setdefault(key, {})
        bucket.update(mapping)
        return len(mapping)

    def zremrangebyrank(self, key, start, stop):
        self.calls.append(("zremrangebyrank", key, start, stop))
        return 0

    def zremrangebyscore(self, key, min_s, max_s):
        self.calls.append(("zremrangebyscore", key, min_s, max_s))
        return 0

    def zrevrangebyscore(self, key, max_s, min_s, start=0, num=50):
        self.calls.append(("zrevrangebyscore", key, max_s, min_s, start, num))
        bucket = self.zsets.get(key, {})
        items = [
            (score, member)
            for member, score in bucket.items()
            if score >= float(min_s)
        ]
        items.sort(key=lambda pair: pair[0], reverse=True)
        return [member for _, member in items[start : start + num]]

    def publish(self, channel, payload):
        self.calls.append(("publish", channel))
        self.published.append((channel, payload))
        return 1

    def xadd(self, stream, fields, maxlen=None, approximate=False):
        self.calls.append(("xadd", stream, maxlen, approximate))
        msg_id = f"{int(time.time() * 1000)}-0"
        self.streams.append((msg_id, stream, fields, maxlen, approximate))
        return msg_id

    def xautoclaim(self, stream, group, consumer, min_idle_time=0, start_id="0-0", count=10):
        self.calls.append(("xautoclaim", stream, group, min_idle_time, start_id, count))
        if self.xautoclaim_batches:
            return self.xautoclaim_batches.pop(0)
        return ("0-0", [])

    def xpending_range(self, stream, group, min="-", max="+", count=1):
        delivered = self.pending_counts.get(min, 1)
        return [{"message_id": min, "times_delivered": delivered}]

    def xackdel(self, stream, group, message_id):
        self.calls.append(("xackdel", stream, group, message_id))
        return 1

    def time(self):
        now = time.time()
        secs = int(now)
        return (secs, int((now - secs) * 1_000_000))

    def eval(self, script, numkeys, *args):
        self.calls.append(("eval", numkeys, args))
        ver_key, cache_key = args[0], args[1]
        expected_ver, payload, ttl = args[2], args[3], int(args[4])
        current_ver = str(self.kv.get(ver_key) or "0")
        if current_ver == str(expected_ver):
            self.kv[cache_key] = payload
            return 1
        return 0


@contextmanager
def _patched_modules(stubs: dict[str, ModuleType]):
    saved = {}
    for mod_name, mod_obj in stubs.items():
        saved[mod_name] = sys.modules.get(mod_name)
        sys.modules[mod_name] = mod_obj
    try:
        yield
    finally:
        for mod_name, old in saved.items():
            if old is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = old


def _load_module_with_stubs(name: str, rel_path: str, stubs: dict[str, ModuleType]):
    with _patched_modules(stubs):
        spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
            return module
        finally:
            sys.modules.pop(name, None)


def _sqlalchemy_stub():
    sqla = ModuleType("sqlalchemy")
    sqla.text = lambda s: s
    sqla.inspect = lambda obj: obj._inspector
    sqla.event = SimpleNamespace(listens_for=lambda *a, **k: (lambda fn: fn), listen=lambda *a, **k: None)
    sqla.String = str
    sqla.Integer = int
    sqla.Float = float
    sqla.case = lambda *a, **k: None
    sqla.cast = lambda *a, **k: None
    sqla.func = SimpleNamespace()
    sqla_exc = ModuleType("sqlalchemy.exc")

    class _DBAPIError(Exception):
        def __init__(self, pgcode=None):
            super().__init__(f"pgcode={pgcode}")
            self.orig = SimpleNamespace(pgcode=pgcode)

    sqla_exc.DBAPIError = _DBAPIError
    sqla_exc.IntegrityError = type("IntegrityError", (Exception,), {})
    sqla_engine = ModuleType("sqlalchemy.engine")
    sqla_engine.Engine = object
    sqla_orm = ModuleType("sqlalchemy.orm")
    sqla_orm.Session = object
    sqla_orm.selectinload = lambda *a, **k: None
    sqla_orm.joinedload = lambda *a, **k: None
    sqla_sql = ModuleType("sqlalchemy.sql")
    sqla_sql.or_ = lambda *a: a
    return {
        "sqlalchemy": sqla,
        "sqlalchemy.exc": sqla_exc,
        "sqlalchemy.engine": sqla_engine,
        "sqlalchemy.orm": sqla_orm,
        "sqlalchemy.sql": sqla_sql,
    }


def _redis_stub(fake_pool_factory=None):
    mod = ModuleType("redis")

    class RedisError(Exception):
        pass

    class ConnectionError(RedisError):
        pass

    class ResponseError(RedisError):
        pass

    class ConnectionPool:
        created = []

        def __init__(self, url, **kwargs):
            self.url = url
            self.kwargs = kwargs
            self.disconnected = False
            ConnectionPool.created.append(self)

        @classmethod
        def from_url(cls, url, **kwargs):
            if fake_pool_factory:
                return fake_pool_factory(url, **kwargs)
            return cls(url, **kwargs)

        def disconnect(self):
            self.disconnected = True

    class Redis:
        def __init__(self, connection_pool=None):
            self.connection_pool = connection_pool

    mod.RedisError = RedisError
    mod.ConnectionError = ConnectionError
    mod.ResponseError = ResponseError
    mod.ConnectionPool = ConnectionPool
    mod.Redis = Redis
    return mod


def test_db_migrations_registers_all_25_blueprint_indexes_and_autocommit():
    db_mig = _load_module_with_stubs(
        "test_perf_db_migrations",
        "dojo_plugin/db_migrations.py",
        _sqlalchemy_stub(),
    )
    assert len(db_mig.PERFORMANCE_INDEX_DEFINITIONS) == 25
    names = [idx_name for _, idx_name, _ in db_mig.PERFORMANCE_INDEX_DEFINITIONS]
    assert len(set(names)) == 25
    expected_names = {
        "ix_submissions_user_correct_date_chal",
        "ix_submissions_date_desc",
        "ix_submissions_user_challenge",
        "ix_learning_attempts_user_started_desc",
        "ix_learning_attempts_user_active_started",
        "ix_learning_attempts_dojo_status_started",
        "ix_model_invocations_created_desc",
        "ix_teaching_job_outbox_unpublished_created",
        "ix_teaching_jobs_owner_active_updated",
        "ix_teaching_jobs_failed_completed",
        "ix_teaching_agent_actions_actor_pending",
        "ix_teaching_agent_threads_user_active_updated",
        "ix_teaching_agent_messages_thread_assistant_created",
        "ix_teaching_agent_messages_user_assistant_created",
        "ix_agent_event_outbox_thread_type_call",
        "ix_learning_audit_events_actor_action_created",
        "ix_dojos_data_type",
        "ix_dojos_data_join_code",
        "ix_workspace_tokens_user_id",
        "ix_material_asset_copies_owner_id",
        "ix_rainier_identities_user_id",
        "ix_rainier_submissions_assessment_id",
        "ix_teaching_session_events_actor_id",
        "ix_learning_appeals_reviewer_id",
        "ix_survey_responses_dojo_user",
    }
    assert set(names) == expected_names

    concurrent_stmts = db_mig.performance_index_statements(concurrent=True)
    assert len(concurrent_stmts) == 25
    assert all("CREATE INDEX CONCURRENTLY IF NOT EXISTS " in s for s in concurrent_stmts)

    tx_stmts = db_mig.performance_index_statements(concurrent=False)
    assert len(tx_stmts) == 25
    assert all("CONCURRENTLY" not in s for s in tx_stmts)
    for stmt in tx_stmts:
        assert db_mig.assert_additive_sql(stmt) == stmt

    perf_mig = next(
        m for m in db_mig.ADDITIVE_MIGRATIONS
        if m.version == "0006_performance_covering_and_fk_indexes"
    )
    assert perf_mig.postgres_only is True
    assert perf_mig.target_table == "submissions"

    executed_sql = []
    isolation_seen = []

    class FakeConn:
        def execution_options(self, **opts):
            isolation_seen.append(opts)
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt):
            executed_sql.append(stmt)

    all_tables = {table for table, _, _ in db_mig.PERFORMANCE_INDEX_DEFINITIONS}
    fake_engine = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"),
        _inspector=SimpleNamespace(get_table_names=lambda: list(all_tables)),
        connect=lambda: FakeConn(),
    )
    applied = db_mig.apply_concurrent_indexes(fake_engine)
    assert len(applied) == 25
    assert len(executed_sql) == 25
    assert isolation_seen == [{"isolation_level": "AUTOCOMMIT"}]


def test_gunicorn_config_is_arbiter_safe_and_disposes_singletons():
    src = (ROOT / "ops/gunicorn-ctfd.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            segment = ast.get_source_segment(src, node) or ""
            assert "gevent" not in segment
    assert "patch_all" not in src or "Never import or invoke gevent.monkey.patch_all()" in src

    old_preload = os.environ.pop("CTFD_PRELOAD_APP", None)
    try:
        mod = _load_module_with_stubs("test_gunicorn_ctfd", "ops/gunicorn-ctfd.py", {})
        assert mod.keepalive == 65
        assert mod.worker_connections == 250
        assert mod.max_requests == 10000
        assert mod.max_requests_jitter == 1000
        assert mod.preload_app is False

        os.environ["CTFD_PRELOAD_APP"] = "1"
        mod_preload = _load_module_with_stubs("test_gunicorn_ctfd_preload", "ops/gunicorn-ctfd.py", {})
        assert mod_preload.preload_app is True

        reinit_called = []
        disposed = []
        pools_reset = []
        docker_reset = []

        gevent_mod = ModuleType("gevent")
        gevent_mod.reinit = lambda: reinit_called.append(True)
        ctfd_models = ModuleType("CTFd.models")
        ctfd_models.db = SimpleNamespace(engine=SimpleNamespace(dispose=lambda: disposed.append(True)))
        ctfd_cache = ModuleType("CTFd.cache")
        backend = SimpleNamespace(_write_client=object(), _read_clients=object())
        ctfd_cache.cache = SimpleNamespace(cache=backend)
        redis_pool_mod = ModuleType("dojo_plugin.utils.redis_pool")
        redis_pool_mod.reset_pools = lambda: pools_reset.append(True)
        bg_mod = ModuleType("dojo_plugin.utils.background_stats")
        bg_mod._redis_client = object()
        metrics_mod = ModuleType("dojo_plugin.agent_runtime.metrics")
        metrics_mod._REDIS_CLIENT = object()
        utils_mod = ModuleType("dojo_plugin.utils")
        utils_mod.reset_docker_clients = lambda: docker_reset.append(True)

        stubs = {
            "gevent": gevent_mod,
            "CTFd": ModuleType("CTFd"),
            "CTFd.models": ctfd_models,
            "CTFd.cache": ctfd_cache,
            "dojo_plugin": ModuleType("dojo_plugin"),
            "dojo_plugin.utils": utils_mod,
            "dojo_plugin.utils.redis_pool": redis_pool_mod,
            "dojo_plugin.utils.background_stats": bg_mod,
            "dojo_plugin.agent_runtime": ModuleType("dojo_plugin.agent_runtime"),
            "dojo_plugin.agent_runtime.metrics": metrics_mod,
        }
        saved = {k: sys.modules.get(k) for k in stubs}
        sys.modules.update(stubs)
        try:
            mod_preload.post_fork(None, None)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

        assert reinit_called == [True]
        assert disposed == [True]
        assert backend._write_client is None
        assert backend._read_clients is None
        assert pools_reset == [True]
        assert bg_mod._redis_client is None
        assert metrics_mod._REDIS_CLIENT is None
        assert docker_reset == [True]
    finally:
        if old_preload is not None:
            os.environ["CTFD_PRELOAD_APP"] = old_preload
        else:
            os.environ.pop("CTFD_PRELOAD_APP", None)


def test_redis_pool_is_pid_safe_and_singleflight_swr_prevents_stampede():
    flask_mod = ModuleType("flask")
    flask_mod.current_app = SimpleNamespace(config={"REDIS_URL": "redis://test:6379/0"})
    flask_mod.has_app_context = lambda: True
    redis_mod = _redis_stub()

    rp = _load_module_with_stubs(
        "test_redis_pool_mod",
        "dojo_plugin/utils/redis_pool.py",
        {"flask": flask_mod, "redis": redis_mod},
    )

    c1 = rp.get_redis()
    c2 = rp.get_redis()
    assert c1 is c2
    assert len(redis_mod.ConnectionPool.created) == 1

    c_bin = rp.get_redis(decode_responses=False)
    assert c_bin is not c1
    assert len(redis_mod.ConnectionPool.created) == 2

    real_getpid = rp.os.getpid
    rp.os.getpid = lambda: real_getpid() + 999
    try:
        c3 = rp.get_redis()
        assert c3 is not c1
        assert len(redis_mod.ConnectionPool.created) == 3
    finally:
        rp.os.getpid = real_getpid

    rp.reset_pools()
    assert rp._POOLS == {}

    fake = _FakeRedis()
    rp.get_redis = lambda decode_responses=True, redis_url=None: fake
    calls = [0]

    def compute():
        calls[0] += 1
        return {"v": calls[0]}

    assert rp.singleflight_swr("k:sf", 10, compute) == {"v": 1}
    assert rp.singleflight_swr("k:sf", 10, compute) == {"v": 1}
    assert calls[0] == 1

    fake.kv["k:sf"] = json.dumps({"fresh_until": time.time() - 5, "data": {"v": 1}})
    fake.kv["sf:lock:k:sf"] = "1"
    assert rp.singleflight_swr("k:sf", 10, compute) == {"v": 1}
    assert calls[0] == 1

    del fake.kv["sf:lock:k:sf"]
    assert rp.singleflight_swr("k:sf", 10, compute) == {"v": 2}
    assert calls[0] == 2


def test_query_timer_does_not_open_new_tx_after_timeout_rollback():
    sqla_stubs = _sqlalchemy_stub()
    DBAPIError = sqla_stubs["sqlalchemy.exc"].DBAPIError
    flask_mod = ModuleType("flask")
    flask_mod.g = SimpleNamespace()
    flask_mod.has_request_context = lambda: False
    flask_mod.request = SimpleNamespace()
    ctfd_models = ModuleType("CTFd.models")
    ctfd_user = ModuleType("CTFd.utils.user")
    ctfd_user.get_current_user = lambda: None

    executed = []
    rolled_back = []
    in_tx = [True]

    class FakeSession:
        def execute(self, stmt):
            executed.append(str(stmt))

        def rollback(self):
            rolled_back.append(True)
            in_tx[0] = False

        def in_transaction(self):
            return in_tx[0]

    ctfd_models.db = SimpleNamespace(session=FakeSession())
    stubs = {
        **sqla_stubs,
        "flask": flask_mod,
        "CTFd": ModuleType("CTFd"),
        "CTFd.models": ctfd_models,
        "CTFd.utils": ModuleType("CTFd.utils"),
        "CTFd.utils.user": ctfd_user,
    }
    qt = _load_module_with_stubs("test_query_timer_mod", "dojo_plugin/utils/query_timer.py", stubs)

    def _timeout_stmt():
        raise DBAPIError(pgcode="57014")

    res = qt.query_timeout(_timeout_stmt, 5000, [])
    assert res == []
    assert rolled_back == [True]
    assert executed == ["SET LOCAL statement_timeout = 5000"]

    executed.clear()
    in_tx[0] = True
    assert qt.query_timeout(lambda: "ok", 1000, None) == "ok"
    assert executed == [
        "SET LOCAL statement_timeout = 1000",
        "SET LOCAL statement_timeout = 0",
    ]


def test_account_activation_uses_redis_cache_and_invalidates_cleanly():
    fake = _FakeRedis()
    db_queries = [0]
    record_state = {"exists": False, "completed_at": None}

    class FakeQuery:
        def filter_by(self, user_id=None):
            db_queries[0] += 1
            return self

        def first(self):
            if not record_state["exists"]:
                return None
            return SimpleNamespace(user_id=7, completed_at=record_state["completed_at"])

    sqla_stubs = _sqlalchemy_stub()
    flask_mod = ModuleType("flask")
    flask_mod.jsonify = lambda p: p
    flask_mod.redirect = lambda u: u
    flask_mod.request = SimpleNamespace(path="/student", method="GET", endpoint="x", query_string=b"")

    class FakeModel:
        query = FakeQuery()

        def __init__(self, user_id=None):
            self.user_id = user_id
            self.completed_at = None

    def fake_add(obj):
        record_state["exists"] = True
        record_state["obj"] = obj

    ctfd_models = ModuleType("CTFd.models")
    ctfd_models.db = SimpleNamespace(
        Model=FakeModel,
        Column=lambda *a, **k: None,
        Integer=int,
        DateTime=object,
        ForeignKey=lambda *a, **k: None,
        session=SimpleNamespace(add=fake_add, info={}),
    )
    ctfd_user = ModuleType("CTFd.utils.user")
    ctfd_user.get_current_user = lambda: None
    pkg = ModuleType("dojo_plugin")
    pkg.__path__ = [str(ROOT / "dojo_plugin")]
    cfg = ModuleType("dojo_plugin.config")
    cfg.ACTIVATION_CACHE_TTL = 3600
    utils_pkg = ModuleType("dojo_plugin.utils")
    utils_pkg.__path__ = [str(ROOT / "dojo_plugin/utils")]
    rp_mod = ModuleType("dojo_plugin.utils.redis_pool")
    rp_mod.get_redis = lambda decode_responses=True: fake

    stubs = {
        **sqla_stubs,
        "flask": flask_mod,
        "CTFd": ModuleType("CTFd"),
        "CTFd.models": ctfd_models,
        "CTFd.utils": ModuleType("CTFd.utils"),
        "CTFd.utils.user": ctfd_user,
        "dojo_plugin": pkg,
        "dojo_plugin.config": cfg,
        "dojo_plugin.utils": utils_pkg,
        "dojo_plugin.utils.redis_pool": rp_mod,
    }
    act = _load_module_with_stubs(
        "dojo_plugin.account_activation",
        "dojo_plugin/account_activation.py",
        stubs,
    )
    act.AssignedAccountActivation.query = FakeQuery()
    user = SimpleNamespace(id=7)

    assert act.activation_required(user) is False
    assert db_queries[0] == 1
    assert act.activation_required(user) is False
    assert db_queries[0] == 1
    assert fake.kv["user:activated:v1:7"] == "0"

    act.require_password_change(user)
    record_state["exists"] = True
    record_state["completed_at"] = None
    assert "user:activated:v1:7" not in fake.kv
    before_req = db_queries[0]
    assert act.activation_required(user) is True
    assert db_queries[0] == before_req + 1
    assert fake.kv["user:activated:v1:7"] == "1"
    assert act.activation_required(user) is True
    assert db_queries[0] == before_req + 1

    act.complete_password_change(user)
    record_state["completed_at"] = "done"
    assert "user:activated:v1:7" not in fake.kv
    assert act.activation_required(user) is False


def test_markdown_cache_docker_singleton_and_passive_ssr_cas_invariants():
    fake = _FakeRedis()
    build_calls = [0]
    bleach_calls = [0]
    docker_clients_created = [0]
    docker_gets = [0]
    live_container = SimpleNamespace(id="cid-1", status="running", labels={"dojo.mode": "standard"})
    current_container_ref = [live_container]

    class FakeDockerClient:
        def __init__(self, **kwargs):
            docker_clients_created[0] += 1
            self.kwargs = kwargs
            self.closed = False
            self.containers = SimpleNamespace(get=self._get)

        def _get(self, name):
            docker_gets[0] += 1
            if current_container_ref[0] is None:
                raise FakeNotFound()
            return current_container_ref[0]

        def close(self):
            self.closed = True

    class FakeNotFound(Exception):
        pass

    docker_mod = ModuleType("docker")
    docker_errors = ModuleType("docker.errors")
    docker_errors.NotFound = FakeNotFound
    docker_mod.errors = docker_errors
    docker_mod.DockerClient = FakeDockerClient
    docker_mod.from_env = lambda **kw: FakeDockerClient(**kw)

    bleach_mod = ModuleType("bleach")
    bleach_mod.clean = lambda html, **kw: (bleach_calls.__setitem__(0, bleach_calls[0] + 1) or f"CLEAN:{html}")
    bleach_css = ModuleType("bleach.css_sanitizer")
    bleach_css.ALLOWED_CSS_PROPERTIES = set()
    bleach_css.CSSSanitizer = lambda **kw: None
    bleach_mod.css_sanitizer = bleach_css

    flask_g = SimpleNamespace()
    flask_mod = ModuleType("flask")
    flask_mod.current_app = SimpleNamespace(config={"SECRET_KEY": "k"})
    flask_mod.Response = object
    flask_mod.Markup = str
    flask_mod.abort = lambda code: None
    flask_mod.g = flask_g
    flask_mod.has_request_context = lambda: True

    itsd_mod = ModuleType("itsdangerous.url_safe")
    itsd_mod.URLSafeSerializer = object
    pytz_mod = ModuleType("pytz")

    ctfd_exc = ModuleType("CTFd.exceptions")
    ctfd_exc.UserNotFoundException = Exception
    ctfd_exc.UserTokenExpiredException = Exception
    ctfd_models = ModuleType("CTFd.models")
    ctfd_models.db = SimpleNamespace()
    ctfd_models.Solves = object
    ctfd_models.Challenges = object
    ctfd_models.Users = object
    ctfd_enc = ModuleType("CTFd.utils.encoding")
    ctfd_enc.hexencode = lambda b: b.hex()
    ctfd_user = ModuleType("CTFd.utils.user")
    ctfd_user.get_current_user = lambda: None
    ctfd_modes = ModuleType("CTFd.utils.modes")
    ctfd_modes.get_model = lambda: None
    ctfd_pages = ModuleType("CTFd.utils.config.pages")
    ctfd_pages.build_markdown = lambda s: (build_calls.__setitem__(0, build_calls[0] + 1) or f"<p>{s}</p>")
    ctfd_san = ModuleType("CTFd.utils.security.sanitize")
    ctfd_san.sanitize_html = lambda s: s

    pkg = ModuleType("dojo_plugin")
    pkg.__path__ = [str(ROOT / "dojo_plugin")]
    cfg = ModuleType("dojo_plugin.config")
    cfg.DISPLAY_CONTAINER_NEGATIVE_TTL = 2
    cfg.DISPLAY_CONTAINER_POSITIVE_TTL = 3
    cfg.MAC_HOSTNAME = None
    cfg.MAC_USERNAME = None
    cfg.MARKDOWN_CACHE_TTL = 86400
    cfg.WORKSPACE_NODES = {}
    models_mod = ModuleType("dojo_plugin.models")
    for attr in ("Dojos", "DojoMembers", "DojoAdmins", "DojoChallenges", "WorkspaceTokens"):
        setattr(models_mod, attr, object)
    utils_pkg = ModuleType("dojo_plugin.utils")
    utils_pkg.__path__ = [str(ROOT / "dojo_plugin/utils")]
    mac_mod = ModuleType("dojo_plugin.utils.mac_docker")
    rp_mod = ModuleType("dojo_plugin.utils.redis_pool")
    rp_mod.get_redis = lambda decode_responses=True: fake

    stubs = {
        **_sqlalchemy_stub(),
        "pytz": pytz_mod,
        "bleach": bleach_mod,
        "bleach.css_sanitizer": bleach_css,
        "docker": docker_mod,
        "docker.errors": docker_errors,
        "flask": flask_mod,
        "itsdangerous": ModuleType("itsdangerous"),
        "itsdangerous.url_safe": itsd_mod,
        "CTFd": ModuleType("CTFd"),
        "CTFd.exceptions": ctfd_exc,
        "CTFd.models": ctfd_models,
        "CTFd.utils": ModuleType("CTFd.utils"),
        "CTFd.utils.encoding": ctfd_enc,
        "CTFd.utils.user": ctfd_user,
        "CTFd.utils.modes": ctfd_modes,
        "CTFd.utils.config": ModuleType("CTFd.utils.config"),
        "CTFd.utils.config.pages": ctfd_pages,
        "CTFd.utils.security": ModuleType("CTFd.utils.security"),
        "CTFd.utils.security.sanitize": ctfd_san,
        "dojo_plugin": pkg,
        "dojo_plugin.config": cfg,
        "dojo_plugin.models": models_mod,
        "dojo_plugin.utils": utils_pkg,
        "dojo_plugin.utils.mac_docker": mac_mod,
        "dojo_plugin.utils.redis_pool": rp_mod,
    }
    utils_mod = _load_module_with_stubs(
        "dojo_plugin.utils",
        "dojo_plugin/utils/__init__.py",
        stubs,
    )

    flask_g.dojo = SimpleNamespace(official=False, privileged=False)
    flask_g.__dict__["dojo"] = flask_g.dojo
    utils_mod.g = {"dojo": flask_g.dojo}
    utils_mod.g = SimpleNamespace(dojo=flask_g.dojo)
    # Use a dict-supporting namespace for `"dojo" in g`
    class GBox:
        def __init__(self, dojo):
            self.dojo = dojo
        def __contains__(self, key):
            return key == "dojo" and self.dojo is not None

    utils_mod.g = GBox(SimpleNamespace(official=False, privileged=False))
    out1 = utils_mod.render_markdown("hello <script>x</script>")
    out2 = utils_mod.render_markdown("hello <script>x</script>")
    assert out1 == out2 == "CLEAN:<p>hello <script>x</script></p>"
    assert build_calls[0] == 1 and bleach_calls[0] == 1

    utils_mod.g = GBox(SimpleNamespace(official=True, privileged=False))
    out_trusted = utils_mod.render_markdown("hello <script>x</script>")
    assert out_trusted == "<p>hello <script>x</script></p>"
    assert build_calls[0] == 2 and bleach_calls[0] == 1

    user = SimpleNamespace(id=42)
    dc1 = utils_mod.user_docker_client(user)
    dc2 = utils_mod.user_docker_client(user)
    assert dc1 is dc2
    assert docker_clients_created[0] == 1

    # Passive SSR display cache hits Redis on second call
    d1 = utils_mod.current_container_for_display_cached(user)
    d2 = utils_mod.current_container_for_display_cached(user)
    assert d1.id == "cid-1" and d2.id == "cid-1"
    assert docker_gets[0] == 1

    # CAS version prevents stale read-miss from overwriting after concurrent container start
    utils_mod.bump_workspace_container_version(42)
    assert fake.kv["workspace:ver:42"] == "1"
    assert "workspace:container:v1:42" not in fake.kv

    orig_get = dc1.containers.get

    def racing_get(name):
        utils_mod.bump_workspace_container_version(42)
        return orig_get(name)

    dc1.containers.get = racing_get
    current_container_ref[0] = None
    assert utils_mod.current_container_for_display_cached(user) is None
    assert "workspace:container:v1:42" not in fake.kv

    # Authoritative get_current_container NEVER reads Redis display cache
    dc1.containers.get = orig_get
    fake.kv["workspace:container:v1:42"] = json.dumps({"exists": False})
    current_container_ref[0] = live_container
    utils_mod.has_request_context = lambda: False
    auth_c = utils_mod.get_current_container(user)
    assert auth_c is live_container


def test_feed_readonly_and_sse_releases_db_session_before_streaming():
    fake = _FakeRedis()
    fake.zsets["activity_feed:events"] = {
        json.dumps({"id": "e1"}): time.time(),
    }
    pkg = ModuleType("dojo_plugin")
    pkg.__path__ = [str(ROOT / "dojo_plugin")]
    cfg = ModuleType("dojo_plugin.config")
    cfg.FEED_EVENT_TTL = 86400
    cfg.FEED_MAX_EVENTS = 1000
    utils_pkg = ModuleType("dojo_plugin.utils")
    utils_pkg.__path__ = [str(ROOT / "dojo_plugin/utils")]
    rp_mod = ModuleType("dojo_plugin.utils.redis_pool")
    rp_mod.get_redis = lambda decode_responses=True, redis_url=None: fake
    rp_mod.get_redis_url = lambda url=None: url or "redis://cache:6379"
    ctfd_models = ModuleType("CTFd.models")
    removed = []
    ctfd_models.db = SimpleNamespace(session=SimpleNamespace(remove=lambda: removed.append(True)))
    ctfd_models.Users = object
    flask_mod = ModuleType("flask")
    flask_mod.Response = lambda gen, **kw: SimpleNamespace(gen=gen, kw=kw)
    flask_mod.current_app = SimpleNamespace(config={"REDIS_URL": "redis://cache:6379"})
    flask_mod.request = SimpleNamespace(args={})
    restx_mod = ModuleType("flask_restx")
    restx_mod.Namespace = lambda *a, **k: SimpleNamespace(route=lambda *ra, **rk: (lambda cls: cls))
    restx_mod.Resource = object

    stubs = {
        "redis": _redis_stub(),
        "flask": flask_mod,
        "flask_restx": restx_mod,
        "CTFd": ModuleType("CTFd"),
        "CTFd.models": ctfd_models,
        "dojo_plugin": pkg,
        "dojo_plugin.config": cfg,
        "dojo_plugin.utils": utils_pkg,
        "dojo_plugin.utils.redis_pool": rp_mod,
    }
    with _patched_modules(stubs):
        feed_utils = _load_module_with_stubs("dojo_plugin.utils.feed", "dojo_plugin/utils/feed.py", stubs)
        events = feed_utils.get_recent_events(limit=10, offset=0)
    assert events == [{"id": "e1"}]
    assert not any(call[0] == "zremrangebyscore" for call in fake.calls)
    assert any(call[0] == "zrevrangebyscore" for call in fake.calls)

    api_pkg = ModuleType("dojo_plugin.api")
    api_pkg.__path__ = [str(ROOT / "dojo_plugin/api")]
    v1_pkg = ModuleType("dojo_plugin.api.v1")
    v1_pkg.__path__ = [str(ROOT / "dojo_plugin/api/v1")]
    stubs["dojo_plugin.utils.feed"] = feed_utils
    stubs["dojo_plugin.api"] = api_pkg
    stubs["dojo_plugin.api.v1"] = v1_pkg

    feed_api = _load_module_with_stubs("dojo_plugin.api.v1.feed", "dojo_plugin/api/v1/feed.py", stubs)
    feed_api._spawn_background = lambda target, *a: None
    resp = feed_api.FeedStream().get()
    assert removed == [True]
    first_chunk = next(resp.gen)
    assert '"connected"' in first_chunk

    hub = feed_api._get_feed_hub("redis://cache:6379")
    q1, _ = hub.subscribe()
    q2, _ = hub.subscribe()
    hub._broadcast('{"id":"ev1"}')
    assert q1.get_nowait() == '{"id":"ev1"}'
    assert q2.get_nowait() == '{"id":"ev1"}'
    hub.unsubscribe(q1)
    hub.unsubscribe(q2)


def test_background_stats_maxlen_xautoclaim_companion_hashes_and_o1_scores():
    fake = _FakeRedis()
    pkg = ModuleType("dojo_plugin")
    pkg.__path__ = [str(ROOT / "dojo_plugin")]
    utils_pkg = ModuleType("dojo_plugin.utils")
    utils_pkg.__path__ = [str(ROOT / "dojo_plugin/utils")]
    rp_mod = ModuleType("dojo_plugin.utils.redis_pool")
    rp_mod.get_redis = lambda decode_responses=True: fake

    stubs = {
        "redis": _redis_stub(),
        "dojo_plugin": pkg,
        "dojo_plugin.utils": utils_pkg,
        "dojo_plugin.utils.redis_pool": rp_mod,
    }
    bg = _load_module_with_stubs(
        "dojo_plugin.utils.background_stats",
        "dojo_plugin/utils/background_stats.py",
        stubs,
    )

    bg.publish_stat_event("solve", {"user_id": 5})
    assert fake.streams[-1][3] == 50000
    assert fake.streams[-1][4] is True

    # Reclaim pending events + dead-letter poison message > MAX_DELIVERY_ATTEMPTS
    fake.pending_counts["1000-0"] = 6
    fake.pending_counts["2000-0"] = 2
    fake.xautoclaim_batches.append(
        (
            "0-0",
            [
                ("1000-0", {"data": json.dumps({"type": "bad", "payload": {}})}),
                ("2000-0", {"data": json.dumps({"type": "ok", "payload": {"k": 1}})}),
            ],
        )
    )
    handled = []
    reclaimed = bg.reclaim_pending_stat_events(
        fake,
        lambda et, pl, ts: handled.append((et, pl)),
    )
    assert reclaimed == 2
    assert handled == [("ok", {"k": 1})]
    assert any(c == ("xackdel", "stat:events", "stats-workers", "1000-0") for c in fake.calls)
    assert any(c == ("xackdel", "stat:events", "stats-workers", "2000-0") for c in fake.calls)

    # Companion hashes written atomically by set_cached_stat
    bg.set_cached_stat("stats:scores:dojo:10", {"ranks": [7, 9, 12], "solves": {"7": 5, "9": 3, "12": 1}})
    bg.set_cached_stat("stats:scores:module:10:0", {"ranks": [9, 7], "solves": {"9": 2, "7": 1}})
    bg.set_cached_stat("stats:emojis", {"emojis": {"7": [{"emoji": "🔥", "category": None, "text": "t", "count": 1, "url": "#", "stale": False}]}})

    assert fake.hashes["stats:user_score:dojo:10"]["9"] == "2:3"
    assert fake.kv["stats:meta:dojo:10"] == "3"
    assert fake.hashes["stats:user_score:module:10:0"]["9"] == "1:2"
    assert "7" in fake.hashes["stats:emojis:by_user"]

    stubs["dojo_plugin.utils.background_stats"] = bg
    scores_mod = _load_module_with_stubs("dojo_plugin.utils.scores", "dojo_plugin/utils/scores.py", stubs)
    assert scores_mod.get_user_dojo_rank(10, 9) == 2
    assert scores_mod.get_user_dojo_solves(10, 9) == 3
    assert scores_mod.get_user_dojo_rank(10, 999) is None

    fake_dojo = SimpleNamespace(
        id="intro",
        dojo_id=10,
        modules=[SimpleNamespace(module_index=0)],
    )
    d_scores, m_scores = scores_mod.get_user_scores_batch(9, [fake_dojo])
    assert d_scores["user_ranks"][9]["intro"] == 2
    assert d_scores["user_solves"][9]["intro"] == 3
    assert len(d_scores["dojo_ranks"]["intro"]) == 3
    assert m_scores["user_ranks"][9]["intro"][0] == 1
    assert len(m_scores["module_ranks"]["intro"][0]) == 2


def test_awards_hmget_target_users_and_scoped_update_awards():
    fake = _FakeRedis()
    fake.kv["stats:emojis:meta"] = "2"
    fake.hashes["stats:emojis:by_user"] = {
        "7": json.dumps([{"text": "Badge7", "emoji": "🔥", "count": 1, "url": "#", "stale": False, "category": None}]),
        "8": json.dumps([{"text": "Badge8", "emoji": "⭐", "count": 1, "url": "#", "stale": False, "category": None}]),
    }
    pkg = ModuleType("dojo_plugin")
    pkg.__path__ = [str(ROOT / "dojo_plugin")]
    utils_pkg = ModuleType("dojo_plugin.utils")
    utils_pkg.__path__ = [str(ROOT / "dojo_plugin/utils")]
    rp_mod = ModuleType("dojo_plugin.utils.redis_pool")
    rp_mod.get_redis = lambda decode_responses=True: fake
    bg_mod = ModuleType("dojo_plugin.utils.background_stats")
    bg_mod.get_cached_stat = lambda k: None
    feed_mod = ModuleType("dojo_plugin.utils.feed")
    feed_mod.publish_emoji_earned = MagicMock()
    models_mod = ModuleType("dojo_plugin.models")
    all_dojos_called = [False]

    class FakeDojos:
        dojo_id = MagicMock()
        query = SimpleNamespace(
            all=lambda: (all_dojos_called.__setitem__(0, True) or []),
            join=lambda *a, **k: SimpleNamespace(
                filter=lambda *fa, **fk: SimpleNamespace(
                    distinct=lambda: SimpleNamespace(all=lambda: [])
                )
            ),
        )

    models_mod.Dojos = FakeDojos
    models_mod.DojoChallenges = SimpleNamespace(dojo_id=MagicMock(), challenge_id=MagicMock())
    models_mod.Emojis = SimpleNamespace()
    flask_mod = ModuleType("flask")
    flask_mod.abort = lambda code: None
    ctfd_models = ModuleType("CTFd.models")
    ctfd_models.db = SimpleNamespace(session=SimpleNamespace(add=MagicMock(), commit=MagicMock()))

    stubs = {
        "flask": flask_mod,
        "CTFd": ModuleType("CTFd"),
        "CTFd.models": ctfd_models,
        "dojo_plugin": pkg,
        "dojo_plugin.models": models_mod,
        "dojo_plugin.utils": utils_pkg,
        "dojo_plugin.utils.redis_pool": rp_mod,
        "dojo_plugin.utils.background_stats": bg_mod,
        "dojo_plugin.utils.feed": feed_mod,
    }
    awards = _load_module_with_stubs("dojo_plugin.utils.awards", "dojo_plugin/utils/awards.py", stubs)

    res = awards.get_viewable_emojis(None, target_user_ids=[7])
    assert set(res.keys()) == {7}
    assert res[7][0]["emoji"] == "🔥"
    assert any(c[0] == "hmget" and c[1] == "stats:emojis:by_user" for c in fake.calls)

    # Scoped update_awards with a non-emoji dojo must NOT scan Dojos.query.all()
    no_emoji_dojo = SimpleNamespace(dojo_id=101, award=None, hex_dojo_id="00000065")
    awards.update_awards(SimpleNamespace(id=7), dojo=no_emoji_dojo, challenge_id=999)
    assert all_dojos_called[0] is False


def test_source_level_invariants_across_owned_modules():
    # 1. analytics.py must stay within file-size ratchet <= 1634 and gate summary_only
    analytics_path = ROOT / "dojo_plugin/learning/analytics.py"
    analytics_src = analytics_path.read_text(encoding="utf-8")
    assert len(analytics_src.splitlines()) <= 1634
    assert "if student_data and not summary_only else {}" in analytics_src
    assert "if not summary_only and live_container is not None and live_sync_budget[0] > 0:" in analytics_src

    # 2. score.py must have @ratelimit and singleflight_swr
    score_src = (ROOT / "dojo_plugin/api/v1/score.py").read_text(encoding="utf-8")
    assert '@ratelimit(method="GET", limit=30, interval=60)' in score_src
    assert "singleflight_swr(" in score_src

    # 3. capabilities.py fixes N+1 and caches ui:user_meta:v1
    cap_src = (ROOT / "dojo_plugin/product/capabilities.py").read_text(encoding="utf-8")
    assert "ui:user_meta:v1:" in cap_src
    assert "if mode == \"teaching\"" in cap_src
    assert ".join(DojoAdmins, DojoAdmins.dojo_id == Dojos.dojo_id)" in cap_src
    assert ".join(DojoUsers, DojoUsers.dojo_id == Dojos.dojo_id)" in cap_src

    # 4. dojo_plugin/__init__.py has pool_pre_ping, AISECEDU_SKIP_WORKER_BOOTSTRAP, scoped awards, limit(2)
    init_src = (ROOT / "dojo_plugin/__init__.py").read_text(encoding="utf-8")
    assert "SQLALCHEMY_ENGINE_OPTIONS" in init_src
    assert "pool_pre_ping" in init_src
    assert "AISECEDU_SKIP_WORKER_BOOTSTRAP" in init_src
    assert "_install_process_orm_hooks()" in init_src
    assert "limit(2)" in init_src
    assert "challenge_id=challenge.id" in init_src

    # 5. pages/dojo.py caches official edit URLs, releases DB before CSV stream, uses passive display cache
    dojo_page_src = (ROOT / "dojo_plugin/pages/dojo.py").read_text(encoding="utf-8")
    assert "dojo:git_edit_urls:v1:" in dojo_page_src
    assert "invalidate_dojo_edit_urls(dojo.dojo_id)" in dojo_page_src
    assert "current_container_for_display_cached" in dojo_page_src
    assert "db.session.remove()" in dojo_page_src

    # 6. pages/users.py uses batched solves, get_user_scores_batch, target_user_ids=[user.id]
    users_src = (ROOT / "dojo_plugin/pages/users.py").read_text(encoding="utf-8")
    assert "get_user_scores_batch" in users_src
    assert "target_user_ids=[user.id]" in users_src
    assert "selectinload(Dojos._modules).selectinload(DojoModules._challenges)" in users_src

    # 7. pages/learning.py caches /metrics/teaching with singleflight_swr
    learning_src = (ROOT / "dojo_plugin/pages/learning.py").read_text(encoding="utf-8")
    assert 'singleflight_swr(\n        "metrics:teaching:v1"' in learning_src

    # 8. pages/dojos.py uses grouped aggregates instead of undefer scalar subqueries + anon cache
    dojos_src = (ROOT / "dojo_plugin/pages/dojos.py").read_text(encoding="utf-8")
    assert "_dojo_catalog_aggregates" in dojos_src
    assert "anon:dojos:v1:" in dojos_src
    assert "db.undefer(Dojos.required_challenges_count)" not in dojos_src

    # 9. pages/rainier.py uses shared redis_pool while remaining AST-test compatible
    rainier_src = (ROOT / "dojo_plugin/pages/rainier.py").read_text(encoding="utf-8")
    assert "from ..utils.redis_pool import get_redis" in rainier_src
    assert 'globals().get("get_redis")' in rainier_src

    # 10. utils/query_timer.py supports SQLAlchemy 1.4 scoped_session (no direct in_transaction proxy)
    qt_src = (ROOT / "dojo_plugin/utils/query_timer.py").read_text(encoding="utf-8")
    assert "def _session_in_transaction()" in qt_src
    assert "db.session.in_transaction()" not in qt_src

    class _InnerSession:
        def __init__(self, active):
            self._active = active

        def in_transaction(self):
            return self._active

    class _ScopedSession14:
        def __init__(self, active):
            self._inner = _InnerSession(active)
            self.executed = []
            self.rolled_back = 0

        def __call__(self):
            return self._inner

        def execute(self, stmt):
            self.executed.append(str(stmt))

        def rollback(self):
            self.rolled_back += 1
            self._inner._active = False

    ns = {"db": SimpleNamespace(session=_ScopedSession14(True)), "text": lambda s: s, "DBAPIError": RuntimeError}
    qt_mod = ast.parse(qt_src)
    for node in qt_mod.body:
        if isinstance(node, ast.FunctionDef) and node.name in {"_session_in_transaction", "query_timeout"}:
            exec(compile(ast.Module(body=[node], type_ignores=[]), "query_timer.py", "exec"), ns)
    assert ns["query_timeout"](lambda: "ok", 5000, []) == "ok"
    assert ns["db"].session.executed == ["SET LOCAL statement_timeout = 5000", "SET LOCAL statement_timeout = 0"]


if __name__ == "__main__":
    test_fns = [
        fn for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    for fn in test_fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"ALL {len(test_fns)} TESTS PASSED")
