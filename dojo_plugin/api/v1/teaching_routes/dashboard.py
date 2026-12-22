"""Teacher dashboard and workspace context routes."""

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
    _error,
    _ok,
    _timestamp,
    teaching_namespace,
)
from .helpers_core import (
    _current_user,
    _dojo_shell_view,
    _dojo_summary_views,
    _dojo_view,
    _require_teacher,
    _teacher_dojos,
)
from .helpers_context import (
    _thread_view,
)
from .helpers_dashboard import (
    _dashboard_learning_changes,
    _generation_batch_dashboard_view,
)

@teaching_namespace.route("/dashboard")
class TeachingDashboard(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            view = str(request.args.get("view") or "full").strip().lower()
            as_of = datetime.datetime.utcnow()
            dojos = _teacher_dojos(user)
            dojo_ids = [dojo.dojo_id for dojo in dojos]
            dojo_by_id = {dojo.dojo_id: dojo for dojo in dojos}
            if view == "learning":
                refresh = str(request.args.get("refresh") or "").strip() == "1"
                learning_changes, scope = _dashboard_learning_changes(
                    dojos,
                    refresh=refresh,
                )
                return _ok(
                    {
                        "learningChanges": learning_changes,
                        "count": len(learning_changes),
                        "scope": scope,
                        "asOf": _timestamp(as_of),
                        "refreshAfterSeconds": 45,
                        "refreshed": refresh,
                    }
                )
            summaries = _dojo_summary_views(dojos)
            summary_by_id = {row["id"]: row for row in summaries}
            module_by_key = {
                (module.dojo_id, module.module_index): module
                for module in (
                    DojoModules.query.filter(DojoModules.dojo_id.in_(dojo_ids)).all()
                    if dojo_ids
                    else []
                )
            }

            batches = (
                TeachingGenerationBatches.query.filter(
                    TeachingGenerationBatches.owner_id == user.id,
                    TeachingGenerationBatches.dojo_id.in_(dojo_ids),
                )
                .options(
                    load_only(
                        TeachingGenerationBatches.id,
                        TeachingGenerationBatches.dojo_id,
                        TeachingGenerationBatches.module_index,
                        TeachingGenerationBatches.thread_id,
                        TeachingGenerationBatches.status,
                        TeachingGenerationBatches.requested_count,
                        TeachingGenerationBatches.counts,
                        TeachingGenerationBatches.created,
                        TeachingGenerationBatches.confirmed,
                        TeachingGenerationBatches.updated,
                        TeachingGenerationBatches.completed,
                    )
                )
                .order_by(TeachingGenerationBatches.updated.desc())
                .limit(200)
                .all()
                if dojo_ids
                else []
            )
            batch_views = [
                _generation_batch_dashboard_view(
                    batch,
                    dojo_by_id.get(batch.dojo_id),
                    module_by_key.get((batch.dojo_id, batch.module_index)),
                )
                for batch in batches
            ]
            batch_ids = [batch.id for batch in batches]
            batch_task_ids = {
                task_id
                for task_id, in (
                    db.session.query(TeachingGenerationBatchItems.task_id)
                    .filter(
                        TeachingGenerationBatchItems.batch_id.in_(batch_ids),
                        TeachingGenerationBatchItems.task_id.isnot(None),
                    )
                    .all()
                    if batch_ids
                    else []
                )
            }
            active_jobs = (
                TeachingJobs.query.filter(
                    TeachingJobs.owner_id == user.id,
                    TeachingJobs.dojo_id.in_(dojo_ids),
                    TeachingJobs.status.in_(("QUEUED", "RUNNING", "CANCEL_REQUESTED")),
                )
                .options(
                    # Active task cards use progress metadata, never the often
                    # large generated result or event history.
                    load_only(
                        TeachingJobs.id,
                        TeachingJobs.dojo_id,
                        TeachingJobs.module_index,
                        TeachingJobs.thread_id,
                        TeachingJobs.kind,
                        TeachingJobs.status,
                        TeachingJobs.stage,
                        TeachingJobs.progress,
                        TeachingJobs.payload,
                        TeachingJobs.created,
                        TeachingJobs.updated,
                    )
                )
                .order_by(TeachingJobs.updated.desc())
                .limit(200)
                .all()
                if dojo_ids
                else []
            )

            waiting_confirmations = []
            recent_messages = (
                TeachingAgentMessages.query.join(
                    TeachingAgentThreads,
                    TeachingAgentThreads.id == TeachingAgentMessages.thread_id,
                )
                .filter(
                    TeachingAgentThreads.user_id == user.id,
                    TeachingAgentThreads.status == "ACTIVE",
                    TeachingAgentMessages.role == "assistant",
                )
                .options(
                    # Plan confirmations only inspect metadata. Avoid loading
                    # assistant prose and the thread's full agent context.
                    load_only(
                        TeachingAgentMessages.id,
                        TeachingAgentMessages.thread_id,
                        TeachingAgentMessages.metadata_json,
                        TeachingAgentMessages.created,
                    ),
                    selectinload(TeachingAgentMessages.thread).load_only(
                        TeachingAgentThreads.id,
                        TeachingAgentThreads.dojo_id,
                        TeachingAgentThreads.module_index,
                    ),
                )
                .order_by(TeachingAgentMessages.created.desc())
                .limit(300)
                .all()
            )
            for message in recent_messages:
                from ....agent_runtime.tool_plan import message_metadata
                selection = message_metadata(message).get("generationSelection")
                if not isinstance(selection, dict) or str(selection.get("status") or "").upper() != "SELECTED" or selection.get('commandJobId'):
                    continue
                thread = message.thread
                dojo = dojo_by_id.get(thread.dojo_id)
                module = module_by_key.get((thread.dojo_id, thread.module_index))
                waiting_confirmations.append(
                    {
                        "id": f"confirmation:{message.id}",
                        "kind": "generation_confirmation",
                        "status": "waiting_confirmation",
                        "title": str(selection.get("title") or "确认生成计划")[:160],
                        "course": {
                            "id": dojo.dojo_id,
                            "referenceId": dojo.reference_id,
                            "name": dojo.name,
                        }
                        if dojo
                        else None,
                        "module": {
                            "index": module.module_index,
                            "id": module.id,
                            "name": module.name,
                        }
                        if module
                        else None,
                        "threadId": thread.id,
                        "sourceMessageId": message.id,
                        "nextAction": "confirm_plan",
                        "href": f"/teacher?thread={thread.id}&message={message.id}",
                        "updated": _timestamp(message.created),
                    }
                )

            attention = list(waiting_confirmations)
            for batch in batch_views:
                if batch["status"] in {"needs_review", "partial_success", "failed"}:
                    attention.append(
                        {
                            "id": batch["id"],
                            "kind": "generation_batch",
                            "status": batch["status"],
                            "title": f"{batch['requestedCount']} 道独立 CTF 题目",
                            "course": batch["course"],
                            "module": batch["module"],
                            "requestedCount": batch["requestedCount"],
                            "createdCount": batch["createdCount"],
                            "validatedCount": batch["validatedCount"],
                            "failedCount": batch["failedCount"],
                            "threadId": batch["threadId"],
                            "nextAction": batch["nextAction"],
                            "href": batch["reviewUrl"],
                            "updated": batch["updated"],
                        }
                    )
            existing_attention_ids = {str(item["id"]) for item in attention}
            for summary in summaries:
                for item in summary.get("attention", []):
                    if str(item.get("objectId")) in existing_attention_ids:
                        continue
                    attention.append(
                        {
                            "id": item.get("objectId"),
                            "kind": item.get("objectType"),
                            "status": item.get("state"),
                            "title": item.get("title"),
                            "course": {
                                "id": summary["id"],
                                "referenceId": summary["referenceId"],
                                "name": summary["name"],
                            },
                            "module": {"index": item.get("moduleIndex")},
                            "nextAction": item.get("nextAction"),
                            "href": (
                                f"/teacher/courses?dojo={summary['referenceId']}&tab=questions"
                                if item.get("objectType") in {"question", "generation_batch"}
                                else f"/teacher/artifacts/{item.get('objectId')}"
                            ),
                            "updated": item.get("updated"),
                        }
                    )

            active_tasks = [
                {
                    "id": batch["id"],
                    "kind": "generation_batch",
                    "status": batch["status"],
                    "title": f"生成 {batch['requestedCount']} 道独立 CTF 题目",
                    "course": batch["course"],
                    "module": batch["module"],
                    "requestedCount": batch["requestedCount"],
                    "createdCount": batch["createdCount"],
                    "validatedCount": batch["validatedCount"],
                    "failedCount": batch["failedCount"],
                    "elapsedSeconds": batch["elapsedSeconds"],
                    "nextAction": batch["nextAction"],
                    "href": batch["reviewUrl"],
                    "updated": batch["updated"],
                }
                for batch in batch_views
                if batch["status"] in {"queued", "generating", "validating"}
            ]
            for job in active_jobs:
                if job.id in batch_task_ids or job.kind == "agent.chat":
                    continue
                dojo = dojo_by_id.get(job.dojo_id)
                module = module_by_key.get((job.dojo_id, job.module_index))
                active_tasks.append(
                    {
                        "id": job.id,
                        "kind": "task",
                        "status": (
                            "validating"
                            if "valid" in str(job.stage or "").lower()
                            else "generating"
                            if job.status == "RUNNING"
                            else "queued"
                        ),
                        "title": str(
                            (job.payload or {}).get("title")
                            or (job.payload or {}).get("artifactType")
                            or "教学内容生成任务"
                        )[:160],
                        "course": {
                            "id": dojo.dojo_id,
                            "referenceId": dojo.reference_id,
                            "name": dojo.name,
                        }
                        if dojo
                        else None,
                        "module": {
                            "index": module.module_index,
                            "id": module.id,
                            "name": module.name,
                        }
                        if module
                        else None,
                        "requestedCount": 1,
                        "createdCount": 0,
                        "validatedCount": 0,
                        "failedCount": 0,
                        "elapsedSeconds": max(
                            0, int((as_of - job.created).total_seconds())
                        ),
                        "nextAction": "open_task",
                        "href": (
                            f"/teacher?thread={job.thread_id}&job={job.id}"
                            if job.thread_id
                            else None
                        ),
                        "updated": _timestamp(job.updated),
                    }
                )

            learning_changes = (
                [] if view == "core" else _dashboard_learning_changes(dojos)
            )
            attention.sort(key=lambda item: str(item.get("updated") or ""), reverse=True)
            active_tasks.sort(key=lambda item: str(item.get("updated") or ""), reverse=True)

            recent_course_times = {dojo_id: datetime.datetime.min for dojo_id in dojo_ids}
            for model in (
                TeachingGenerationBatches,
                TeachingJobs,
                TeachingArtifacts,
                TeachingMaterials,
                LearningDrafts,
            ):
                rows = (
                    db.session.query(model.dojo_id, func.max(model.updated))
                    .filter(model.dojo_id.in_(dojo_ids))
                    .group_by(model.dojo_id)
                    .all()
                    if dojo_ids
                    else []
                )
                for dojo_id, updated in rows:
                    if updated and updated > recent_course_times[dojo_id]:
                        recent_course_times[dojo_id] = updated
            recent_courses = []
            for dojo_id, updated in sorted(
                recent_course_times.items(),
                key=lambda row: row[1],
                reverse=True,
            ):
                summary = summary_by_id[dojo_id]
                attention_count = sum(
                    value["needsAttention"]
                    for value in summary.get("counts", {}).values()
                )
                recent_courses.append(
                    {
                        "id": summary["id"],
                        "referenceId": summary["referenceId"],
                        "name": summary["name"],
                        "studentCount": summary["studentCount"],
                        "moduleCount": summary["moduleCount"],
                        "challengeCount": summary["challengeCount"],
                        "counts": summary["counts"],
                        "attentionCount": attention_count,
                        "lastActivityAt": _timestamp(updated if updated != datetime.datetime.min else None),
                        "nextAction": "handle_attention" if attention_count else "continue_course",
                        "href": f"/teacher/courses?dojo={summary['referenceId']}",
                    }
                )
            return _ok(
                {
                    "user": {"id": user.id, "name": user.name},
                    "attention": attention[:12],
                    "activeTasks": active_tasks[:12],
                    "recentCourses": recent_courses[:12],
                    "learningChanges": learning_changes,
                    "components": {
                        "learningChanges": "deferred" if view == "core" else "ready"
                    },
                    "counts": {
                        "attention": len(attention),
                        "activeTasks": len(active_tasks),
                        "courses": len(recent_courses),
                        "learningChanges": len(learning_changes),
                    },
                    "scope": {"kind": "teacher", "userId": user.id},
                    "asOf": _timestamp(as_of),
                    "evidenceCount": sum(
                        int((summary.get("evidence") or {}).get("evidenceCount") or 0)
                        for summary in summaries
                    ),
                }
            )
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")


@teaching_namespace.route("/context")
class TeachingContext(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        view = str(request.args.get("view") or "full").strip().lower()
        teacher_only = view in {
            "teacher",
            "teacher-shell",
            "teacher-summary",
            "teacher-focus",
        }
        shell_only = view == "teacher-shell"
        summary_only = view == "teacher-summary"
        focus_only = view == "teacher-focus"
        teacher_dojos = _teacher_dojos(
            user,
            eager=not shell_only and not summary_only and not focus_only,
            include_modules=shell_only,
        )
        focused_dojo = None
        if focus_only:
            focus_value = str(request.args.get("dojo") or "").strip()
            focused_basic = next(
                (
                    dojo
                    for dojo in teacher_dojos
                    if focus_value in {str(dojo.dojo_id), str(dojo.reference_id)}
                ),
                None,
            )
            if focused_basic is not None:
                focused_dojo = (
                    Dojos.query.options(
                        selectinload(Dojos.users),
                        selectinload(Dojos.modules).selectinload(
                            DojoModules.challenges
                        ),
                    )
                    .filter_by(dojo_id=focused_basic.dojo_id)
                    .first()
                )
        student_dojos = (
            []
            if teacher_only
            else Dojos.query.join(DojoUsers)
            .options(
                selectinload(Dojos.users),
                selectinload(Dojos.modules).selectinload(DojoModules.challenges),
            )
            .filter(DojoUsers.user_id == user.id)
            .order_by(Dojos.name, Dojos.dojo_id)
            .all()
        )
        thread = (
            TeachingAgentThreads.query.filter_by(user_id=user.id, status="ACTIVE")
            .filter(TeachingAgentThreads.phase != "SELF_LEARNING")
            .order_by(TeachingAgentThreads.updated.desc())
            .first()
        )
        recent_attempts = (
            []
            if teacher_only
            else (
                LearningAttempts.query.filter_by(user_id=user.id)
                .order_by(LearningAttempts.started.desc())
                .limit(50)
                .all()
            )
        )
        live_sessions = []
        return _ok(
            {
                "user": {
                    "id": user.id,
                    "name": user.name,
                    "isTeacher": getattr(user, "type", None) == "admin" or bool(teacher_dojos),
                },
                "teacherDojos": (
                    [_dojo_shell_view(dojo) for dojo in teacher_dojos]
                    if shell_only
                    else [_dojo_view(focused_dojo)] if focus_only and focused_dojo
                    else [] if focus_only
                    else
                    _dojo_summary_views(teacher_dojos)
                    if summary_only
                    else [_dojo_view(dojo) for dojo in teacher_dojos]
                ),
                **({"ordinaryProjectCourseIds": [
                    dojo.dojo_id for dojo in teacher_dojos if course_policy.enabled(dojo.dojo_id)
                ]} if shell_only and course_policy.configured() else {}),
                "studentDojos": [_dojo_view(dojo) for dojo in student_dojos],
                "activeThread": _thread_view(thread) if thread else None,
                "learningAttempts": [
                    {
                        "id": attempt.id,
                        "dojoId": attempt.dojo_id,
                        "moduleIndex": attempt.module_index,
                        "challengeId": attempt.challenge_id,
                        "challengeTitle": (
                            attempt.challenge.name
                            if attempt.challenge is not None
                            else str(attempt.challenge_id)
                        ),
                        "status": attempt.status,
                    }
                    for attempt in recent_attempts
                ],
                "liveSessions": [
                    {
                        "id": session.id,
                        "title": session.title,
                        "dojoId": session.dojo_id,
                        "moduleIndex": session.module_index,
                        "started": _timestamp(session.started),
                    }
                    for session in live_sessions
                ],
                "runtimeOrigin": config.AGENT_RUNTIME_PUBLIC_ORIGIN,
                "asOf": _timestamp(datetime.datetime.utcnow()),
            }
        )
