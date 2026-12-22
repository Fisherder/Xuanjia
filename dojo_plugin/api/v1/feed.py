import json
import os
import queue
import threading
import time

from CTFd.models import db
from flask import Response, current_app, request
from flask_restx import Namespace, Resource

from ...utils.feed import get_recent_events
from ...utils.redis_pool import get_redis, get_redis_url

feed_namespace = Namespace("feed", description="Activity feed endpoints")

_SUBSCRIBER_QUEUE_MAXSIZE = 64
_HEARTBEAT_INTERVAL = 30.0


def _make_queue():
    try:
        import gevent.queue

        return gevent.queue.Queue(maxsize=_SUBSCRIBER_QUEUE_MAXSIZE), gevent.queue.Empty
    except Exception:
        return queue.Queue(maxsize=_SUBSCRIBER_QUEUE_MAXSIZE), queue.Empty


def _spawn_background(target, *args):
    try:
        import gevent

        return gevent.spawn(target, *args)
    except Exception:
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        return thread


class _WorkerFeedHub:
    def __init__(self, redis_url: str, pid: int):
        self.redis_url = redis_url
        self.pid = pid
        self._lock = threading.Lock()
        self._subscribers: set = set()
        self._running = False

    def subscribe(self):
        subscriber_queue, empty_exc = _make_queue()
        start_listener = False
        with self._lock:
            self._subscribers.add(subscriber_queue)
            if not self._running:
                self._running = True
                start_listener = True
        if start_listener:
            _spawn_background(self._listen_loop)
        return subscriber_queue, empty_exc

    def unsubscribe(self, subscriber_queue):
        with self._lock:
            self._subscribers.discard(subscriber_queue)

    def _broadcast(self, payload: str):
        with self._lock:
            targets = list(self._subscribers)
        for target_queue in targets:
            try:
                target_queue.put_nowait(payload)
            except Exception:
                try:
                    target_queue.get_nowait()
                    target_queue.put_nowait(payload)
                except Exception:
                    pass

    def _listen_loop(self):
        pubsub = None
        try:
            while True:
                with self._lock:
                    if not self._subscribers:
                        self._running = False
                        return
                try:
                    if pubsub is None:
                        client = get_redis(decode_responses=True, redis_url=self.redis_url)
                        pubsub = client.pubsub(ignore_subscribe_messages=True)
                        pubsub.subscribe("activity_feed:live")
                    message = pubsub.get_message(timeout=1.0)
                    if message and message.get("type") == "message":
                        data = message.get("data")
                        if isinstance(data, str):
                            self._broadcast(data)
                except Exception:
                    if pubsub is not None:
                        try:
                            pubsub.close()
                        except Exception:
                            pass
                        pubsub = None
                    time.sleep(1.0)
        finally:
            if pubsub is not None:
                try:
                    pubsub.close()
                except Exception:
                    pass
            with self._lock:
                self._running = False


_HUB_LOCK = threading.Lock()
_HUBS: dict[tuple[int, str], _WorkerFeedHub] = {}


def _get_feed_hub(redis_url: str) -> _WorkerFeedHub:
    pid = os.getpid()
    key = (pid, redis_url)
    hub = _HUBS.get(key)
    if hub is not None:
        return hub
    with _HUB_LOCK:
        for existing_key in list(_HUBS):
            if existing_key[0] != pid:
                _HUBS.pop(existing_key, None)
        hub = _HUBS.get(key)
        if hub is None:
            hub = _WorkerFeedHub(redis_url, pid)
            _HUBS[key] = hub
        return hub


@feed_namespace.route("/events")
class FeedEvents(Resource):
    def get(self):
        try:
            limit = min(int(request.args.get("limit", 50)), 100)
            offset = max(int(request.args.get("offset", 0)), 0)
        except (ValueError, TypeError):
            limit, offset = 50, 0
        events = get_recent_events(limit=limit, offset=offset)
        return {"success": True, "data": events, "meta": {"limit": limit, "offset": offset, "count": len(events)}}


@feed_namespace.route("/stream")
class FeedStream(Resource):
    def get(self):
        redis_url = get_redis_url(current_app.config.get("REDIS_URL"))
        # Release any SQLAlchemy transaction opened in before_request so this
        # long-lived SSE stream holds zero PgBouncer/PostgreSQL slots.
        db.session.remove()
        hub = _get_feed_hub(redis_url)

        def generate():
            subscriber_queue, empty_exc = hub.subscribe()
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            try:
                while True:
                    try:
                        payload = subscriber_queue.get(timeout=_HEARTBEAT_INTERVAL)
                        yield f"data: {payload}\n\n"
                    except empty_exc:
                        yield f"data: {json.dumps({'type': 'heartbeat'})}\n\n"
            except GeneratorExit:
                raise
            finally:
                hub.unsubscribe(subscriber_queue)

        return Response(
            generate(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )
