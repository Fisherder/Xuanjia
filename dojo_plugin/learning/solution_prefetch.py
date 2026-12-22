import datetime
import logging
import os
import threading
import time
from types import SimpleNamespace

from flask import current_app
from sqlalchemy import text

from CTFd.models import db

from ..models import LearningAttempts
from .ai_cache import release_db_session

logger = logging.getLogger(__name__)

SOLUTION_PREFETCH_MARKER_SECONDS = 180
SOLUTION_PREFETCH_WAIT_SECONDS = 8.0
_solution_prefetch_lock = threading.Lock()
_solution_prefetchs = set()


def cached_solution_reference(attempt):
    cached = ((attempt.data or {}).get("agentContext") or {}).get("solutionReference")
    if isinstance(cached, dict) and cached.get("steps"):
        return cached
    return None


def _prefetch_marker_fresh(attempt):
    marker = ((attempt.data or {}).get("agentContext") or {}).get(
        "solutionPrefetchStartedAt"
    )
    if not isinstance(marker, str) or not marker:
        return False
    try:
        started = datetime.datetime.strptime(marker, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=datetime.timezone.utc
        )
    except ValueError:
        return False
    age = (datetime.datetime.now(datetime.timezone.utc) - started).total_seconds()
    return 0 <= age < SOLUTION_PREFETCH_MARKER_SECONDS


def _mark_prefetch_started(attempt):
    data = dict(attempt.data or {})
    agent_context = dict(data.get("agentContext") or {})
    agent_context["solutionPrefetchStartedAt"] = datetime.datetime.now(
        datetime.timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    data["agentContext"] = agent_context
    attempt.data = data
    try:
        db.session.commit()
    except Exception:
        logger.exception("Unable to record tutor solution prefetch marker")
        db.session.rollback()


def solution_prefetch_in_flight(attempt_id):
    with _solution_prefetch_lock:
        return attempt_id in _solution_prefetchs


def _cooperative_sleep(seconds):
    try:
        from gevent import sleep as green_sleep
        from gevent.monkey import is_module_patched
    except ImportError:
        time.sleep(seconds)
        return
    if is_module_patched("socket"):
        green_sleep(seconds)
    else:
        time.sleep(seconds)


def execute_solution_prefetch(attempt_id, *, generator=None):
    if generator is None:
        from .intelligence import ensure_solution_reference
        generator = ensure_solution_reference
    target = LearningAttempts.query.get(attempt_id)
    if target is None or cached_solution_reference(target):
        return False
    from .context import attempt_agent_context
    context = attempt_agent_context(target, include_private=True, include_container=False)
    attempt_stub = SimpleNamespace(
        id=target.id,
        user_id=target.user_id,
        dojo_id=target.dojo_id,
        challenge_id=target.challenge_id,
        data=dict(target.data or {}),
    )
    release_db_session(db.session, commit=False)
    reference = generator(attempt_stub, context)
    if isinstance(reference, dict) and reference.get("steps"):
        refreshed = LearningAttempts.query.get(attempt_id)
        if refreshed is not None and not cached_solution_reference(refreshed):
            data = dict(refreshed.data or {})
            agent_context = dict(data.get("agentContext") or {})
            agent_context["solutionReference"] = reference
            agent_context["solutionGeneratedAt"] = datetime.datetime.utcnow().isoformat() + "Z"
            data["agentContext"] = agent_context
            refreshed.data = data
            db.session.commit()
    return True


def prefetch_solution_reference(attempt, *, generator=None):
    if attempt is None or cached_solution_reference(attempt):
        return False
    if generator is None:
        from .intelligence import ensure_solution_reference
        generator = ensure_solution_reference
    try:
        db.session.expire(attempt, ["data"])
    except Exception:
        pass
    if _prefetch_marker_fresh(attempt):
        return False
    attempt_id = attempt.id
    challenge_id = attempt.challenge_id
    dojo_id = attempt.dojo_id
    user_id = attempt.user_id
    package_version = ((attempt.data or {}).get("runtime") or {}).get("challengeVersion") or 0

    if generator.__name__ == "ensure_solution_reference" and os.getenv("DOJO_SOLUTION_PREFETCH_STREAM", "1") != "0":
        try:
            _mark_prefetch_started(attempt)
            from ..agent_runtime.jobs import enqueue_job, publish_pending_outbox
            enqueue_job(
                owner_id=user_id,
                kind="learning.solution_prefetch",
                idempotency_key=f"solution-ref:{challenge_id}:v{package_version}:{attempt_id}",
                payload={"attemptId": attempt_id, "challengeId": challenge_id, "taskListHidden": True},
                dojo_id=dojo_id,
                priority=80,
                max_attempts=2,
                commit=True,
            )
            publish_pending_outbox()
            return True
        except Exception:
            db.session.rollback()

    with _solution_prefetch_lock:
        if attempt_id in _solution_prefetchs:
            return False
        _solution_prefetchs.add(attempt_id)
    _mark_prefetch_started(attempt)
    app = current_app._get_current_object()

    def generate():
        with app.app_context():
            try:
                execute_solution_prefetch(attempt_id, generator=generator)
                logger.info("Tutor solution reference prefetched for %s", attempt_id)
            except Exception:
                logger.exception("Tutor solution reference prefetch failed")
                db.session.rollback()
            finally:
                db.session.remove()
                with _solution_prefetch_lock:
                    _solution_prefetchs.discard(attempt_id)

    threading.Thread(
        target=generate, name="tutor-solution-prefetch", daemon=True
    ).start()
    return True


def resolve_solution_reference(attempt, context, wait_seconds=None, *, fallback=None, generator=None):
    cached = cached_solution_reference(attempt)
    if cached:
        return cached
    wait = SOLUTION_PREFETCH_WAIT_SECONDS if wait_seconds is None else max(0.0, wait_seconds)
    prefetch_solution_reference(attempt, generator=generator)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        _cooperative_sleep(0.4)
        try:
            db.session.expire(attempt, ["data"])
        except Exception:
            pass
        cached = cached_solution_reference(attempt)
        if cached:
            return cached
        if not solution_prefetch_in_flight(attempt.id):
            break
    if fallback is not None:
        return fallback(context)
    from .intelligence import _solution_fallback
    return _solution_fallback(context)


def preserve_solution_reference(attempt):
    try:
        row = db.session.execute(
            text("SELECT data FROM learning_attempts WHERE id = :attempt_id"),
            {"attempt_id": attempt.id},
        ).first()
    except Exception:
        return
    stored = row[0] if row else None
    if not isinstance(stored, dict):
        return
    reference = (stored.get("agentContext") or {}).get("solutionReference")
    if not isinstance(reference, dict) or not reference.get("steps"):
        return
    if cached_solution_reference(attempt):
        return
    data = dict(attempt.data or {})
    agent_context = dict(data.get("agentContext") or {})
    agent_context["solutionReference"] = reference
    data["agentContext"] = agent_context
    attempt.data = data
