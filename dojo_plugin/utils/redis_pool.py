import json
import os
import threading
import time
from typing import Any, Callable, Optional

import redis
from flask import current_app, has_app_context


_LOCK = threading.Lock()
_POOLS: dict[tuple[int, str, bool], tuple[redis.ConnectionPool, redis.Redis]] = {}


def get_redis_url(redis_url: Optional[str] = None) -> str:
    if redis_url:
        return redis_url
    if has_app_context():
        configured = current_app.config.get("REDIS_URL")
        if configured:
            return configured
    return os.getenv("REDIS_URL") or "redis://cache:6379"


def _max_connections() -> int:
    try:
        return max(8, int(os.getenv("AISECEDU_REDIS_MAX_CONNECTIONS") or "64"))
    except ValueError:
        return 64


def get_redis(
    *,
    decode_responses: bool = True,
    redis_url: Optional[str] = None,
) -> redis.Redis:
    pid = os.getpid()
    url = get_redis_url(redis_url)
    key = (pid, url, bool(decode_responses))
    cached = _POOLS.get(key)
    if cached is not None:
        return cached[1]

    with _LOCK:
        stale_keys = [existing for existing in _POOLS if existing[0] != pid]
        for stale_key in stale_keys:
            _POOLS.pop(stale_key, None)

        cached = _POOLS.get(key)
        if cached is not None:
            return cached[1]

        pool = redis.ConnectionPool.from_url(
            url,
            max_connections=_max_connections(),
            decode_responses=decode_responses,
            socket_keepalive=True,
            socket_connect_timeout=2,
            socket_timeout=5,
            health_check_interval=30,
        )
        client = redis.Redis(connection_pool=pool)
        _POOLS[key] = (pool, client)
        return client


def reset_pools() -> None:
    with _LOCK:
        entries = list(_POOLS.values())
        _POOLS.clear()
    for pool, _client in entries:
        try:
            pool.disconnect()
        except Exception:
            pass


def singleflight_swr(
    key: str,
    ttl: int,
    compute_fn: Callable[[], Any],
    *,
    stale_multiplier: int = 4,
    lock_ttl: int = 15,
    redis_url: Optional[str] = None,
) -> Any:
    now = time.time()
    client = None
    stale_payload = None
    has_stale = False

    try:
        client = get_redis(decode_responses=True, redis_url=redis_url)
        raw = client.get(key)
        if raw:
            envelope = json.loads(raw)
            if isinstance(envelope, dict) and "fresh_until" in envelope and "data" in envelope:
                if now <= float(envelope["fresh_until"]):
                    return envelope["data"]
                stale_payload = envelope["data"]
                has_stale = True
    except (redis.RedisError, ValueError, TypeError):
        client = None

    if client is None:
        return compute_fn()

    lock_key = f"sf:lock:{key}"
    lock_acquired = False
    try:
        lock_acquired = bool(client.set(lock_key, "1", nx=True, ex=max(1, int(lock_ttl))))
    except redis.RedisError:
        lock_acquired = False

    if not lock_acquired and has_stale:
        return stale_payload

    try:
        value = compute_fn()
        physical_ttl = max(int(ttl) * max(1, int(stale_multiplier)), int(ttl) + 5)
        envelope = {"fresh_until": time.time() + int(ttl), "data": value}
        try:
            client.set(key, json.dumps(envelope, default=str), ex=physical_ttl)
        except (redis.RedisError, TypeError, ValueError):
            pass
        return value
    finally:
        if lock_acquired:
            try:
                client.delete(lock_key)
            except redis.RedisError:
                pass
