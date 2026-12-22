import json
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional, Any

import redis
from CTFd.models import Users

from .redis_pool import get_redis


def get_redis_client() -> redis.Redis:
    return get_redis(decode_responses=True)


def create_event(event_type: str, user: Users, data: Dict[str, Any]) -> Optional[str]:
    if user.hidden:
        return None

    from ..models import Emojis

    user_emojis = [e.name for e in Emojis.query.filter_by(user=user)]

    event = {
        "id": str(uuid.uuid4()),
        "type": event_type,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_id": user.id,
        "user_name": user.name,
        "user_emojis": user_emojis,
        "data": data,
    }

    try:
        r = get_redis_client()
        now = time.time()
        payload = json.dumps(event)
        from ..config import FEED_MAX_EVENTS, FEED_EVENT_TTL

        pipe = r.pipeline()
        pipe.zadd("activity_feed:events", {payload: now})
        pipe.zremrangebyrank("activity_feed:events", 0, -FEED_MAX_EVENTS - 1)
        pipe.zremrangebyscore("activity_feed:events", "-inf", now - FEED_EVENT_TTL)
        pipe.publish("activity_feed:live", payload)
        pipe.execute()

        return event["id"]
    except (redis.RedisError, redis.ConnectionError):
        return None


def get_recent_events(limit: int = 50, offset: int = 0):
    try:
        r = get_redis_client()
        from ..config import FEED_EVENT_TTL

        min_score = time.time() - FEED_EVENT_TTL
        events = r.zrevrangebyscore(
            "activity_feed:events",
            "+inf",
            min_score,
            start=offset,
            num=limit,
        )
        return [json.loads(e) for e in events]
    except (redis.RedisError, redis.ConnectionError, json.JSONDecodeError):
        return []

def publish_container_start(user: Users, mode: str, challenge_data: Dict) -> Optional[str]:
    return create_event("container_start", user, challenge_data | {"mode": mode})

def publish_challenge_solve(user: Users, dojo_challenge: Any, dojo: Any, module: Any, points: int, first_blood: bool = False) -> Optional[str]:
    return create_event("challenge_solve", user, {
        "challenge_id": dojo_challenge.challenge_id,
        "challenge_name": dojo_challenge.name,
        "module_id": module.id if module else None,
        "module_name": module.name if module else None,
        "dojo_id": dojo.reference_id if dojo else None,
        "dojo_name": dojo.name if dojo else None,
        "points": points,
        "first_blood": first_blood
    })

def publish_emoji_earned(user: Users, emoji: str, emoji_name: str, reason: str, dojo_id: str = None, dojo_name: str = None) -> Optional[str]:
    return create_event("emoji_earned", user, {
        "emoji": emoji, "emoji_name": emoji_name, "reason": reason,
        "dojo_id": dojo_id, "dojo_name": dojo_name
    })

def publish_dojo_update(user: Users, dojo: Any, summary: str, changes: Dict) -> Optional[str]:
    return create_event("dojo_update", user, {
        "dojo_id": dojo.reference_id, "dojo_name": dojo.name,
        "summary": summary, "changes": changes
    })
