from __future__ import annotations

import datetime
import hashlib
import hmac
import logging
import time

from flask import Response, request, session as flask_session, stream_with_context
from flask_restx import Resource
from sqlalchemy import func

from CTFd.models import db
from CTFd.utils.decorators import authed_only

from .... import config
from ....agent_runtime.conversation import HARNESS_VERSION, submission_fingerprint
from ....agent_runtime.jobs import (
    _agent_message_for_job,
    cancel_job,
    enqueue_job,
    publish_pending_outbox,
)
from ....agent_runtime.model_inputs import freeze_input
from ....agent_runtime.scope import ScopeError, build_scope
from ....agent_runtime.session_events import (
    project_session_events,
    session_history_replayable,
)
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
from ....agent_runtime import course_policy, grading_turn, teacher_dsh_chat, teaching_workshop
from ....agent_runtime.workbench import execution_mode
from ....learning.evidence import scrub_payload
from ....models import (
    TeachingAgentMessages,
    TeachingAgentSessionEvents,
    TeachingAgentThreads,
    TeachingCourseProjects,
    TeachingJobs,
)
from ._namespace import (
    DEFAULT_THREAD_TITLES,
    MAX_MESSAGE_CHARS,
    _body,
    _error,
    _ok,
)
from .helpers_context import _thread_for_owner, _thread_title_from_message
from .helpers_core import _current_user, _require_teacher, _supplied_idempotency


logger = logging.getLogger(__name__)

SSE_XREAD_BLOCK_MS = 5000
SSE_PING_INTERVAL_SECONDS = 15.0
SSE_LEASE_DURATION_SECONDS = 150.0
SSE_CANCEL_GRACE_SECONDS = 0.25
ACTIVE_JOB_STATUSES = ("QUEUED", "RUNNING", "CANCEL_REQUESTED")


def _sse_headers() -> dict[str, str]:
    return {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }


def _verify_csrf_token() -> bool:
    expected = flask_session.get("nonce")
    if not expected:
        return True
    supplied = request.headers.get("CSRF-Token") or request.headers.get("X-CSRF-Token") or ""
    if not supplied:
        body = _body()
        supplied = str(body.get("nonce") or "")
    return bool(supplied and hmac.compare_digest(str(expected), str(supplied)))


def _next_branch_index(thread_id: str, parent_message_id: int | None) -> tuple[int, int]:
    query = db.session.query(
        func.count(TeachingAgentMessages.id),
        func.max(TeachingAgentMessages.branch_index),
    ).filter(TeachingAgentMessages.thread_id == thread_id)
    if parent_message_id is None:
        query = query.filter(TeachingAgentMessages.parent_message_id.is_(None))
    else:
        query = query.filter(TeachingAgentMessages.parent_message_id == parent_message_id)
    count_val, max_val = query.one()
    existing_count = int(count_val or 0)
    next_idx = 0 if existing_count == 0 else max(existing_count, int(max_val or 0) + 1)
    return next_idx, existing_count + 1


def _resolve_session_sequence(thread_id: str) -> int:
    if session_history_replayable(thread_id):
        projected = project_session_events(thread_id, limit=500)
        if projected is not None:
            return int(projected.get("lastSequence") or 0)
    latest = (
        db.session.query(func.max(TeachingAgentSessionEvents.sequence))
        .filter_by(thread_id=thread_id)
        .scalar()
    )
    return int(latest or 0)


def _normalize_context_pills(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    pills = []
    for item in raw[:32]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        pill_id = str(item.get("id") or "").strip()
        if not kind or not pill_id:
            continue
        pills.append(scrub_payload(item))
    return pills


def _recent_thread_messages_for_intent(thread_id: str, *, before_message_id: int | None = None, limit: int = 8) -> list[dict]:
    try:
        query = TeachingAgentMessages.query.filter_by(thread_id=thread_id)
        if before_message_id is not None:
            query = query.filter(TeachingAgentMessages.id < before_message_id)
        rows = (
            query.filter(TeachingAgentMessages.role.in_(("user", "assistant")))
            .order_by(TeachingAgentMessages.id.desc())
            .limit(limit)
            .all()
        )
        rows.reverse()
        return [
            {"role": row.role, "content": str(row.content or "")}
            for row in rows
            if str(row.content or "").strip()
        ]
    except Exception:
        return []


def _build_turn_job_payload(thread, user_msg, assistant_msg, body: dict, context_pills: list[dict]) -> dict:
    source_refs = body.get("sourceRefs") if isinstance(body.get("sourceRefs"), list) else []
    artifact_type = body.get("artifactType") or "auto"
    skill = str(body.get("skill") or "").strip() or None
    raw_skills = body.get("skills") if isinstance(body.get("skills"), list) else []
    skills = [scrub_payload(item) for item in raw_skills[:16]]
    learning_pattern = str(body.get("learningPattern") or "").strip() or None
    material_question = bool(body.get("materialQuestion"))
    candidate_mode = str(body.get("candidateMode") or "").strip() or None
    candidate_count = body.get("candidateCount")
    regenerate_strategy = str(body.get("regenerateStrategy") or "").strip() or None
    canvas_patch_request = (
        scrub_payload(body["canvasPatchRequest"])
        if isinstance(body.get("canvasPatchRequest"), dict)
        else None
    )
    question_reply = (
        scrub_payload(body["questionReply"])
        if isinstance(body.get("questionReply"), dict)
        else None
    )
    plan_source_message_id = body.get("planSourceMessageId")

    has_generative_intent = bool(
        str(artifact_type or "").strip().lower() not in {"", "auto"}
        or skill
        or skills
        or learning_pattern
        or canvas_patch_request is not None
        or plan_source_message_id is not None
        or candidate_mode
        or candidate_count is not None
    )
    if material_question or (
        source_refs and not body.get("executionMode") and not has_generative_intent
    ):
        mode = "ask"
    else:
        mode = execution_mode(body)

    payload = {
        "prompt": user_msg.content,
        "executionMode": mode,
        "phase": thread.phase,
        "userMessageId": user_msg.id,
        "assistantMessageId": assistant_msg.id,
        "parentMessageId": user_msg.parent_message_id,
        "branchIndex": user_msg.branch_index,
        "contextPills": context_pills,
        "sourceRefs": scrub_payload(source_refs),
        "constraints": scrub_payload(body.get("constraints") or {}) if isinstance(body.get("constraints"), dict) else {},
        "artifactType": artifact_type,
        "skill": skill,
        "baseArtifactRevision": body.get("baseArtifactRevision"),
        "allowDegraded": bool(body.get("allowDegraded")),
        "harnessVersion": HARNESS_VERSION,
        "submissionFingerprint": submission_fingerprint(body),
        "context": {
            "thread": scrub_payload(thread.context or {}),
            "questionReply": question_reply,
        },
    }
    if skills:
        payload["skills"] = skills
    if learning_pattern:
        payload["learningPattern"] = learning_pattern
    if material_question:
        payload["materialQuestion"] = True
    if candidate_mode:
        payload["candidateMode"] = candidate_mode
    if candidate_count is not None:
        payload["candidateCount"] = candidate_count
    if regenerate_strategy:
        payload["regenerateStrategy"] = regenerate_strategy
    if canvas_patch_request is not None:
        payload["canvasPatchRequest"] = canvas_patch_request
    if plan_source_message_id is not None:
        payload["planSourceMessageId"] = plan_source_message_id

    prior_messages = _recent_thread_messages_for_intent(
        thread.id,
        before_message_id=getattr(user_msg, "id", None),
    )
    demo_match = None
    if not material_question and canvas_patch_request is None:
        demo_match = course_policy.detect_interactive_demo_request(
            user_msg.content,
            artifact_type=artifact_type,
            skill=skill,
            skills=skills,
            learning_pattern=learning_pattern,
            execution_mode=body.get("executionMode"),
            prior_messages=prior_messages,
        )

    if demo_match is not None:
        demo_spec = teaching_workshop.admit_interactive_demo(
            demo_match["prompt"],
            artifact_type=demo_match["artifactType"],
            plan_text=demo_match.get("planText"),
            original_prompt=demo_match.get("originalPrompt"),
            from_confirmation=bool(demo_match.get("fromConfirmation")),
            dojo_id=thread.dojo_id,
            module_index=thread.module_index,
        )
        payload["executionMode"] = "execute"
        payload["artifactType"] = demo_spec["artifactType"]
        payload["title"] = demo_spec["title"]
        payload["allowDegraded"] = False
        payload[teaching_workshop.DEMO_PIN] = demo_spec
        return payload

    # Rich v4 turns (materials, skills, learning patterns, clarifications, or canvas patches)
    # must stay on the upstream orchestration path instead of the plain DSH text pin.
    has_rich_turn_features = bool(
        source_refs
        or has_generative_intent
        or question_reply is not None
        or material_question
        or regenerate_strategy
    )
    if teacher_dsh_chat.enabled() and not has_rich_turn_features:
        try:
            admitted = teacher_dsh_chat.admit(thread, body, mode)
        except ValueError:
            admitted = None
        if admitted:
            payload[teacher_dsh_chat.PIN] = admitted["model"]
            payload["executionMode"] = "execute" if admitted["formats"] else "ask"
            if admitted["formats"]:
                payload["chatBackend"] = "upstream"
                payload[teacher_dsh_chat.DOCUMENT_FORMATS] = admitted["formats"]
        else:
            payload["chatBackend"] = "upstream"
    else:
        payload["chatBackend"] = "upstream"
    return payload


def _serialize_session_boundary_event(row) -> dict | None:
    payload = row.payload if isinstance(row.payload, dict) else {}
    seq = int(row.sequence)
    ev_type = str(row.event_type or "")
    if ev_type in {"message.created", "message.updated"}:
        status = str(payload.get("status") or "COMPLETED").upper()
        msg_id = payload.get("messageId")
        role = payload.get("role")
        if role != "assistant":
            return None
        content = str(payload.get("content") or "")
        if status == "ABORTED":
            return {
                "event": "stream.aborted",
                "eventId": format_event_id(seq, 0),
                "envelope": {
                    "v": 1,
                    "threadId": row.thread_id,
                    "runId": (payload.get("metadata") or {}).get("jobId"),
                    "turnMessageId": msg_id,
                    "ts": utc_iso_now(),
                    "reason": "USER_STOP",
                    "persistedChars": len(content),
                    "partialRevisionSaved": False,
                },
            }
        if status == "COMPLETED" and (payload.get("metadata") or {}).get("pending") is False:
            return {
                "event": "message.done",
                "eventId": format_event_id(seq, 0),
                "envelope": {
                    "v": 1,
                    "threadId": row.thread_id,
                    "runId": (payload.get("metadata") or {}).get("jobId"),
                    "turnMessageId": msg_id,
                    "ts": utc_iso_now(),
                    "status": "COMPLETED",
                    "finalContentSha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                    "activeLeafMessageId": msg_id,
                    "content": content,
                    "artifactBindings": [],
                },
            }
    return None


def _tail_live_sse_stream(
    *,
    thread_id: str,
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
                    "threadId": thread_id,
                    "runId": run_id,
                    "turnMessageId": turn_message_id,
                    "ts": utc_iso_now(),
                    "resumeEventId": resume_id,
                    "reason": "LEASE_ROLLOVER",
                },
                event_id=resume_id,
            )
            return

        remaining_lease_ms = max(1, int((effective_lease - elapsed) * 1000))
        wait_ms = min(effective_block_ms, remaining_lease_ms)
        if cancel_seen_at is not None:
            remaining_grace_ms = int((SSE_CANCEL_GRACE_SECONDS - (now - cancel_seen_at)) * 1000)
            if remaining_grace_ms <= 0:
                abort_id = format_event_id(last_seq, last_offset)
                yield format_sse_frame(
                    "stream.aborted",
                    {
                        "v": 1,
                        "threadId": thread_id,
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
            thread_id,
            cursor,
            block_ms=wait_ms,
            client=redis_client,
        )
        if not entries:
            now = time.monotonic()
            if now - last_emit_at >= effective_ping:
                yield format_sse_ping()
                last_emit_at = now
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
            event_id = format_event_id(last_seq, last_offset)
            yield format_sse_frame(ev_type, entry["envelope"], event_id=event_id)
            last_emit_at = time.monotonic()
            if ev_type in TERMINAL_SSE_EVENTS:
                return


def _terminal_snapshot_for_job(job, assistant_msg, thread_id: str, session_seq: int) -> str | None:
    status = str(getattr(job, "status", "") or "").upper()
    if status not in {"SUCCEEDED", "FAILED", "CANCELED"}:
        return None
    msg_id = assistant_msg.id if assistant_msg is not None else None
    content = assistant_msg.content if assistant_msg is not None else ""
    event_id = format_event_id(session_seq, 0)
    if status == "SUCCEEDED":
        return format_sse_frame(
            "message.done",
            {
                "v": 1,
                "threadId": thread_id,
                "runId": job.id,
                "turnMessageId": msg_id,
                "ts": utc_iso_now(),
                "status": "COMPLETED",
                "finalContentSha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "activeLeafMessageId": msg_id,
                "artifactBindings": [],
            },
            event_id=event_id,
        )
    if status == "CANCELED":
        return format_sse_frame(
            "stream.aborted",
            {
                "v": 1,
                "threadId": thread_id,
                "runId": job.id,
                "turnMessageId": msg_id,
                "ts": utc_iso_now(),
                "reason": "USER_STOP",
                "persistedChars": len(content),
                "partialRevisionSaved": False,
            },
            event_id=event_id,
        )
    return format_sse_frame(
        "stream.error",
        {
            "v": 1,
            "threadId": thread_id,
            "runId": job.id,
            "turnMessageId": msg_id,
            "ts": utc_iso_now(),
            "code": "EXECUTION_FAILED",
            "message": "任务未完成，请稍后重试。",
            "retryable": True,
            "retryAfterMs": 2000,
        },
        event_id=event_id,
    )


def register_stream_routes(teaching_ns):
    if getattr(teaching_ns, "_v4_stream_routes_registered", False):
        return teaching_ns
    teaching_ns._v4_stream_routes_registered = True

    @teaching_ns.route("/threads/<string:thread_id>/turns/stream")
    @teaching_ns.route("/threads/<string:thread_id>/stream-turns")
    class TeachingThreadTurnsStream(Resource):
        @authed_only
        def post(self, thread_id):
            user = _current_user()
            try:
                _require_teacher(user)
            except ScopeError as exc:
                return _error(exc, 403, code="FORBIDDEN")
            if not _verify_csrf_token():
                return _error("CSRF token validation failed", 403, code="CSRF_INVALID")

            body = _body()
            raw_idem = request.headers.get("Idempotency-Key") or body.get("idempotencyKey")
            submission_key = (
                _supplied_idempotency(user.id, "thread-turn-stream", raw_idem)
                if raw_idem
                else _supplied_idempotency(user.id, "thread-turn-stream", None)
            )

            try:
                thread = _thread_for_owner(thread_id, user)
                thread = (
                    TeachingAgentThreads.query.filter_by(id=thread.id, user_id=user.id)
                    .with_for_update()
                    .populate_existing()
                    .one()
                )
                if thread.status != "ACTIVE":
                    db.session.rollback()
                    return _error(
                        "Restore this conversation before sending another message",
                        409,
                        code="THREAD_ARCHIVED",
                    )

                existing_job = (
                    TeachingJobs.query.filter_by(
                        owner_id=user.id,
                        idempotency_key=submission_key,
                    ).first()
                    if raw_idem
                    else None
                )
                if existing_job is not None:
                    if existing_job.thread_id != thread.id:
                        db.session.rollback()
                        return _error("Idempotency key belongs to another conversation", 409, code="TURN_CONFLICT")
                    existing_payload = existing_job.payload or {}
                    assistant_msg = _agent_message_for_job(existing_job)
                    user_msg_id = existing_payload.get("userMessageId")
                    parent_msg_id = (
                        assistant_msg.parent_message_id
                        if assistant_msg is not None
                        else existing_payload.get("parentMessageId")
                    )
                    branch_idx = int(existing_payload.get("branchIndex") or 0)
                    session_seq = _resolve_session_sequence(thread.id)
                    job_id_val = existing_job.id
                    thread_id_val = thread.id
                    asst_msg_id = assistant_msg.id if assistant_msg is not None else existing_payload.get("assistantMessageId")
                    meta_payload = {
                        "v": 1,
                        "threadId": thread_id_val,
                        "runId": job_id_val,
                        "turnMessageId": asst_msg_id,
                        "ts": utc_iso_now(),
                        "userMessageId": user_msg_id,
                        "assistantMessageId": asst_msg_id,
                        "parentMessageId": parent_msg_id,
                        "branchIndex": branch_idx,
                        "siblingCount": branch_idx + 1,
                        "projectId": getattr(thread, "project_id", None),
                        "dojoId": thread.dojo_id,
                        "moduleIndex": thread.module_index,
                        "title": thread.title,
                        "model": config.HARNESS_DEEPSEEK_MODEL,
                        "resumed": True,
                    }
                    terminal_fallback = _terminal_snapshot_for_job(
                        existing_job, assistant_msg, thread_id_val, session_seq
                    )
                    db.session.commit()
                    # Release the DB connection to PgBouncer before touching Redis or yielding SSE frames.
                    db.session.remove()

                    replayed, tail_cursor = read_stream_entries_after_offset(
                        thread_id_val, 0, run_id=job_id_val
                    )
                    pre_frames = [
                        format_sse_frame(
                            "session.meta",
                            meta_payload,
                            event_id=format_event_id(session_seq, 0),
                        )
                    ]
                    saw_terminal = False
                    last_offset = 0
                    for entry in replayed:
                        last_offset = max(last_offset, entry["offset"])
                        pre_frames.append(
                            format_sse_frame(
                                entry["event"],
                                entry["envelope"],
                                event_id=format_event_id(max(session_seq, entry["sessionSeq"]), entry["offset"]),
                            )
                        )
                        if entry["event"] in TERMINAL_SSE_EVENTS:
                            saw_terminal = True
                    if not saw_terminal and terminal_fallback is not None:
                        pre_frames.append(terminal_fallback)
                        saw_terminal = True
                    return Response(
                        stream_with_context(
                            _tail_live_sse_stream(
                                thread_id=thread_id_val,
                                run_id=job_id_val,
                                turn_message_id=asst_msg_id,
                                initial_session_seq=session_seq,
                                initial_redis_cursor=tail_cursor,
                                initial_offset=last_offset,
                                pre_frames=pre_frames,
                                should_tail=not saw_terminal,
                            )
                        ),
                        status=200,
                        headers=_sse_headers(),
                    )

                if body.get("projectId"):
                    project = TeachingCourseProjects.query.filter_by(
                        id=str(body["projectId"]), owner_id=user.id
                    ).first()
                    if project is None:
                        db.session.rollback()
                        return _error("Course project not found", 404, code="NOT_FOUND")
                    thread.project_id = project.id
                    if project.dojo_id is not None and thread.dojo_id is None:
                        thread.dojo_id = project.dojo_id

                if body.get("dojoId") is not None or body.get("moduleIndex") is not None:
                    scope = build_scope(
                        user,
                        role="teacher",
                        dojo_id=body.get("dojoId") if body.get("dojoId") is not None else thread.dojo_id,
                        module_index=body.get("moduleIndex") if "moduleIndex" in body else thread.module_index,
                    )
                    thread.dojo_id = scope.dojo_id
                    thread.module_index = scope.module_index
                elif thread.dojo_id is not None:
                    build_scope(
                        user,
                        role="teacher",
                        dojo_id=thread.dojo_id,
                        module_index=thread.module_index,
                    )

                raw_content = str(body.get("content") or "").strip()
                if len(raw_content) > MAX_MESSAGE_CHARS:
                    db.session.rollback()
                    return _error(f"Message exceeds {MAX_MESSAGE_CHARS} characters", 413)

                has_explicit_parent = "parentMessageId" in body
                raw_parent = body.get("parentMessageId")
                parent_msg = None
                if has_explicit_parent:
                    if raw_parent is not None:
                        try:
                            parent_id = int(raw_parent)
                        except (TypeError, ValueError):
                            db.session.rollback()
                            return _error("Invalid parentMessageId", 400, code="INVALID_REQUEST")
                        parent_msg = TeachingAgentMessages.query.filter_by(
                            id=parent_id, thread_id=thread.id
                        ).first()
                        if parent_msg is None:
                            db.session.rollback()
                            return _error("Parent message not found", 404, code="NOT_FOUND")
                    else:
                        parent_id = None
                else:
                    if thread.active_leaf_message_id:
                        parent_msg = TeachingAgentMessages.query.filter_by(
                            id=thread.active_leaf_message_id, thread_id=thread.id
                        ).first()
                    if parent_msg is None:
                        parent_msg = (
                            TeachingAgentMessages.query.filter_by(thread_id=thread.id)
                            .order_by(TeachingAgentMessages.id.desc())
                            .first()
                        )
                    parent_id = parent_msg.id if parent_msg is not None else None

                is_regenerate = bool(body.get("regenerate")) or (
                    has_explicit_parent
                    and parent_msg is not None
                    and parent_msg.role == "user"
                    and not raw_content
                )
                context_pills = _normalize_context_pills(body.get("contextPills"))
                source_refs_for_grading = body.get("sourceRefs") if isinstance(body.get("sourceRefs"), list) else []
                is_grading_turn = grading_turn.requested(
                    thread,
                    {**body, "content": raw_content},
                    source_refs_for_grading,
                    owner_id=user.id,
                )
                if not is_regenerate and not raw_content and is_grading_turn:
                    raw_content = "批改上传的作业"

                if is_regenerate:
                    if parent_msg is None or parent_msg.role != "user":
                        db.session.rollback()
                        return _error("Regenerate requires a user parentMessageId", 400, code="INVALID_REQUEST")
                    user_msg = parent_msg
                    asst_branch_index, sibling_count = _next_branch_index(thread.id, user_msg.id)
                    meta_parent_id = user_msg.id
                    meta_branch_index = asst_branch_index
                else:
                    if not raw_content:
                        db.session.rollback()
                        return _error("Message content is required", 400, code="INVALID_REQUEST")
                    user_branch_index, sibling_count = _next_branch_index(thread.id, parent_id)
                    user_msg = TeachingAgentMessages(
                        thread_id=thread.id,
                        user_id=user.id,
                        parent_message_id=parent_id,
                        branch_index=user_branch_index,
                        role="user",
                        status="COMPLETED",
                        content=raw_content,
                        context_pills_json=context_pills,
                        metadata_json={"client": body.get("client") or "workbench-v4"},
                    )
                    db.session.add(user_msg)
                    db.session.flush()
                    asst_branch_index = 0
                    meta_parent_id = parent_id
                    meta_branch_index = user_branch_index
                    if thread.title in DEFAULT_THREAD_TITLES:
                        thread.title = _thread_title_from_message(raw_content)

                assistant_msg = TeachingAgentMessages(
                    thread_id=thread.id,
                    user_id=user.id,
                    parent_message_id=user_msg.id,
                    branch_index=asst_branch_index,
                    role="assistant",
                    status="STREAMING",
                    content="",
                    reasoning_trace_json={},
                    tool_calls_json=[],
                    context_pills_json=[],
                    metadata_json={
                        "pending": True,
                        "presentation": "activity",
                        "jobKind": "agent.chat",
                        "jobStatus": "QUEUED",
                        "executionMode": execution_mode(body),
                    },
                )
                db.session.add(assistant_msg)
                db.session.flush()

                job_payload = _build_turn_job_payload(thread, user_msg, assistant_msg, body, context_pills)
                if is_grading_turn or grading_turn.requested(
                    thread,
                    {**body, "content": user_msg.content},
                    source_refs_for_grading,
                    owner_id=user.id,
                ):
                    question_reply = (
                        scrub_payload(body["questionReply"])
                        if isinstance(body.get("questionReply"), dict)
                        else None
                    )
                    grading_spec = grading_turn.admit(
                        user,
                        thread,
                        {**body, "content": user_msg.content},
                        source_refs_for_grading,
                        question_context=question_reply,
                    )
                    job_payload.pop(teacher_dsh_chat.PIN, None)
                    job_payload.pop(teaching_workshop.DEMO_PIN, None)
                    job_payload["executionMode"] = "execute"
                    job_payload[grading_turn.PIN] = grading_spec
                    job_payload["allowDegraded"] = True
                job, _ = enqueue_job(
                    owner_id=user.id,
                    kind="agent.chat",
                    idempotency_key=submission_key,
                    payload=job_payload,
                    dojo_id=thread.dojo_id,
                    module_index=thread.module_index,
                    thread_id=thread.id,
                    priority=80,
                    publish=False,
                    commit=False,
                )
                freeze_input(job)
                demo_meta = {}
                if teaching_workshop.DEMO_PIN in job_payload:
                    demo_spec = job_payload[teaching_workshop.DEMO_PIN]
                    demo_meta = {
                        "artifactType": demo_spec.get("artifactType") or "simulation",
                        "demoTitle": demo_spec.get("title"),
                    }
                assistant_msg.metadata_json = {
                    **(assistant_msg.metadata_json or {}),
                    "executionMode": job_payload["executionMode"],
                    "jobId": job.id,
                    "agentRootJobId": job.id,
                    **demo_meta,
                }
                thread.active_leaf_message_id = assistant_msg.id
                thread.updated = datetime.datetime.utcnow()
                db.session.flush()

                session_seq = _resolve_session_sequence(thread.id)

                thread_id_val = thread.id
                job_id_val = job.id
                user_msg_id = user_msg.id
                asst_msg_id = assistant_msg.id
                meta_payload = {
                    "v": 1,
                    "threadId": thread_id_val,
                    "runId": job_id_val,
                    "turnMessageId": asst_msg_id,
                    "ts": utc_iso_now(),
                    "userMessageId": user_msg_id,
                    "assistantMessageId": asst_msg_id,
                    "parentMessageId": meta_parent_id,
                    "branchIndex": meta_branch_index,
                    "siblingCount": sibling_count,
                    "projectId": getattr(thread, "project_id", None),
                    "dojoId": thread.dojo_id,
                    "moduleIndex": thread.module_index,
                    "title": thread.title,
                    "model": config.HARNESS_DEEPSEEK_MODEL,
                    "resumed": False,
                }
                db.session.commit()

                set_thread_session_sequence(thread_id_val, session_seq)
                tail_cursor, current_offset = current_stream_tail_cursor(thread_id_val)
                publish_pending_outbox(job_id=job_id_val)
                # Return the connection to PgBouncer before entering long-lived SSE XREAD.
                db.session.remove()

                first_frame = format_sse_frame(
                    "session.meta",
                    meta_payload,
                    event_id=format_event_id(session_seq, current_offset),
                )
                return Response(
                    stream_with_context(
                        _tail_live_sse_stream(
                            thread_id=thread_id_val,
                            run_id=job_id_val,
                            turn_message_id=asst_msg_id,
                            initial_session_seq=session_seq,
                            initial_redis_cursor=tail_cursor,
                            initial_offset=current_offset,
                            pre_frames=[first_frame],
                            should_tail=True,
                        )
                    ),
                    status=200,
                    headers=_sse_headers(),
                )
            except ScopeError as exc:
                db.session.rollback()
                return _error(exc, 404, code="NOT_FOUND")
            except ValueError as exc:
                db.session.rollback()
                return _error(exc, 400, code="INVALID_REQUEST")

    @teaching_ns.route("/threads/<string:thread_id>/stream")
    class TeachingThreadEventStream(Resource):
        @authed_only
        def get(self, thread_id):
            user = _current_user()
            try:
                _require_teacher(user)
                thread = _thread_for_owner(thread_id, user)
            except ScopeError as exc:
                return _error(exc, 404 if "Thread" in str(exc) else 403, code="NOT_FOUND" if "Thread" in str(exc) else "FORBIDDEN")

            raw_last_id = request.headers.get("Last-Event-ID") or request.args.get("lastEventId")
            try:
                after_seq, after_offset = parse_last_event_id(raw_last_id)
            except ValueError:
                return _error("Invalid Last-Event-ID cursor", 400, code="INVALID_CURSOR")

            thread_id_val = thread.id
            current_seq = _resolve_session_sequence(thread_id_val)
            boundary_rows = (
                TeachingAgentSessionEvents.query.filter_by(thread_id=thread_id_val)
                .filter(TeachingAgentSessionEvents.sequence > after_seq)
                .order_by(TeachingAgentSessionEvents.sequence)
                .limit(500)
                .all()
            )
            boundary_frames: list[str] = []
            max_seq = max(after_seq, current_seq)
            for row in boundary_rows:
                max_seq = max(max_seq, int(row.sequence))
                converted = _serialize_session_boundary_event(row)
                if converted is not None:
                    boundary_frames.append(
                        format_sse_frame(
                            converted["event"],
                            converted["envelope"],
                            event_id=converted["eventId"],
                        )
                    )

            active_job = (
                TeachingJobs.query.filter(
                    TeachingJobs.thread_id == thread_id_val,
                    TeachingJobs.owner_id == user.id,
                    TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
                )
                .order_by(TeachingJobs.created.desc())
                .first()
            )
            active_run_id = active_job.id if active_job is not None else None
            active_msg_id = None
            if active_job is not None:
                active_msg = _agent_message_for_job(active_job)
                active_msg_id = active_msg.id if active_msg is not None else (active_job.payload or {}).get("assistantMessageId")
            else:
                streaming_msg = (
                    TeachingAgentMessages.query.filter_by(
                        thread_id=thread_id_val,
                        role="assistant",
                        status="STREAMING",
                    )
                    .order_by(TeachingAgentMessages.id.desc())
                    .first()
                )
                if streaming_msg is not None:
                    active_msg_id = streaming_msg.id

            db.session.commit()
            # Release the DB connection to PgBouncer before replaying or tailing Redis.
            db.session.remove()

            set_thread_session_sequence(thread_id_val, max_seq)
            replayed_entries, tail_cursor = read_stream_entries_after_offset(
                thread_id_val, after_offset
            )
            pre_frames = list(boundary_frames)
            last_offset = after_offset
            saw_terminal = False
            for entry in replayed_entries:
                last_offset = max(last_offset, entry["offset"])
                ev_seq = max(max_seq, entry["sessionSeq"])
                pre_frames.append(
                    format_sse_frame(
                        entry["event"],
                        entry["envelope"],
                        event_id=format_event_id(ev_seq, entry["offset"]),
                    )
                )
                if entry["event"] in TERMINAL_SSE_EVENTS and (
                    active_run_id is None or entry["runId"] == active_run_id
                ):
                    saw_terminal = True

            should_tail = bool(active_run_id is not None and not saw_terminal)
            return Response(
                stream_with_context(
                    _tail_live_sse_stream(
                        thread_id=thread_id_val,
                        run_id=active_run_id,
                        turn_message_id=active_msg_id,
                        initial_session_seq=max_seq,
                        initial_redis_cursor=tail_cursor,
                        initial_offset=last_offset,
                        pre_frames=pre_frames,
                        should_tail=should_tail,
                    )
                ),
                status=200,
                headers=_sse_headers(),
            )

    @teaching_ns.route("/threads/<string:thread_id>/stop")
    class TeachingThreadStop(Resource):
        @authed_only
        def post(self, thread_id):
            user = _current_user()
            try:
                _require_teacher(user)
                thread = _thread_for_owner(thread_id, user)
            except ScopeError as exc:
                return _error(exc, 404 if "Thread" in str(exc) else 403, code="NOT_FOUND" if "Thread" in str(exc) else "FORBIDDEN")
            if not _verify_csrf_token():
                return _error("CSRF token validation failed", 403, code="CSRF_INVALID")

            body = _body()
            requested_job_id = str(body.get("jobId") or body.get("runId") or "").strip() or None
            query = TeachingJobs.query.filter(
                TeachingJobs.thread_id == thread.id,
                TeachingJobs.owner_id == user.id,
                TeachingJobs.status.in_(ACTIVE_JOB_STATUSES),
            )
            if requested_job_id:
                query = query.filter(TeachingJobs.id == requested_job_id)
            active_jobs = query.order_by(TeachingJobs.created.desc()).with_for_update().all()

            stopped_job_ids: list[str] = []
            aborted_message_ids: list[int] = []
            cancel_signals: list[tuple[str, int | None, int, bool]] = []
            for job in active_jobs:
                canceled_job = cancel_job(job, user.id)
                stopped_job_ids.append(canceled_job.id)
                msg = _agent_message_for_job(canceled_job)
                msg_id = msg.id if msg is not None else (canceled_job.payload or {}).get("assistantMessageId")
                persisted_chars = len(msg.content or "") if msg is not None else 0
                emit_aborted_now = str(canceled_job.status or "").upper() == "CANCELED"
                if emit_aborted_now and msg is not None:
                    msg.status = "ABORTED"
                    msg.metadata_json = {
                        **(msg.metadata_json or {}),
                        "pending": False,
                        "presentation": "canceled",
                        "jobStatus": "CANCELED",
                        "turnStatus": "aborted",
                        "persistedChars": persisted_chars,
                    }
                    aborted_message_ids.append(msg.id)
                cancel_signals.append((canceled_job.id, msg_id, persisted_chars, emit_aborted_now))

            if not active_jobs:
                streaming_msgs = (
                    TeachingAgentMessages.query.filter_by(
                        thread_id=thread.id,
                        role="assistant",
                        status="STREAMING",
                    )
                    .with_for_update()
                    .all()
                )
                for msg in streaming_msgs:
                    msg.status = "ABORTED"
                    msg.metadata_json = {
                        **(msg.metadata_json or {}),
                        "pending": False,
                        "presentation": "canceled",
                        "turnStatus": "aborted",
                    }
                    aborted_message_ids.append(msg.id)

            session_seq = _resolve_session_sequence(thread.id)
            thread_id_val = thread.id
            db.session.commit()

            for job_id_val, msg_id, persisted_chars, emit_now in cancel_signals:
                request_fast_job_cancel(
                    job_id_val,
                    thread_id_val,
                    turn_message_id=msg_id,
                    session_seq=session_seq,
                    persisted_chars=persisted_chars,
                    emit_aborted=emit_now,
                )

            return _ok(
                {
                    "threadId": thread_id_val,
                    "stoppedJobIds": stopped_job_ids,
                    "abortedMessageIds": aborted_message_ids,
                    "status": "ABORTED",
                }
            )

    return teaching_ns
