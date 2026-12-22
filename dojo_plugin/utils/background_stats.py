import json
import time
import os
import logging
from typing import Optional, Dict, Any, Callable
from datetime import datetime, timezone

import redis

from .redis_pool import get_redis

logger = logging.getLogger(__name__)

REDIS_STREAM_NAME = "stat:events"
CONSUMER_GROUP = "stats-workers"
CONSUMER_NAME = f"worker-{os.getpid()}"

STAT_EVENTS_MAXLEN = 50000
PEL_RECLAIM_IDLE_MS = 60000
PEL_RECLAIM_INTERVAL_SECONDS = 30.0
MAX_DELIVERY_ATTEMPTS = 5
DAILY_RESTART_HOUR_UTC = 12

_redis_client: Optional[redis.Redis] = None


class DailyRestartException(Exception):
    pass


def should_daily_restart(start_time: float) -> bool:
    now = datetime.now(timezone.utc)
    if now.hour != DAILY_RESTART_HOUR_UTC:
        return False
    hours_running = (time.time() - start_time) / 3600
    return hours_running >= 1


def get_message_timestamp(message_id: str) -> float:
    timestamp_ms = int(message_id.split('-')[0])
    return timestamp_ms / 1000.0


def is_event_stale(cache_key: str, event_timestamp: float) -> bool:
    cache_updated = get_cache_updated_at(cache_key)
    if cache_updated and event_timestamp < cache_updated:
        logger.info(f"Skipping stale event for {cache_key} (event: {event_timestamp}, cache: {cache_updated})")
        return True
    return False


def get_redis_client() -> redis.Redis:
    global _redis_client
    _redis_client = get_redis(decode_responses=True)
    return _redis_client


def publish_stat_event(event_type: str, payload: Dict[str, Any]) -> Optional[str]:
    try:
        r = get_redis_client()
        event = {
            "type": event_type,
            "payload": payload,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
        message_id = r.xadd(
            REDIS_STREAM_NAME,
            {"data": json.dumps(event)},
            maxlen=STAT_EVENTS_MAXLEN,
            approximate=True,
        )
        logger.info(f"Published event {event_type} to stream: {message_id}")
        return message_id
    except (redis.RedisError, redis.ConnectionError) as e:
        logger.error(f"Failed to publish event {event_type}: {e}")
        return None


def _ack_and_delete(r: redis.Redis, message_id: str) -> None:
    if hasattr(r, "xackdel"):
        r.xackdel(REDIS_STREAM_NAME, CONSUMER_GROUP, message_id)
    else:
        r.xack(REDIS_STREAM_NAME, CONSUMER_GROUP, message_id)
        r.xdel(REDIS_STREAM_NAME, message_id)


def _delivery_count(r: redis.Redis, message_id: str) -> int:
    try:
        pending = r.xpending_range(
            REDIS_STREAM_NAME,
            CONSUMER_GROUP,
            min=message_id,
            max=message_id,
            count=1,
        )
        if pending:
            entry = pending[0]
            return int(entry.get("times_delivered", 1))
    except Exception:
        pass
    return 1


def _process_stream_entries(
    r: redis.Redis,
    stream_messages,
    handler: Callable[[str, Dict[str, Any], float], None],
    *,
    reclaimed: bool = False,
) -> None:
    for message_id, message_data in stream_messages:
        if reclaimed and _delivery_count(r, message_id) > MAX_DELIVERY_ATTEMPTS:
            logger.error(
                "Dead-lettering poison stat event %s after >%d deliveries",
                message_id,
                MAX_DELIVERY_ATTEMPTS,
            )
            _ack_and_delete(r, message_id)
            continue
        try:
            event_data = json.loads(message_data["data"])
            event_type = event_data["type"]
            payload = event_data["payload"]
            event_timestamp = get_message_timestamp(message_id)
            queue_time_ms = (get_redis_time(r) - event_timestamp) * 1000

            logger.info(f"Processing event: {event_type} {queue_time_ms=:.0f} payload={payload}")
            start = time.time()
            handler(event_type, payload, event_timestamp)
            processing_time_ms = (time.time() - start) * 1000

            _ack_and_delete(r, message_id)
            logger.info(f"Processed event {message_id}: {event_type} {queue_time_ms=:.0f} {processing_time_ms=:.0f}")
        except Exception as e:
            logger.error(f"Error processing event {message_id}: {e}", exc_info=True)
            if _delivery_count(r, message_id) >= MAX_DELIVERY_ATTEMPTS:
                logger.error(
                    "Acking poison stat event %s after %d failed attempts",
                    message_id,
                    MAX_DELIVERY_ATTEMPTS,
                )
                try:
                    _ack_and_delete(r, message_id)
                except Exception:
                    pass


def reclaim_pending_stat_events(
    r: redis.Redis,
    handler: Callable[[str, Dict[str, Any], float], None],
    *,
    batch_size: int = 10,
    min_idle_time: int = PEL_RECLAIM_IDLE_MS,
) -> int:
    claimed_total = 0
    start_id = "0-0"
    while True:
        result = r.xautoclaim(
            REDIS_STREAM_NAME,
            CONSUMER_GROUP,
            CONSUMER_NAME,
            min_idle_time=min_idle_time,
            start_id=start_id,
            count=batch_size,
        )
        next_start_id, claimed_messages = result[0], result[1]
        if not claimed_messages:
            break
        claimed_total += len(claimed_messages)
        _process_stream_entries(r, claimed_messages, handler, reclaimed=True)
        if next_start_id == "0-0" or len(claimed_messages) < batch_size:
            break
        start_id = next_start_id
    return claimed_total


def consume_stat_events(handler: Callable[[str, Dict[str, Any], float], None], batch_size: int = 10, block_ms: int = 5000, start_time: Optional[float] = None):
    r = get_redis_client()
    if start_time is None:
        start_time = time.time()

    def ensure_consumer_group():
        try:
            r.xgroup_create(REDIS_STREAM_NAME, CONSUMER_GROUP, id="0", mkstream=True)
            logger.info(f"Created consumer group {CONSUMER_GROUP} for stream {REDIS_STREAM_NAME}")
        except redis.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise
            logger.info(f"Consumer group {CONSUMER_GROUP} already exists")

    ensure_consumer_group()
    logger.info(f"Worker {CONSUMER_NAME} waiting for events...")
    last_reclaim = 0.0

    while True:
        if should_daily_restart(start_time):
            logger.info(f"Daily restart triggered at UTC hour {DAILY_RESTART_HOUR_UTC}")
            raise DailyRestartException("Scheduled daily restart for cache refresh")
        try:
            now = time.time()
            if now - last_reclaim >= PEL_RECLAIM_INTERVAL_SECONDS:
                last_reclaim = now
                reclaim_pending_stat_events(r, handler, batch_size=batch_size)

            messages = r.xreadgroup(
                CONSUMER_GROUP,
                CONSUMER_NAME,
                {REDIS_STREAM_NAME: ">"},
                count=batch_size,
                block=block_ms
            )

            if not messages:
                continue

            for _stream_name, stream_messages in messages:
                logger.info(f"Received {len(stream_messages)} event(s) from stream")
                _process_stream_entries(r, stream_messages, handler, reclaimed=False)
        except redis.ResponseError as e:
            if "NOGROUP" in str(e):
                logger.warning("Consumer group was deleted, recreating...")
                ensure_consumer_group()
            else:
                logger.error(f"Redis error: {e}")
                time.sleep(1)
        except redis.ConnectionError as e:
            logger.error(f"Redis connection error: {e}")
            time.sleep(1)
        except KeyboardInterrupt:
            logger.info("Received interrupt signal, shutting down...")
            break


def _companion_keys_for_stat(key: str):
    if key.startswith("stats:scores:dojo:"):
        suffix = key[len("stats:scores:dojo:"):]
        return f"stats:user_score:dojo:{suffix}", f"stats:meta:dojo:{suffix}"
    if key.startswith("stats:scores:module:"):
        suffix = key[len("stats:scores:module:"):]
        return f"stats:user_score:module:{suffix}", f"stats:meta:module:{suffix}"
    return None, None


def _sync_companion_hashes(pipe, key: str, data: Dict[str, Any]) -> None:
    if not isinstance(data, dict):
        return
    hash_key, meta_key = _companion_keys_for_stat(key)
    if hash_key and meta_key:
        ranks = data.get("ranks") or []
        solves = data.get("solves") or {}
        mapping = {}
        for index, uid in enumerate(ranks, start=1):
            solve_count = solves.get(str(uid))
            if solve_count is None:
                solve_count = solves.get(uid, 0)
            mapping[str(uid)] = f"{index}:{int(solve_count or 0)}"
        pipe.delete(hash_key)
        if mapping:
            pipe.hset(hash_key, mapping=mapping)
        pipe.set(meta_key, str(len(ranks)))
        return

    if key == "stats:emojis":
        emojis_by_user = data.get("emojis") or {}
        mapping = {
            str(uid): json.dumps(entries)
            for uid, entries in emojis_by_user.items()
        }
        pipe.delete("stats:emojis:by_user")
        if mapping:
            pipe.hset("stats:emojis:by_user", mapping=mapping)
        pipe.set("stats:emojis:meta", str(len(mapping)))


def get_cached_stat(key: str) -> Optional[Dict[str, Any]]:
    try:
        r = get_redis_client()
        data = r.get(key)
        if data:
            return json.loads(data)
        return None
    except (redis.RedisError, redis.ConnectionError, json.JSONDecodeError):
        return None


def get_redis_time(r: redis.Redis) -> float:
    redis_time = r.time()
    return float(redis_time[0]) + float(redis_time[1]) / 1_000_000


def set_cached_stat(key: str, data: Dict[str, Any], updated_at: Optional[float] = None):
    try:
        r = get_redis_client()
        ts = str(updated_at) if updated_at else str(get_redis_time(r))
        pipe = r.pipeline()
        pipe.set(key, json.dumps(data))
        pipe.set(f"{key}:updated", ts)
        _sync_companion_hashes(pipe, key, data)
        pipe.execute()
    except (redis.RedisError, redis.ConnectionError):
        pass


def get_cache_updated_at(key: str) -> Optional[float]:
    try:
        r = get_redis_client()
        updated = r.get(f"{key}:updated")
        if updated:
            return float(updated)
        return None
    except (redis.RedisError, redis.ConnectionError, ValueError):
        return None


def invalidate_cached_stat(key: str):
    try:
        r = get_redis_client()
        keys = [key, f"{key}:updated"]
        hash_key, meta_key = _companion_keys_for_stat(key)
        if hash_key and meta_key:
            keys.extend([hash_key, meta_key])
        elif key == "stats:emojis":
            keys.extend(["stats:emojis:by_user", "stats:emojis:meta"])
        r.delete(*keys)
    except (redis.RedisError, redis.ConnectionError):
        pass
