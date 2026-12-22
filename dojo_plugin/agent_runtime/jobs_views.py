"""Job view formatting, progress syncing, and cancellation finalization."""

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
    JobCanceled,
    _cancel_native_authoring_compatibility_job,
    _job_cancellation_requested,
    _job_failure_message,
    _native_authoring_batch_outcome,
    _runtime_job_lease_seconds,
    _set_material_job_state,
    _sync_agent_message_status,
    append_job_event,
    assert_job_lease,
)

def _should_append_native_progress_event(latest, stage, status, message):
    return bool(
        latest is None
        or latest.stage != stage
        or latest.status != status
        or latest.message != message
    )


def _course_result_href(job, tab, **extra):
    dojo = Dojos.query.filter_by(dojo_id=job.dojo_id).first() if job.dojo_id else None
    query = {"tab": tab}
    if dojo is not None:
        query["dojo"] = dojo.reference_id
    if job.module_index is not None:
        query["module"] = job.module_index
    query.update(
        {key: value for key, value in extra.items() if value not in (None, "")}
    )
    return f"/teacher/courses?{urlencode(query)}"


def _native_authoring_draft_id(job, result=None):
    payload = job.payload if isinstance(job.payload, dict) else {}
    result = result if isinstance(result, dict) else {}
    draft_id = result.get("draftId") or payload.get("draftId")
    if draft_id:
        return str(draft_id)
    legacy_job_id = result.get("legacyJobId") or payload.get("legacyJobId")
    if not legacy_job_id:
        return None
    legacy_job = LearningAuthoringJobs.query.filter_by(id=legacy_job_id).first()
    return str(legacy_job.draft_id) if legacy_job and legacy_job.draft_id else None


def _job_result_target(job, result=None):
    """Return the single teacher-facing destination for a completed job.

    The worker result remains an auditable machine payload.  This small view
    model deliberately exposes only the destination the teacher needs next.
    """

    payload = job.payload if isinstance(job.payload, dict) else {}
    result = result if isinstance(result, dict) else {}
    kind = str(job.kind or "")

    artifact_id = result.get("artifactId") or payload.get("artifactId")
    materialization_job_id = result.get("materializationJobId")
    if (
        kind in {"candidate.generate", "self.candidate.generate"}
        and artifact_id
        and materialization_job_id
    ):
        return {
            "kind": "link",
            "href": f"/teacher/artifacts/{quote(str(artifact_id), safe='')}",
        }

    candidate_set_id = result.get("candidateSetId") or payload.get("candidateSetId")
    if kind in {"candidate.generate", "self.candidate.generate"} and candidate_set_id:
        return {"kind": "candidate", "candidateSetId": str(candidate_set_id)}

    material_id = result.get("materialId") or payload.get("materialId")
    if kind == "material.analyze" and material_id:
        return {
            "kind": "link",
            "href": _course_result_href(job, "courseware", material=str(material_id)),
        }

    if artifact_id:
        return {
            "kind": "link",
            "href": f"/teacher/artifacts/{quote(str(artifact_id), safe='')}",
        }

    assignment_id = result.get("assignmentId") or payload.get("assignmentId")
    if assignment_id:
        return {
            "kind": "link",
            "href": _course_result_href(job, "labs", assignment=str(assignment_id)),
        }

    challenge_id = result.get("challengeId") or payload.get("challengeId")
    if challenge_id:
        return {
            "kind": "link",
            "href": _course_result_href(job, "labs", challenge=str(challenge_id)),
        }

    if kind == "learning.authoring":
        draft_id = _native_authoring_draft_id(job, result)
        dojo = Dojos.query.filter_by(dojo_id=job.dojo_id).first()
        module = (
            DojoModules.query.filter_by(
                dojo_id=job.dojo_id,
                module_index=job.module_index,
            ).first()
            if job.dojo_id is not None and job.module_index is not None
            else None
        )
        if dojo is not None:
            query = {"dojo": dojo.reference_id, "tab": "questions"}
            if module is not None:
                query["module"] = module.id
            if draft_id:
                query["selectedId"] = str(draft_id)
            else:
                query["tab"] = "jobs"
            return {
                "kind": "link",
                "href": f"/teacher/courses?{urlencode(query)}",
            }
        return {"kind": "link", "href": _course_result_href(job, "labs")}
    if kind == "agent.chat":
        return {"kind": "conversation"}
    if job.dojo_id:
        tab = "labs" if kind.startswith("learning.") else "overview"
        return {"kind": "link", "href": _course_result_href(job, tab)}
    return {"kind": "conversation"}


def _single_candidate_materialization(job, raw_result):
    if job.kind not in {"candidate.generate", "self.candidate.generate"}:
        return None, None
    raw_result = raw_result if isinstance(raw_result, dict) else {}
    raw_result = {key: value for key, value in raw_result.items() if key != "_executionRecovery"}
    candidate_set_id = raw_result.get("candidateSetId") or (job.payload or {}).get(
        "candidateSetId"
    )
    if not candidate_set_id:
        return None, None
    candidate_set = TeachingCandidateSets.query.filter_by(
        id=str(candidate_set_id),
        owner_id=job.owner_id,
    ).first()
    if candidate_set is None:
        return None, None
    generation_mode = str(
        raw_result.get("generationMode")
        or (candidate_set.request_json or {}).get("generationMode")
        or (job.payload or {}).get("generationMode")
        or ""
    ).lower()
    if generation_mode != "single":
        return None, None

    artifact_id = raw_result.get("artifactId")
    if not artifact_id:
        candidate = (
            TeachingArtifactCandidates.query.filter_by(
                candidate_set_id=candidate_set.id,
            )
            .filter(TeachingArtifactCandidates.materialized_artifact_id.isnot(None))
            .order_by(TeachingArtifactCandidates.ordinal)
            .first()
        )
        artifact_id = candidate.materialized_artifact_id if candidate else None
    if not artifact_id:
        return None, None

    child_id = raw_result.get("materializationJobId")
    child = None
    if child_id:
        child = TeachingJobs.query.filter_by(
            id=str(child_id),
            owner_id=job.owner_id,
            kind="artifact.materialize",
        ).first()
    if child is None:
        recent = (
            TeachingJobs.query.filter_by(
                owner_id=job.owner_id,
                kind="artifact.materialize",
            )
            .order_by(TeachingJobs.created.desc())
            .limit(50)
            .all()
        )
        child = next(
            (
                row
                for row in recent
                if (row.payload or {}).get("artifactId") == artifact_id
            ),
            None,
        )
    return str(artifact_id), child


def job_view(job, *, include_payload=False):
    raw_result = job.result
    if isinstance(raw_result, dict) and "_generationCheckpoint" in raw_result:
        checkpoint = raw_result.get("_generationCheckpoint") or {}
        raw_result = {
            "checkpointStage": "generated",
            "requestHash": checkpoint.get("requestHash"),
        }
    raw_result = raw_result if isinstance(raw_result, dict) else {}
    artifact_id, materialization_job = _single_candidate_materialization(
        job, raw_result
    )
    if artifact_id and materialization_job:
        raw_result = {
            **raw_result,
            "artifactId": artifact_id,
            "materializationJobId": materialization_job.id,
        }
    public_result = raw_result
    if isinstance(raw_result.get("files"), list):
        public_result = {
            **raw_result,
            "files": [
                public
                for item in raw_result["files"]
                if (public := public_agent_file(item)) is not None
            ],
        }

    status = job.status
    stage = job.stage
    progress = job.progress
    updated = job.updated
    completed = job.completed
    failure_message = _job_failure_message(job)
    if materialization_job:
        status = materialization_job.status
        stage = materialization_job.stage
        updated = materialization_job.updated
        completed = materialization_job.completed
        failure_message = _job_failure_message(materialization_job)
        if status == "SUCCEEDED":
            progress = 100
        else:
            progress = max(
                50,
                min(99, 50 + int(materialization_job.progress or 0) // 2),
            )

    # ``status`` is the durable source of truth for terminality.  A nested
    # native runner can report its final stage before the outer job has
    # persisted the result payload, card destination and assistant message.
    # Never expose that short (or, after an interrupted finalization, long)
    # window as a completed task with no result to open.
    normalized_status = str(status or "QUEUED").upper()
    if normalized_status in {"QUEUED", "RUNNING", "CANCEL_REQUESTED"}:
        progress = min(99, max(0, int(progress or 0)))
        if str(stage or "").lower() in {"complete", "completed"}:
            stage = "finalizing"

    payload = job.payload if isinstance(job.payload, dict) else {}
    execution = materialization_job or job
    if payload.get("harnessVersion") and not payload.get("harnessInternal"):
        execution = execution_chain(db.session, job)
        if execution.id != job.id:
            status, stage, progress = execution.status, execution.stage, execution.progress
            updated, completed = execution.updated, execution.completed
            failure_message = _job_failure_message(execution)
    execution_payload = execution.payload if isinstance(execution.payload, dict) else {}
    display_title = str(
        raw_result.get("title")
        or payload.get("title")
        or payload.get("brief")
        or payload.get("instruction")
        or ""
    ).strip()[:240]
    result = {
        "id": job.id,
        "kind": job.kind,
        "title": display_title or None,
        "artifactType": (job.payload or {}).get("artifactType"),
        "taskListHidden": bool((job.payload or {}).get("taskListHidden")),
        "harnessRootJobId": payload.get("harnessRootJobId"),
        "harnessInternal": bool(payload.get("harnessInternal")),
        "status": status,
        "stage": stage,
        "progress": progress,
        "traceId": job.trace_id,
        "executionId": execution.trace_id,
        "executionStarted": execution_payload.get("manualRetryStartedAt") or job.created.isoformat() + "Z",
        "dojoId": job.dojo_id,
        "moduleIndex": job.module_index,
        "threadId": job.thread_id,
        "attemptCount": execution.attempt_count,
        "maxAttempts": execution.max_attempts,
        "recovery": public_recovery(execution),
        "result": public_result,
        "error": failure_message,
        "failureMessage": failure_message,
        "created": job.created.isoformat() + "Z",
        "updated": updated.isoformat() + "Z",
        "completed": completed.isoformat() + "Z" if completed else None,
        "resultTarget": _job_result_target(job, raw_result),
    }
    if job.kind in {"learning.authoring", "learning.solution"}:
        result["modelRoute"] = {
            "route": "aisecedu-native-validation",
            "requiredModel": None,
            "actualModel": None,
            "degraded": False,
        }
        if job.kind == "learning.authoring":
            payload = job.payload if isinstance(job.payload, dict) else {}
            try:
                batch_index = min(5, max(1, int(payload.get("batchIndex") or 1)))
            except (TypeError, ValueError):
                batch_index = 1
            try:
                batch_count = max(batch_index, int(payload.get("batchCount") or 1))
            except (TypeError, ValueError):
                batch_count = batch_index
            result["batch"] = {
                "id": str(payload.get("batchId") or "")[:128] or None,
                "index": batch_index,
                "count": min(5, batch_count),
                "topic": str(payload.get("batchTopic") or "")[:80] or None,
            }
    else:
        predicted = route_model(
            job.kind,
            prompt=str(
                (job.payload or {}).get("prompt")
                or (job.payload or {}).get("instruction")
                or ""
            ),
            payload=job.payload or {},
            allow_degraded=bool((job.payload or {}).get("allowDegraded")),
        )
        invocation = (
            ModelInvocations.query.filter_by(job_id=job.id)
            .order_by(ModelInvocations.created.desc())
            .first()
        )
        result["modelRoute"] = {
            "route": predicted["route"],
            "requiredModel": predicted["required_model"],
            "actualModel": (
                invocation.actual_model if invocation else predicted["actual_model"]
            ),
            "provider": invocation.provider if invocation else predicted["provider"],
            "degraded": bool(invocation.degraded if invocation else False),
            "invocationStatus": invocation.status if invocation else None,
            "usage": invocation.usage if invocation else None,
            "latencyMs": invocation.latency_ms if invocation else None,
        }
    if include_payload:
        result["payload"] = job.payload
    return result


def _sync_candidate_generation_card(job, presented=None):
    if job.kind not in {"candidate.generate", "self.candidate.generate"}:
        return
    candidate_set_id = (job.payload or {}).get("candidateSetId")
    if not candidate_set_id:
        return
    raw_result = job.result if isinstance(job.result, dict) else {}
    presented = presented or {
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "result": raw_result,
        "resultTarget": _job_result_target(job, raw_result),
        "failureMessage": _job_failure_message(job),
    }
    terminal = str(presented.get("status") or "").upper()
    card_status = (
        "READY"
        if terminal == "SUCCEEDED"
        else "FAILED"
        if terminal == "FAILED"
        else "CANCELED"
        if terminal == "CANCELED"
        else "GENERATING"
    )
    result = (
        presented.get("result") if isinstance(presented.get("result"), dict) else {}
    )
    synced_message_ids = set()
    for card in ConversationCards.query.filter_by(
        object_type="candidate_set",
        object_id=str(candidate_set_id),
    ).all():
        card.state = {
            **(card.state or {}),
            "status": card_status,
            "jobId": job.id,
            "stage": presented.get("stage"),
            "progress": presented.get("progress"),
            "artifactId": result.get("artifactId")
            or (card.state or {}).get("artifactId"),
            "resultTarget": presented.get("resultTarget"),
            "failureMessage": presented.get("failureMessage"),
        }
        if terminal in {"FAILED", "CANCELED"}:
            card.actions = ["open", "retry"]
        elif terminal == "SUCCEEDED":
            card.actions = ["open"]
        elif terminal != "SUCCEEDED":
            card.actions = ["open", "cancel"]
        message = card.message
        if message is None or message.id in synced_message_ids:
            continue
        synced_message_ids.add(message.id)
        pending = terminal not in {"SUCCEEDED", "FAILED", "CANCELED"}
        presentation = (
            "result"
            if terminal == "SUCCEEDED"
            else "error"
            if terminal == "FAILED"
            else "canceled"
            if terminal == "CANCELED"
            else "activity"
        )
        message.metadata_json = {
            **(message.metadata_json or {}),
            "pending": pending,
            "presentation": presentation,
            "jobId": job.id,
            "jobKind": job.kind,
            "jobStatus": terminal,
            "failed": terminal == "FAILED",
        }
        if terminal == "SUCCEEDED":
            message.content = "生成结果已准备好。"
        elif terminal == "FAILED":
            message.content = presented.get("failureMessage") or (
                "这项任务未完成，系统没有产生可用结果。"
            )
        elif terminal == "CANCELED":
            message.content = "任务已取消。"


def _sync_parent_generation_state(materialization_job):
    parent_id = (materialization_job.payload or {}).get("parentGenerationJobId")
    if not parent_id:
        return
    parent = TeachingJobs.query.filter_by(
        id=str(parent_id),
        owner_id=materialization_job.owner_id,
        kind="candidate.generate",
    ).first()
    if parent is None:
        return
    artifact_id = (materialization_job.payload or {}).get("artifactId")
    candidate_set_id = (materialization_job.payload or {}).get("candidateSetId") or (
        parent.payload or {}
    ).get("candidateSetId")
    parent_result = parent.result if isinstance(parent.result, dict) else {}
    if "_generationCheckpoint" not in parent_result:
        parent.result = {
            **parent_result,
            "candidateSetId": candidate_set_id,
            "generationMode": "single",
            "artifactId": artifact_id,
            "materializationJobId": materialization_job.id,
        }

    presented = job_view(parent)
    terminal = str(presented["status"] or "").upper()
    for card in ConversationCards.query.filter_by(
        object_type="job",
        object_id=parent.id,
    ).all():
        card.state = {
            **(card.state or {}),
            "status": presented["status"],
            "stage": presented["stage"],
            "progress": presented["progress"],
            "resultTarget": presented["resultTarget"],
            "error": presented["failureMessage"],
            "failureMessage": presented["failureMessage"],
        }
        card.actions = (
            ["open", "result"]
            if terminal == "SUCCEEDED"
            else ["open", "retry"]
            if terminal in {"FAILED", "CANCELED"}
            else ["open"]
        )

    if candidate_set_id:
        _sync_candidate_generation_card(parent, presented)
        for card in ConversationCards.query.filter_by(
            object_type="candidate_set",
            object_id=str(candidate_set_id),
        ).all():
            card.state = {
                **(card.state or {}),
                "artifactId": artifact_id,
                "materializationJobId": materialization_job.id,
            }
            if terminal == "SUCCEEDED":
                card.actions = ["open"]

    if terminal in {"FAILED", "CANCELED"} and artifact_id:
        artifact = TeachingArtifacts.query.filter_by(
            id=str(artifact_id),
            owner_id=materialization_job.owner_id,
        ).first()
        if artifact is not None and artifact.status == "GENERATING":
            artifact.status = "FAILED" if terminal == "FAILED" else "CANCELED"

    if parent.action_id:
        action = TeachingAgentActions.query.filter_by(id=parent.action_id).first()
        if action:
            if terminal == "SUCCEEDED":
                action.status = "SUCCEEDED"
                action.completed = materialization_job.completed
                action.error = None
            elif terminal in {"FAILED", "CANCELED"}:
                action.status = "FAILED"
                action.completed = materialization_job.completed
                action.error = presented["failureMessage"]
            else:
                action.status = "PENDING"
                action.completed = None
            action.result = {
                **(action.result or {}),
                "artifactId": artifact_id,
                "materializationJobId": materialization_job.id,
            }


def job_events_view(job_id, after_sequence=0, *, limit=None):
    hidden_detail_keys = {
        "error",
        "exception",
        "stack",
        "traceback",
        "model",
        "actualmodel",
        "provider",
        "route",
        "requestid",
        "requesthash",
        "traceid",
    }

    def public_details(value, path=()):
        if isinstance(value, dict):
            return {
                key: "[REDACTED]" if any(part in str(key).lower() for part in SENSITIVE_KEYS) else public_details(item, (*path, key))
                for key, item in value.items()
                if str(key).replace("_", "").lower() not in hidden_detail_keys
            }
        if isinstance(value, list):
            return [public_details(item, path) for item in value]
        if isinstance(value, str):
            live_text = bool(path) and path[0] == "agentRun"
            return redact_text(value, limit=len(value) if live_text else 1000)
        return value

    def public_message(event):
        if str(event.status or "").upper() == "FAILED":
            return "这一步未完成，系统没有产生可用结果。"
        message = str(event.message or "")
        message = re.sub(
            r"调用\s*OpenMAIC(?:（[^）]*）)?",
            "正在生成教学内容",
            message,
            flags=re.IGNORECASE,
        )
        return (
            message.replace("玄甲原生题目", "CTF 实践题")
            .replace("OpenMAIC", "生成服务")
            .replace("模型", "智能体")
            .replace("Dojo", "课程")
            .replace("Studio", "内容管理")
        )

    query = TeachingJobEvents.query.filter_by(job_id=job_id).filter(
        TeachingJobEvents.sequence > after_sequence,
    ).order_by(TeachingJobEvents.sequence)
    if limit is not None:
        query = query.limit(max(1, int(limit)))
    return [
        {
            "sequence": event.sequence,
            "stage": event.stage,
            "status": event.status,
            "message": public_message(event),
            "details": public_details(event.details or {}),
            "created": event.created.isoformat() + "Z",
        }
        for event in query.all()
    ]


def heartbeat(
    job,
    *,
    stage,
    progress,
    message,
    step_index=None,
    step_total=None,
    artifact_type=None,
    title=None,
):
    refreshed = assert_job_lease(job)
    if _job_cancellation_requested(refreshed):
        raise JobCanceled("Task cancellation requested")
    now = datetime.datetime.utcnow()
    refreshed.stage = stage
    refreshed.progress = progress
    refreshed.heartbeat = now
    refreshed.lease_expires = now + datetime.timedelta(seconds=_runtime_job_lease_seconds(refreshed))
    refreshed.updated = now
    append_job_event(refreshed, stage, "RUNNING", message)
    _sync_candidate_generation_card(refreshed)
    db.session.commit()
    if getattr(refreshed, "thread_id", None):
        try:
            from .stream_bus import publish_tool_progress

            payload = refreshed.payload if isinstance(refreshed.payload, dict) else {}
            demo_spec = payload.get("interactiveDemo") if isinstance(payload.get("interactiveDemo"), dict) else {}
            resolved_type = artifact_type or demo_spec.get("artifactType") or payload.get("artifactType")
            resolved_title = title or demo_spec.get("title") or payload.get("title")
            event_payload = {
                "callId": refreshed.id,
                "jobId": refreshed.id,
                "stage": stage,
                "label": message,
                "message": message,
                "progress": int(progress or 0),
                "percent": int(progress or 0),
            }
            if step_index is not None:
                event_payload["stepIndex"] = int(step_index)
            if step_total is not None:
                event_payload["stepTotal"] = int(step_total)
            if resolved_type:
                event_payload["artifactType"] = str(resolved_type)
            if resolved_title:
                event_payload["title"] = str(resolved_title)
            publish_tool_progress(
                refreshed.thread_id,
                event_payload,
                run_id=refreshed.id,
                turn_message_id=payload.get("assistantMessageId"),
            )
        except Exception:
            pass
    return refreshed


def _sync_native_authoring_batch_action(job):
    """Aggregate a multi-CTF action without letting the last child win.

    Every native authoring job remains independently retryable and visible.
    The shared action becomes terminal only after every child is terminal, so
    a late success cannot hide a failed sibling (or vice versa).
    """

    if job.kind != "learning.authoring" or not job.action_id:
        return
    action = TeachingAgentActions.query.filter_by(id=job.action_id).first()
    if action is None:
        return
    action_result = dict(action.result or {})
    raw_ids = action_result.get("formalJobIds")
    if not isinstance(raw_ids, list) or len(raw_ids) <= 1:
        return
    job_ids = [str(item) for item in raw_ids if str(item or "").strip()]
    rows = TeachingJobs.query.filter(TeachingJobs.id.in_(job_ids)).all()
    rows_by_id = {row.id: row for row in rows}
    if len(rows_by_id) != len(job_ids):
        action.status = "PENDING"
        action.completed = None
        return
    terminal = {"SUCCEEDED", "FAILED", "CANCELED"}
    statuses = [str(rows_by_id[job_id].status or "").upper() for job_id in job_ids]
    action_status, batch_status = _native_authoring_batch_outcome(statuses)
    outcomes = []
    for job_id in job_ids:
        child = rows_by_id[job_id]
        child_result = child.result if isinstance(child.result, dict) else {}
        child_payload = child.payload if isinstance(child.payload, dict) else {}
        legacy_job_id = child_result.get("legacyJobId") or child_payload.get(
            "legacyJobId"
        )
        draft_id = _native_authoring_draft_id(child, child_result)
        result_target = _job_result_target(
            child,
            {**child_result, "draftId": draft_id},
        )
        outcomes.append(
            {
                "jobId": child.id,
                "status": child.status,
                "draftId": draft_id,
                "title": (
                    child_result.get("title")
                    or child_payload.get("title")
                    or child_payload.get("batchTopic")
                    or "题目草稿"
                ),
                "batchId": child_payload.get("batchId"),
                "batchIndex": child_payload.get("batchIndex"),
                "batchCount": child_payload.get("batchCount"),
                "batchTopic": child_payload.get("batchTopic"),
                "manageUrl": (
                    result_target.get("href")
                    if result_target.get("kind") == "link"
                    else None
                ),
                "legacyJobId": legacy_job_id,
                "validation": child_result.get("validation"),
                "error": _job_failure_message(child),
            }
        )
    batch = TeachingGenerationBatches.query.filter_by(action_id=action.id).first()
    if batch is None:
        batch_id = str((job.payload or {}).get("batchId") or "").strip()
        if batch_id:
            batch = TeachingGenerationBatches.query.filter_by(
                id=batch_id,
                owner_id=job.owner_id,
            ).first()
    batch_items = {item.task_id: item for item in (batch.items if batch else [])}
    now = datetime.datetime.utcnow()
    for outcome in outcomes:
        batch_item = batch_items.get(outcome["jobId"])
        if batch_item is None:
            continue
        child = rows_by_id[outcome["jobId"]]
        child_status = str(child.status or "QUEUED").upper()
        child_stage = str(child.stage or "queued").lower()
        if child_status == "SUCCEEDED":
            item_status = "NEEDS_REVIEW"
        elif child_status == "FAILED":
            item_status = "FAILED"
        elif child_status == "CANCELED":
            item_status = "CANCELED"
        elif "valid" in child_stage or "review" in child_stage or "build" in child_stage:
            item_status = "VALIDATING"
        elif child_status == "RUNNING":
            item_status = "GENERATING"
        else:
            item_status = "QUEUED"
        batch_item.status = item_status
        batch_item.draft_id = outcome.get("draftId") or batch_item.draft_id
        batch_item.validation = scrub_payload(outcome.get("validation") or {})
        batch_item.error = outcome.get("error")
        batch_item.updated = now
        batch_item.completed = child.completed if child_status in terminal else None

    created_count = sum(bool(row.get("draftId")) for row in outcomes)
    validated_count = sum(
        row["status"] == "SUCCEEDED" and bool(row.get("draftId"))
        for row in outcomes
    )
    failed_count = sum(row["status"] in {"FAILED", "CANCELED"} for row in outcomes)
    if batch is not None:
        batch.counts = {
            "requested": batch.requested_count,
            "created": created_count,
            "validated": validated_count,
            "failed": failed_count,
        }
        if all(status in terminal for status in statuses):
            if validated_count == batch.requested_count:
                batch.status = "NEEDS_REVIEW"
            elif created_count or validated_count:
                batch.status = "PARTIAL_SUCCESS"
            elif all(status == "CANCELED" for status in statuses):
                batch.status = "CANCELED"
                batch.canceled = now
            else:
                batch.status = "FAILED"
            batch.completed = max(
                (
                    rows_by_id[job_id].completed
                    for job_id in job_ids
                    if rows_by_id[job_id].completed
                ),
                default=now,
            )
        elif any(status == "RUNNING" for status in statuses):
            batch.status = (
                "VALIDATING"
                if any(
                    "valid" in str(rows_by_id[job_id].stage or "").lower()
                    or "build" in str(rows_by_id[job_id].stage or "").lower()
                    for job_id in job_ids
                )
                else "GENERATING"
            )
            batch.completed = None
        else:
            batch.status = "QUEUED"
            batch.completed = None
        batch.updated = now
    action.result = {
        **action_result,
        "batchResults": outcomes,
        "draftIds": [
            row["draftId"] for row in outcomes if row.get("draftId")
        ],
        "completedCount": sum(status in terminal for status in statuses),
        "requestedCount": len(job_ids),
        "createdCount": created_count,
        "validatedCount": validated_count,
        "succeededCount": sum(status == "SUCCEEDED" for status in statuses),
        "failedCount": failed_count,
        "canceledCount": sum(status == "CANCELED" for status in statuses),
        "batchStatus": batch_status,
        "taskStatus": (
            str(batch.status or "").lower()
            if batch is not None
            else "partial_success"
            if batch_status == "PARTIAL"
            else "needs_review"
            if batch_status == "SUCCEEDED"
            else "failed"
            if batch_status == "FAILED"
            else "generating"
        ),
    }
    if action_status == "PENDING":
        action.status = "PENDING"
        action.error = None
        action.completed = None
        return
    failed = [row for row in outcomes if row["status"] in {"FAILED", "CANCELED"}]
    action.status = action_status
    if action_status == "FAILED":
        action.status = "FAILED"
        action.error = f"批次中有 {len(failed)} 项未完成构建或可用性验证。"
    else:
        action.error = None
    action.completed = max(
        (rows_by_id[job_id].completed for job_id in job_ids if rows_by_id[job_id].completed),
        default=datetime.datetime.utcnow(),
    )


def _finalize_canceled_job(job, message):
    now = datetime.datetime.utcnow()
    job.status = "CANCELED"
    job.stage = "canceled"
    job.completed = now
    job.updated = now
    job.error = None
    job.lease_owner = None
    job.lease_expires = None
    close_canceled_model_calls(job)
    finish_command_job(job, 'CANCELED')
    _set_material_job_state(job, "CANCELED")
    _cancel_native_authoring_compatibility_job(job)
    append_job_event(job, "canceled", "CANCELED", message)
    for card in ConversationCards.query.filter_by(
        object_type="job", object_id=job.id
    ).all():
        card.state = {
            **(card.state or {}),
            "status": "CANCELED",
            "stage": "canceled",
            "progress": job.progress,
            "error": None,
            "failureMessage": None,
        }
        card.actions = ["open", "retry"]
    _sync_candidate_generation_card(job)
    _sync_parent_generation_state(job)
    _sync_agent_message_status(job)
    _sync_native_authoring_batch_action(job)
