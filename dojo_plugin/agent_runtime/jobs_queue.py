"""Job enqueueing, outbox publishing, retry, cancel, and lease acquisition."""

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import socket
import threading
import time
import uuid
from urllib.parse import quote, urlencode

import redis
import requests
from flask import current_app
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from CTFd.models import Users, db

from .. import config
from ..models import (
    ConversationCards,
    DojoAdmins,
    DojoModules,
    Dojos,
    LearningAuthoringJobs,
    LearningDrafts,
    LearningSolutionRuns,
    ModelInvocations,
    TeachingAgentActions,
    TeachingAgentEventOutbox,
    TeachingAgentMessages,
    TeachingAgentThreads,
    TeachingAssignments,
    TeachingArtifactCandidates,
    TeachingArtifactRevisions,
    TeachingArtifacts,
    TeachingCandidateSets,
    TeachingGenerationBatchItems,
    TeachingGenerationBatches,
    TeachingJobEvents,
    TeachingJobOutbox,
    TeachingJobs,
    TeachingMaterialChunks,
    TeachingMaterialRevisions,
    TeachingMaterials,
    TeachingSessions,
)
from ..learning.evidence import redact_text, scrub_payload, SENSITIVE_KEYS
from ..utils.request_logging import (
    clear_background_trace_context,
    get_trace_id,
    set_background_trace_context,
)
from .artifacts import (
    add_card,
    candidate_request_prompt,
    content_hash,
    create_revision,
    materialize_candidate,
    replace_generated_candidates,
)
from . import course_policy, ordinary_courseware, teacher_dsh_chat, teaching_workshop
from .files import persist_agent_deliverables, public_agent_file
from .model_router import (
    UPSTREAM_DEBATE_CANDIDATE_ROUTE, UPSTREAM_DEBATE_ROUTE, UPSTREAM_DECK_REVISION_ROUTE,
    UPSTREAM_LESSON_CANDIDATE_ROUTE, UPSTREAM_LESSON_PLAN_ROUTE, UPSTREAM_LESSON_PLAN_REVISION_ROUTE,
    UPSTREAM_ORDINARY_TEACHING_ROUTE, UPSTREAM_SLIDE_LAYOUT_ROUTE, UPSTREAM_SLIDE_NOTES_ROUTE, UPSTREAM_TEACHER_ROUTE,
    route_model, validate_actual_model,
)
from . import (
    ordinary_debate, ordinary_debate_candidate, ordinary_lesson_plan, ordinary_lesson_plan_revision,
    ordinary_material_turn, ordinary_slide_layout, ordinary_slide_notes,
)
from .model_journal import close_canceled_model_calls
from .model_inputs import ModelInputError, accepted_input, freeze_input, freeze_prepared, prepared_input, request_payload, restore_input_cache
from .conversation import turn_wait_state, execution_chain
from .session_events import record_step_lifecycle, record_turn_lifecycle
from .harness import TurnDeferred, advance_turn
from .teacher_model_context import teacher_model_payload, teacher_platform_facts
from .teacher_documents import DOCUMENT_INSTRUCTION, document_deliverables, requested_document_formats
from .upstream_turn import (
    UpstreamTurnError, invoke_teaching_material_turn, invoke_turn, ordinary_slide_wording_request,
    ordinary_teaching_course, request_body, result_object, upstream_enabled, valid_material_reads,
)
from .commands import COMMAND_JOB_KINDS, execute_command, finish_command_job, reopen_command_job, recover_command_job
from .local_extract import index_verified_local_source, locally_extractable
from .reliability import RuntimeJobError, recovery_decision, recovery_due, public_recovery
from .materials import (
    MATERIAL_ANALYSIS_VERSION,
    MATERIAL_INDEX_VERSION,
    MaterialContextError,
    build_course_material_context,
    compact_material_grounding,
    course_material_grounding_requested,
    singular_material_reference_requested,
)

from .jobs_common import (
    JOB_DONE_KEY_PREFIX,
    _agent_message_for_job,
    _cancel_native_authoring_compatibility_job,
    _job_cancellation_requested,
    _persist_agent_failure_message,
    _redis,
    _runtime_job_lease_seconds,
    _safe_error,
    _set_material_job_state,
    _stream_for_job,
    _sync_agent_message_status,
    append_job_event,
    logger,
)
from .jobs_views import (
    _finalize_canceled_job,
    _single_candidate_materialization,
    _sync_candidate_generation_card,
    _sync_native_authoring_batch_action,
    _sync_parent_generation_state,
)
from .jobs_payloads import (
    _admit_ordinary_teaching_job,
)

_COURSEWARE_QUIZ_FIELDS = (
    "prompt",
    "description",
    "title",
    "kind",
    "questionCount",
    "passPercent",
    "moduleIndex",
    "difficulty",
    "availableFrom",
    "dueAt",
    "allowLate",
    "allowResubmit",
    "sourceRefs",
    "questionTypes",
    "challengeIds",
)


def enqueue_job(
    *,
    owner_id,
    kind,
    idempotency_key,
    payload,
    dojo_id=None,
    module_index=None,
    thread_id=None,
    action_id=None,
    priority=100,
    trace_id=None,
    max_attempts=3,
    publish=True,
    commit=True,
):
    if kind in {"material.analyze", "material.enrich", "courseware.quiz.generate"}:
        payload = {**payload, "taskListHidden": True}
    existing = TeachingJobs.query.filter_by(idempotency_key=idempotency_key).first()
    if existing:
        if existing.owner_id != owner_id:
            raise PermissionError("Idempotency key belongs to another user")
        return existing, False

    if kind == "candidate.generate":
        payload = ordinary_debate_candidate.admit(payload, owner_id, dojo_id, module_index, thread_id)
        if not ordinary_debate_candidate.explicit(payload):
            payload = ordinary_lesson_plan.admit_generation(payload, owner_id, dojo_id, module_index, thread_id)
    if kind in {"artifact.materialize", "artifact.revise"} and (
        payload.get("artifactType") == "debate" or "ordinaryDebate" in payload or "debateAuthoringBackend" in payload
    ):
        payload = ordinary_debate.admit(kind, payload, owner_id, dojo_id, module_index, thread_id)
    if kind == "artifact.materialize":
        payload = ordinary_lesson_plan.admit(payload, owner_id, dojo_id, module_index, thread_id)
    if (kind == "artifact.revise" and payload.get("artifactType") == "slide-deck"
            and not payload.get("workspaceId") and ordinary_slide_wording_request(payload.get("instruction"))
            and ordinary_teaching_course(dojo_id) and upstream_enabled()):
        # Pin the new request so a later access or configuration change cannot
        # silently reroute the teacher's slides to a different model backend.
        payload = {**payload, "revisionBackend": "ordinary-slide-wording"}

    if kind in {"candidate.generate", "material.enrich"} and "ordinaryTeachingPin" in payload:
        # Only the queue may admit and pin this backend.
        payload = {key: value for key, value in payload.items() if key != "ordinaryTeachingPin"}
    inherited_trace_id = get_trace_id()
    if inherited_trace_id in {None, "", "NONE", "LOCAL"}:
        inherited_trace_id = None
    trace_id = trace_id or inherited_trace_id or uuid.uuid4().hex
    job = TeachingJobs(
        owner_id=owner_id,
        dojo_id=dojo_id,
        module_index=module_index,
        thread_id=thread_id,
        action_id=action_id,
        kind=kind,
        status="QUEUED",
        stage="queued",
        progress=0,
        priority=priority,
        idempotency_key=idempotency_key,
        trace_id=trace_id,
        payload=payload,
        max_attempts=max_attempts,
    )
    if course_policy.configured():
        payload = ordinary_courseware.admit(job, payload)
        job.payload = course_policy.admit_inputs(kind, payload, dojo_id)
    if kind in {"candidate.generate", "material.enrich"} and course_policy.classify(kind, job.payload or {}) != "slide-deck":
        job.payload = _admit_ordinary_teaching_job(job, job.payload)
    if course_policy.configured():
        course_policy.require_consumer(job, teacher_dsh_chat.PIN)
    db.session.add(job)
    db.session.flush()
    if kind == "agent.chat":
        payload = job.payload
        if payload.get("harnessVersion"):
            root_id = str(payload.get("harnessRootJobId") or (payload.get("context") or {}).get("agentLoop", {}).get("rootJobId") or job.id)
            job.payload = {**payload, "harnessRootJobId": root_id,
                           "harnessInternal": root_id != job.id, "taskListHidden": root_id != job.id}
        freeze_input(job)
    append_job_event(job, "queued", "QUEUED", "任务已持久化，等待执行")
    db.session.add(
        TeachingJobOutbox(
            job_id=job.id,
            payload={"job_id": job.id, "trace_id": trace_id},
        )
    )
    if not commit:
        # Batch callers keep the durable job, its outbox row, the surrounding
        # domain mutation and the conversation card in one transaction.  The
        # caller publishes the outbox only after that transaction commits.
        db.session.flush()
        return job, True
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = TeachingJobs.query.filter_by(idempotency_key=idempotency_key).first()
        if existing is None:
            raise
        if existing.owner_id != owner_id:
            raise PermissionError("Idempotency key belongs to another user")
        return existing, False
    if publish:
        publish_pending_outbox(job_id=job.id)
    return job, True


def _pending_outbox_rows(query, batch_size=100):
    last_id = 0
    while True:
        rows = query.filter(TeachingJobOutbox.id > last_id).order_by(TeachingJobOutbox.id).limit(batch_size).all()
        if not rows:
            return
        last_id = rows[-1].id
        yield from rows


def publish_pending_outbox(*, job_id=None, limit=100):
    query = TeachingJobOutbox.query.filter(TeachingJobOutbox.published.is_(None))
    if job_id:
        query = query.filter_by(job_id=job_id)
    published = 0
    # Waiting follow-ups must not occupy the whole first page and starve the
    # tool jobs that unblock them. Keyset paging remains safe across commits.
    for row in _pending_outbox_rows(query):
        if published >= limit:
            break
        job = TeachingJobs.query.filter_by(id=row.job_id).first()
        if job is None or job.status != "QUEUED":
            row.published = datetime.datetime.utcnow()
            row.last_error = None
            db.session.commit()
            continue
        if not recovery_due(job, datetime.datetime.utcnow()):
            continue
        if turn_wait_state(db.session, job) == "waiting":
            continue
        dependency_ids = [
            str(item)
            for item in ((request_payload(job) if job.kind == "agent.chat" else (job.payload or {})).get("dependsOnJobIds") or [])
            if str(item or "").strip() and str(item) != job.id
        ][:100]
        if dependency_ids:
            dependencies = TeachingJobs.query.filter(
                TeachingJobs.id.in_(dependency_ids),
                TeachingJobs.owner_id == job.owner_id,
            ).all()
            by_id = {dependency.id: dependency for dependency in dependencies}
            failed = [
                dependency_id
                for dependency_id in dependency_ids
                if dependency_id not in by_id
                or str(by_id[dependency_id].status or "").upper()
                in {"FAILED", "CANCELED"}
            ]
            if failed and job.kind != "agent.chat":
                now = datetime.datetime.utcnow()
                job.status = "FAILED"
                job.stage = "failed"
                job.progress = 0
                job.error = (
                    "附件正文未能提取，无法依据该文件完成本次生成。"
                    "请上传可读取的版本后重试。"
                )
                job.completed = now
                job.updated = now
                row.published = now
                row.last_error = job.error
                _persist_agent_failure_message(job)
                append_job_event(
                    job,
                    "dependency-failed",
                    "FAILED",
                    "附件正文未能提取，后续生成未执行",
                    {"dependencyJobIds": failed},
                )
                db.session.commit()
                continue
            if any(
                str(by_id[dependency_id].status or "").upper() != "SUCCEEDED"
                for dependency_id in dependency_ids
                if dependency_id not in failed
            ):
                continue
        try:
            _redis().xadd(
                _stream_for_job(job),
                {"data": json.dumps(row.payload)},
                maxlen=100000,
            )
            row.published = datetime.datetime.utcnow()
            row.publish_attempts += 1
            row.last_error = None
            db.session.commit()
            published += 1
        except redis.RedisError as exc:
            db.session.rollback()
            current = TeachingJobOutbox.query.filter_by(id=row.id).first()
            if current:
                current.publish_attempts += 1
                current.last_error = _safe_error(exc, limit=4000)
                db.session.commit()
            logger.warning(
                "Unable to publish teaching job %s", row.job_id, exc_info=True
            )
    return published


def cancel_job(job, user_id, *, cascade=True):
    job = TeachingJobs.query.filter_by(id=job.id).with_for_update().populate_existing().first()
    if job is None or job.owner_id != user_id:
        raise PermissionError("Job not found")
    if cascade and (job.payload or {}).get("harnessRootJobId"):
        root_id = (job.payload or {})["harnessRootJobId"]
        root = TeachingJobs.query.filter_by(id=root_id, owner_id=user_id, thread_id=job.thread_id).with_for_update().populate_existing().first()
        if root is not None:
            root.payload = {**(root.payload or {}), "harnessCanceled": True}
            db.session.commit()
            descendants = TeachingJobs.query.filter_by(owner_id=user_id, thread_id=job.thread_id).filter(
                TeachingJobs.status.in_({"QUEUED", "RUNNING", "CANCEL_REQUESTED"}), TeachingJobs.id != job.id,
            ).all()
            for child in descendants:
                if (child.payload or {}).get("harnessRootJobId") == root.id:
                    cancel_job(child, user_id, cascade=False)
    if job.status in {"SUCCEEDED", "FAILED", "CANCELED"}:
        _, materialization_job = _single_candidate_materialization(
            job,
            job.result,
        )
        if materialization_job and materialization_job.status in {
            "QUEUED",
            "RUNNING",
            "CANCEL_REQUESTED",
        }:
            cancel_job(materialization_job, user_id)
        return job
    now = datetime.datetime.utcnow()
    if job.status == "CANCEL_REQUESTED" and job.lease_owner is None:
        job.canceled = job.canceled or now
        _finalize_canceled_job(job, "任务已取消")
        db.session.commit()
        return job
    job.status = "CANCELED" if job.status == "QUEUED" else "CANCEL_REQUESTED"
    job.canceled = now
    job.updated = now
    append_job_event(job, job.stage, job.status, "用户已请求取消任务")
    if job.status == "CANCELED":
        close_canceled_model_calls(job)
        finish_command_job(job, 'CANCELED')
        _set_material_job_state(job, "CANCELED")
        _cancel_native_authoring_compatibility_job(job)
    for card in ConversationCards.query.filter_by(
        object_type="job", object_id=job.id
    ).all():
        card.state = {
            **(card.state or {}),
            "status": job.status,
            "stage": job.stage,
            "progress": job.progress,
        }
        card.actions = ["open", "retry"] if job.status == "CANCELED" else ["open"]
    _sync_candidate_generation_card(job)
    _sync_parent_generation_state(job)
    _sync_agent_message_status(job)
    db.session.commit()
    return job


def dismiss_job_from_task_list(job, user_id):
    """Hide a terminal task from the drawer without deleting its conversation."""

    job = TeachingJobs.query.filter_by(id=job.id).with_for_update().populate_existing().first()
    if job is None or job.owner_id != user_id:
        raise PermissionError("Job not found")
    _, materialization_job = _single_candidate_materialization(job, job.result)
    effective_status = str(
        (materialization_job and materialization_job.status) or job.status or ""
    ).upper()
    if effective_status not in {"SUCCEEDED", "FAILED", "CANCELED"}:
        raise ValueError("只有已完成、失败或已取消的任务才能从列表删除")
    job.payload = {
        **(job.payload or {}),
        "taskListHidden": True,
    }
    job.updated = datetime.datetime.utcnow()
    cards = {
        card.id: card
        for card in ConversationCards.query.filter_by(
            object_type="job",
            object_id=job.id,
        ).all()
    }
    message = _agent_message_for_job(job)
    if message is not None:
        message.metadata_json = {
            **(message.metadata_json or {}),
            "taskListHidden": True,
        }
        for card in ConversationCards.query.filter_by(message_id=message.id).all():
            card_state = card.state or {}
            if str(card.object_id) == str(job.id) or str(
                card_state.get("jobId") or ""
            ) == str(job.id):
                cards[card.id] = card
    for card in cards.values():
        card.state = {
            **(card.state or {}),
            "taskListHidden": True,
        }
    db.session.commit()
    return job


def _legacy_authoring_retry_source(job, user_id):
    """Find the live native record left by the former clone-on-retry flow."""

    payload = job.payload or {}
    descriptor = str(payload.get("title") or payload.get("prompt") or "").strip()
    if not descriptor:
        return None, None, []
    query = TeachingJobs.query.filter_by(owner_id=user_id, kind=job.kind)
    if job.action_id:
        query = query.filter_by(action_id=job.action_id)
    elif job.thread_id:
        query = query.filter_by(thread_id=job.thread_id)
    else:
        return None, None, []
    discriminators = (
        "batchId",
        "batchIndex",
        "artifactId",
        "candidateSetId",
        "challengeId",
        "materialId",
    )
    matches = []
    for candidate in query.order_by(TeachingJobs.created.desc()).limit(100).all():
        candidate_payload = candidate.payload or {}
        candidate_descriptor = str(
            candidate_payload.get("title") or candidate_payload.get("prompt") or ""
        ).strip()
        if candidate_descriptor != descriptor:
            continue
        if any(
            str(candidate_payload.get(key) or "") != str(payload.get(key) or "")
            for key in discriminators
        ):
            continue
        matches.append(candidate)
    for candidate in matches:
        legacy_id = (candidate.payload or {}).get("legacyJobId")
        if not legacy_id:
            continue
        source = LearningAuthoringJobs.query.filter_by(
            id=legacy_id,
            author_id=user_id,
        ).first()
        if source is not None:
            return candidate, source, matches
    return None, None, matches


def _replace_legacy_retry_surfaces(job, superseded_job_ids):
    """Keep old jobs for audit while removing their duplicate conversation UI."""

    ids = {str(item) for item in superseded_job_ids if str(item) != str(job.id)}
    if not ids:
        return
    cards = ConversationCards.query.filter(
        ConversationCards.object_type == "job",
        ConversationCards.object_id.in_(ids),
    ).all()
    message_ids = {card.message_id for card in cards}
    for card in cards:
        db.session.delete(card)
    for superseded in TeachingJobs.query.filter(TeachingJobs.id.in_(ids)).all():
        superseded.payload = {
            **(superseded.payload or {}),
            "supersededByJobId": job.id,
        }
    db.session.flush()
    if not message_ids:
        return
    messages = TeachingAgentMessages.query.filter(
        TeachingAgentMessages.id.in_(message_ids),
        TeachingAgentMessages.role == "assistant",
    ).all()
    for message in messages:
        if ConversationCards.query.filter_by(message_id=message.id).count() == 0:
            db.session.delete(message)


def retry_job(job, user_id, idempotency_token):
    job = TeachingJobs.query.filter_by(id=job.id).with_for_update().populate_existing().first()
    if job is None or job.owner_id != user_id:
        raise PermissionError("Job not found")
    if (job.payload or {}).get("supersededByMessageEdit"):
        raise ValueError("该任务已被重发的消息替换。")
    if course_policy.configured():
        course_policy.require_consumer(job, teacher_dsh_chat.PIN)
    token = str(idempotency_token or "").strip()
    if not token or len(token) > 80:
        raise ValueError("A retry idempotency key is required")
    if (job.payload or {}).get("harnessVersion") and not (job.payload or {}).get("harnessInternal"):
        execution = execution_chain(db.session, job)
        if execution.id != job.id:
            if str((execution.payload or {}).get("manualRetryToken") or "") == token:
                return job, False
            if execution.status not in {"FAILED", "CANCELED"}:
                raise ValueError("Only failed or canceled jobs can be retried")
            job.payload = {**(job.payload or {}), "harnessCanceled": False}
            for child_id in (execution.payload or {}).get("waitForJobIds") or []:
                child = TeachingJobs.query.filter_by(id=child_id, owner_id=user_id, thread_id=job.thread_id).first()
                if child is not None and child.status in {"FAILED", "CANCELED"}:
                    retry_job(child, user_id, token)
            _, created = retry_job(execution, user_id, token)
            return job, created
    if str((job.payload or {}).get("manualRetryToken") or "") == token:
        return job, False
    if job.status == "SUCCEEDED":
        _, materialization_job = _single_candidate_materialization(
            job,
            job.result,
        )
        if materialization_job and str((materialization_job.payload or {}).get("manualRetryToken") or "") == token:
            return job, False
        if materialization_job and materialization_job.status in {
            "FAILED",
            "CANCELED",
        }:
            retried, created = retry_job(
                materialization_job,
                user_id,
                idempotency_token,
            )
            _sync_parent_generation_state(retried)
            db.session.commit()
            return job, created
    if job.status not in {"FAILED", "CANCELED"}:
        raise ValueError("Only failed or canceled jobs can be retried")
    payload = _retry_payload(job, user_id)
    if payload.get("harnessVersion") and not payload.get("harnessInternal"):
        # A root canceled before it produced any child is its own execution.
        # Re-arming only the SQL status leaves the lineage cancel latch set,
        # causing the very next worker checkpoint to cancel this new attempt.
        payload["harnessCanceled"] = False
    superseded_job_ids = payload.pop("_supersededRetryJobIds", [])
    # Internal execution steps stay behind their original conversation task,
    # including after a retry, instead of leaking duplicate task-list entries.
    if not payload.get("harnessInternal") and job.kind not in COMMAND_JOB_KINDS and job.kind != "coding.review":
        payload.pop("taskListHidden", None)
    _replace_legacy_retry_surfaces(job, superseded_job_ids)
    payload["manualRetryToken"] = token
    payload["manualRetryAttempt"] = max(
        1,
        int((job.payload or {}).get("manualRetryAttempt") or 0) + 1,
    )
    now = datetime.datetime.utcnow()
    payload["manualRetryStartedAt"] = now.isoformat() + "Z"
    job.payload = payload
    recovery = (job.result or {}).get("_executionRecovery", {})
    if isinstance(recovery, dict) and isinstance(recovery.get("baseMaxAttempts"), int):
        job.max_attempts = max(1, recovery["baseMaxAttempts"])
    workshop_checkpoint = (job.result or {}).get("_workshop") if payload.get("teachingWorkshop") else None
    job.result = {"_workshop": workshop_checkpoint} if workshop_checkpoint else {}
    job.status = "QUEUED"
    job.stage = "queued"
    job.progress = 0
    job.trace_id = uuid.uuid4().hex
    job.lease_owner = None
    job.lease_expires = None
    job.heartbeat = None
    job.attempt_count = 0
    job.error = None
    job.updated = now
    job.completed = None
    job.canceled = None
    TeachingJobEvents.query.filter_by(job_id=job.id).delete(
        synchronize_session=False
    )
    ModelInvocations.query.filter_by(job_id=job.id).delete(
        synchronize_session=False
    )
    db.session.flush()
    reopen_command_job(job)
    append_job_event(job, "queued", "QUEUED", "任务已按失败反馈重新排队")
    outbox = TeachingJobOutbox.query.filter_by(job_id=job.id).first()
    if outbox is None:
        outbox = TeachingJobOutbox(job_id=job.id)
        db.session.add(outbox)
    outbox.payload = {"job_id": job.id, "trace_id": job.trace_id}
    outbox.published = None
    outbox.publish_attempts = 0
    outbox.last_error = None
    if job.action_id:
        action = TeachingAgentActions.query.filter_by(id=job.action_id).first()
        if action:
            action.status = "PENDING"
            action.error = None
            action.completed = None
            prior_result = {
                key: value
                for key, value in (action.result or {}).items()
                if key
                not in {
                    "error",
                    "failure",
                    "failedJobId",
                    "retryOfJobId",
                    "retryOfLegacyJobId",
                    "retryOfSolutionRunId",
                }
            }
            action.result = {
                **prior_result,
                "retryJobId": job.id,
                **(
                    {"legacyJobId": payload["legacyJobId"]}
                    if payload.get("legacyJobId")
                    else {}
                ),
                **(
                    {"solutionRunId": payload["solutionRunId"]}
                    if payload.get("solutionRunId")
                    else {}
                ),
            }
    _set_material_job_state(job, "PENDING")
    if job.kind == "artifact.materialize":
        artifact = TeachingArtifacts.query.filter_by(
            id=(job.payload or {}).get("artifactId"),
            owner_id=user_id,
        ).first()
        if artifact:
            artifact.status = "GENERATING"
    elif job.kind == "learning.authoring":
        artifact = TeachingArtifacts.query.filter_by(
            id=payload.get("artifactId"),
            owner_id=user_id,
        ).first()
        if artifact:
            artifact.status = "VALIDATING"
    for card in ConversationCards.query.filter_by(
        object_type="job", object_id=job.id
    ).all():
        card.state = {
            key: value
            for key, value in (card.state or {}).items()
            if key
            not in {
                "error",
                "failureMessage",
                "result",
                "resultTarget",
                "taskListHidden",
            }
        }
        card.state.update(
            {
                "status": "QUEUED",
                "stage": "queued",
                "progress": 0,
                "kind": job.kind,
                "artifactType": payload.get("artifactType"),
            }
        )
        card.actions = ["open", "cancel"]
    message = _agent_message_for_job(job)
    if message is not None:
        message.content = "正在根据上一轮失败反馈重新执行…"
        message.metadata_json = {
            **(message.metadata_json or {}),
            "pending": True,
            "presentation": "activity",
            "jobId": job.id,
            "jobKind": job.kind,
            "jobStatus": "QUEUED",
            "failed": False,
            "taskListHidden": bool(payload.get("harnessInternal")),
            "manualRetryAttempt": payload["manualRetryAttempt"],
        }
    if job.kind in {"candidate.generate", "self.candidate.generate"}:
        candidate_set = TeachingCandidateSets.query.filter_by(
            id=payload.get("candidateSetId"),
            owner_id=user_id,
        ).first()
        if candidate_set:
            candidate_set.status = "GENERATING"
        _sync_candidate_generation_card(job)
    _sync_parent_generation_state(job)
    _sync_native_authoring_batch_action(job)
    db.session.commit()
    publish_pending_outbox(job_id=job.id)
    return job, True


def _retry_payload(job, user_id):
    if job.kind == "candidate.generate":
        ordinary_debate_candidate.prepare(job)
    if "ordinaryDebate" in (job.payload or {}):
        ordinary_debate.prepare(job, job.payload)
    payload = {**(job.payload or {}), "manualRetry": True}
    for key in (
        "retryOfJobId",
        "retryOfLegacyJobId",
        "retryOfSolutionRunId",
    ):
        payload.pop(key, None)
    if job.kind == "learning.authoring":
        source = LearningAuthoringJobs.query.filter_by(
            id=payload.get("legacyJobId"),
            author_id=user_id,
        ).first()
        if source is None:
            fallback_job, source, lineage = _legacy_authoring_retry_source(
                job,
                user_id,
            )
            if source is None or fallback_job is None:
                raise ValueError("The authoring run required for retry no longer exists")
            payload = {
                **(fallback_job.payload or {}),
                "manualRetry": True,
                "manualRetryRootJobId": job.id,
                "_supersededRetryJobIds": [
                    item.id for item in lineage if item.id != job.id
                ],
            }
            for key in (
                "retryOfJobId",
                "retryOfLegacyJobId",
                "retryOfSolutionRunId",
            ):
                payload.pop(key, None)
        steps = []
        for item in source.steps or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            steps.append(
                {
                    "id": str(item["id"]),
                    "label": str(item.get("label") or item["id"]),
                    "status": "PENDING",
                    "message": "",
                }
            )
        retry_kind = source.kind
        if source.draft_id and retry_kind == "CREATE":
            retry_kind = "VALIDATE"
        cloned = LearningAuthoringJobs(
            dojo_id=source.dojo_id,
            module_index=source.module_index,
            author_id=source.author_id,
            draft_id=(
                source.draft_id
                if retry_kind in {"REVISE", "VALIDATE"}
                else None
            ),
            kind=retry_kind,
            title=source.title,
            request_json=dict(source.request_json or {}),
            steps=steps,
        )
        db.session.add(cloned)
        db.session.flush()
        payload["legacyJobId"] = cloned.id
        db.session.delete(source)
    elif job.kind == "learning.solution":
        source = LearningSolutionRuns.query.filter_by(
            id=payload.get("solutionRunId")
        ).first()
        if source is None:
            raise ValueError("The solution run required for retry no longer exists")
        verification = dict(source.verification or {})
        verification["flagVerified"] = False
        verification["flagRedacted"] = True
        cloned = LearningSolutionRuns(
            dojo_id=source.dojo_id,
            module_index=source.module_index,
            challenge_index=source.challenge_index,
            challenge_id=source.challenge_id,
            requested_by=user_id,
            package_version=source.package_version,
            model=source.model,
            steps=[],
            solution={},
            verification=verification,
        )
        db.session.add(cloned)
        db.session.flush()
        payload["solutionRunId"] = cloned.id
        db.session.delete(source)
    return payload


def _acquire_job(job_id, worker_id):
    now = datetime.datetime.utcnow()
    observed = TeachingJobs.query.filter_by(id=job_id).first()
    if observed is not None and observed.kind in {"agent.chat", "agent.advance"} and observed.thread_id:
        db.session.query(TeachingAgentThreads).filter_by(id=observed.thread_id, user_id=observed.owner_id).with_for_update().first()
    job = TeachingJobs.query.filter_by(id=job_id).with_for_update().populate_existing().first()
    if job is None or job.status in {"SUCCEEDED", "FAILED", "CANCELED"}:
        db.session.rollback()
        return None
    if course_policy.configured():
        try:
            course_policy.require_consumer(job, teacher_dsh_chat.PIN)
        except course_policy.WorkerUnavailable:
            db.session.rollback()
            return None
    text_turn = teacher_dsh_chat.PIN in (job.payload or {})
    try:
        if text_turn:
            admitted = accepted_input(job)
            if not admitted or teacher_dsh_chat.PIN not in admitted["payload"]:
                db.session.rollback()
                return None
        restore_input_cache(job, bootstrap=not text_turn)
    except ModelInputError as exc:
        job.status, job.stage, job.error = "FAILED", "failed", str(exc)
        job.completed = now
        job.lease_owner = job.lease_expires = None
        append_job_event(job, "failed", "FAILED", str(exc))
        db.session.commit()
        return None
    if _job_cancellation_requested(job):
        job.status = "CANCELED"
        job.completed = now
        _set_material_job_state(job, "CANCELED")
        _cancel_native_authoring_compatibility_job(job)
        append_job_event(job, job.stage, "CANCELED", "任务在执行前已取消")
        for card in ConversationCards.query.filter_by(
            object_type="job", object_id=job.id
        ).all():
            card.state = {
                **(card.state or {}),
                "status": "CANCELED",
                "stage": "canceled",
                "progress": job.progress,
            }
            card.actions = ["open", "retry"]
        _sync_candidate_generation_card(job)
        _sync_agent_message_status(job)
        finish_command_job(job, 'CANCELED')
        db.session.commit()
        return None
    if job.status == "RUNNING" and job.lease_expires and job.lease_expires > now:
        db.session.rollback()
        return None
    if not recovery_due(job, now):
        db.session.rollback()
        return None
    if turn_wait_state(db.session, job) == "waiting":
        db.session.rollback()
        return None
    job.status = "RUNNING"
    job.stage = "routing"
    job.progress = max(job.progress, 5)
    job.lease_owner = worker_id
    job.lease_expires = now + datetime.timedelta(seconds=_runtime_job_lease_seconds(job))
    job.heartbeat = now
    job.attempt_count += 1
    job.error = None
    append_job_event(job, "routing", "RUNNING", "Worker 已获取任务租约")
    _sync_candidate_generation_card(job)
    db.session.commit()
    return job


def run_courseware_quiz_job(body, dojo, user, *, timeout_seconds=105.0, poll_interval=0.5):
    """Delegate courseware quiz generation to Redis Stream workers without sharing secrets."""
    from ..courseware_quiz import CoursewareQuizError
    from .scope import ScopeError

    request_body = {key: body[key] for key in _COURSEWARE_QUIZ_FIELDS if key in body}
    raw_module = request_body.get("moduleIndex")
    job, _ = enqueue_job(
        owner_id=user.id,
        kind="courseware.quiz.generate",
        idempotency_key=f"courseware-quiz:{user.id}:{dojo.dojo_id}:{secrets.token_hex(12)}",
        payload={"coursewareQuizRequest": request_body, "taskListHidden": True},
        dojo_id=dojo.dojo_id,
        module_index=raw_module if type(raw_module) is int else None,
        priority=15,
        max_attempts=1,
        publish=True,
        commit=True,
    )
    client = None
    try:
        client = _redis()
    except Exception:
        client = None
    done_key = f"{JOB_DONE_KEY_PREFIX}{job.id}"
    deadline = time.monotonic() + float(timeout_seconds)
    current = None
    while time.monotonic() < deadline:
        db.session.rollback()
        current = TeachingJobs.query.filter_by(id=job.id, owner_id=user.id).first()
        if current is not None and current.status in {"SUCCEEDED", "FAILED", "CANCELED"}:
            break
        remaining = max(1, min(5, int(deadline - time.monotonic()) or 1))
        if client is not None and hasattr(client, "blpop"):
            try:
                client.blpop(done_key, timeout=remaining)
                continue
            except Exception:
                client = None
        time.sleep(float(poll_interval))
    else:
        db.session.rollback()
        current = TeachingJobs.query.filter_by(id=job.id, owner_id=user.id).first()

    if current is None or current.status != "SUCCEEDED":
        raise CoursewareQuizError(
            "MODEL_UNAVAILABLE",
            "课件测验生成服务暂时不可用或超时，请稍后重试。",
        )
    result = current.result or {}
    if "coursewareError" in result:
        err = result["coursewareError"] or {}
        raise CoursewareQuizError(
            err.get("code") or "MODEL_UNAVAILABLE",
            err.get("message") or "课件测验生成失败。",
            report=err.get("report") or {},
        )
    if "scopeError" in result:
        raise ScopeError(result["scopeError"])
    if "valueError" in result:
        raise ValueError(result["valueError"])
    if isinstance(result.get("payload"), dict):
        return result["payload"]
    raise CoursewareQuizError("MODEL_UNAVAILABLE", "课件测验生成服务未返回有效结果。")
