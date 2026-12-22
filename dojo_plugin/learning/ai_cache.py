import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager

import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

_REDIS_LOCK = threading.Lock()
_REDIS_POOL = None
_REDIS_PID = None

_SESSION_LOCK = threading.Lock()
_SESSIONS = {}
_SESSIONS_PID = None

_RELEASE_LOCK_LUA = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) else return 0 end"
)


def _redis_url():
    try:
        from flask import current_app
        url = current_app.config.get("REDIS_URL")
        if url:
            return url
    except Exception:
        pass
    return os.getenv("REDIS_URL") or "redis://cache:6379"


def get_ai_redis():
    try:
        from ..utils.redis_pool import get_redis
        client = get_redis()
        if client is not None:
            return client
    except Exception:
        pass
    global _REDIS_POOL, _REDIS_PID
    try:
        import redis
    except ImportError:
        return None
    pid = os.getpid()
    with _REDIS_LOCK:
        if _REDIS_POOL is None or _REDIS_PID != pid:
            _REDIS_POOL = redis.ConnectionPool.from_url(
                _redis_url(),
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=1.5,
                max_connections=64,
            )
            _REDIS_PID = pid
        return redis.Redis(connection_pool=_REDIS_POOL)


def get_http_session(name="default", *, pool_connections=16, pool_maxsize=64):
    global _SESSIONS_PID
    pid = os.getpid()
    with _SESSION_LOCK:
        if _SESSIONS_PID != pid:
            for existing in _SESSIONS.values():
                try:
                    existing.close()
                except Exception:
                    pass
            _SESSIONS.clear()
            _SESSIONS_PID = pid
        session = _SESSIONS.get(name)
        if session is None:
            session = requests.Session()
            adapter = HTTPAdapter(
                pool_connections=pool_connections,
                pool_maxsize=pool_maxsize,
            )
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            _SESSIONS[name] = session
        return session


def _stable_sha256(value):
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_question_text(question):
    text = str(question or "").strip().casefold()
    text = re.sub(r"[\s\u3000]+", " ", text)
    text = re.sub(r"[。！？!?.,，；;:：]+$", "", text).strip()
    return text


def solution_reference_cache_key(challenge_id, package_version, inputs_payload):
    return f"ai:solref:v1:{challenge_id}:{package_version}:{_stable_sha256(inputs_payload)}"


def coding_review_cache_key(actor_id, rubric_version, submission_sha256, checks_payload):
    checks_digest = _stable_sha256(checks_payload)
    return f"ai:coderev:v1:{actor_id}:{rubric_version}:{submission_sha256}:{checks_digest}"


def tutor_reply_cache_key(challenge_id, package_version, prompt_version, question, context_hash):
    q_hash = hashlib.sha256(normalize_question_text(question).encode("utf-8")).hexdigest()[:24]
    return f"ai:tutor:v1:{challenge_id}:{package_version}:{prompt_version}:{q_hash}:{context_hash}"


def guide_reply_cache_key(scope_mode, reference_ids, question, context_hash):
    q_hash = hashlib.sha256(normalize_question_text(question).encode("utf-8")).hexdigest()[:24]
    refs_hash = _stable_sha256(sorted(str(x) for x in (reference_ids or [])))[:16]
    return f"ai:guide:v1:{scope_mode}:{refs_hash}:{q_hash}:{context_hash}"


def ocr_cache_key(png_bytes):
    return f"ocr:v1:{hashlib.sha256(png_bytes).hexdigest()}"


def cache_get_json(key):
    client = get_ai_redis()
    if client is None:
        return None
    try:
        raw = client.get(key)
        if not raw:
            return None
        return json.loads(raw)
    except Exception:
        return None


def cache_set_json(key, value, ttl_seconds):
    client = get_ai_redis()
    if client is None:
        return False
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        client.set(key, encoded, ex=max(1, int(ttl_seconds)))
        return True
    except Exception:
        return False


def acquire_redis_lock(key, ttl_seconds=60):
    client = get_ai_redis()
    token = secrets.token_hex(12)
    if client is None:
        return True, token
    try:
        acquired = bool(client.set(key, token, nx=True, ex=max(1, int(ttl_seconds))))
        return acquired, token
    except Exception:
        return True, token


def release_redis_lock(key, token):
    client = get_ai_redis()
    if client is None or not token:
        return False
    try:
        client.eval(_RELEASE_LOCK_LUA, 1, key, token)
        return True
    except Exception:
        return False


@contextmanager
def redis_lease(key, ttl_seconds=60):
    acquired, token = acquire_redis_lock(key, ttl_seconds=ttl_seconds)
    try:
        yield acquired
    finally:
        if acquired:
            release_redis_lock(key, token)


def circuit_is_open(name="deepseek", *, half_open_probe_ttl=15):
    if os.getenv("DOJO_AI_CIRCUIT_BREAKER", "1") == "0":
        return False
    client = get_ai_redis()
    if client is None:
        return False
    try:
        raw_until = client.get(f"cb:{name}:open_until")
        if not raw_until:
            return False
        open_until = float(raw_until)
        now = time.time()
        if now < open_until:
            return True
        probe_acquired = bool(
            client.set(f"cb:{name}:half_open", "1", nx=True, ex=max(1, int(half_open_probe_ttl)))
        )
        return not probe_acquired
    except Exception:
        return False


def circuit_record_failure(name="deepseek", *, threshold=5, window_seconds=30, cooldown_seconds=15):
    if os.getenv("DOJO_AI_CIRCUIT_BREAKER", "1") == "0":
        return False
    client = get_ai_redis()
    if client is None:
        return False
    try:
        fail_key = f"cb:{name}:failures"
        pipe = client.pipeline(transaction=False)
        pipe.incr(fail_key)
        pipe.expire(fail_key, max(1, int(window_seconds)))
        count, _ = pipe.execute()
        if int(count) >= int(threshold):
            open_until = time.time() + float(cooldown_seconds)
            client.set(
                f"cb:{name}:open_until",
                f"{open_until:.3f}",
                ex=max(1, int(cooldown_seconds) + 60),
            )
            client.delete(f"cb:{name}:half_open")
            return True
        return False
    except Exception:
        return False


def circuit_record_success(name="deepseek"):
    client = get_ai_redis()
    if client is None:
        return
    try:
        client.delete(
            f"cb:{name}:failures",
            f"cb:{name}:open_until",
            f"cb:{name}:half_open",
        )
    except Exception:
        pass


def check_ai_rate_limit(scope, user_id, *, per_minute=None, per_hour=None):
    if os.getenv("DOJO_AI_RATE_LIMIT_ENABLED", "1") == "0":
        return True, None
    try:
        from flask import current_app
        if current_app.config.get("TESTING"):
            return True, None
    except Exception:
        pass
    minute_limit = int(os.getenv("DOJO_AI_RATE_LIMIT_PER_MIN", "20")) if per_minute is None else int(per_minute)
    hour_limit = int(os.getenv("DOJO_AI_RATE_LIMIT_PER_HOUR", "120")) if per_hour is None else int(per_hour)
    if minute_limit <= 0 and hour_limit <= 0:
        return True, None
    client = get_ai_redis()
    if client is None:
        return True, None
    now = int(time.time())
    try:
        pipe = client.pipeline(transaction=False)
        min_key = f"rl:ai:{scope}:{user_id}:m:{now // 60}"
        hr_key = f"rl:ai:{scope}:{user_id}:h:{now // 3600}"
        pipe.incr(min_key)
        pipe.expire(min_key, 120)
        pipe.incr(hr_key)
        pipe.expire(hr_key, 7200)
        min_count, _, hr_count, _ = pipe.execute()
        if minute_limit > 0 and int(min_count) > minute_limit:
            return False, "请求过于频繁，请稍后再试。"
        if hour_limit > 0 and int(hr_count) > hour_limit:
            return False, "本小时提问次数已达上限，请稍后再试。"
        return True, None
    except Exception:
        return True, None


def in_nested_transaction(db_session):
    direct = getattr(db_session, "in_nested_transaction", None)
    if callable(direct):
        return bool(direct())
    session = db_session() if callable(db_session) else db_session
    nested = getattr(session, "in_nested_transaction", None)
    if callable(nested):
        return bool(nested())
    tx = getattr(session, "transaction", None)
    return bool(getattr(tx, "nested", False))


def release_db_session(db_session, *, commit=True):
    try:
        if commit:
            db_session.commit()
        else:
            db_session.rollback()
    finally:
        db_session.close()


def is_gui_challenge(attempt, container):
    env = getattr(getattr(attempt, "dojo_challenge", None), "runtime_environment", None)
    if not env and container is not None:
        env = (getattr(container, "labels", None) or {}).get("dojo.runtime_environment")
    if not env:
        return False
    lowered = str(env).lower()
    if "windows" in lowered or "desktop" in lowered or "gui" in lowered:
        return True
    try:
        from ..runtime_profiles import runtime_profile
        return bool(getattr(runtime_profile(env), "is_windows", False))
    except Exception:
        return False


def format_generated_solution_reference(generated, model, sanitize_fn):
    return {
        "overview": str(generated.get("overview") or "")[:4000],
        "steps": [
            {
                "goal": str(item.get("goal") or "")[:1000],
                "action": str(item.get("action") or "")[:2000],
                "expectedEvidence": str(item.get("expectedEvidence") or "")[:1200],
                "files": [str(path)[:240] for path in (item.get("files") or [])[:20]],
            }
            for item in generated.get("steps")[:20] if isinstance(item, dict)
        ],
        "successIndicators": [str(item)[:1000] for item in (generated.get("successIndicators") or [])[:20]],
        "commonFailureModes": [str(item)[:1000] for item in (generated.get("commonFailureModes") or [])[:20]],
        "protectedFacts": sanitize_fn(generated.get("protectedFacts")),
        "confidence": max(0, min(1, float(generated.get("confidence") or 0))),
        "provider": "MODEL",
        "model": model,
        "agentMeta": generated.get("_agentMeta") or {},
    }
