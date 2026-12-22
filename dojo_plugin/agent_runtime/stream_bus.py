from __future__ import annotations

import codecs
import contextlib
import datetime
import json
import logging
import os
import socket
import threading
import time

try:
    import redis
except ImportError:
    redis = None

try:
    from flask import current_app, has_app_context
except ImportError:
    current_app = None

    def has_app_context():
        return False


logger = logging.getLogger(__name__)

STREAM_MAXLEN = 8192
STREAM_TTL_SECONDS = 3600
CANCEL_TTL_SECONDS = 300
CONTROL_CANCEL_EVENT = "__control.cancel"

SSE_EVENT_TYPES = frozenset({
    "session.meta",
    "reasoning.start",
    "reasoning.delta",
    "reasoning.done",
    "tool.call",
    "tool.progress",
    "tool.result",
    "message.delta",
    "message.done",
    "canvas.open",
    "canvas.patch",
    "canvas.revision_created",
    "verify.lint",
    "verify.sandbox_result",
    "stream.aborted",
    "stream.error",
    "stream.reconnect",
})

TERMINAL_SSE_EVENTS = frozenset({
    "message.done",
    "stream.aborted",
    "stream.error",
    "stream.reconnect",
})


def utc_iso_now() -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def live_stream_key(thread_id: str) -> str:
    return f"teaching:stream:{thread_id}:live"


def live_offset_key(thread_id: str) -> str:
    return f"teaching:stream:{thread_id}:offset"


def live_session_seq_key(thread_id: str) -> str:
    return f"teaching:stream:{thread_id}:session_seq"


def cancel_key(job_id: str) -> str:
    return f"teaching:job:{job_id}:cancel"


def cancel_channel(job_id: str) -> str:
    return f"teaching:cancel:{job_id}"


def format_event_id(session_seq: int, delta_offset: int) -> str:
    return f"{max(0, int(session_seq or 0))}:{max(0, int(delta_offset or 0))}"


def parse_last_event_id(raw: str | None) -> tuple[int, int]:
    text = str(raw or "").strip()
    if not text:
        return 0, 0
    if ":" not in text:
        seq = int(text)
        if seq < 0:
            raise ValueError("Negative session sequence")
        return seq, 0
    left, right = text.split(":", 1)
    seq = int(left.strip() or "0")
    offset = int(right.strip() or "0")
    if seq < 0 or offset < 0:
        raise ValueError("Negative Last-Event-ID cursor")
    return seq, offset


def format_sse_frame(event_type: str, payload: dict, *, event_id: str | None = None) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {serialized}")
    return "\n".join(lines) + "\n\n"


def format_sse_ping(ts_ms: int | None = None) -> str:
    stamp = ts_ms if ts_ms is not None else int(time.time() * 1000)
    return f": ping {stamp}\n\n"


class InMemoryStreamBackend:
    def __init__(self):
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._kv: dict[str, tuple[str, float | None]] = {}
        self._streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self._stream_seq: int = 0
        self._pubsub_log: list[tuple[str, str]] = []

    def _purge_expired(self, key: str) -> None:
        entry = self._kv.get(key)
        if entry is not None and entry[1] is not None and time.monotonic() >= entry[1]:
            self._kv.pop(key, None)

    def get(self, key: str) -> str | None:
        with self._lock:
            self._purge_expired(key)
            entry = self._kv.get(key)
            return entry[0] if entry is not None else None

    def set(self, key: str, value, ex: int | None = None) -> bool:
        expires = time.monotonic() + ex if ex is not None else None
        with self._lock:
            self._kv[key] = (str(value), expires)
            self._cond.notify_all()
            return True

    def setex(self, key: str, ttl_seconds: int, value) -> bool:
        return self.set(key, value, ex=int(ttl_seconds))

    def delete(self, *keys: str) -> int:
        removed = 0
        with self._lock:
            for key in keys:
                if key in self._kv:
                    self._kv.pop(key, None)
                    removed += 1
                if key in self._streams:
                    self._streams.pop(key, None)
                    removed += 1
            return removed

    def exists(self, key: str) -> int:
        with self._lock:
            self._purge_expired(key)
            return int(key in self._kv or key in self._streams)

    def incr(self, key: str) -> int:
        with self._lock:
            self._purge_expired(key)
            entry = self._kv.get(key)
            current = int(entry[0]) if entry is not None else 0
            expires = entry[1] if entry is not None else None
            nxt = current + 1
            self._kv[key] = (str(nxt), expires)
            return nxt

    def expire(self, key: str, ttl_seconds: int) -> bool:
        with self._lock:
            if key in self._kv:
                self._kv[key] = (self._kv[key][0], time.monotonic() + ttl_seconds)
                return True
            return key in self._streams

    def publish(self, channel: str, message: str) -> int:
        with self._lock:
            self._pubsub_log.append((channel, str(message)))
            self._cond.notify_all()
            return 1

    def xadd(
        self,
        stream: str,
        fields: dict,
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        with self._lock:
            self._stream_seq += 1
            entry_id = (
                f"{int(time.time() * 1000)}-{self._stream_seq}"
                if id == "*"
                else str(id)
            )
            bucket = self._streams.setdefault(stream, [])
            bucket.append((entry_id, {str(k): str(v) for k, v in fields.items()}))
            if maxlen is not None and len(bucket) > maxlen:
                del bucket[: len(bucket) - maxlen]
            self._cond.notify_all()
            return entry_id

    @staticmethod
    def _id_tuple(entry_id: str) -> tuple[int, int]:
        if entry_id in {"-", "0", "0-0"}:
            return (0, 0)
        if entry_id == "+":
            return (2**62, 2**62)
        left, _, right = entry_id.partition("-")
        return (int(left or "0"), int(right or "0"))

    def xrange(
        self,
        stream: str,
        min: str = "-",
        max: str = "+",
        count: int | None = None,
    ) -> list[tuple[str, dict[str, str]]]:
        min_exclusive = str(min).startswith("(")
        min_key = self._id_tuple(str(min)[1:] if min_exclusive else str(min))
        max_key = self._id_tuple(str(max))
        with self._lock:
            bucket = list(self._streams.get(stream, ()))
        matched = []
        for entry_id, fields in bucket:
            key = self._id_tuple(entry_id)
            if (key > min_key if min_exclusive else key >= min_key) and key <= max_key:
                matched.append((entry_id, dict(fields)))
                if count is not None and len(matched) >= count:
                    break
        return matched

    def xread(
        self,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        deadline = (
            time.monotonic() + (block / 1000.0)
            if block is not None and block > 0
            else None
        )
        with self._lock:
            resolved_cursors: dict[str, tuple[int, int]] = {}
            for stream, cursor in streams.items():
                if cursor == "$":
                    bucket = self._streams.get(stream, ())
                    resolved_cursors[stream] = (
                        self._id_tuple(bucket[-1][0]) if bucket else (0, 0)
                    )
                else:
                    resolved_cursors[stream] = self._id_tuple(cursor)

            while True:
                results = []
                for stream, min_tuple in resolved_cursors.items():
                    bucket = self._streams.get(stream, ())
                    entries = [
                        (eid, dict(fields))
                        for eid, fields in bucket
                        if self._id_tuple(eid) > min_tuple
                    ]
                    if count is not None:
                        entries = entries[:count]
                    if entries:
                        results.append((stream, entries))
                if results or deadline is None:
                    return results
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._cond.wait(timeout=remaining)


_OVERRIDE_CLIENT = None
_FALLBACK_MEMORY_BACKEND = InMemoryStreamBackend()


def set_stream_redis_client(client) -> None:
    global _OVERRIDE_CLIENT
    _OVERRIDE_CLIENT = client


def get_in_memory_stream_backend() -> InMemoryStreamBackend:
    return _FALLBACK_MEMORY_BACKEND


def _redis_client(client=None):
    if client is not None:
        return client
    if _OVERRIDE_CLIENT is not None:
        return _OVERRIDE_CLIENT
    if redis is None:
        return _FALLBACK_MEMORY_BACKEND
    url = None
    if has_app_context() and current_app is not None:
        url = current_app.config.get("REDIS_URL")
    url = url or os.environ.get("REDIS_URL")
    if not url:
        if has_app_context():
            url = "redis://cache:6379"
        else:
            return _FALLBACK_MEMORY_BACKEND
    return redis.from_url(url, decode_responses=True)


def set_thread_session_sequence(thread_id: str, session_seq: int, *, client=None) -> None:
    conn = _redis_client(client)
    try:
        conn.setex(live_session_seq_key(thread_id), STREAM_TTL_SECONDS, str(max(0, int(session_seq))))
    except Exception:
        logger.debug("Could not cache session sequence for thread %s", thread_id, exc_info=True)


def get_thread_session_sequence(thread_id: str, *, client=None) -> int:
    conn = _redis_client(client)
    try:
        raw = conn.get(live_session_seq_key(thread_id))
        return max(0, int(raw)) if raw is not None else 0
    except Exception:
        return 0


def current_stream_tail_cursor(thread_id: str, *, client=None) -> tuple[str, int]:
    conn = _redis_client(client)
    try:
        entries = conn.xrange(live_stream_key(thread_id), min="-", max="+")
        if not entries:
            return "0-0", 0
        last_id, fields = entries[-1]
        if isinstance(last_id, bytes):
            last_id = last_id.decode("utf-8")
        offset = int(fields.get("offset") or fields.get(b"offset") or 0)
        return str(last_id), offset
    except Exception:
        return "0-0", 0


def publish_stream_event(
    thread_id: str,
    event_type: str,
    data: dict | None = None,
    *,
    run_id: str | None = None,
    turn_message_id: int | None = None,
    session_seq: int | None = None,
    client=None,
) -> dict | None:
    if not thread_id:
        return None
    if event_type not in SSE_EVENT_TYPES and event_type != CONTROL_CANCEL_EVENT:
        raise ValueError(f"Unsupported SSE event type: {event_type}")

    conn = _redis_client(client)
    resolved_seq = (
        max(0, int(session_seq))
        if session_seq is not None
        else get_thread_session_sequence(thread_id, client=conn)
    )
    if session_seq is not None:
        set_thread_session_sequence(thread_id, resolved_seq, client=conn)

    envelope = {
        "v": 1,
        "threadId": str(thread_id),
        "runId": str(run_id) if run_id is not None else None,
        "turnMessageId": int(turn_message_id) if turn_message_id is not None else None,
        "ts": utc_iso_now(),
        **(data or {}),
    }

    stream = live_stream_key(thread_id)
    offset_key = live_offset_key(thread_id)
    try:
        delta_offset = (
            0
            if event_type == CONTROL_CANCEL_EVENT
            else int(conn.incr(offset_key))
        )
        conn.expire(offset_key, STREAM_TTL_SECONDS)
        event_id = format_event_id(resolved_seq, delta_offset)
        entry_fields = {
            "event": event_type,
            "seq": str(resolved_seq),
            "offset": str(delta_offset),
            "run_id": str(run_id or ""),
            "turn_message_id": str(turn_message_id or ""),
            "data": json.dumps(envelope, ensure_ascii=False, separators=(",", ":")),
        }
        redis_id = conn.xadd(
            stream,
            entry_fields,
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )
        conn.expire(stream, STREAM_TTL_SECONDS)
        if isinstance(redis_id, bytes):
            redis_id = redis_id.decode("utf-8")
        return {
            "eventId": event_id,
            "redisId": str(redis_id),
            "offset": delta_offset,
            "sessionSeq": resolved_seq,
            "event": event_type,
            "envelope": envelope,
        }
    except Exception:
        logger.warning(
            "Unable to publish SSE event %s for thread %s",
            event_type,
            thread_id,
            exc_info=True,
        )
        return None


emit_stream_event = publish_stream_event


def publish_session_meta(thread_id: str, meta: dict, **kwargs):
    return publish_stream_event(thread_id, "session.meta", meta, **kwargs)


def publish_reasoning_start(thread_id: str, trace_id: str, label: str, **kwargs):
    return publish_stream_event(thread_id, "reasoning.start", {"traceId": str(trace_id), "label": str(label)}, **kwargs)


def publish_reasoning_delta(thread_id: str, trace_id: str, delta: str, *, summary_line: str | None = None, **kwargs):
    payload = {"traceId": str(trace_id), "delta": str(delta)}
    if summary_line:
        payload["summaryLine"] = str(summary_line)
    return publish_stream_event(thread_id, "reasoning.delta", payload, **kwargs)


def publish_reasoning_done(thread_id: str, trace_id: str, duration_ms: int, *, step_count: int = 1, collapsed_label: str | None = None, **kwargs):
    secs = max(1, round(max(0, int(duration_ms)) / 1000))
    return publish_stream_event(
        thread_id,
        "reasoning.done",
        {"traceId": str(trace_id), "durationMs": max(0, int(duration_ms)), "collapsedLabel": collapsed_label or f"已思考 {secs} 秒", "stepCount": max(0, int(step_count))},
        **kwargs,
    )


def publish_tool_call(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "tool.call", payload, **kwargs)


def publish_tool_progress(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "tool.progress", payload, **kwargs)


def publish_tool_result(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "tool.result", payload, **kwargs)


def publish_message_delta(thread_id: str, delta: str, **kwargs):
    if not delta:
        return None
    return publish_stream_event(thread_id, "message.delta", {"delta": str(delta)}, **kwargs)


def publish_message_done(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "message.done", payload, **kwargs)


def publish_canvas_open(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "canvas.open", payload, **kwargs)


def publish_canvas_patch(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "canvas.patch", payload, **kwargs)


def publish_canvas_revision_created(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "canvas.revision_created", payload, **kwargs)


def publish_verify_lint(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "verify.lint", payload, **kwargs)


def publish_verify_sandbox_result(thread_id: str, payload: dict, **kwargs):
    return publish_stream_event(thread_id, "verify.sandbox_result", payload, **kwargs)


def publish_stream_aborted(thread_id: str, *, reason: str = "USER_STOP", persisted_chars: int = 0, partial_revision_saved: bool = False, **kwargs):
    return publish_stream_event(
        thread_id,
        "stream.aborted",
        {"reason": str(reason), "persistedChars": max(0, int(persisted_chars)), "partialRevisionSaved": bool(partial_revision_saved)},
        **kwargs,
    )


def publish_stream_error(thread_id: str, *, code: str = "EXECUTION_FAILED", message: str = "任务未完成，请稍后重试。", retryable: bool = True, retry_after_ms: int = 2000, **kwargs):
    return publish_stream_event(
        thread_id,
        "stream.error",
        {"code": str(code), "message": str(message), "retryable": bool(retryable), "retryAfterMs": max(0, int(retry_after_ms))},
        **kwargs,
    )


def publish_stream_reconnect(thread_id: str, resume_event_id: str, *, reason: str = "LEASE_ROLLOVER", **kwargs):
    return publish_stream_event(thread_id, "stream.reconnect", {"resumeEventId": str(resume_event_id), "reason": str(reason)}, **kwargs)


def _decode_stream_entry(entry_id, raw_fields: dict) -> dict:
    eid = entry_id.decode("utf-8") if isinstance(entry_id, bytes) else str(entry_id)
    fields = {
        (k.decode("utf-8") if isinstance(k, bytes) else str(k)): (
            v.decode("utf-8") if isinstance(v, bytes) else str(v)
        )
        for k, v in raw_fields.items()
    }
    offset = int(fields.get("offset") or 0)
    seq = int(fields.get("seq") or 0)
    raw_data = fields.get("data") or "{}"
    try:
        envelope = json.loads(raw_data)
    except ValueError:
        envelope = {}
    return {
        "redisId": eid,
        "event": fields.get("event") or "",
        "sessionSeq": seq,
        "offset": offset,
        "eventId": format_event_id(seq, offset),
        "runId": fields.get("run_id") or None,
        "turnMessageId": int(fields["turn_message_id"]) if fields.get("turn_message_id") else None,
        "envelope": envelope,
    }


def read_stream_entries_after_offset(
    thread_id: str,
    after_offset: int = 0,
    *,
    run_id: str | None = None,
    client=None,
) -> tuple[list[dict], str]:
    conn = _redis_client(client)
    raw_entries = conn.xrange(live_stream_key(thread_id), min="-", max="+")
    if not raw_entries:
        return [], "0-0"
    results = []
    last_redis_id = "0-0"
    for entry_id, raw_fields in raw_entries:
        decoded = _decode_stream_entry(entry_id, raw_fields)
        last_redis_id = decoded["redisId"]
        if decoded["event"] == CONTROL_CANCEL_EVENT:
            continue
        if decoded["offset"] <= after_offset:
            continue
        if run_id and decoded["runId"] and decoded["runId"] != run_id:
            continue
        results.append(decoded)
    return results, last_redis_id


def xread_stream_entries(
    thread_id: str,
    last_redis_id: str,
    *,
    block_ms: int = 5000,
    count: int = 128,
    client=None,
) -> tuple[list[dict], str]:
    conn = _redis_client(client)
    stream = live_stream_key(thread_id)
    response = conn.xread({stream: last_redis_id}, count=count, block=block_ms)
    if not response:
        return [], last_redis_id
    decoded_entries = []
    cursor = last_redis_id
    for _stream_name, entries in response:
        for entry_id, raw_fields in entries:
            item = _decode_stream_entry(entry_id, raw_fields)
            cursor = item["redisId"]
            decoded_entries.append(item)
    return decoded_entries, cursor


def request_fast_job_cancel(
    job_id: str,
    thread_id: str | None = None,
    *,
    turn_message_id: int | None = None,
    session_seq: int | None = None,
    reason: str = "USER_STOP",
    persisted_chars: int = 0,
    emit_aborted: bool = False,
    client=None,
) -> bool:
    if not job_id:
        return False
    conn = _redis_client(client)
    ok = False
    try:
        conn.setex(cancel_key(job_id), CANCEL_TTL_SECONDS, "1")
        ok = True
    except Exception:
        logger.warning("Could not write Redis fast-cancel key for job %s", job_id, exc_info=True)
    try:
        conn.publish(cancel_channel(job_id), "1")
    except Exception:
        logger.debug("Could not publish cancel channel for job %s", job_id, exc_info=True)
    if thread_id:
        publish_stream_event(
            thread_id,
            CONTROL_CANCEL_EVENT,
            {"reason": reason, "jobId": str(job_id)},
            run_id=str(job_id),
            turn_message_id=turn_message_id,
            session_seq=session_seq,
            client=conn,
        )
        if emit_aborted:
            publish_stream_aborted(
                thread_id,
                reason=reason,
                persisted_chars=persisted_chars,
                run_id=str(job_id),
                turn_message_id=turn_message_id,
                session_seq=session_seq,
                client=conn,
            )
    return ok


def is_fast_job_canceled(job_id: str | None, *, client=None) -> bool:
    if not job_id:
        return False
    conn = _redis_client(client)
    try:
        return str(conn.get(cancel_key(str(job_id))) or "") == "1"
    except Exception:
        return False


def clear_fast_job_cancel(job_id: str | None, *, client=None) -> None:
    if not job_id:
        return
    conn = _redis_client(client)
    try:
        conn.delete(cancel_key(str(job_id)))
    except Exception:
        pass


def force_close_http_response(response) -> None:
    if response is None:
        return
    # Shut down the underlying OS socket before response.close() so a blocking
    # recv() inside urllib3 wakes immediately instead of waiting for read timeout.
    raw = getattr(response, "raw", None)
    for attr_chain in (
        ("_fp", "fp", "raw", "_sock"),
        ("_fp", "fp", "_sock"),
        ("_connection", "sock"),
    ):
        obj = raw
        for attr in attr_chain:
            obj = getattr(obj, attr, None)
            if obj is None:
                break
        if obj is not None and hasattr(obj, "shutdown"):
            with contextlib.suppress(OSError):
                obj.shutdown(socket.SHUT_RDWR)
            break
    with contextlib.suppress(Exception):
        response.close()


@contextlib.contextmanager
def watch_fast_cancel(
    job_id: str | None,
    on_cancel,
    *,
    poll_interval: float = 0.025,
    client=None,
):
    if not job_id or on_cancel is None:
        yield
        return
    conn = _redis_client(client)
    stop_evt = threading.Event()
    triggered = threading.Event()

    def _monitor():
        while not stop_evt.wait(poll_interval):
            if is_fast_job_canceled(job_id, client=conn):
                triggered.set()
                with contextlib.suppress(Exception):
                    on_cancel()
                return

    watcher = threading.Thread(
        target=_monitor,
        name=f"fast-cancel-{job_id}",
        daemon=True,
    )
    watcher.start()
    try:
        yield triggered
    finally:
        stop_evt.set()
        watcher.join(timeout=0.2)


class LiveTurnAccumulator:
    def __init__(self, job_id: str, *, thread_id: str | None = None, turn_message_id: int | None = None):
        self.lock = threading.RLock()
        self.job_id = str(job_id)
        self.thread_id = thread_id
        self.turn_message_id = turn_message_id
        self.streamed_markdown = ""
        self.reasoning_started_ms: int | None = None
        self.reasoning_completed_ms: int | None = None
        self.raw_thinking_text = ""
        self.streaming_summary = ""
        self.steps: list[dict] = []
        self._steps_by_id: dict[str, dict] = {}
        self.tool_calls: list[dict] = []
        self._tools_by_id: dict[str, dict] = {}
        self.terminal_emitted = False

    def append_markdown(self, delta: str) -> None:
        if not delta:
            return
        with self.lock:
            self.streamed_markdown += delta

    def start_reasoning(self, step_id: str, title: str) -> int:
        now_ms = int(time.time() * 1000)
        with self.lock:
            if self.reasoning_started_ms is None:
                self.reasoning_started_ms = now_ms
            self.streaming_summary = title or self.streaming_summary
            step = {
                "id": str(step_id),
                "kind": "thinking",
                "title": str(title or "深度思考"),
                "detail": "",
                "status": "running",
                "startedAtMs": now_ms,
            }
            self._steps_by_id[str(step_id)] = step
            self.steps.append(step)
            return now_ms

    def append_reasoning(self, step_id: str, delta: str, summary_line: str | None = None) -> None:
        with self.lock:
            now_ms = int(time.time() * 1000)
            if self.reasoning_started_ms is None:
                self.reasoning_started_ms = now_ms
            self.raw_thinking_text += delta or ""
            if summary_line:
                self.streaming_summary = summary_line
            step = self._steps_by_id.get(str(step_id))
            if step is not None:
                step["detail"] = (step.get("detail") or "") + (delta or "")

    def finish_reasoning(self, step_id: str, *, aborted: bool = False) -> tuple[int, int]:
        now_ms = int(time.time() * 1000)
        with self.lock:
            if self.reasoning_started_ms is None:
                self.reasoning_started_ms = now_ms
            self.reasoning_completed_ms = now_ms
            step = self._steps_by_id.get(str(step_id))
            if step is not None:
                step["status"] = "aborted" if aborted else "completed"
                step["endedAtMs"] = now_ms
            duration_ms = max(0, now_ms - self.reasoning_started_ms)
            return duration_ms, len(self.steps)

    def record_tool_start(self, call_id: str, tool_name: str, title: str, *, meta: dict | None = None) -> None:
        now_ms = int(time.time() * 1000)
        with self.lock:
            if self.reasoning_started_ms is None:
                self.reasoning_started_ms = now_ms
            step = {
                "id": str(call_id),
                "kind": "tool_call",
                "title": str(title or tool_name),
                "status": "running",
                "startedAtMs": now_ms,
                "meta": dict(meta or {}),
            }
            self._steps_by_id[str(call_id)] = step
            self.steps.append(step)
            tool_record = {
                "callId": str(call_id),
                "tool": str(tool_name),
                "title": str(title or tool_name),
                "status": "RUNNING",
                "startedAtMs": now_ms,
                **(meta or {}),
            }
            self._tools_by_id[str(call_id)] = tool_record
            self.tool_calls.append(tool_record)

    def record_tool_finish(self, call_id: str, *, status: str = "SUCCEEDED", summary: str = "") -> None:
        now_ms = int(time.time() * 1000)
        with self.lock:
            step = self._steps_by_id.get(str(call_id))
            if step is not None:
                step["status"] = "completed" if status == "SUCCEEDED" else "failed"
                step["endedAtMs"] = now_ms
                if summary:
                    step["detail"] = summary
            tool_record = self._tools_by_id.get(str(call_id))
            if tool_record is not None:
                tool_record["status"] = status
                tool_record["durationMs"] = max(0, now_ms - int(tool_record.get("startedAtMs") or now_ms))
                if summary:
                    tool_record["outputSummary"] = summary

    def to_reasoning_trace(self, *, completed: bool = False, aborted: bool = False) -> dict:
        with self.lock:
            if self.reasoning_started_ms is None and not self.raw_thinking_text and not self.steps:
                return {}
            now_ms = int(time.time() * 1000)
            started = self.reasoning_started_ms or now_ms
            ended = self.reasoning_completed_ms or (now_ms if (completed or aborted) else None)
            steps_copy = []
            for item in self.steps:
                entry = dict(item)
                if (completed or aborted) and entry.get("status") == "running":
                    entry["status"] = "aborted" if aborted else "completed"
                    entry.setdefault("endedAtMs", ended or now_ms)
                steps_copy.append(entry)
            duration_sec = (
                round(max(0, (ended - started)) / 1000.0, 2)
                if ended is not None
                else None
            )
            return {
                "startedAtMs": started,
                "completedAtMs": ended,
                "durationSec": duration_sec,
                "streamingSummary": self.streaming_summary,
                "rawThinkingText": self.raw_thinking_text,
                "steps": steps_copy,
                "collapsed": bool(completed or aborted),
            }


_ACCUMULATORS_LOCK = threading.RLock()
_LIVE_ACCUMULATORS: dict[str, LiveTurnAccumulator] = {}


def get_live_turn_accumulator(
    job_id: str,
    *,
    thread_id: str | None = None,
    turn_message_id: int | None = None,
) -> LiveTurnAccumulator:
    key = str(job_id)
    with _ACCUMULATORS_LOCK:
        acc = _LIVE_ACCUMULATORS.get(key)
        if acc is None:
            acc = LiveTurnAccumulator(key, thread_id=thread_id, turn_message_id=turn_message_id)
            _LIVE_ACCUMULATORS[key] = acc
        else:
            if thread_id and not acc.thread_id:
                acc.thread_id = thread_id
            if turn_message_id and not acc.turn_message_id:
                acc.turn_message_id = turn_message_id
        return acc


def peek_live_turn_accumulator(job_id: str) -> LiveTurnAccumulator | None:
    with _ACCUMULATORS_LOCK:
        return _LIVE_ACCUMULATORS.get(str(job_id))


def pop_live_turn_accumulator(job_id: str) -> LiveTurnAccumulator | None:
    with _ACCUMULATORS_LOCK:
        return _LIVE_ACCUMULATORS.pop(str(job_id), None)


_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


class IncrementalAnswerUnwrapper:
    """Streamingly peel {"answer": "...", ...} or {"text": "..."} JSON envelopes into unescaped Markdown."""

    def __init__(self, *, allow_outer_text_wrapper: bool = True):
        self._allow_outer_text = allow_outer_text_wrapper
        self._mode = "DETECT"
        self._detect_buf = ""
        self._raw_parts: list[str] = []
        self._answer_parts: list[str] = []

        self._obj_depth = 0
        self._arr_depth = 0
        self._expecting_key = False
        self._after_key_colon = False
        self._current_key: str | None = None
        self._key_buf: list[str] = []
        self._in_string_kind: str | None = None
        self._escape_buf: str | None = None
        self._pending_high_surrogate: int | None = None
        self._inner_unwrapper: IncrementalAnswerUnwrapper | None = None

    @property
    def raw_text(self) -> str:
        return "".join(self._raw_parts)

    @property
    def answer_text(self) -> str:
        if self._inner_unwrapper is not None:
            return self._inner_unwrapper.answer_text
        return "".join(self._answer_parts)

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._raw_parts.append(chunk)
        if self._mode == "PASSTHROUGH":
            self._answer_parts.append(chunk)
            return chunk
        if self._mode == "DONE":
            return ""
        if self._mode == "DETECT":
            self._detect_buf += chunk
            return self._step_detect()
        return self._step_json(chunk)

    def finalize(self) -> str:
        out = ""
        if self._mode == "DETECT" and self._detect_buf:
            buf = self._detect_buf
            self._detect_buf = ""
            stripped = buf.lstrip()
            if stripped.startswith("```"):
                lines = stripped.splitlines()
                if lines and lines[0].strip().lower() in {"```", "```json"}:
                    stripped = "\n".join(lines[1:])
            if stripped.startswith("{"):
                self._enter_json_object()
                out += self._step_json(stripped[1:])
            else:
                self._mode = "PASSTHROUGH"
                self._answer_parts.append(buf)
                out += buf
        if self._pending_high_surrogate is not None:
            ch = chr(self._pending_high_surrogate)
            self._pending_high_surrogate = None
            out += self._emit_target_char(ch)
        if self._inner_unwrapper is not None:
            out += self._inner_unwrapper.finalize()
        return out

    def _enter_json_object(self) -> None:
        self._mode = "JSON"
        self._obj_depth = 1
        self._arr_depth = 0
        self._expecting_key = True
        self._after_key_colon = False
        self._current_key = None

    def _step_detect(self) -> str:
        s = self._detect_buf.lstrip()
        if not s:
            return ""
        if s[0] == "{":
            self._detect_buf = ""
            self._enter_json_object()
            return self._step_json(s[1:])
        if s[0] == "`":
            if len(s) < 3:
                return ""
            if not s.startswith("```"):
                raw = self._detect_buf
                self._detect_buf = ""
                self._mode = "PASSTHROUGH"
                self._answer_parts.append(raw)
                return raw
            nl_idx = s.find("\n")
            if nl_idx < 0:
                if len(s) > 16:
                    raw = self._detect_buf
                    self._detect_buf = ""
                    self._mode = "PASSTHROUGH"
                    self._answer_parts.append(raw)
                    return raw
                return ""
            fence_header = s[3:nl_idx].strip().lower()
            after_fence = s[nl_idx + 1 :].lstrip()
            if fence_header not in {"", "json"}:
                raw = self._detect_buf
                self._detect_buf = ""
                self._mode = "PASSTHROUGH"
                self._answer_parts.append(raw)
                return raw
            if not after_fence:
                return ""
            if after_fence[0] == "{":
                self._detect_buf = ""
                self._enter_json_object()
                return self._step_json(after_fence[1:])
            raw = self._detect_buf
            self._detect_buf = ""
            self._mode = "PASSTHROUGH"
            self._answer_parts.append(raw)
            return raw

        raw = self._detect_buf
        self._detect_buf = ""
        self._mode = "PASSTHROUGH"
        self._answer_parts.append(raw)
        return raw

    def _emit_target_char(self, text: str) -> str:
        if not text:
            return ""
        if self._in_string_kind == "OUTER_TEXT" and self._inner_unwrapper is not None:
            return self._inner_unwrapper.feed(text)
        self._answer_parts.append(text)
        return text

    def _decode_string_char(self, ch: str) -> tuple[str, bool]:
        if self._escape_buf is not None:
            self._escape_buf += ch
            esc = self._escape_buf
            if len(esc) == 1:
                if esc in _SIMPLE_ESCAPES:
                    self._escape_buf = None
                    decoded = _SIMPLE_ESCAPES[esc]
                    if self._pending_high_surrogate is not None:
                        prefix = chr(self._pending_high_surrogate)
                        self._pending_high_surrogate = None
                        return prefix + decoded, False
                    return decoded, False
                if esc == "u":
                    return "", False
                self._escape_buf = None
                if self._pending_high_surrogate is not None:
                    prefix = chr(self._pending_high_surrogate)
                    self._pending_high_surrogate = None
                    return prefix + esc, False
                return esc, False
            if esc[0] == "u":
                if len(esc) < 5:
                    return "", False
                hex_part = esc[1:5]
                self._escape_buf = None
                try:
                    code = int(hex_part, 16)
                except ValueError:
                    return "\\u" + hex_part, False
                if self._pending_high_surrogate is not None:
                    high = self._pending_high_surrogate
                    self._pending_high_surrogate = None
                    if 0xDC00 <= code <= 0xDFFF:
                        cp = 0x10000 + ((high - 0xD800) << 10) + (code - 0xDC00)
                        return chr(cp), False
                    if 0xD800 <= code <= 0xDBFF:
                        self._pending_high_surrogate = code
                        return chr(high), False
                    return chr(high) + chr(code), False
                if 0xD800 <= code <= 0xDBFF:
                    self._pending_high_surrogate = code
                    return "", False
                return chr(code), False
            self._escape_buf = None
            return esc, False

        if ch == "\\":
            self._escape_buf = ""
            return "", False
        if ch == '"':
            prefix = ""
            if self._pending_high_surrogate is not None:
                prefix = chr(self._pending_high_surrogate)
                self._pending_high_surrogate = None
            return prefix, True
        if self._pending_high_surrogate is not None:
            prefix = chr(self._pending_high_surrogate)
            self._pending_high_surrogate = None
            return prefix + ch, False
        return ch, False

    def _step_json(self, data: str) -> str:
        out_chunks: list[str] = []
        for ch in data:
            if self._mode == "DONE":
                break
            if self._in_string_kind is not None:
                decoded, closed = self._decode_string_char(ch)
                kind = self._in_string_kind
                if kind == "KEY":
                    if decoded:
                        self._key_buf.append(decoded)
                    if closed:
                        self._current_key = "".join(self._key_buf)
                        self._key_buf.clear()
                        self._in_string_kind = None
                        self._expecting_key = False
                        self._after_key_colon = False
                elif kind in {"ANSWER", "OUTER_TEXT"}:
                    if decoded:
                        emitted = self._emit_target_char(decoded)
                        if emitted:
                            out_chunks.append(emitted)
                    if closed:
                        if kind == "OUTER_TEXT" and self._inner_unwrapper is not None:
                            flushed = self._inner_unwrapper.finalize()
                            if flushed:
                                out_chunks.append(flushed)
                        self._in_string_kind = None
                        self._current_key = None
                        self._after_key_colon = False
                        if kind == "ANSWER":
                            self._mode = "DONE"
                else:
                    if closed:
                        self._in_string_kind = None
                        if self._obj_depth == 1 and self._arr_depth == 0:
                            self._current_key = None
                            self._after_key_colon = False
                continue

            if ch in " \t\r\n":
                continue

            if self._obj_depth == 1 and self._arr_depth == 0:
                if self._expecting_key:
                    if ch == '"':
                        self._key_buf.clear()
                        self._in_string_kind = "KEY"
                    elif ch == "}":
                        self._obj_depth = 0
                        self._mode = "DONE"
                    continue
                if not self._after_key_colon:
                    if ch == ":":
                        self._after_key_colon = True
                    elif ch == ",":
                        self._current_key = None
                        self._expecting_key = True
                    elif ch == "}":
                        self._obj_depth = 0
                        self._mode = "DONE"
                    continue
                if ch == '"':
                    if self._current_key == "answer":
                        self._in_string_kind = "ANSWER"
                    elif self._current_key == "text" and self._allow_outer_text and not self._answer_parts:
                        self._inner_unwrapper = IncrementalAnswerUnwrapper(
                            allow_outer_text_wrapper=False
                        )
                        self._in_string_kind = "OUTER_TEXT"
                    else:
                        self._in_string_kind = "SKIP"
                    continue
                if ch == "{":
                    self._obj_depth += 1
                    continue
                if ch == "[":
                    self._arr_depth += 1
                    continue
                if ch == ",":
                    self._current_key = None
                    self._after_key_colon = False
                    self._expecting_key = True
                    continue
                if ch == "}":
                    self._obj_depth = 0
                    self._mode = "DONE"
                    continue
            else:
                if ch == '"':
                    self._in_string_kind = "SKIP"
                elif ch == "{":
                    self._obj_depth += 1
                elif ch == "}":
                    self._obj_depth -= 1
                    if self._obj_depth == 1 and self._arr_depth == 0:
                        self._current_key = None
                        self._after_key_colon = False
                    elif self._obj_depth <= 0:
                        self._mode = "DONE"
                elif ch == "[":
                    self._arr_depth += 1
                elif ch == "]":
                    self._arr_depth = max(0, self._arr_depth - 1)
                    if self._obj_depth == 1 and self._arr_depth == 0:
                        self._current_key = None
                        self._after_key_colon = False
        return "".join(out_chunks)


class FastCancelTriggered(RuntimeError):
    pass


_TOOL_ITEM_KINDS = frozenset({
    "tool", "tool_call", "action", "command", "standards_resolve", "lint_check", "sandbox_verify",
})


def project_agent_run_event_to_stream(
    job,
    event: dict,
    accumulator: LiveTurnAccumulator,
    unwrapper: IncrementalAnswerUnwrapper,
    item_kinds_by_id: dict[str, str],
) -> None:
    thread_id = getattr(job, "thread_id", None)
    job_id = getattr(job, "id", None)
    turn_msg_id = accumulator.turn_message_id
    kind = event.get("type")
    meta_kw = {"run_id": job_id, "turn_message_id": turn_msg_id}

    if kind == "item.started":
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        item_id = str(item.get("id") or event.get("itemId") or "item_0")
        item_kind = str(item.get("kind") or "message")
        item_kinds_by_id[item_id] = item_kind
        title = str(item.get("title") or item.get("name") or "")
        if item_kind == "reasoning":
            label = title or "正在解析课程规范与规划教学方案..."
            accumulator.start_reasoning(item_id, label)
            if thread_id:
                publish_reasoning_start(thread_id, item_id, label, **meta_kw)
        elif item_kind in _TOOL_ITEM_KINDS:
            tool_name = str(item.get("tool") or item.get("name") or item_kind)
            risk = str(item.get("riskLevel") or "R0")
            accumulator.record_tool_start(item_id, tool_name, title or tool_name, meta={"riskLevel": risk})
            if thread_id:
                publish_tool_call(
                    thread_id,
                    {"callId": item_id, "tool": tool_name, "jobId": job_id, "title": title or tool_name, "riskLevel": risk, "requiresApproval": bool(item.get("requiresApproval")), "inputSummary": item.get("input") if isinstance(item.get("input"), dict) else {}},
                    **meta_kw,
                )
        elif item_kind in {"artifact", "canvas"} and thread_id:
            publish_canvas_open(thread_id, {"artifactId": item.get("artifactId") or item_id, "artifactType": item.get("artifactType") or "lesson-plan", "title": title or "共创产物", "viewMode": "edit"}, **meta_kw)
        return

    if kind in {"item.delta", "item.updated"}:
        patch = event.get("patch") if isinstance(event.get("patch"), dict) else {}
        item_obj = event.get("item") if isinstance(event.get("item"), dict) else {}
        item_id = str(event.get("itemId") or item_obj.get("id") or "item_0")
        item_kind = item_kinds_by_id.get(item_id) or str(patch.get("kind") or item_obj.get("kind") or "message")
        raw_delta = next((c for c in (event.get("delta"), event.get("text"), event.get("content"), patch.get("delta"), patch.get("content")) if isinstance(c, str)), "")
        if item_kind == "reasoning":
            summary_line = str(patch.get("title") or event.get("summaryLine") or "") or None
            accumulator.append_reasoning(item_id, raw_delta, summary_line=summary_line)
            if thread_id and (raw_delta or summary_line):
                publish_reasoning_delta(thread_id, item_id, raw_delta, summary_line=summary_line, **meta_kw)
        elif item_kind in _TOOL_ITEM_KINDS:
            if thread_id:
                publish_tool_progress(thread_id, {"callId": item_id, "jobId": job_id, "stage": str(patch.get("stage") or event.get("stage") or "running"), "progress": int(patch.get("progress") or event.get("progress") or 50), "message": raw_delta or str(patch.get("message") or "正在处理")}, **meta_kw)
        elif item_kind in {"artifact", "canvas"}:
            if thread_id and raw_delta:
                publish_canvas_patch(thread_id, {"artifactId": patch.get("artifactId") or item_id, "filePath": patch.get("filePath") or "", "mode": patch.get("mode") or "full_stream", "delta": raw_delta, "isFinalChunk": False}, **meta_kw)
        elif raw_delta:
            clean = unwrapper.feed(raw_delta)
            if clean:
                accumulator.append_markdown(clean)
                if thread_id:
                    publish_message_delta(thread_id, clean, **meta_kw)
        return

    if kind == "item.completed":
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        item_id = str(item.get("id") or event.get("itemId") or "item_0")
        item_kind = item_kinds_by_id.get(item_id) or str(item.get("kind") or "message")
        if item_kind == "reasoning":
            full_thinking = item.get("content") or item.get("output")
            if isinstance(full_thinking, str) and full_thinking and not accumulator.raw_thinking_text:
                accumulator.append_reasoning(item_id, full_thinking)
                if thread_id:
                    publish_reasoning_delta(thread_id, item_id, full_thinking, **meta_kw)
            duration_ms, step_count = accumulator.finish_reasoning(item_id)
            if thread_id:
                publish_reasoning_done(thread_id, item_id, duration_ms, step_count=step_count, **meta_kw)
        elif item_kind in _TOOL_ITEM_KINDS:
            status_val = str(item.get("status") or "SUCCEEDED").upper()
            summary_val = str(item.get("summary") or item.get("outputSummary") or "")
            accumulator.record_tool_finish(item_id, status=status_val, summary=summary_val)
            if thread_id:
                publish_tool_result(thread_id, {"callId": item_id, "jobId": job_id, "status": status_val, "outputSummary": summary_val}, **meta_kw)
        return

    if kind == "run.completed":
        tail = unwrapper.finalize()
        if tail:
            accumulator.append_markdown(tail)
            if thread_id:
                publish_message_delta(thread_id, tail, **meta_kw)


def consume_cancellable_http_text(
    response,
    *,
    job=None,
    unwrapper: IncrementalAnswerUnwrapper | None = None,
    emit_deltas: bool = True,
    chunk_size: int = 256,
    client=None,
) -> str:
    job_id = getattr(job, "id", None) if job is not None else None
    thread_id = getattr(job, "thread_id", None) if job is not None else None
    payload_dict = getattr(job, "payload", None) if job is not None else None
    turn_msg_id = int(payload_dict["assistantMessageId"]) if isinstance(payload_dict, dict) and payload_dict.get("assistantMessageId") else None
    accumulator = get_live_turn_accumulator(job_id, thread_id=thread_id, turn_message_id=turn_msg_id) if job_id else None
    unwrapper = unwrapper or IncrementalAnswerUnwrapper()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    raw_chunks: list[str] = []

    def _emit_clean(clean: str) -> None:
        if not clean:
            return
        if accumulator is not None:
            accumulator.append_markdown(clean)
        if emit_deltas and thread_id:
            publish_message_delta(thread_id, clean, run_id=job_id, turn_message_id=turn_msg_id, client=client)

    if job_id and is_fast_job_canceled(job_id, client=client):
        force_close_http_response(response)
        raise FastCancelTriggered("Task cancellation requested")

    with watch_fast_cancel(job_id, lambda: force_close_http_response(response), client=client) as cancel_triggered:
        try:
            for chunk in response.iter_content(chunk_size=chunk_size):
                if job_id and ((cancel_triggered is not None and cancel_triggered.is_set()) or is_fast_job_canceled(job_id, client=client)):
                    force_close_http_response(response)
                    raise FastCancelTriggered("Task cancellation requested")
                if not chunk:
                    continue
                text_piece = decoder.decode(chunk, final=False) if isinstance(chunk, (bytes, bytearray)) else str(chunk)
                if not text_piece:
                    continue
                raw_chunks.append(text_piece)
                _emit_clean(unwrapper.feed(text_piece))
            tail_piece = decoder.decode(b"", final=True)
            if tail_piece:
                raw_chunks.append(tail_piece)
                _emit_clean(unwrapper.feed(tail_piece))
            _emit_clean(unwrapper.finalize())
        except FastCancelTriggered:
            raise
        except Exception:
            if job_id and ((cancel_triggered is not None and cancel_triggered.is_set()) or is_fast_job_canceled(job_id, client=client)):
                force_close_http_response(response)
                raise FastCancelTriggered("Task cancellation requested") from None
            raise
    if job_id and is_fast_job_canceled(job_id, client=client):
        force_close_http_response(response)
        raise FastCancelTriggered("Task cancellation requested")
    return "".join(raw_chunks)

