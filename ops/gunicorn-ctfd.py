"""Gunicorn hooks used by the production CTFd service.

Gunicorn's gevent worker can only multiplex database waits when psycopg2 uses
gevent-aware polling.  Without this callback, one greenlet waiting for a
PgBouncer connection blocks the worker OS thread.  Other greenlets in that
worker can then neither finish their requests nor return their transactions,
which turns a small connection-pool queue into a process-wide deadlock.

This is the small polling adapter provided by ``psycogreen`` inlined here so
the deployment does not need to mutate the upstream CTFd Python image at
runtime.
"""

from __future__ import annotations

import os


worker_tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else None
keepalive = int(os.environ.get("CTFD_KEEPALIVE", "65"))
worker_connections = int(os.environ.get("CTFD_WORKER_CONNECTIONS", "250"))
max_requests = int(os.environ.get("CTFD_MAX_REQUESTS", "10000"))
max_requests_jitter = int(os.environ.get("CTFD_MAX_REQUESTS_JITTER", "1000"))
# Never import or invoke gevent.monkey.patch_all() at module top so the Master
# Arbiter retains native signal/select semantics across fork() when preloading.
preload_app = os.environ.get("CTFD_PRELOAD_APP", "0").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


def gevent_wait_callback(connection, timeout=None):
    """Yield to gevent while psycopg2 waits for socket readiness."""

    from gevent.socket import wait_read, wait_write
    from psycopg2 import OperationalError, extensions

    while True:
        state = connection.poll()
        if state == extensions.POLL_OK:
            return
        if state == extensions.POLL_READ:
            wait_read(connection.fileno(), timeout=timeout)
            continue
        if state == extensions.POLL_WRITE:
            wait_write(connection.fileno(), timeout=timeout)
            continue
        raise OperationalError(f"Unexpected psycopg2 poll state: {state!r}")


def post_fork(server, worker):
    """Dispose pre-fork pools and client singletons inside each child worker."""

    try:
        import gevent

        gevent.reinit()
    except Exception:
        pass

    try:
        from CTFd.models import db

        if getattr(db, "engine", None) is not None:
            db.engine.dispose()
    except Exception:
        pass

    try:
        from CTFd.cache import cache

        backend = getattr(cache, "cache", None)
        if backend is not None:
            if hasattr(backend, "_write_client"):
                backend._write_client = None
            if hasattr(backend, "_read_clients"):
                backend._read_clients = None
    except Exception:
        pass

    for module_name in (
        "CTFd.plugins.dojo_plugin.utils.redis_pool",
        "dojo_plugin.utils.redis_pool",
    ):
        try:
            mod = __import__(module_name, fromlist=["reset_pools"])
            mod.reset_pools()
            break
        except Exception:
            continue

    for module_name in (
        "CTFd.plugins.dojo_plugin.utils.background_stats",
        "dojo_plugin.utils.background_stats",
    ):
        try:
            mod = __import__(module_name, fromlist=["_redis_client"])
            mod._redis_client = None
            break
        except Exception:
            continue

    for module_name in (
        "CTFd.plugins.dojo_plugin.agent_runtime.metrics",
        "dojo_plugin.agent_runtime.metrics",
    ):
        try:
            mod = __import__(module_name, fromlist=["_REDIS_CLIENT"])
            mod._REDIS_CLIENT = None
            break
        except Exception:
            continue

    for module_name in (
        "CTFd.plugins.dojo_plugin.utils",
        "dojo_plugin.utils",
    ):
        try:
            mod = __import__(module_name, fromlist=["reset_docker_clients"])
            reset_fn = getattr(mod, "reset_docker_clients", None)
            if callable(reset_fn):
                reset_fn()
            break
        except Exception:
            continue


def post_worker_init(worker):
    """Install cooperative PostgreSQL I/O after the gevent worker is ready."""

    enabled = os.environ.get("CTFD_GEVENT_PSYCOPG", "true").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        worker.log.warning("cooperative psycopg2 polling is disabled")
        return

    from psycopg2 import extensions

    extensions.set_wait_callback(gevent_wait_callback)
    worker.log.info("enabled cooperative psycopg2 polling for gevent")
