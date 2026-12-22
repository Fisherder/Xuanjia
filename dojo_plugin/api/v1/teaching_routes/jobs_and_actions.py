"""Teaching jobs, generation batches, and approval action routes."""

import csv
import datetime
import hashlib
import io
import json
import logging
import mimetypes
import os
import pathlib
import re
import secrets
import shutil
import time
import unicodedata
import uuid
import zipfile
from collections import defaultdict
from urllib.parse import quote, urlencode
import requests
from flask import request, send_file
from flask_restx import Namespace, Resource
from sqlalchemy import case, func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, load_only, selectinload
from werkzeug.utils import secure_filename
from CTFd.cache import cache, clear_challenges, clear_standings
from CTFd.models import Challenges, Solves, Users, db
from CTFd.plugins import bypass_csrf_protection
from CTFd.utils import get_config
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user
from .... import config
from ....learning import course_catalog
from ....runtime_profiles import RUNTIME_PROFILES
from ....learning.legacy_runtime import catalog_icon, is_runtime_reference, runtime_reference_matches, runtime_url
from ....agent_runtime.conversation import (
    HARNESS_VERSION, ConversationConflict, prepare_turn_submission,
    submission_fingerprint, pending_turns, unreferenced_attachment_refs,
)
from ....agent_runtime.session_events import (
    project_session_events, replay_session_messages, session_history_origin,
    session_history_replayable,
)
from ....agent_runtime.approval_journal import (
    ApprovalJournalError, action_request, decide as decide_approval,
    message_approval_metadata, proposal_operation, proposal_request,
    record_execution, recorded_decision, request_reference, require_approved,
)
from ....models.global_agent import teaching_id
from ....agent_runtime.commands import action_execution, admit_action, admit_teacher_tool
from ....agent_runtime.approved_actions import ApprovedActionError, apply_action, prepare_action
from ....coursework_observation import assignment_agent_observation
from ....course_codes import (
    course_join_code,
    ensure_course_join_code,
    format_course_code,
)
from ....coursework import (
    assignment_view,
    close_assignment,
    create_assignment,
    delete_assignment,
    generate_assignment_payload,
    override_submission_grade,
    publish_assignment,
    update_assignment,
)
from ....models import (
    ConversationCards,
    DojoAdmins,
    DojoChallenges,
    DojoMembers,
    DojoModules,
    DojoResources,
    DojoUsers,
    Dojos,
    LearningAssessments,
    LearningAuditEvents,
    LearningAuthoringJobs,
    LearningChallengeProfiles,
    LearningAttempts,
    LearningDrafts,
    LearningEvidenceEvents,
    LearningSkillStates,
    ModelInvocations,
    ObjectiveMappings,
    SelfLearningWorkspaces,
    TeachingAgentActions,
    TeachingAgentApprovals,
    TeachingAgentEventOutbox,
    TeachingAgentMessages,
    TeachingAgentSessionEvents,
    TeachingAgentThreads,
    TeachingAssignments,
    TeachingArtifactCandidates,
    TeachingArtifactRevisions,
    TeachingArtifacts,
    TeachingCandidateSets,
    TeachingGenerationBatchItems,
    TeachingGenerationBatches,
    TeachingJobEvents,
    TeachingJobs,
    TeachingMaterialChunks,
    TeachingMaterialRevisions,
    TeachingMaterials,
    TeachingSessionEvents,
    TeachingSessions,
)
from ....agent_runtime.ordinary_debate import OrdinaryDebateError, derived_prompt as debate_derived_prompt
from ....agent_runtime.ordinary_debate_candidate import REASON as ORDINARY_DEBATE_REASON
from ....agent_runtime.ordinary_lesson_plan import GENERATION_REASON as ORDINARY_PLAN_REASON, OrdinaryLessonPlanError
from ....agent_runtime import ordinary_slide_layout
from ....agent_runtime.artifacts import (
    PERSONAL_REVIEWABLE_ARTIFACT_STATUSES,
    RevisionConflict,
    add_card,
    artifact_capabilities,
    artifact_for_user,
    artifact_for_viewer,
    artifact_revision_source_issue,
    artifact_view,
    candidate_request_prompt,
    candidate_set_view,
    content_hash,
    create_candidate_set,
    create_revision,
    current_artifact_revision,
    materialize_candidate,
    revision_view,
    select_candidate,
)
from ....agent_runtime.auth import (
    AgentRuntimeAuthError,
    bearer_session_token,
    exchange_launch_ticket,
    mint_launch_ticket,
    require_service_auth,
    verify_session_token,
)
from ....agent_runtime.files import agent_file_path, public_agent_file
from ....agent_runtime.file_preview import PreviewTooLarge, PreviewUnavailable, preview_html, preview_manifest, preview_page
from ....agent_runtime.skills import (
    builtin_catalog,
    create_skill,
    delete_skill,
    import_builtin,
    list_skills,
    owned_skill,
    parse_skill_text,
    skill_invocation_from_markdown,
    skill_summaries,
    skill_view,
    update_skill,
)
from ....agent_runtime.local_extract import locally_extractable
from ....agent_runtime.generation_refinement import (
    generation_refinement_prompt,
    generation_refinement_request,
)
from ....agent_runtime.jobs import (
    AGENT_TOOL_SCHEMAS,
    _job_failure_message,
    _sync_parent_generation_state,
    cancel_job,
    dismiss_job_from_task_list,
    enqueue_job,
    job_events_view,
    job_view,
    publish_pending_outbox,
    retry_job,
    validated_generation_options,
)
from ....agent_runtime.materials import (
    build_course_material_context,
    compact_material_grounding,
    freeze_selected_material_refs,
    course_material_grounding_requested,
    singular_material_reference_requested,
)
from ....agent_runtime.model_journal import ModelJournalError, record_model_event
from ....agent_runtime.project_collection import project_collection_view
from ....agent_runtime.reliability import public_recovery
from ....agent_runtime.teacher_documents import requests_debate_candidates, requests_lesson_plan_candidates
from ....agent_runtime import course_policy, ordinary_courseware, ordinary_lesson_plan_revision, ordinary_material_turn, ordinary_slide_notes
from ....agent_runtime.upstream_turn import ordinary_teaching_course, ordinary_teaching_image_allowed, upstream_enabled
from ....agent_runtime.scope import (
    ScopeError,
    assert_capability,
    build_scope,
    dojo_for_user,
    owner_or_teacher,
)
from ....learning.evidence import append_evidence, redact_text, scrub_payload
from ....learning.analytics import (
    build_course_learning_analytics,
    learning_intervention_snapshot,
)
from ....learning.exercise_modes import exercise_mode, is_supported_exercise
from ....learning.grounding import build_student_course_grounding
from ....utils.request_logging import get_trace_id
from ....authoring_standards import planner_context as authoring_standards_context

from ._namespace import (
    MAX_MESSAGE_CHARS,
    _body,
    _error,
    _ok,
    _timestamp,
    teaching_namespace,
)
from .helpers_core import (
    _current_user,
    _require_teacher,
    _teacher_dojos,
)
from .helpers_context import (
    _action_for_teacher,
    _action_view,
    _generation_batch_for_user,
    _generation_batch_view,
    _job_for_user,
    _thread_for_owner,
    _thread_view,
)
from .helpers_dashboard import (
    _generation_batch_task_view,
    _job_activity_sources,
    _job_activity_view,
    _job_collection_view,
)

@teaching_namespace.route("/jobs")
class TeachingJobCollection(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            view = str(request.args.get("view") or "active").strip().lower()
            if view not in {"active", "attention", "history", "all"}:
                raise ValueError("未知任务视图。")
            query = TeachingJobs.query.filter_by(owner_id=user.id)
            query = query.filter(func.coalesce(TeachingJobs.payload["harnessInternal"].astext, "false") != "true")
            query = query.filter(TeachingJobs.kind.notin_(("material.analyze", "material.enrich")))
            effective_status = func.coalesce(TeachingJobs.payload["harnessStatus"].astext, TeachingJobs.status)
            dojo_value = str(request.args.get("dojoId") or "").strip()
            dojo = None
            if dojo_value:
                dojo = dojo_for_user(user, dojo_value, teacher=True)
                query = query.filter_by(dojo_id=dojo.dojo_id)
            thread_id = str(request.args.get("threadId") or "").strip()
            if thread_id:
                _thread_for_owner(thread_id, user)
                query = query.filter_by(thread_id=thread_id)
            if view == "active":
                query = query.filter(
                    effective_status.in_(("QUEUED", "RUNNING", "CANCEL_REQUESTED"))
                )
            elif view == "attention":
                query = query.filter(effective_status.in_(("FAILED", "CANCELED")))
            elif view == "history":
                query = query.filter(
                    effective_status.in_(("SUCCEEDED", "FAILED", "CANCELED"))
                )
            limit = request.args.get("limit", default=50, type=int) or 50
            limit = max(1, min(200, limit))
            offset = request.args.get("offset", default=0, type=int) or 0
            offset = max(0, min(10000, offset))
            page_rows = (
                query.order_by(TeachingJobs.updated.desc())
                .offset(offset)
                .limit(limit + 1)
                .all()
            )
            has_next = len(page_rows) > limit
            rows = page_rows[:limit]

            batch_query = TeachingGenerationBatches.query.filter_by(owner_id=user.id)
            if dojo is not None:
                batch_query = batch_query.filter_by(dojo_id=dojo.dojo_id)
            if thread_id:
                batch_query = batch_query.filter_by(thread_id=thread_id)
            batch_statuses = {
                "active": ("QUEUED", "GENERATING", "VALIDATING"),
                "attention": ("NEEDS_REVIEW", "PARTIAL_SUCCESS", "FAILED"),
                "history": ("NEEDS_REVIEW", "PARTIAL_SUCCESS", "FAILED", "CANCELED"),
            }
            if view in batch_statuses:
                batch_query = batch_query.filter(
                    TeachingGenerationBatches.status.in_(batch_statuses[view])
                )
            batches = (
                batch_query.options(
                    selectinload(TeachingGenerationBatches.items)
                )
                .order_by(TeachingGenerationBatches.updated.desc())
                .limit(200)
                .all()
            )
            child_ids = {
                item.task_id for batch in batches for item in batch.items if item.task_id
            }
            visible_jobs = [
                job
                for job in rows
                if job.id not in child_ids
                and not bool((job.payload or {}).get("taskListHidden"))
            ]
            course_ids = {
                row.dojo_id for row in visible_jobs if row.dojo_id is not None
            }
            course_ids.update(batch.dojo_id for batch in batches)
            course_rows = (
                Dojos.query.filter(Dojos.dojo_id.in_(course_ids)).all()
                if course_ids
                else []
            )
            courses_by_id = {row.dojo_id: row for row in course_rows}
            module_keys = {
                (row.dojo_id, row.module_index)
                for row in visible_jobs
                if row.dojo_id is not None and row.module_index is not None
            }
            module_keys.update(
                (batch.dojo_id, batch.module_index) for batch in batches
            )
            module_rows = (
                DojoModules.query.filter(
                    DojoModules.dojo_id.in_(course_ids),
                ).all()
                if module_keys
                else []
            )
            modules_by_key = {
                (row.dojo_id, row.module_index): row
                for row in module_rows
                if (row.dojo_id, row.module_index) in module_keys
            }
            materialization_ids = {
                str(value)
                for row in visible_jobs
                for value in (
                    (row.result or {}).get("materializationJobId")
                    if isinstance(row.result, dict)
                    else None,
                )
                if value
            }
            materialization_jobs = {
                row.id: row
                for row in (
                    TeachingJobs.query.filter(
                        TeachingJobs.owner_id == user.id,
                        TeachingJobs.id.in_(materialization_ids),
                    ).all()
                    if materialization_ids
                    else []
                )
            }
            job_views = [
                _job_collection_view(
                    row,
                    courses_by_id.get(row.dojo_id),
                    modules_by_key.get((row.dojo_id, row.module_index)),
                    materialization_jobs.get(
                        str((row.result or {}).get("materializationJobId"))
                    )
                    if isinstance(row.result, dict)
                    else None,
                )
                for row in visible_jobs
            ]
            batch_views = (
                [
                    _generation_batch_task_view(
                        batch,
                        courses_by_id.get(batch.dojo_id),
                        modules_by_key.get((batch.dojo_id, batch.module_index)),
                    )
                    for batch in batches
                ]
                if offset == 0
                else []
            )
            return _ok(
                {
                    "jobs": job_views,
                    "batches": batch_views,
                    "pagination": {
                        "offset": offset,
                        "limit": limit,
                        "returned": len(job_views),
                        "nextOffset": offset + limit if has_next else None,
                        "hasNext": has_next,
                    },
                    "scope": {
                        "kind": "teacher",
                        "dojoId": dojo.dojo_id if dojo is not None else None,
                        "threadId": thread_id or None,
                    },
                    "asOf": _timestamp(datetime.datetime.utcnow()),
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_TASK_FILTER")


@teaching_namespace.route("/jobs/<string:job_id>")
class TeachingJob(Resource):
    @authed_only
    def get(self, job_id):
        try:
            job = _job_for_user(job_id, _current_user())
            raw_sequence = request.args.get("afterSequence")
            after_sequence = None
            if raw_sequence is not None:
                if not raw_sequence.isdigit() or len(raw_sequence) > 12:
                    return _error("invalid event cursor", 400, code="INVALID_CURSOR")
                after_sequence = int(raw_sequence)
            return _ok(_job_activity_view(
                job,
                after_sequence=after_sequence,
                event_stream_id=str(request.args.get("eventStreamId") or ""),
            ))
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def delete(self, job_id):
        try:
            user = _current_user()
            job = _job_for_user(job_id, user)
            cancel_job(job, user.id)
            return _ok({"job": job_view(job)})
        except (ScopeError, PermissionError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/jobs/<string:job_id>/input")
class TeachingPendingInput(Resource):
    @authed_only
    def patch(self, job_id):
        from ....agent_runtime.conversation import validated_pending_input
        from ....agent_runtime.jobs import append_job_event
        from ....agent_runtime.model_inputs import ModelInputError, request_payload, revise_pending_input

        user = _current_user()
        try:
            _require_teacher(user)
            owned = _job_for_user(job_id, user)
            thread = TeachingAgentThreads.query.filter_by(id=owned.thread_id, user_id=user.id).with_for_update().one_or_none()
            if thread is None or thread.status != "ACTIVE":
                raise ScopeError("对话不可用。")
            job = TeachingJobs.query.filter_by(id=job_id, owner_id=user.id, thread_id=thread.id).with_for_update().populate_existing().one()
            if job.kind != "agent.chat":
                raise ConversationConflict("此任务不是排队输入，不能编辑。")
            body = _body()
            payload = request_payload(job)
            content, revision = validated_pending_input(payload, job.status, body.get("content"), body.get("revision"), MAX_MESSAGE_CHARS)
            if ordinary_material_turn.PIN in payload:
                try:
                    ordinary_material_turn.validate_question(content)
                except ValueError as error:
                    raise ConversationConflict(str(error)) from None
            message = TeachingAgentMessages.query.filter_by(id=payload.get("userMessageId"), user_id=user.id, thread_id=thread.id, role="user").first()
            if message is None:
                raise ConversationConflict("原始输入已不存在，未修改任务。")
            message.content = content
            revise_pending_input(job, {**payload, "prompt": content, "inputRevision": revision}, reason="teacher-edit")
            job.updated = thread.updated = datetime.datetime.utcnow()
            append_job_event(job, "input-updated", job.status, "排队中的要求已修改", details={"revision": revision})
            db.session.commit()
            return _ok({"job": job_view(job), "thread": _thread_view(thread, include_messages=True)})
        except (ScopeError, ConversationConflict, ModelInputError) as exc:
            db.session.rollback()
            return _error(exc, 404 if isinstance(exc, ScopeError) else 409, code="NOT_FOUND" if isinstance(exc, ScopeError) else "INPUT_CONFLICT")


@teaching_namespace.route("/jobs/<string:job_id>/events")
class TeachingJobActivity(Resource):
    @authed_only
    def get(self, job_id):
        from ....agent_runtime.activity import activity_event_page, InvalidActivityCursor

        try:
            job = _job_for_user(job_id, _current_user())
            view = job_view(job)
            sources = _job_activity_sources(job, view)
            page = activity_event_page(
                job.id, [source.id for source in sources],
                lambda source_id, after, limit: job_events_view(
                    source_id, after_sequence=after, limit=limit),
                cursor=request.args.get("cursor"),
                page_size=request.args.get("limit", default=128, type=int) or 128,
            )
            return _ok({**page, "job": view})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except InvalidActivityCursor as exc:
            return _error(exc, 400, code="INVALID_ACTIVITY_CURSOR")


@teaching_namespace.route("/generation-batches")
class TeachingGenerationBatchCollection(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            query = TeachingGenerationBatches.query.filter_by(owner_id=user.id)
            requested_dojo = request.args.get("dojoId")
            if requested_dojo:
                dojo = dojo_for_user(user, requested_dojo, teacher=True)
                query = query.filter_by(dojo_id=dojo.dojo_id)
            requested_thread = str(request.args.get("threadId") or "").strip()
            if requested_thread:
                _thread_for_owner(requested_thread, user)
                query = query.filter_by(thread_id=requested_thread)
            requested_status = str(request.args.get("status") or "").strip().upper()
            if requested_status:
                query = query.filter_by(status=requested_status)
            limit = request.args.get("limit", default=50, type=int) or 50
            limit = max(1, min(100, limit))
            rows = query.order_by(TeachingGenerationBatches.updated.desc()).limit(limit).all()
            return _ok(
                {
                    "batches": [_generation_batch_view(row) for row in rows],
                    "scope": {
                        "kind": "teacher",
                        "dojoId": rows[0].dojo_id if requested_dojo and rows else None,
                    },
                    "asOf": _timestamp(datetime.datetime.utcnow()),
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/generation-batches/<string:batch_id>")
class TeachingGenerationBatchDetail(Resource):
    @authed_only
    def get(self, batch_id):
        user = _current_user()
        try:
            _require_teacher(user)
            return _ok({"batch": _generation_batch_view(_generation_batch_for_user(batch_id, user))})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def delete(self, batch_id):
        user = _current_user()
        try:
            _require_teacher(user)
            batch = _generation_batch_for_user(batch_id, user)
            canceled = []
            for item in batch.items:
                task = item.task
                if task is None or str(task.status or "").upper() not in {
                    "QUEUED",
                    "RUNNING",
                    "CANCEL_REQUESTED",
                }:
                    continue
                cancel_job(task, user.id)
                canceled.append(task.id)
            refreshed = _generation_batch_for_user(batch_id, user)
            if not canceled and refreshed.status not in {
                "QUEUED",
                "GENERATING",
                "VALIDATING",
            }:
                raise ValueError("当前批次已经结束，无法取消。")
            return _ok(
                {
                    "batch": _generation_batch_view(refreshed),
                    "canceledTaskIds": canceled,
                    "successfulItemsPreserved": sum(
                        str(item.status or "").upper() == "NEEDS_REVIEW"
                        for item in refreshed.items
                    ),
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 409, code="INVALID_BATCH_STATE")


@teaching_namespace.route(
    "/generation-batches/<string:batch_id>/retry-failed"
)
class TeachingGenerationBatchRetryFailed(Resource):
    @authed_only
    def post(self, batch_id):
        user = _current_user()
        try:
            _require_teacher(user)
            batch = _generation_batch_for_user(batch_id, user)
            token = str(_body().get("idempotencyKey") or "").strip()
            if not token or len(token) > 64:
                raise ValueError("重试需要有效的幂等键。")
            retry_items = []
            for item in batch.items:
                expected_token = f"{token}:{item.item_index}"
                already_requested = (
                    item.task is not None
                    and str(
                        ((item.task.payload or {}).get("manualRetryToken")) or ""
                    )
                    == expected_token
                )
                if (
                    str(item.status or "").upper() in {"FAILED", "CANCELED"}
                    or already_requested
                ):
                    retry_items.append(item)
            if not retry_items:
                raise ValueError("当前批次没有可重试的失败项。")
            retried = []
            for item in retry_items:
                if item.task is None:
                    raise ValueError(f"第 {item.item_index} 项的持久任务不存在。")
                task, created = retry_job(
                    item.task,
                    user.id,
                    f"{token}:{item.item_index}",
                )
                retried.append(
                    {
                        "itemIndex": item.item_index,
                        "taskId": task.id,
                        "requeued": created,
                    }
                )
            refreshed = _generation_batch_for_user(batch_id, user)
            return _ok(
                {
                    "batch": _generation_batch_view(refreshed),
                    "retried": retried,
                    "successfulItemsPreserved": sum(
                        str(item.status or "").upper() == "NEEDS_REVIEW"
                        for item in refreshed.items
                    ),
                },
                202,
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except (PermissionError, ValueError) as exc:
            return _error(exc, 409, code="INVALID_BATCH_STATE")


@teaching_namespace.route(
    "/generation-batches/<string:batch_id>/items/<int:item_index>/retry"
)
class TeachingGenerationBatchItemRetry(Resource):
    @authed_only
    def post(self, batch_id, item_index):
        user = _current_user()
        try:
            _require_teacher(user)
            batch = _generation_batch_for_user(batch_id, user)
            token = str(_body().get("idempotencyKey") or "").strip()
            if not token or len(token) > 64:
                raise ValueError("重试需要有效的幂等键。")
            item = next(
                (row for row in batch.items if row.item_index == item_index),
                None,
            )
            if item is None:
                raise ScopeError("Generation batch item not found")
            already_requested = (
                item.task is not None
                and str(
                    ((item.task.payload or {}).get("manualRetryToken")) or ""
                )
                == token
            )
            if (
                str(item.status or "").upper() not in {"FAILED", "CANCELED"}
                and not already_requested
            ):
                raise ValueError("这道题当前不需要重试。")
            if item.task is None:
                raise ValueError("这道题的持久任务不存在。")
            task, created = retry_job(item.task, user.id, token)
            refreshed = _generation_batch_for_user(batch_id, user)
            return _ok(
                {
                    "batch": _generation_batch_view(refreshed),
                    "retried": {
                        "itemIndex": item_index,
                        "taskId": task.id,
                        "requeued": created,
                    },
                    "successfulItemsPreserved": sum(
                        str(row.status or "").upper() == "NEEDS_REVIEW"
                        for row in refreshed.items
                    ),
                },
                202,
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except (PermissionError, ValueError) as exc:
            return _error(exc, 409, code="INVALID_BATCH_STATE")


@teaching_namespace.route("/jobs/<string:job_id>/task-list")
class TeachingJobTaskList(Resource):
    @authed_only
    def delete(self, job_id):
        try:
            user = _current_user()
            job = _job_for_user(job_id, user)
            dismissed = dismiss_job_from_task_list(job, user.id)
            return _ok({"job": job_view(dismissed), "removed": True})
        except (ScopeError, PermissionError) as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 409, code="INVALID_JOB_STATE")


@teaching_namespace.route("/jobs/<string:job_id>/files/<string:file_id>")
class TeachingJobFile(Resource):
    @authed_only
    def get(self, job_id, file_id):
        try:
            job = _job_for_user(job_id, _current_user())
            result = job.result if isinstance(job.result, dict) else {}
            files = result.get("files") if isinstance(result.get("files"), list) else []
            file_value = next(
                (
                    item
                    for item in files
                    if isinstance(item, dict) and str(item.get("id")) == file_id
                ),
                None,
            )
            if file_value is None:
                raise ScopeError("Generated file not found")
            public_file = public_agent_file(file_value)
            if public_file is None:
                raise ScopeError("Generated file not found")
            source = agent_file_path(file_value)
            view = request.args.get("view")
            try:
                if view == "preview":
                    response = _ok(preview_manifest(source, public_file))
                elif view == "page":
                    response = preview_page(source, public_file, request.args.get("page", ""))
                elif view == "html":
                    response = preview_html(source, public_file)
                elif view is None:
                    response = send_file(source, mimetype=public_file["mimeType"], as_attachment=True,
                                         download_name=public_file["filename"], conditional=True, max_age=0)
                else:
                    raise ValueError("Unknown file view")
            except PreviewTooLarge as exc:
                response = _error(str(exc), 422, code="PREVIEW_LIMIT")
            except PreviewUnavailable as exc:
                response = _error(str(exc), 503, code="PREVIEW_UNAVAILABLE")
            if isinstance(response, tuple):
                payload, status = response
                return payload, status, {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (ScopeError, ValueError):
            return _error("Generated file not found", 404, code="NOT_FOUND")


@teaching_namespace.route("/jobs/<string:job_id>/retry")
class TeachingJobRetry(Resource):
    @authed_only
    def post(self, job_id):
        try:
            user = _current_user()
            job = _job_for_user(job_id, user)
            retried, created = retry_job(
                job,
                user.id,
                _body().get("idempotencyKey"),
            )
            return _ok(
                {
                    "job": job_view(retried),
                    "created": created,
                    "replacedInPlace": retried.id == job.id,
                    "replacedJobId": job.id,
                },
                202 if created else 200,
            )
        except (ScopeError, PermissionError) as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 409, code="INVALID_JOB_STATE")


@teaching_namespace.route("/actions")
class TeachingActions(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            allowed_dojo_ids = {dojo.dojo_id for dojo in _teacher_dojos(user)}
            requested_dojo = request.args.get("dojoId", type=int)
            if requested_dojo is not None:
                dojo_for_user(user, requested_dojo, teacher=True)
                allowed_dojo_ids &= {requested_dojo}
            status = str(request.args.get("status") or "").strip().upper()
            query = TeachingAgentActions.query
            if status:
                query = query.filter_by(status=status)
            target_id = str(request.args.get("targetId") or "").strip()
            if target_id:
                query = query.filter_by(target_id=target_id)
            rows = query.order_by(TeachingAgentActions.created.desc()).limit(500).all()
            rows = [
                row
                for row in rows
                if (row.request_json or {}).get("dojoId") in allowed_dojo_ids
                and (
                    (
                        row.action_type != "review-self-artifact"
                        and row.actor_id == user.id
                    )
                    or (
                        row.action_type == "review-self-artifact"
                        and row.actor_id != user.id
                    )
                )
            ][:200]
            return _ok({"actions": [_action_view(row) for row in rows]})
        except ScopeError as exc:
            return _error(exc, 403)


@teaching_namespace.route("/actions/<string:action_id>/decision")
class TeachingActionDecision(Resource):
    @authed_only
    def get(self, action_id):
        user = _current_user()
        try:
            _require_teacher(user)
            action = _action_for_teacher(
                TeachingAgentActions.query.filter_by(id=action_id).first(),
                user,
            )
            return _ok({"action": _action_view(action)})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def post(self, action_id):
        user = _current_user()
        body = _body()
        decision = str(body.get('decision') or '').upper()
        if body.get('confirmed') is not True or decision not in {'APPROVED', 'REJECTED'}:
            return _error('Explicit confirmed approval or rejection is required')
        try:
            action = TeachingAgentActions.query.filter_by(id=action_id).with_for_update().populate_existing().first()
            _action_for_teacher(action, user)
            envelope = action_request(action)
            prior = recorded_decision(action.thread_id, envelope['id'])
            legacy = TeachingAgentApprovals.query.filter_by(action_id=action.id).first()
            if prior is not None:
                decide_approval(envelope, body.get('approvalRequest'), decision, user.id)
                view = _action_view(action)
                return _ok({'action': view, 'deduplicated': True},
                           202 if view['status'] == 'EXECUTING' else 200)
            if legacy is not None:
                if legacy.decision != decision:
                    raise ApprovalJournalError('这项请求已有决定。', 'ALREADY_DECIDED')
                return _ok({'action': _action_view(action), 'deduplicated': True, 'legacy': True})
            if action.status != 'AWAITING_APPROVAL':
                return _error('操作尚未就绪或已经取消。', 409, code='ACTION_NOT_READY')
            prepare_action(action, user, decision)
            decide_approval(envelope, body.get('approvalRequest'), decision, user.id, body.get('comment'))
            db.session.add(TeachingAgentApprovals(
                action_id=action.id, approver_id=user.id, decision=decision,
                comment=str(body.get('comment') or '')[:8000],
            ))
            if decision == 'REJECTED':
                action.result, _ = apply_action(action, user, decision)
                action.status = 'REJECTED'
                action.error = None
                action.completed = datetime.datetime.utcnow()
                db.session.commit()
                return _ok({'action': _action_view(action), 'deduplicated': False})
            command = admit_action(action, user)
            command_id = command.id
            action.status = 'EXECUTING'
            action.error = None
            action.completed = None
            db.session.commit()
            publish_pending_outbox(job_id=command_id)
            return _ok({'action': _action_view(action), 'deduplicated': False}, 202)
        except (ApprovalJournalError, ApprovedActionError) as exc:
            return _error(exc, exc.status, code=exc.code)
        except (ScopeError, ValueError) as exc:
            return _error(exc, 404 if isinstance(exc, ScopeError) else 409,
                          code='NOT_FOUND' if isinstance(exc, ScopeError) else 'INVALID_REQUEST')
        finally:
            db.session.rollback()
