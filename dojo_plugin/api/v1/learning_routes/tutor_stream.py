from __future__ import annotations

import datetime
import hashlib
import re
import time
import uuid

from flask import Response, abort, request, stream_with_context
from flask_restx import Resource

from CTFd.models import db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ....agent_runtime.jobs import cancel_job, enqueue_job, publish_pending_outbox
from ....agent_runtime.model_inputs import freeze_input
from ....agent_runtime.stream_bus import (
    CONTROL_CANCEL_EVENT,
    TERMINAL_SSE_EVENTS,
    current_stream_tail_cursor,
    format_event_id,
    format_sse_frame,
    format_sse_ping,
    parse_last_event_id,
    read_stream_entries_after_offset,
    request_fast_job_cancel,
    set_thread_session_sequence,
    utc_iso_now,
    xread_stream_entries,
)
from ....learning.ai_cache import check_ai_rate_limit
from ....learning.evidence import redact_text
from ....learning.tutor_illustrations import resolve_tutor_illustration
from ....learning.tutor_stream import (
    HINT_LADDER,
    STREAM_KIND_GUIDE,
    STREAM_KIND_TUTOR,
    clamp_hint_level,
    compute_adaptive_hint_level,
    guide_stream_thread_key,
    is_high_stakes_attempt,
    tutor_stream_thread_key,
)
from ....models import (
    LearningChallengeProfiles,
    LearningGuideMessages,
    LearningGuideThreads,
    LearningTutorMessages,
    TeachingJobs,
)
from ....product.preview_guard import is_preview_student_active
from ._namespace import learning_namespace
from .student_and_tutor import _current_tutor_attempt, _guide_thread_or_404

SSE_XREAD_BLOCK_MS = 5000
SSE_PING_INTERVAL_SECONDS = 15.0
SSE_LEASE_DURATION_SECONDS = 150.0
SSE_CANCEL_GRACE_SECONDS = 0.25
ACTIVE_JOB_STATUSES = ("QUEUED", "RUNNING", "CANCEL_REQUESTED")
_IMAGE_INJECTION_RE = re.compile(r"data\s*:\s*image/|[A-Za-z0-9+/]{256,}", re.IGNORECASE)
_LAB_SCREENSHOT_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
_LAB_FLAG_PATTERNS = (
    re.compile(r"pwn\.college\{[^}\r\n]{1,}\}", re.IGNORECASE),
    re.compile(r"\b(?:flag|ctf)\{[^}\r\n]{2,}\}", re.IGNORECASE),
)
LAB_CONTEXT_MAX_SCREENSHOT_BYTES = 250 * 1024
LAB_CONTEXT_MAX_TERMINAL_LINES = 50
LAB_CONTEXT_MAX_TERMINAL_CHARS = 4000
LAB_CONTEXT_MAX_CHECK_CHARS = 1500


def _resolve_tutor_hint_level(requested, attempt, *, profile=None, high_stakes: bool = False, has_diagnostic: bool = False) -> int:
    is_auto = requested is None or (isinstance(requested, str) and requested.strip().lower() in {"", "auto"})
    if not is_auto:
        return clamp_hint_level(requested, high_stakes=high_stakes)
    adaptive_fn = globals().get("compute_adaptive_hint_level")
    if callable(adaptive_fn):
        return adaptive_fn(attempt, profile=profile, has_diagnostic=has_diagnostic, high_stakes=high_stakes)
    prior_turns = 0
    attempt_id = getattr(attempt, "id", None)
    if attempt_id is not None and hasattr(LearningTutorMessages, "query"):
        try:
            prior_turns = int(LearningTutorMessages.query.filter_by(attempt_id=attempt_id, role="user").count() or 0)
        except Exception:
            prior_turns = 0
    level = 3 if prior_turns >= 5 else 2 if prior_turns >= 3 else 1 if prior_turns >= 1 else 0
    if has_diagnostic and level < 1:
        level = 1
    return clamp_hint_level(level, high_stakes=high_stakes)


def _strip_flag_literals(value: str) -> str:
    cleaned = str(value or "")
    for pattern in _LAB_FLAG_PATTERNS:
        cleaned = pattern.sub("[REDACTED_FLAG]", cleaned)
    return cleaned


def _sanitize_lab_context(raw_context, *, high_stakes: bool) -> dict | None:
    if raw_context is None:
        return None
    if not isinstance(raw_context, dict):
        raise ValueError("labContext 必须是 JSON 对象")
    sanitized: dict = {}

    raw_tab = raw_context.get("activeRuntimeTab")
    if isinstance(raw_tab, str) and raw_tab.strip():
        sanitized["activeRuntimeTab"] = raw_tab.strip()[:32]

    raw_stage = raw_context.get("currentStageId")
    if isinstance(raw_stage, str) and raw_stage.strip():
        sanitized["currentStageId"] = raw_stage.strip()[:64]

    if "simulationTurn" in raw_context and raw_context["simulationTurn"] is not None:
        try:
            turn_val = int(raw_context["simulationTurn"])
        except (TypeError, ValueError) as exc:
            raise ValueError("labContext.simulationTurn 必须是整数") from exc
        if turn_val < 0:
            raise ValueError("labContext.simulationTurn 不能为负数")
        sanitized["simulationTurn"] = turn_val

    raw_tail = raw_context.get("terminalTail")
    if isinstance(raw_tail, str) and raw_tail.strip():
        lines = raw_tail.splitlines()[-LAB_CONTEXT_MAX_TERMINAL_LINES:]
        stripped = _strip_flag_literals("\n".join(lines))
        sanitized["terminalTail"] = redact_text(stripped, limit=LAB_CONTEXT_MAX_TERMINAL_CHARS)

    raw_check = raw_context.get("failedCheckSummary")
    if isinstance(raw_check, str) and raw_check.strip():
        sanitized["failedCheckSummary"] = redact_text(
            _strip_flag_literals(raw_check.strip()),
            limit=LAB_CONTEXT_MAX_CHECK_CHARS,
        )

    raw_shot = raw_context.get("screenshotDataUrl")
    if raw_shot:
        if not isinstance(raw_shot, str):
            raise ValueError("screenshotDataUrl 格式无效")
        if high_stakes:
            sanitized["visualBlocked"] = True
            sanitized["visualBlockReason"] = "HIGH_STAKES_EXAM_POLICY"
        else:
            match = _LAB_SCREENSHOT_RE.match(raw_shot.strip())
            if not match:
                raise ValueError("仅支持 png/jpeg/webp Base64 DataURL 截屏")
            import base64 as _base64

            b64_body = re.sub(r"\s+", "", match.group(1))
            if len(b64_body) > int(LAB_CONTEXT_MAX_SCREENSHOT_BYTES * 1.4) + 64:
                raise ValueError("实验现场截屏超过 250 KB 上限")
            try:
                decoded = _base64.b64decode(b64_body, validate=True)
            except Exception as exc:
                raise ValueError("截屏 Base64 编码无效") from exc
            if len(decoded) > LAB_CONTEXT_MAX_SCREENSHOT_BYTES:
                raise ValueError("实验现场截屏超过 250 KB 上限")
            sanitized["screenshotDataUrl"] = raw_shot.strip()
            sanitized["screenshotBytes"] = len(decoded)
            sanitized["visualBlocked"] = False

    return sanitized or None


def _sse_headers() -> dict[str, str]:
    return {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }


def _tail_student_sse(
    *,
    stream_thread_id: str,
    run_id: str | None,
    turn_message_id: int | None,
    initial_session_seq: int,
    initial_redis_cursor: str,
    initial_offset: int,
    pre_frames: list[str],
    should_tail: bool,
    redis_client=None,
    block_ms: int | None = None,
    ping_interval: float | None = None,
    lease_duration: float | None = None,
):
    effective_block_ms = SSE_XREAD_BLOCK_MS if block_ms is None else int(block_ms)
    effective_ping = SSE_PING_INTERVAL_SECONDS if ping_interval is None else float(ping_interval)
    effective_lease = SSE_LEASE_DURATION_SECONDS if lease_duration is None else float(lease_duration)

    for frame in pre_frames:
        yield frame
    if not should_tail:
        return

    started_at = time.monotonic()
    last_emit_at = started_at
    cursor = initial_redis_cursor or "0-0"
    last_seq = max(0, int(initial_session_seq))
    last_offset = max(0, int(initial_offset))
    cancel_seen_at: float | None = None

    while True:
        now = time.monotonic()
        elapsed = now - started_at
        if elapsed >= effective_lease:
            resume_id = format_event_id(last_seq, last_offset)
            yield format_sse_frame(
                "stream.reconnect",
                {
                    "v": 1,
                    "threadId": stream_thread_id,
                    "runId": run_id,
                    "turnMessageId": turn_message_id,
                    "ts": utc_iso_now(),
                    "resumeEventId": resume_id,
                    "reason": "LEASE_ROLLOVER",
                },
                event_id=resume_id,
            )
            return

        wait_ms = min(effective_block_ms, max(1, int((effective_lease - elapsed) * 1000)))
        if cancel_seen_at is not None:
            remaining_grace_ms = int((SSE_CANCEL_GRACE_SECONDS - (now - cancel_seen_at)) * 1000)
            if remaining_grace_ms <= 0:
                abort_id = format_event_id(last_seq, last_offset)
                yield format_sse_frame(
                    "stream.aborted",
                    {
                        "v": 1,
                        "threadId": stream_thread_id,
                        "runId": run_id,
                        "turnMessageId": turn_message_id,
                        "ts": utc_iso_now(),
                        "reason": "USER_STOP",
                        "persistedChars": 0,
                        "partialRevisionSaved": False,
                    },
                    event_id=abort_id,
                )
                return
            wait_ms = min(wait_ms, max(10, remaining_grace_ms))

        entries, cursor = xread_stream_entries(
            stream_thread_id,
            cursor,
            block_ms=wait_ms,
            client=redis_client,
        )
        if not entries:
            if time.monotonic() - last_emit_at >= effective_ping:
                yield format_sse_ping()
                last_emit_at = time.monotonic()
            continue

        for entry in entries:
            ev_type = entry["event"]
            if ev_type == CONTROL_CANCEL_EVENT:
                if run_id is None or not entry["runId"] or entry["runId"] == run_id:
                    cancel_seen_at = cancel_seen_at or time.monotonic()
                continue
            if run_id and entry["runId"] and entry["runId"] != run_id:
                continue
            if entry["offset"] > 0 and entry["offset"] <= last_offset:
                continue
            last_seq = max(last_seq, entry["sessionSeq"])
            last_offset = max(last_offset, entry["offset"])
            yield format_sse_frame(ev_type, entry["envelope"], event_id=format_event_id(last_seq, last_offset))
            last_emit_at = time.monotonic()
            if ev_type in TERMINAL_SSE_EVENTS:
                return


def _preview_sse_response(stream_thread_id: str, question: str) -> Response:
    content = f"（镜像预览模式）已收到问题“{redact_text(question, limit=120)}”。真实学生对话记录未写入数据库。"
    frames = [
        format_sse_frame("session.meta", {"v": 1, "threadId": stream_thread_id, "previewMode": True, "ts": utc_iso_now()}, event_id="1:0"),
        format_sse_frame("message.delta", {"v": 1, "threadId": stream_thread_id, "delta": content, "ts": utc_iso_now()}, event_id="1:1"),
        format_sse_frame("message.done", {"v": 1, "threadId": stream_thread_id, "status": "COMPLETED", "previewMode": True, "finalContentSha256": hashlib.sha256(content.encode("utf-8")).hexdigest(), "ts": utc_iso_now()}, event_id="1:2"),
    ]
    return Response(iter(frames), status=200, headers=_sse_headers())


def _find_active_student_jobs(user_id: int, kind: str, stream_thread_id: str, job_id: str | None = None):
    query = TeachingJobs.query.filter(
        TeachingJobs.owner_id == user_id,
        TeachingJobs.kind == kind,
        TeachingJobs.thread_id.is_(None),
        TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
    )
    if job_id:
        query = query.filter(TeachingJobs.id == job_id)
    rows = query.order_by(TeachingJobs.created.desc()).limit(20).all()
    return [row for row in rows if (row.payload or {}).get("streamThreadId") == stream_thread_id]


@learning_namespace.route("/tutor/turns/stream")
class LearningTutorTurnsStream(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict) or not isinstance(data.get("question"), str):
            return {"success": False, "error": "请输入本轮的教学问题"}, 400
        question = data["question"].strip()
        if not question:
            return {"success": False, "error": "问题不能为空"}, 400
        if _IMAGE_INJECTION_RE.search(question):
            return {"success": False, "error": "请从当前课堂的插图列表选择图片"}, 400

        attempt = _current_tutor_attempt(user)
        if attempt is None or ("attemptId" in data and str(data["attemptId"]) != str(attempt.id)):
            return {"success": False, "error": "当前题目会话已变化，请重新打开学习助手"}, 409

        stream_key = tutor_stream_thread_key(attempt.id)
        if is_preview_student_active():
            db.session.rollback()
            return _preview_sse_response(stream_key, question)

        allowed, limit_error = check_ai_rate_limit("tutor", user.id)
        if not allowed:
            return {"success": False, "error": limit_error}, 429

        image = None
        if data.get("teachingImage"):
            try:
                image = resolve_tutor_illustration(user, attempt, data["teachingImage"])
            except PermissionError as exc:
                return {"success": False, "error": str(exc)}, 403
            except ValueError as exc:
                return {"success": False, "error": str(exc)}, 400

        quote_anchor = redact_text(str(data.get("quoteAnchor") or "").strip(), limit=500)
        profile = LearningChallengeProfiles.query.get(attempt.challenge_id)
        high_stakes = is_high_stakes_attempt(attempt, profile) or bool(data.get("isHighStakesExam"))

        try:
            lab_context = _sanitize_lab_context(data.get("labContext"), high_stakes=high_stakes)
        except ValueError as exc:
            return {"success": False, "error": str(exc)}, 400

        has_diagnostic = bool(
            data.get("diagnosticContext")
            or (lab_context and lab_context.get("failedCheckSummary"))
        )
        hint_level = _resolve_tutor_hint_level(
            data.get("hintLevel"),
            attempt,
            profile=profile,
            high_stakes=high_stakes,
            has_diagnostic=has_diagnostic,
        )

        user_meta = {}
        if quote_anchor:
            user_meta["quoteAnchor"] = quote_anchor
        if lab_context:
            user_meta["labContextMeta"] = {
                "hasScreenshot": bool(lab_context.get("screenshotDataUrl")),
                "visualBlocked": bool(lab_context.get("visualBlocked")),
                "simulationTurn": lab_context.get("simulationTurn"),
                "activeRuntimeTab": lab_context.get("activeRuntimeTab"),
                "currentStageId": lab_context.get("currentStageId"),
            }

        user_msg = LearningTutorMessages(
            attempt_id=attempt.id,
            user_id=user.id,
            role="user",
            guidance_level=hint_level,
            content=question,
            metadata_json=user_meta,
        )
        assistant_msg = LearningTutorMessages(
            attempt_id=attempt.id,
            user_id=user.id,
            role="assistant",
            guidance_level=hint_level,
            content="",
            metadata_json={"pending": True, "streamStatus": "QUEUED", "hintLevel": HINT_LADDER[hint_level]["code"]},
        )
        db.session.add_all([user_msg, assistant_msg])
        db.session.flush()

        idem = str(request.headers.get("Idempotency-Key") or data.get("idempotencyKey") or uuid.uuid4().hex)
        job_payload = {
            "streamThreadId": stream_key,
            "attemptId": attempt.id,
            "question": question,
            "hintLevel": hint_level,
            "quoteAnchor": quote_anchor,
            "teachingImage": image,
            "labContext": lab_context,
            "diagnosticContext": data.get("diagnosticContext") if isinstance(data.get("diagnosticContext"), dict) else None,
            "userMessageId": user_msg.id,
            "assistantMessageId": assistant_msg.id,
        }
        # thread_id MUST be None because teaching_jobs.thread_id FKs teaching_agent_threads.
        job, _ = enqueue_job(
            owner_id=user.id,
            kind=STREAM_KIND_TUTOR,
            idempotency_key=f"stu-tutor:{user.id}:{idem}",
            payload=job_payload,
            dojo_id=attempt.dojo_id,
            module_index=attempt.module_index,
            thread_id=None,
            priority=90,
            publish=False,
            commit=False,
        )
        freeze_input(job)
        assistant_msg.metadata_json = {**(assistant_msg.metadata_json or {}), "jobId": job.id}
        job_id_val = job.id
        asst_msg_id = assistant_msg.id
        user_msg_id = user_msg.id
        session_seq = int(asst_msg_id or 1)
        db.session.commit()

        set_thread_session_sequence(stream_key, session_seq)
        tail_cursor, current_offset = current_stream_tail_cursor(stream_key)
        publish_pending_outbox(job_id=job_id_val)
        db.session.remove()

        meta_frame = format_sse_frame(
            "session.meta",
            {
                "v": 1,
                "threadId": stream_key,
                "runId": job_id_val,
                "turnMessageId": asst_msg_id,
                "userMessageId": user_msg_id,
                "hintLevel": HINT_LADDER[hint_level]["code"],
                "highStakes": high_stakes,
                "visualBlocked": bool(lab_context and lab_context.get("visualBlocked")),
                "ts": utc_iso_now(),
            },
            event_id=format_event_id(session_seq, current_offset),
        )
        return Response(
            stream_with_context(
                _tail_student_sse(
                    stream_thread_id=stream_key,
                    run_id=job_id_val,
                    turn_message_id=asst_msg_id,
                    initial_session_seq=session_seq,
                    initial_redis_cursor=tail_cursor,
                    initial_offset=current_offset,
                    pre_frames=[meta_frame],
                    should_tail=True,
                )
            ),
            status=200,
            headers=_sse_headers(),
        )


@learning_namespace.route("/tutor/stream")
class LearningTutorEventStream(Resource):
    @authed_only
    def get(self):
        user = get_current_user()
        requested_attempt_id = str(request.args.get("attemptId") or "").strip()
        attempt = _current_tutor_attempt(user)
        if attempt is None or (requested_attempt_id and requested_attempt_id != str(attempt.id)):
            return {"success": False, "error": "当前题目会话不存在"}, 404
        raw_last_id = request.headers.get("Last-Event-ID") or request.args.get("lastEventId")
        try:
            after_seq, after_offset = parse_last_event_id(raw_last_id)
        except ValueError:
            return {"success": False, "error": "Invalid Last-Event-ID"}, 400

        stream_key = tutor_stream_thread_key(attempt.id)
        active = _find_active_student_jobs(user.id, STREAM_KIND_TUTOR, stream_key)
        active_job = active[0] if active else None
        run_id = active_job.id if active_job else None
        msg_id = (active_job.payload or {}).get("assistantMessageId") if active_job else None
        db.session.commit()
        db.session.remove()

        replayed, tail_cursor = read_stream_entries_after_offset(stream_key, after_offset, run_id=run_id)
        pre_frames = []
        last_offset = after_offset
        max_seq = after_seq
        saw_terminal = False
        for entry in replayed:
            last_offset = max(last_offset, entry["offset"])
            max_seq = max(max_seq, entry["sessionSeq"])
            pre_frames.append(format_sse_frame(entry["event"], entry["envelope"], event_id=format_event_id(max_seq, entry["offset"])))
            if entry["event"] in TERMINAL_SSE_EVENTS:
                saw_terminal = True

        return Response(
            stream_with_context(
                _tail_student_sse(
                    stream_thread_id=stream_key,
                    run_id=run_id,
                    turn_message_id=msg_id,
                    initial_session_seq=max_seq,
                    initial_redis_cursor=tail_cursor,
                    initial_offset=last_offset,
                    pre_frames=pre_frames,
                    should_tail=bool(run_id is not None and not saw_terminal),
                )
            ),
            status=200,
            headers=_sse_headers(),
        )


@learning_namespace.route("/tutor/stop")
class LearningTutorStop(Resource):
    @authed_only
    def post(self):
        user = get_current_user()
        data = request.get_json(silent=True) or {}
        attempt = _current_tutor_attempt(user)
        attempt_id = str(data.get("attemptId") or (attempt.id if attempt else "")).strip()
        if not attempt_id:
            return {"success": False, "error": "缺少题目会话标识"}, 400
        stream_key = tutor_stream_thread_key(attempt_id)
        requested_job_id = str(data.get("jobId") or data.get("runId") or "").strip() or None
        jobs = _find_active_student_jobs(user.id, STREAM_KIND_TUTOR, stream_key, job_id=requested_job_id)

        stopped_ids = []
        signals = []
        for job in jobs:
            canceled = cancel_job(job, user.id)
            stopped_ids.append(canceled.id)
            msg_id = (canceled.payload or {}).get("assistantMessageId")
            emit_now = str(canceled.status or "").upper() == "CANCELED"
            signals.append((canceled.id, msg_id, emit_now))
        db.session.commit()
        db.session.remove()

        for job_id_val, msg_id, emit_now in signals:
            request_fast_job_cancel(job_id_val, stream_key, turn_message_id=msg_id, emit_aborted=emit_now)
        return {"success": True, "streamThreadId": stream_key, "stoppedJobIds": stopped_ids, "status": "ABORTED"}


@learning_namespace.route("/guide/threads/<string:thread_id>/turns/stream")
class LearningGuideTurnsStream(Resource):
    @authed_only
    def post(self, thread_id):
        user = get_current_user()
        thread = _guide_thread_or_404(thread_id, user)
        data = request.get_json(silent=True) or {}
        question = str(data.get("question") or data.get("content") or "").strip()
        if not question:
            return {"success": False, "error": "问题不能为空"}, 400

        stream_key = guide_stream_thread_key(thread.id)
        if is_preview_student_active():
            db.session.rollback()
            return _preview_sse_response(stream_key, question)

        allowed, limit_error = check_ai_rate_limit("guide", user.id)
        if not allowed:
            return {"success": False, "error": limit_error}, 429

        user_msg = LearningGuideMessages(thread_id=thread.id, user_id=user.id, role="user", content=question, metadata_json={})
        assistant_msg = LearningGuideMessages(
            thread_id=thread.id,
            user_id=user.id,
            role="assistant",
            content="",
            metadata_json={"pending": True, "streamStatus": "QUEUED"},
        )
        db.session.add_all([user_msg, assistant_msg])
        db.session.flush()

        idem = str(request.headers.get("Idempotency-Key") or data.get("idempotencyKey") or uuid.uuid4().hex)
        job_payload = {
            "streamThreadId": stream_key,
            "guideThreadId": thread.id,
            "question": question,
            "userMessageId": user_msg.id,
            "assistantMessageId": assistant_msg.id,
        }
        job, _ = enqueue_job(
            owner_id=user.id,
            kind=STREAM_KIND_GUIDE,
            idempotency_key=f"stu-guide:{user.id}:{idem}",
            payload=job_payload,
            thread_id=None,
            priority=90,
            publish=False,
            commit=False,
        )
        freeze_input(job)
        assistant_msg.metadata_json = {**(assistant_msg.metadata_json or {}), "jobId": job.id}
        thread.updated = datetime.datetime.utcnow()
        job_id_val = job.id
        asst_msg_id = assistant_msg.id
        user_msg_id = user_msg.id
        session_seq = int(asst_msg_id or 1)
        db.session.commit()

        set_thread_session_sequence(stream_key, session_seq)
        tail_cursor, current_offset = current_stream_tail_cursor(stream_key)
        publish_pending_outbox(job_id=job_id_val)
        db.session.remove()

        meta_frame = format_sse_frame(
            "session.meta",
            {
                "v": 1,
                "threadId": stream_key,
                "guideThreadId": thread_id,
                "runId": job_id_val,
                "turnMessageId": asst_msg_id,
                "userMessageId": user_msg_id,
                "ts": utc_iso_now(),
            },
            event_id=format_event_id(session_seq, current_offset),
        )
        return Response(
            stream_with_context(
                _tail_student_sse(
                    stream_thread_id=stream_key,
                    run_id=job_id_val,
                    turn_message_id=asst_msg_id,
                    initial_session_seq=session_seq,
                    initial_redis_cursor=tail_cursor,
                    initial_offset=current_offset,
                    pre_frames=[meta_frame],
                    should_tail=True,
                )
            ),
            status=200,
            headers=_sse_headers(),
        )


@learning_namespace.route("/guide/threads/<string:thread_id>/stream")
class LearningGuideEventStream(Resource):
    @authed_only
    def get(self, thread_id):
        user = get_current_user()
        thread = _guide_thread_or_404(thread_id, user)
        raw_last_id = request.headers.get("Last-Event-ID") or request.args.get("lastEventId")
        try:
            after_seq, after_offset = parse_last_event_id(raw_last_id)
        except ValueError:
            return {"success": False, "error": "Invalid Last-Event-ID"}, 400

        stream_key = guide_stream_thread_key(thread.id)
        active = _find_active_student_jobs(user.id, STREAM_KIND_GUIDE, stream_key)
        active_job = active[0] if active else None
        run_id = active_job.id if active_job else None
        msg_id = (active_job.payload or {}).get("assistantMessageId") if active_job else None
        db.session.commit()
        db.session.remove()

        replayed, tail_cursor = read_stream_entries_after_offset(stream_key, after_offset, run_id=run_id)
        pre_frames = []
        last_offset = after_offset
        max_seq = after_seq
        saw_terminal = False
        for entry in replayed:
            last_offset = max(last_offset, entry["offset"])
            max_seq = max(max_seq, entry["sessionSeq"])
            pre_frames.append(format_sse_frame(entry["event"], entry["envelope"], event_id=format_event_id(max_seq, entry["offset"])))
            if entry["event"] in TERMINAL_SSE_EVENTS:
                saw_terminal = True

        return Response(
            stream_with_context(
                _tail_student_sse(
                    stream_thread_id=stream_key,
                    run_id=run_id,
                    turn_message_id=msg_id,
                    initial_session_seq=max_seq,
                    initial_redis_cursor=tail_cursor,
                    initial_offset=last_offset,
                    pre_frames=pre_frames,
                    should_tail=bool(run_id is not None and not saw_terminal),
                )
            ),
            status=200,
            headers=_sse_headers(),
        )


@learning_namespace.route("/guide/threads/<string:thread_id>/stop")
class LearningGuideStop(Resource):
    @authed_only
    def post(self, thread_id):
        user = get_current_user()
        thread = _guide_thread_or_404(thread_id, user)
        data = request.get_json(silent=True) or {}
        stream_key = guide_stream_thread_key(thread.id)
        requested_job_id = str(data.get("jobId") or data.get("runId") or "").strip() or None
        jobs = _find_active_student_jobs(user.id, STREAM_KIND_GUIDE, stream_key, job_id=requested_job_id)

        stopped_ids = []
        signals = []
        for job in jobs:
            canceled = cancel_job(job, user.id)
            stopped_ids.append(canceled.id)
            msg_id = (canceled.payload or {}).get("assistantMessageId")
            emit_now = str(canceled.status or "").upper() == "CANCELED"
            signals.append((canceled.id, msg_id, emit_now))
        db.session.commit()
        db.session.remove()

        for job_id_val, msg_id, emit_now in signals:
            request_fast_job_cancel(job_id_val, stream_key, turn_message_id=msg_id, emit_aborted=emit_now)
        return {"success": True, "streamThreadId": stream_key, "stoppedJobIds": stopped_ids, "status": "ABORTED"}
