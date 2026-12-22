"""Teaching job queue, worker execution, and runtime coordination facade."""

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

from .._facade import install_facade_proxy
from . import (
    jobs_common,
    jobs_views,
    jobs_payloads,
    jobs_queue,
    jobs_persistence,
    jobs_worker,
)
from .jobs_common import (
    logger,
    STREAM,
    CODING_STREAM,
    AUTHORING_STREAM,
    MATERIAL_INDEX_STREAM,
    MATERIAL_STREAM,
    SUPPORTED_STREAMS,
    JOB_DONE_KEY_PREFIX,
    GROUP,
    AUTHORING_JOB_KINDS,
    LEASE_SECONDS,
    AUTHORING_LEASE_SECONDS,
    WORKER_LIVENESS_KEY_PREFIX,
    WORKER_LIVENESS_INTERVAL_SECONDS,
    WORKER_LIVENESS_TTL_SECONDS,
    AGENT_RUNTIME_CONNECT_RETRY_DELAYS_SECONDS,
    AGENT_TOOL_SCHEMAS,
    JobCanceled,
    JobLeaseLost,
    PermanentJobError,
    RetryableJobError,
    UPSTREAM_APPROVED_TEACHING_TOOLS,
    GENERATION_OPTION_TOOLS,
    GENERATION_OPTION_ARTIFACT_TYPES,
    _stream_for_job_kind,
    _stream_for_job,
    _native_authoring_retryable_error,
    _native_solution_retryable_error,
    _safe_error,
    _agent_answer,
    _job_failure_message,
    _validated_tool_proposals,
    _validated_generation_scope,
    validated_generation_options,
    _redis,
    _worker_liveness_key,
    _new_worker_id,
    _mark_worker_alive,
    _clear_worker_liveness,
    _worker_liveness_state,
    _job_heartbeat_is_stale,
    _running_job_recovery_reason,
    _start_worker_liveness_heartbeat,
    _next_sequence,
    append_job_event,
    _set_material_job_state,
    _cancel_native_authoring_compatibility_job,
    _reset_native_authoring_compatibility_job,
    _reset_native_solution_compatibility_run,
    _is_courseware_runtime_job,
    _is_simulation_runtime_job,
    _runtime_read_timeout,
    _runtime_job_lease_seconds,
    _owned_job_attempt,
    assert_job_lease,
    _agent_message_for_job,
    _sync_agent_message_status,
    _bind_generation_scope,
    _persist_agent_failure_message,
    _native_authoring_batch_outcome,
    _job_cancellation_requested,
    _native_outer_job_is_active,
    _notify_job_done,
)
from .jobs_views import (
    _should_append_native_progress_event,
    _course_result_href,
    _native_authoring_draft_id,
    _job_result_target,
    _single_candidate_materialization,
    job_view,
    _sync_candidate_generation_card,
    _sync_parent_generation_state,
    job_events_view,
    heartbeat,
    _sync_native_authoring_batch_action,
    _finalize_canceled_job,
)
from .jobs_payloads import (
    AGENT_RUN_PROTOCOL,
    AGENT_RUN_EVENT_TYPES,
    _job_material_grounding_required,
    _student_material_snapshot,
    _teacher_learning_request,
    _prepare_model_request,
    _runtime_payload,
    _agent_runtime_startup_connection_error,
    _index_material_on_worker,
    _harness_courseware_authorized,
    _ordinary_teaching_job_scope,
    _admit_ordinary_teaching_job,
    _require_ordinary_teaching_job,
    _validate_ordinary_teaching_receipt,
    _runtime_request_body,
    _runtime_json_bytes,
    _runtime_event_row,
    _runtime_request_digest,
    _recover_runtime_response,
    _record_runtime_dispatch,
    _record_runtime_response,
    _agent_run_event_lines,
    _record_agent_run_progress,
    _refresh_agent_run_control,
    _consume_agent_run_stream,
    _upstream_teacher_result,
    _require_upstream_teacher_scope,
    _require_teacher_document_sources,
    _require_ordinary_material_question,
    _invoke_ordinary_material_question,
    _invoke_ordinary_slide_notes,
    _invoke_agent_runtime,
    _record_invocation,
)
from .jobs_queue import (
    _COURSEWARE_QUIZ_FIELDS,
    enqueue_job,
    _pending_outbox_rows,
    publish_pending_outbox,
    cancel_job,
    dismiss_job_from_task_list,
    _legacy_authoring_retry_source,
    _replace_legacy_retry_surfaces,
    retry_job,
    _retry_payload,
    _acquire_job,
    run_courseware_quiz_job,
)
from .jobs_persistence import (
    _workshop_result,
    _workshop_simulation_revision,
    _persist_result,
    _execute_local_job,
    _execute_courseware_quiz_job,
)
from .jobs_worker import (
    process_job,
    recover_expired_jobs,
    recover_unleased_queued_jobs,
    ensure_group,
    parse_worker_streams,
    _reroute_queued_job_message,
    _consume_stream_message,
    consume_jobs,
    run_teaching_worker,
)

install_facade_proxy(
    __name__,
    (
        jobs_common,
        jobs_views,
        jobs_payloads,
        jobs_queue,
        jobs_persistence,
        jobs_worker,
    ),
)
