"""Stream worker processing loop, recovery, and job dispatch."""

import datetime
import hashlib
import importlib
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
from . import course_policy, grading_turn, ordinary_courseware, teacher_dsh_chat, teaching_workshop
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
    GROUP,
    JobCanceled,
    JobLeaseLost,
    PermanentJobError,
    RetryableJobError,
    STREAM,
    SUPPORTED_STREAMS,
    WORKER_LIVENESS_TTL_SECONDS,
    _agent_message_for_job,
    _clear_worker_liveness,
    _job_cancellation_requested,
    _job_failure_message,
    _new_worker_id,
    _notify_job_done,
    _owned_job_attempt,
    _persist_agent_failure_message,
    _redis,
    _running_job_recovery_reason,
    _safe_error,
    _set_material_job_state,
    _start_worker_liveness_heartbeat,
    _stream_for_job,
    _sync_agent_message_status,
    _worker_liveness_state,
    append_job_event,
    logger,
)
from .stream_bus import (
    clear_fast_job_cancel,
    is_fast_job_canceled,
    pop_live_turn_accumulator,
    publish_canvas_revision_created,
    publish_message_delta,
    publish_message_done,
    publish_stream_aborted,
    publish_stream_error,
    publish_tool_progress,
)
from .jobs_views import (
    _finalize_canceled_job,
    _sync_candidate_generation_card,
    _sync_native_authoring_batch_action,
    _sync_parent_generation_state,
    heartbeat,
    job_view,
)
from .jobs_payloads import (
    _index_material_on_worker,
    _invoke_agent_runtime,
    _ordinary_teaching_job_scope,
    _prepare_model_request,
    _record_invocation,
    _record_runtime_dispatch,
    _record_runtime_response,
    _recover_runtime_response,
    _require_ordinary_material_question,
    _runtime_json_bytes,
    _runtime_request_body,
    _runtime_request_digest,
    _validate_ordinary_teaching_receipt,
)
from .jobs_queue import (
    _acquire_job,
    publish_pending_outbox,
)
from .jobs_persistence import (
    _execute_courseware_quiz_job,
    _execute_local_job,
    _persist_result,
    _workshop_result,
    _workshop_simulation_revision,
)

def _execute_sandbox_verify_job(job):
    pkg = __package__ or "dojo_plugin.agent_runtime"
    mod = importlib.import_module(f"{pkg}.sandbox_dryrun")
    for fn_name in ("execute_sandbox_verify", "run_sandbox_verify", "run_sandbox_dryrun", "verify_artifact_in_sandbox"):
        fn = getattr(mod, fn_name, None)
        if callable(fn):
            return fn(job) or {}
    raise PermanentJobError("Sandbox dry-run runner does not expose a callable entry point")


def _sync_live_stream_and_message_on_success(job, compact_result, accumulator):
    if not job.thread_id:
        return None
    message = _agent_message_for_job(job)
    artifact_bindings = []
    artifact_id = (compact_result or {}).get("artifactId") if isinstance(compact_result, dict) else None
    revision_id = (compact_result or {}).get("revisionId") if isinstance(compact_result, dict) else None
    revision_num = (compact_result or {}).get("revision") if isinstance(compact_result, dict) else None
    if artifact_id and not revision_id and revision_num:
        rev_row = TeachingArtifactRevisions.query.filter_by(
            artifact_id=str(artifact_id),
            revision=int(revision_num),
        ).first()
        if rev_row is not None:
            revision_id = rev_row.id
    artifact_type = compact_result.get("artifactType") if isinstance(compact_result, dict) else None
    artifact_title = compact_result.get("title") if isinstance(compact_result, dict) else None
    preview_url = compact_result.get("previewUrl") if isinstance(compact_result, dict) else None
    download_url = compact_result.get("downloadUrl") if isinstance(compact_result, dict) else None
    auto_validation = compact_result.get("autoValidation") if isinstance(compact_result, dict) else None
    auto_open_canvas = (
        compact_result.get("autoOpenCanvas")
        if isinstance(compact_result, dict) and "autoOpenCanvas" in compact_result
        else None
    )
    if message is not None:
        message.status = "COMPLETED"
        if accumulator is not None:
            trace = accumulator.to_reasoning_trace(completed=True)
            if trace:
                message.reasoning_trace_json = trace
            if accumulator.tool_calls:
                message.tool_calls_json = list(accumulator.tool_calls)
        if revision_id:
            message.artifact_revision_id = str(revision_id)
            rev_row = TeachingArtifactRevisions.query.filter_by(id=str(revision_id)).first()
            if rev_row is not None and rev_row.source_message_id is None:
                rev_row.source_message_id = message.id
            if rev_row is not None:
                art_row = TeachingArtifacts.query.filter_by(id=str(rev_row.artifact_id)).first()
                if art_row is not None:
                    artifact_type = artifact_type or art_row.artifact_type
                    artifact_title = artifact_title or art_row.title
                if not preview_url:
                    preview_url = f"/pwncollege_api/v1/teaching/artifacts/{rev_row.artifact_id}/preview?revision={int(rev_row.revision)}"
                if auto_validation is None:
                    existing_val = rev_row.validation if isinstance(rev_row.validation, dict) else {}
                    auto_validation = existing_val.get("autoValidation")
                    if auto_validation is None and artifact_type:
                        auto_validation = teaching_workshop.auto_validation_for_artifact(
                            artifact_type,
                            rev_row.content,
                            render_evidence=existing_val.get("renderEvidence"),
                            sandbox_report=getattr(rev_row, "sandbox_verify_report_json", None),
                        )
                        rev_row.validation = {**existing_val, "autoValidation": auto_validation}
                if auto_open_canvas is None and artifact_type in {"grade-sheet", "simulation", "attack-defense-scene"}:
                    auto_open_canvas = False
                binding = {
                    "artifactId": str(rev_row.artifact_id),
                    "revisionId": str(rev_row.id),
                    "revisionNumber": int(rev_row.revision),
                    "previewUrl": preview_url,
                }
                if artifact_type:
                    binding["artifactType"] = str(artifact_type)
                if artifact_title:
                    binding["title"] = str(artifact_title)
                if download_url:
                    binding["downloadUrl"] = str(download_url)
                if auto_validation is not None:
                    binding["autoValidation"] = auto_validation
                if auto_open_canvas is False:
                    binding["autoOpenCanvas"] = False
                artifact_bindings.append(binding)
                message.metadata_json = {
                    **(message.metadata_json or {}),
                    "artifactBindings": list(artifact_bindings),
                }
        thread = TeachingAgentThreads.query.filter_by(id=job.thread_id).first()
        if thread is not None:
            thread.active_leaf_message_id = message.id
            if artifact_id:
                thread.active_artifact_id = str(artifact_id)
            if revision_num:
                thread.active_artifact_revision = int(revision_num)
    done_metadata = {}
    if auto_open_canvas is False:
        done_metadata["autoOpenCanvas"] = False
    if preview_url:
        done_metadata["previewUrl"] = preview_url
    if auto_validation is not None:
        done_metadata["autoValidation"] = auto_validation
    if isinstance(compact_result, dict) and compact_result.get("questions"):
        done_metadata["questions"] = compact_result["questions"]
    if isinstance(compact_result, dict) and compact_result.get("deliverableFiles"):
        done_metadata["deliverableFiles"] = compact_result["deliverableFiles"]
    return {
        "messageId": message.id if message is not None else None,
        "content": message.content if message is not None else (compact_result.get("answer") if isinstance(compact_result, dict) else ""),
        "artifactBindings": artifact_bindings,
        "artifactId": artifact_id,
        "revisionId": revision_id,
        "revisionNumber": revision_num,
        "artifactType": artifact_type,
        "title": artifact_title,
        "previewUrl": preview_url,
        "downloadUrl": download_url,
        "autoValidation": auto_validation,
        "autoOpenCanvas": auto_open_canvas,
        "metadata": done_metadata or None,
    }


def _emit_post_commit_success_stream(job, sync_info, accumulator):
    if not job.thread_id:
        return
    msg_id = (sync_info or {}).get("messageId")
    content = str((sync_info or {}).get("content") or "")
    if (
        job.kind == "agent.chat"
        and content
        and (accumulator is None or not accumulator.streamed_markdown)
    ):
        publish_message_delta(job.thread_id, content, run_id=job.id, turn_message_id=msg_id)
    if (sync_info or {}).get("artifactId") and (sync_info or {}).get("revisionId"):
        rev_payload = {
            "artifactId": str(sync_info["artifactId"]),
            "revisionId": str(sync_info["revisionId"]),
            "revisionNumber": int(sync_info.get("revisionNumber") or 1),
            "sourceMessageId": msg_id,
        }
        if sync_info.get("artifactType"):
            rev_payload["artifactType"] = str(sync_info["artifactType"])
        if sync_info.get("title"):
            rev_payload["title"] = str(sync_info["title"])
        if sync_info.get("previewUrl"):
            rev_payload["previewUrl"] = str(sync_info["previewUrl"])
        if sync_info.get("downloadUrl"):
            rev_payload["downloadUrl"] = str(sync_info["downloadUrl"])
        if sync_info.get("autoValidation") is not None:
            rev_payload["autoValidation"] = sync_info["autoValidation"]
        if sync_info.get("autoOpenCanvas") is False:
            rev_payload["autoOpenCanvas"] = False
        publish_canvas_revision_created(
            job.thread_id,
            rev_payload,
            run_id=job.id,
            turn_message_id=msg_id,
        )
    done_payload = {
        "status": "COMPLETED",
        "finalContentSha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "activeLeafMessageId": msg_id,
        "artifactBindings": (sync_info or {}).get("artifactBindings") or [],
    }
    if (sync_info or {}).get("metadata"):
        done_payload["metadata"] = sync_info["metadata"]
    publish_message_done(
        job.thread_id,
        done_payload,
        run_id=job.id,
        turn_message_id=msg_id,
    )


def _persist_aborted_turn_and_emit(job, accumulator):
    partial_text = accumulator.streamed_markdown if accumulator is not None else ""
    msg_id = accumulator.turn_message_id if accumulator is not None else None
    if job.thread_id:
        message = _agent_message_for_job(job)
        if message is not None:
            msg_id = message.id
            message.status = "ABORTED"
            if partial_text:
                message.content = partial_text
            if accumulator is not None:
                trace = accumulator.to_reasoning_trace(aborted=True)
                if trace:
                    message.reasoning_trace_json = trace
                if accumulator.tool_calls:
                    message.tool_calls_json = list(accumulator.tool_calls)
            message.metadata_json = {
                **(message.metadata_json or {}),
                "pending": False,
                "presentation": "canceled",
                "jobStatus": "CANCELED",
                "turnStatus": "aborted",
                "persistedChars": len(partial_text),
            }
    db.session.commit()
    clear_fast_job_cancel(job.id)
    if job.thread_id:
        publish_stream_aborted(
            job.thread_id,
            reason="USER_STOP",
            persisted_chars=len(partial_text),
            partial_revision_saved=False,
            run_id=job.id,
            turn_message_id=msg_id,
        )


def process_job(job_id, *, worker_id=None):
    worker_id = worker_id or _new_worker_id()
    job = _acquire_job(job_id, worker_id)
    if job is None:
        return False
    # Capture immutable values before any ORM refresh can observe a replacement
    # worker or retry. The attempt count also fences automatic same-trace retries.
    identity = (worker_id, job.trace_id, job.attempt_count)
    job._execution_identity = identity
    payload_obj = job.payload or {}
    scoped_course = course_policy.configured()
    project_kind = course_policy.classify(job.kind, payload_obj)
    text_turn = job.kind == "agent.chat" and teacher_dsh_chat.PIN in payload_obj
    route = None
    failed_model_meta = {}
    try:
        if job.kind == 'rainier.submit':
            from ..rainier import send_submission
            compact_result = send_submission(job)
        elif job.kind == 'coding.review':
            from ..coding_grading import execute_review
            job = heartbeat(job, stage='reviewing', progress=30, message='依据固定源码与核验量规评价代码')
            compact_result = execute_review(job)
        elif job.kind == 'coursework.grade':
            from ..coursework import grade_submission_by_id
            job = heartbeat(job, stage='grading', progress=30, message='正在完成主观题智能批改')
            compact_result = grade_submission_by_id(payload_obj.get('submissionId')) or {}
        elif str(job.kind or '').startswith('grading.'):
            from ..grading.worker_handlers import dispatch_grading_job
            compact_result = dispatch_grading_job(job, heartbeat=heartbeat)
        elif job.kind == 'learning.solution_prefetch':
            from ..learning.solution_prefetch import execute_solution_prefetch
            compact_result = {"prefetched": bool(execute_solution_prefetch(payload_obj.get('attemptId')))}
        elif job.kind == 'learning.tutor.stream':
            from ..learning.tutor_stream import execute_tutor_stream_job
            compact_result = execute_tutor_stream_job(job)
        elif job.kind == 'learning.guide.stream':
            from ..learning.tutor_stream import execute_guide_stream_job
            compact_result = execute_guide_stream_job(job)
        elif job.kind == "artifact.sandbox_verify":
            job = heartbeat(job, stage="sandbox_verify", progress=25, message="正在执行出题规范与隔离沙箱夺旗验题")
            if job.thread_id:
                publish_tool_progress(
                    job.thread_id,
                    {"callId": job.id, "jobId": job.id, "stage": "sandbox_verify", "progress": 25, "message": "正在执行出题规范与隔离沙箱夺旗验题"},
                    run_id=job.id,
                )
            compact_result = _execute_sandbox_verify_job(job)
        elif job.kind in COMMAND_JOB_KINDS:
            compact_result = execute_command(job)
        elif project_kind == "grading-turn" or (job.kind == "agent.chat" and grading_turn.PIN in payload_obj):
            compact_result = grading_turn.execute_grading_turn(job)
        elif project_kind == "interactive-demo" or (job.kind == "agent.chat" and teaching_workshop.DEMO_PIN in payload_obj):
            compact_result = teaching_workshop.execute_interactive_demo_turn(job)
        elif project_kind == "workshop":
            compact_result = _workshop_result(job)
        elif project_kind == "workshop-revision":
            compact_result = _workshop_simulation_revision(job)
        elif project_kind == "material-index":
            job = heartbeat(job, stage="extracting", progress=25, message="正在提取课程资料文本并建立索引")
            response = _index_material_on_worker(job, payload_obj)
            job = _owned_job_attempt(job_id, identity)
            compact_result = _persist_result(job, response["result"])
        elif project_kind == "courseware-quiz" or job.kind == "courseware.quiz.generate":
            job = heartbeat(job, stage="generating", progress=25, message="正在依据课件生成测验题")
            compact_result = _execute_courseware_quiz_job(job)
        elif job.kind == "agent.advance":
            compact_result = advance_turn(job)
        elif job.kind in {"learning.authoring", "learning.solution"}:
            job = heartbeat(
                job,
                stage="native-authoring",
                progress=20,
                message=(
                    "构建 CTF 实践题并执行独立验证"
                    if job.kind == "learning.authoring"
                    else "执行玄甲隔离环境解题验证"
                ),
            )
            compact_result = _execute_local_job(job)
        else:
            scoped_courseware = ordinary_courseware.is_courseware(job)
            if text_turn:
                admitted = accepted_input(job)
                if not admitted or teacher_dsh_chat.PIN not in admitted["payload"]:
                    raise PermanentJobError("找不到已接收的教学问答输入。")
                payload, model_route = teacher_dsh_chat.execution_input(job, admitted["payload"])
                frozen = prepared_input(job)
                if frozen is None:
                    frozen = freeze_prepared(job, payload, model_route)
                runtime_payload, route = frozen["payload"], frozen["modelRoute"]
                if route != model_route or runtime_payload != payload:
                    raise PermanentJobError("教学问答的输入版本已经变化，请重新发起。")
                db.session.commit()
            else:
                if scoped_courseware:
                    runtime_payload, route = ordinary_courseware.prepare(job)
                else:
                    if scoped_course:
                        course_policy.require_inputs(payload_obj)
                    runtime_payload, route = _prepare_model_request(job)
                if scoped_course and not scoped_courseware:
                    if route.get("degraded"):
                        raise PermanentJobError("普通教学项目的指定执行路径不可用。")
                    if (
                        route["route"] not in course_policy.ROUTES
                        and not (
                            job.kind == "agent.chat"
                            or runtime_payload.get("chatBackend") == "upstream"
                            or runtime_payload.get("v4UnifiedDispatch")
                            or project_kind is not None
                        )
                    ):
                        raise PermanentJobError("普通教学项目的指定执行路径不可用。")
                    course_policy.require_inputs(runtime_payload)
                    teacher_dsh_chat.validate_prompt(runtime_payload.get("prompt") or runtime_payload.get("requestPrompt")
                                                     or runtime_payload.get("instruction"))
            debate_candidate = job.kind == "candidate.generate" and route.get("route") == UPSTREAM_DEBATE_CANDIDATE_ROUTE
            checkpoint = (
                (job.result or {}).get("_generationCheckpoint")
                if isinstance(job.result, dict)
                else None
            )
            checkpoint_matches = (
                isinstance(checkpoint, dict)
                and checkpoint.get("requestHash") == route["request_hash"]
                and isinstance(checkpoint.get("result"), dict)
                and isinstance(checkpoint.get("model"), dict)
            )
            lesson_revision = (job.kind == "artifact.revise" and "ordinaryLessonPlanRevisionModel" in runtime_payload)
            if lesson_revision and checkpoint is not None and not checkpoint_matches:
                raise PermanentJobError("普通教案修订的模型请求已变化，请重新发起。")
            if debate_candidate and checkpoint is not None and not checkpoint_matches:
                raise PermanentJobError("普通辩论候选的模型请求已变化，请重新发起。")
            if checkpoint_matches:
                if "ordinaryMaterialQuestion" in runtime_payload:
                    _require_ordinary_material_question(job, runtime_payload)
                response = {
                    "result": checkpoint["result"],
                    "model": checkpoint["model"],
                }
                job = heartbeat(
                    job,
                    stage="persisting",
                    progress=70,
                    message="恢复已完成的模型生成检查点",
                )
            else:
                started = None
                response = _recover_runtime_response(job, route, runtime_payload)
                if response is not None:
                    job = heartbeat(
                        job, stage="persisting", progress=70,
                        message="从会话事件恢复已收到的模型服务结果",
                    )
                else:
                    job = heartbeat(
                        job,
                        stage="planning" if job.kind == "agent.chat" else "generating",
                        progress=20,
                        message=(
                            "正在准备教学对话回复"
                            if job.kind == "agent.chat"
                            else "正在生成教学内容"
                        ),
                    )
                    started = time.monotonic()
                    if text_turn:
                        body = _runtime_request_body(job, route, runtime_payload)
                        _record_runtime_dispatch(job, body, _runtime_json_bytes(body))
                        response = teacher_dsh_chat.invoke(runtime_payload, route, job=job)
                    elif scoped_courseware:
                        response = ordinary_courseware.invoke(job, runtime_payload, route)
                    elif job.kind == "material.analyze" and runtime_payload.get("localExtraction"):
                        response = _index_material_on_worker(job, runtime_payload)
                    else:
                        response = _invoke_agent_runtime(job, route, runtime_payload)
                    if job.kind == "agent.chat" and job.thread_id:
                        _record_runtime_response(
                            job, _runtime_request_digest(job, route, runtime_payload), response,
                        )
                job = _owned_job_attempt(job_id, identity)
                model_meta = response.get("model") or {}
                if "ordinaryMaterialQuestion" in runtime_payload:
                    failed_model_meta = model_meta
                    _require_ordinary_material_question(job, runtime_payload)
                if started is not None:
                    model_meta.setdefault(
                        "latencyMs", int((time.monotonic() - started) * 1000)
                    )
                if route.get("route") == UPSTREAM_ORDINARY_TEACHING_ROUTE:
                    failed_model_meta = model_meta
                    _validate_ordinary_teaching_receipt(job, runtime_payload, route, response)
                if debate_candidate:
                    failed_model_meta = model_meta
                elif route.get("route") in {
                    UPSTREAM_TEACHER_ROUTE, UPSTREAM_LESSON_PLAN_ROUTE, UPSTREAM_LESSON_CANDIDATE_ROUTE,
                    UPSTREAM_SLIDE_LAYOUT_ROUTE, UPSTREAM_DECK_REVISION_ROUTE, UPSTREAM_DEBATE_ROUTE,
                }:
                    # A mismatched receipt still represents a measured model invocation.
                    failed_model_meta = model_meta
                if lesson_revision:
                    failed_model_meta = model_meta
                    ordinary_lesson_plan_revision.validate_receipt(route, response)
                if debate_candidate:
                    ordinary_debate_candidate.require_current(job, runtime_payload)
                    ordinary_debate_candidate.validate_receipt(route, runtime_payload, response)
                elif route.get("route") == UPSTREAM_DEBATE_ROUTE:
                    ordinary_debate.validate_receipt(route, response)
                elif route.get("route") == UPSTREAM_LESSON_PLAN_ROUTE:
                    ordinary_lesson_plan.validate_receipt(route, response)
                elif route.get("route") == UPSTREAM_LESSON_CANDIDATE_ROUTE:
                    ordinary_lesson_plan.validate_generation_receipt(route, response)
                elif route.get("route") in {UPSTREAM_SLIDE_LAYOUT_ROUTE, UPSTREAM_DECK_REVISION_ROUTE}:
                    ordinary_slide_layout.validate_receipt(route, runtime_payload, response)
                _record_invocation(job, route, model_meta, status="SUCCEEDED")
                failed_model_meta = {}
                checkpoint_job = _owned_job_attempt(job_id, identity)
                checkpoint_job.result = {
                    **(checkpoint_job.result or {}),
                    "_generationCheckpoint": {
                        "requestHash": route["request_hash"],
                        "result": response["result"],
                        "model": model_meta,
                    }
                }
                db.session.commit()

            if route.get("route") == UPSTREAM_ORDINARY_TEACHING_ROUTE:
                _validate_ordinary_teaching_receipt(job, runtime_payload, route, response)
            if lesson_revision:
                ordinary_lesson_plan_revision.validate_receipt(route, response)
            if debate_candidate:
                ordinary_debate_candidate.require_current(job, runtime_payload)
                ordinary_debate_candidate.validate_receipt(route, runtime_payload, response)
            elif route.get("route") == UPSTREAM_DEBATE_ROUTE:
                ordinary_debate.validate_receipt(route, response)
                ordinary_debate.prepare(job, job.payload)
            elif route.get("route") == UPSTREAM_LESSON_PLAN_ROUTE:
                # Renewed jobs and recovered checkpoints must pass the live source and model checks too.
                ordinary_lesson_plan.validate_receipt(route, response)
                ordinary_lesson_plan.prepare(job, runtime_payload)
            elif route.get("route") == UPSTREAM_LESSON_CANDIDATE_ROUTE:
                ordinary_lesson_plan.validate_generation_receipt(route, response)
                ordinary_lesson_plan.generation_model(
                    job, job.payload or {}, _ordinary_teaching_job_scope(job, job.payload or {}),
                )
            if route.get("route") in {UPSTREAM_SLIDE_LAYOUT_ROUTE, UPSTREAM_DECK_REVISION_ROUTE}:
                ordinary_slide_layout.validate_receipt(route, runtime_payload, response)
            if scoped_courseware and ordinary_courseware.prepare(job) != (runtime_payload, route):
                raise PermanentJobError("课件方案或权限已变化，请重新生成。")
            model_mode = str((response.get("model") or {}).get("executionMode") or "")
            if (job.kind == "artifact.revise" and runtime_payload.get("revisionBackend") == "ordinary-slide-wording"
                    and model_mode != "ordinary-slide-wording"):
                raise PermanentJobError("课件文字修订未取得指定教学服务的回执。")
            if (model_mode.startswith("ordinary-") and route.get("route") not in {
                UPSTREAM_SLIDE_LAYOUT_ROUTE, UPSTREAM_DECK_REVISION_ROUTE, UPSTREAM_DEBATE_ROUTE,
            } and not (debate_candidate or lesson_revision)):
                authorized_scope = _ordinary_teaching_job_scope(job, runtime_payload)
                if not authorized_scope or model_mode != f"ordinary-{authorized_scope}":
                    raise PermanentJobError("普通教学作业的课程或资料授权已变化，请重新发起。")
            job = heartbeat(
                job,
                stage="delivering" if job.kind == "agent.chat" else "persisting",
                progress=85,
                message=(
                    "正在核验回答、执行文件渲染并持久化可下载结果"
                    if job.kind == "agent.chat"
                    else "保存候选与 revision"
                ),
            )
            if text_turn:
                teacher_dsh_chat.execution_input(job, admitted["payload"])
            if debate_candidate:
                compact_result = _persist_result(job, response["result"], prepared=runtime_payload)
            else:
                compact_result = _persist_result(job, response["result"])
        job = _owned_job_attempt(job_id, identity)
        if _job_cancellation_requested(job) or is_fast_job_canceled(job.id):
            raise JobCanceled("Task canceled before persistence completion")
        if isinstance(compact_result, dict) and compact_result.get("artifactId") and not compact_result.get("autoValidation"):
            target_rev = None
            if compact_result.get("revisionId"):
                target_rev = TeachingArtifactRevisions.query.filter_by(id=str(compact_result["revisionId"])).first()
            elif compact_result.get("revision"):
                target_rev = TeachingArtifactRevisions.query.filter_by(
                    artifact_id=str(compact_result["artifactId"]),
                    revision=int(compact_result["revision"]),
                ).first()
            if target_rev is not None:
                art_row = TeachingArtifacts.query.filter_by(id=str(target_rev.artifact_id)).first()
                existing_val = target_rev.validation if isinstance(target_rev.validation, dict) else {}
                auto_val = existing_val.get("autoValidation")
                if auto_val is None and art_row is not None:
                    auto_val = teaching_workshop.auto_validation_for_artifact(
                        art_row.artifact_type,
                        target_rev.content,
                        render_evidence=existing_val.get("renderEvidence"),
                        sandbox_report=getattr(target_rev, "sandbox_verify_report_json", None),
                    )
                    target_rev.validation = {**existing_val, "autoValidation": auto_val}
                if auto_val is not None:
                    compact_result = {
                        **compact_result,
                        "autoValidation": auto_val,
                        "previewUrl": compact_result.get("previewUrl")
                        or f"/pwncollege_api/v1/teaching/artifacts/{target_rev.artifact_id}/preview?revision={int(target_rev.revision)}",
                    }
        now = datetime.datetime.utcnow()
        finish_command_job(job, 'SUCCEEDED', result=compact_result)
        job.result = compact_result
        job.status = "SUCCEEDED"
        job.stage = "complete"
        job.progress = 100
        job.completed = now
        job.updated = now
        job.lease_owner = None
        job.lease_expires = None
        presented = job_view(job)
        for card in ConversationCards.query.filter_by(
            object_type="job", object_id=job.id
        ).all():
            card.state = {
                **(card.state or {}),
                "status": presented["status"],
                "stage": presented["stage"],
                "progress": presented["progress"],
                "result": presented["result"],
                "resultTarget": presented["resultTarget"],
                "title": (
                    (presented["result"] or {}).get("title")
                    or (card.state or {}).get("title")
                ),
                "failureMessage": presented["failureMessage"],
            }
            card.actions = (
                ["open", "result"] if presented["status"] == "SUCCEEDED" else ["open"]
            )
        _sync_candidate_generation_card(job, presented)
        _sync_parent_generation_state(job)
        _sync_agent_message_status(job)
        _sync_native_authoring_batch_action(job)
        accumulator = pop_live_turn_accumulator(job.id)
        sync_info = _sync_live_stream_and_message_on_success(job, compact_result, accumulator)
        append_job_event(job, "complete", "SUCCEEDED", "任务完成", compact_result)
        db.session.commit()
        _emit_post_commit_success_stream(job, sync_info, accumulator)
        _notify_job_done(job.id)
        publish_pending_outbox()
        return True
    except JobLeaseLost:
        pop_live_turn_accumulator(job_id)
        db.session.rollback()
        logger.info("Ignoring superseded execution of teaching job %s", job_id)
        return True
    except TurnDeferred:
        # Waiting for a tool is normal scheduling, not a failed attempt. Its
        # result is checked before the model is allowed to report completion.
        job = _owned_job_attempt(job_id, identity, required=False)
        if job is None:
            pop_live_turn_accumulator(job_id)
            db.session.rollback()
            return True
        if _job_cancellation_requested(job) or is_fast_job_canceled(job.id):
            _finalize_canceled_job(job, "任务已停止")
            _persist_aborted_turn_and_emit(job, pop_live_turn_accumulator(job.id))
            _notify_job_done(job.id)
            publish_pending_outbox()
            return True
        waiting_approval = bool((job.payload or {}).get('waitForApproval'))
        job.status, job.stage = "QUEUED", "awaiting-approval" if waiting_approval else "waiting-tool"
        job.attempt_count = max(0, job.attempt_count - 1)
        job.lease_owner = job.lease_expires = None
        outbox = TeachingJobOutbox.query.filter_by(job_id=job.id).first()
        if outbox:
            outbox.published = None
        append_job_event(job, job.stage, "QUEUED", "等待批准" if waiting_approval else "等待操作结果")
        db.session.commit()
        publish_pending_outbox()
        return True
    except JobCanceled as exc:
        db.session.rollback()
        job = _owned_job_attempt(job_id, identity, required=False)
        if job is None:
            pop_live_turn_accumulator(job_id)
            db.session.rollback()
            return True
        _finalize_canceled_job(job, _safe_error(exc))
        _persist_aborted_turn_and_emit(job, pop_live_turn_accumulator(job.id))
        _notify_job_done(job.id)
        publish_pending_outbox()
        return True
    except Exception as exc:
        db.session.rollback()
        job = _owned_job_attempt(job_id, identity, required=False)
        if job is None:
            pop_live_turn_accumulator(job_id)
            db.session.rollback()
            logger.info(
                "Teaching job %s was removed or superseded; this execution cannot update it",
                job_id,
            )
            return True
        if _job_cancellation_requested(job) or is_fast_job_canceled(job.id):
            _finalize_canceled_job(job, "任务已取消；忽略取消期间产生的执行异常")
            _persist_aborted_turn_and_emit(job, pop_live_turn_accumulator(job.id))
            _notify_job_done(job.id)
            publish_pending_outbox()
            return True
        permanent = isinstance(exc, (PermanentJobError, ValueError))
        category = "permanent" if permanent else (
            exc.category if isinstance(exc, RuntimeJobError) else
            "service" if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError, RetryableJobError)) else "internal"
        )
        retry, recovery = recovery_decision(job, category, now=datetime.datetime.utcnow(), retry_after=getattr(exc, "retry_after", 0))
        retry = retry and not job.canceled
        finish_command_job(job, 'FAILED', error=_safe_error(exc),
                           error_code=getattr(exc, 'code', category.upper()), retry=retry)
        job.result = {**(job.result or {}), "_executionRecovery": recovery}
        if retry:
            job.max_attempts = max(job.max_attempts, job.attempt_count + 1)
        job.error = _safe_error(exc, limit=16000)
        job.lease_owner = None
        job.lease_expires = None
        job.updated = datetime.datetime.utcnow()
        if retry:
            job.status = "QUEUED"
            job.stage = "waiting-service" if category == "service" else "repairing-content" if category == "quality" else "retrying"
            append_job_event(
                job,
                job.stage,
                "QUEUED",
                "生成服务暂时未响应，保留进度并等待自动恢复" if category == "service" else "内容检查发现问题，保留原要求并继续修复" if category == "quality" else "执行中断，稍后继续",
                {
                    "error": job.error,
                    "retryable": isinstance(exc, RetryableJobError),
                    "category": category,
                    "nextAttemptAt": recovery["nextAttemptAt"],
                },
            )
            outbox = TeachingJobOutbox.query.filter_by(job_id=job.id).first()
            if outbox:
                outbox.published = None
                outbox.last_error = job.error
            for card in ConversationCards.query.filter_by(
                object_type="job", object_id=job.id
            ).all():
                card.state = {
                    **(card.state or {}),
                    "status": "QUEUED",
                    "stage": job.stage,
                    "progress": job.progress,
                    "error": None,
                    "failureMessage": None,
                }
                card.actions = ["open", "cancel"]
        else:
            job.status = "FAILED"
            job.stage = "failed"
            job.completed = datetime.datetime.utcnow()
            _set_material_job_state(job, "FAILED")
            _persist_agent_failure_message(job)
            append_job_event(job, "failed", "FAILED", "任务失败", {"error": job.error})
            candidate_set_id = job.payload.get("candidateSetId")
            if candidate_set_id:
                candidate_set = TeachingCandidateSets.query.filter_by(
                    id=candidate_set_id, owner_id=job.owner_id
                ).first()
                if candidate_set:
                    candidate_set.status = "FAILED"
            for card in ConversationCards.query.filter_by(
                object_type="job", object_id=job.id
            ).all():
                card.state = {
                    **(card.state or {}),
                    "status": "FAILED",
                    "stage": "failed",
                    "progress": job.progress,
                    "error": _job_failure_message(job),
                    "failureMessage": _job_failure_message(job),
                }
                card.actions = ["open", "retry"]
        _sync_candidate_generation_card(job)
        _sync_parent_generation_state(job)
        _sync_agent_message_status(job)
        _sync_native_authoring_batch_action(job)
        failed_msg_id = None
        if not retry and job.thread_id:
            acc = pop_live_turn_accumulator(job.id)
            msg = _agent_message_for_job(job)
            if msg is not None:
                failed_msg_id = msg.id
                msg.status = "FAILED"
                if acc is not None:
                    trace = acc.to_reasoning_trace(completed=True)
                    if trace:
                        msg.reasoning_trace_json = trace
                    if acc.tool_calls:
                        msg.tool_calls_json = list(acc.tool_calls)
        if route is not None:
            try:
                _record_invocation(job, route, getattr(exc, "model_meta", failed_model_meta), status="FAILED", error=exc)
            except Exception:
                logger.debug("Could not record failed model invocation", exc_info=True)
        db.session.commit()
        if not retry:
            if job.thread_id:
                publish_stream_error(
                    job.thread_id,
                    code=str(getattr(exc, "code", None) or category.upper()),
                    message=_job_failure_message(job) or "任务未完成，请稍后重试。",
                    retryable=True,
                    run_id=job.id,
                    turn_message_id=failed_msg_id,
                )
            _notify_job_done(job.id)
        if retry:
            if job.thread_id:
                try:
                    retry_label = (
                        f"生成服务暂时繁忙，正在准备第 {job.attempt_count + 1}/{job.max_attempts} 次自动重试…"
                        if category == "service"
                        else f"自动校验发现问题，正在第 {job.attempt_count + 1}/{job.max_attempts} 次自动修复…"
                        if category == "quality"
                        else f"任务中断，正在准备第 {job.attempt_count + 1}/{job.max_attempts} 次自动重试…"
                    )
                    retry_payload = job.payload if isinstance(job.payload, dict) else {}
                    demo_spec = retry_payload.get("interactiveDemo") if isinstance(retry_payload.get("interactiveDemo"), dict) else {}
                    publish_tool_progress(
                        job.thread_id,
                        {
                            "callId": job.id,
                            "jobId": job.id,
                            "stage": job.stage,
                            "label": retry_label,
                            "message": retry_label,
                            "progress": int(job.progress or 10),
                            "percent": int(job.progress or 10),
                            "artifactType": demo_spec.get("artifactType") or retry_payload.get("artifactType"),
                            "title": demo_spec.get("title") or retry_payload.get("title"),
                            "retrying": True,
                            "attempt": int(job.attempt_count or 1),
                            "maxAttempts": int(job.max_attempts or 1),
                            "nextAttemptAt": recovery.get("nextAttemptAt"),
                        },
                        run_id=job.id,
                        turn_message_id=retry_payload.get("assistantMessageId"),
                    )
                except Exception:
                    pass
            publish_pending_outbox(job_id=job.id)
        else:
            publish_pending_outbox()
        logger.exception("Teaching job %s failed", job_id)
        return True


def recover_expired_jobs(client=None):
    now = datetime.datetime.utcnow()
    stale_after = now - datetime.timedelta(seconds=WORKER_LIVENESS_TTL_SECONDS)
    query = TeachingJobs.query.filter(
        TeachingJobs.status.in_(("RUNNING", "CANCEL_REQUESTED")),
        TeachingJobs.lease_expires.isnot(None),
    )
    if client is None:
        query = query.filter(TeachingJobs.lease_expires < now)
    else:
        # A stopped worker can leave a long native-authoring lease behind.
        # Check only expired leases and jobs whose durable heartbeat is old;
        # fresh jobs are owned by a worker that has not had time to announce
        # its liveness yet.
        query = query.filter(
            (TeachingJobs.lease_expires < now)
            | (TeachingJobs.heartbeat.isnot(None) & (TeachingJobs.heartbeat < stale_after))
        )
    jobs = query.with_for_update(skip_locked=True).populate_existing().all()
    recovered = []
    for job in jobs:
        recovery_reason = _running_job_recovery_reason(
            job,
            now=now,
            owner_alive=_worker_liveness_state(client, job.lease_owner),
        )
        if recovery_reason is None:
            continue
        if _job_cancellation_requested(job):
            _finalize_canceled_job(job, "执行进程已结束；任务停止请求已收束")
            continue
        recovery_message = (
            "执行该任务的 Worker 已失活，任务已恢复"
            if recovery_reason == "worker-offline"
            else "租约过期，任务已恢复"
        )
        if job.attempt_count >= job.max_attempts:
            job.status = "FAILED"
            job.stage = "failed"
            job.error = (
                "Worker stopped before completing the task and the automatic retry "
                "limit was reached"
                if recovery_reason == "worker-offline"
                else "Worker lease expired and the automatic retry limit was reached"
            )
            job.completed = now
            job.updated = now
            job.lease_owner = None
            job.lease_expires = None
            finish_command_job(job, 'FAILED', error=job.error, error_code='WORKER_INTERRUPTED')
            _set_material_job_state(job, "FAILED")
            _persist_agent_failure_message(job)
            append_job_event(
                job,
                "failed",
                "FAILED",
                (
                    "执行该任务的 Worker 已失活，自动恢复次数已耗尽"
                    if recovery_reason == "worker-offline"
                    else "Worker 租约反复过期，自动恢复次数已耗尽"
                ),
                {
                    "attemptCount": job.attempt_count,
                    "maxAttempts": job.max_attempts,
                    "recoveryReason": recovery_reason,
                },
            )
            candidate_set_id = (job.payload or {}).get("candidateSetId")
            if candidate_set_id:
                candidate_set = TeachingCandidateSets.query.filter_by(
                    id=candidate_set_id,
                    owner_id=job.owner_id,
                ).first()
                if candidate_set:
                    candidate_set.status = "FAILED"
            if job.action_id:
                action = TeachingAgentActions.query.filter_by(
                    id=job.action_id,
                    actor_id=job.owner_id,
                ).first()
                if action:
                    action.status = "FAILED"
                    action.error = job.error
                    action.completed = now
            for card in ConversationCards.query.filter_by(
                object_type="job",
                object_id=job.id,
            ).all():
                card.state = {
                    **(card.state or {}),
                    "status": "FAILED",
                    "stage": "failed",
                    "progress": job.progress,
                    "error": _job_failure_message(job),
                    "failureMessage": _job_failure_message(job),
                }
                card.actions = ["open", "retry"]
            _sync_candidate_generation_card(job)
            _sync_parent_generation_state(job)
            continue
        job.status = "QUEUED"
        job.stage = "recovering"
        recover_command_job(job, recovery_reason)
        job.lease_owner = None
        job.lease_expires = None
        job.updated = now
        append_job_event(
            job,
            "recovering",
            "QUEUED",
            recovery_message,
            {"recoveryReason": recovery_reason},
        )
        outbox = TeachingJobOutbox.query.filter_by(job_id=job.id).first()
        if outbox:
            outbox.published = None
        _sync_candidate_generation_card(job)
        _sync_parent_generation_state(job)
        recovered.append(job)
    db.session.commit()
    if recovered:
        publish_pending_outbox()
    return len(recovered)


def recover_unleased_queued_jobs():
    """Republish jobs that may have been read from Redis before lease acquisition."""
    cutoff = datetime.datetime.utcnow() - datetime.timedelta(minutes=2)
    rows = (
        TeachingJobs.query.join(
            TeachingJobOutbox, TeachingJobOutbox.job_id == TeachingJobs.id
        )
        .filter(
            TeachingJobs.status == "QUEUED",
            TeachingJobs.updated < cutoff,
            TeachingJobOutbox.published.isnot(None),
        )
        .limit(100)
        .with_for_update(skip_locked=True)
        .all()
    )
    for job in rows:
        outbox = TeachingJobOutbox.query.filter_by(job_id=job.id).first()
        outbox.published = None
        append_job_event(job, "recovering", "QUEUED", "队列消息超时，重新投递")
        job.updated = datetime.datetime.utcnow()
    db.session.commit()
    if rows:
        publish_pending_outbox()
    return len(rows)


def ensure_group(client, stream=STREAM):
    try:
        client.xgroup_create(stream, GROUP, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def parse_worker_streams(raw_streams=None, single_stream=None):
    raw = str(raw_streams or "").strip()
    items = [part.strip() for part in raw.split(",") if part.strip()] if raw else [str(single_stream or STREAM).strip()]
    ordered = tuple(dict.fromkeys(items))
    if not ordered or any(item not in SUPPORTED_STREAMS for item in ordered):
        raise RuntimeError("TEACHING_WORKER_STREAMS must contain supported teaching streams")
    return ordered


def _reroute_queued_job_message(client, source_stream, payload, *, active_streams=None):
    """Move queued messages onto their dedicated stream unless this worker consumes it."""

    job_id = str((payload or {}).get("job_id") or "").strip()
    if not job_id:
        return False
    job = TeachingJobs.query.filter_by(id=job_id).first()
    if job is None or str(job.status or "").upper() != "QUEUED":
        return False
    target_stream = _stream_for_job(job)
    handled = set(active_streams) if active_streams else {source_stream}
    if target_stream == source_stream or target_stream in handled:
        return False
    client.xadd(
        target_stream,
        {"data": json.dumps(payload)},
        maxlen=100000,
    )
    logger.info(
        "Rerouted queued teaching job %s kind=%s from %s to %s",
        job.id,
        job.kind,
        source_stream,
        target_stream,
    )
    return True


def _consume_stream_message(client, stream, message_id, values, worker_id, *, active_streams=None):
    """Execute one stream entry or hand an old heavy entry to its own pool."""

    payload = json.loads(values["data"])
    set_background_trace_context(payload.get("trace_id"))
    try:
        rerouted = _reroute_queued_job_message(client, stream, payload, active_streams=active_streams)
        if not rerouted:
            process_job(payload["job_id"], worker_id=worker_id)
        client.xack(stream, GROUP, message_id)
        client.xdel(stream, message_id)
    finally:
        clear_background_trace_context()


def consume_jobs(*, stream=STREAM, streams=None, stop_requested=lambda: False, block_ms=5000):
    import os as _os

    raw_streams = ",".join(streams) if isinstance(streams, (list, tuple, set)) else streams
    active_streams = parse_worker_streams(raw_streams, stream)
    client = _redis()
    for active_stream in active_streams:
        ensure_group(client, active_stream)
    worker_id = _new_worker_id()
    liveness_stop, liveness_thread = _start_worker_liveness_heartbeat(
        client,
        worker_id,
    )
    max_concurrency = max(1, min(32, int(_os.getenv("TEACHING_WORKER_CONCURRENCY") or "1")))
    min_idle_ms = max(120_000, int(globals().get("WORKER_LIVENESS_TTL_SECONDS", 90)) * 1000)
    last_sweep = 0.0
    read_cursors = {active_stream: ">" for active_stream in active_streams}
    app = current_app._get_current_object() if max_concurrency > 1 else None
    if max_concurrency > 1:
        from concurrent.futures import ThreadPoolExecutor
        executor = ThreadPoolExecutor(max_workers=max_concurrency)
    else:
        executor = None
    in_flight = set()

    def _run_entry(stream_name, message_id, values):
        def _task():
            try:
                _consume_stream_message(
                    client,
                    stream_name,
                    message_id,
                    values,
                    worker_id,
                    active_streams=active_streams,
                )
            except Exception:
                logger.exception(
                    "Unable to consume teaching job message %s on %s",
                    message_id,
                    stream_name,
                )
            finally:
                clear_background_trace_context()

        if executor is None:
            try:
                _task()
            finally:
                if globals().get("db") is not None:
                    db.session.remove()
            return

        def _threaded():
            with app.app_context():
                try:
                    _task()
                finally:
                    if globals().get("db") is not None:
                        db.session.remove()

        in_flight.add(executor.submit(_threaded))

    def _reap_finished():
        if not in_flight:
            return
        done = {fut for fut in in_flight if fut.done()}
        for fut in done:
            in_flight.discard(fut)
            try:
                fut.result()
            except Exception:
                logger.exception("Concurrent teaching worker task failed")

    try:
        while not stop_requested():
            _reap_finished()
            if executor is not None and len(in_flight) >= max_concurrency:
                time.sleep(0.05)
                continue
            now = time.monotonic()
            if now - last_sweep >= 30:
                try:
                    recover_expired_jobs(client=client)
                    recover_unleased_queued_jobs()
                    publish_pending_outbox()
                finally:
                    if globals().get("db") is not None:
                        db.session.remove()
                last_sweep = now
            for active_stream in active_streams:
                _reap_finished()
                if executor is not None and len(in_flight) >= max_concurrency:
                    break
                try:
                    claimed = client.xautoclaim(
                        active_stream,
                        GROUP,
                        worker_id,
                        min_idle_time=min_idle_ms,
                        start_id="0-0",
                        count=1,
                    )
                    claimed_entries = claimed[1] if len(claimed) > 1 else []
                except (redis.ResponseError, AttributeError):
                    claimed_entries = []
                for message_id, values in claimed_entries:
                    _run_entry(active_stream, message_id, values)
            _reap_finished()
            if executor is not None and len(in_flight) >= max_concurrency:
                time.sleep(0.05)
                continue
            # Pull exactly 1 message per available worker slot to avoid PEL double-publish
            messages = client.xreadgroup(
                GROUP,
                worker_id,
                read_cursors,
                count=1,
                block=block_ms if not in_flight else min(block_ms, 500),
            )
            for raw_stream, entries in messages:
                stream_name = raw_stream.decode("utf-8") if isinstance(raw_stream, bytes) else raw_stream
                for message_id, values in entries:
                    _run_entry(stream_name, message_id, values)
    finally:
        if executor is not None:
            executor.shutdown(wait=True)
        liveness_stop.set()
        liveness_thread.join(timeout=1)
        _clear_worker_liveness(client, worker_id)


def run_teaching_worker(app=None, *, streams=None):
    shutdown_requested = False

    def _shutdown(signum, _frame):
        nonlocal shutdown_requested
        logger.info("Received signal %s; teaching worker will stop after the current job", signum)
        shutdown_requested = True

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    worker_streams = (
        parse_worker_streams(",".join(streams) if isinstance(streams, (list, tuple, set)) else streams)
        if streams
        else parse_worker_streams(os.getenv("TEACHING_WORKER_STREAMS"), os.getenv("TEACHING_WORKER_STREAM"))
    )
    if app is None:
        consume_jobs(streams=worker_streams, stop_requested=lambda: shutdown_requested)
        return
    with app.app_context():
        consume_jobs(streams=worker_streams, stop_requested=lambda: shutdown_requested)
