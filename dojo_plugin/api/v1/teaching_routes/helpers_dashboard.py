"""Teacher agent context, job activity, and dashboard summary helpers."""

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
    _ARTIFACT_ACTIVE_JOB_STATUSES,
    _timestamp,
    logger,
)
from .helpers_attachments import (
    _thread_attachment_views,
)
from .helpers_core import (
    _status_counts,
    _teacher_dojos,
)
from .helpers_context import (
    _agent_progress_snapshot,
    _material_analysis_view,
)

def _teacher_agent_context(user, thread):
    available_courses = _teacher_dojos(user)[:200]
    snapshot = {
        "generatedAt": _timestamp(datetime.datetime.utcnow()),
        "scope": {
            "teacherId": user.id,
            "threadId": thread.id,
            "dojoId": thread.dojo_id,
            "moduleIndex": thread.module_index,
            "phase": thread.phase,
        },
        "course": None,
        "availableCourses": [
            {
                "referenceId": dojo.reference_id,
                "name": dojo.name,
                "modules": [
                    {"index": module.module_index, "name": module.name}
                    for module in dojo.modules[:100]
                ],
            }
            for dojo in available_courses
        ],
        "materials": {"statusCounts": {}, "recent": []},
        "pendingAttachments": _thread_attachment_views(thread, user),
        "candidateSets": {"statusCounts": {}},
        "artifacts": {"statusCounts": {}, "recent": []},
        "assignments": {"statusCounts": {}, "recent": []},
        "runtimeEnvironments": [profile.public_context for profile in RUNTIME_PROFILES.values()],
        "nativeAuthoring": {"recentDrafts": [], "recentJobs": []},
        "authoringStandards": authoring_standards_context(thread.dojo_id),
        "learningPatterns": [],
        "selectedLearningPattern": None,
        "jobs": {"statusCounts": {}, "recent": []},
        "classrooms": {"statusCounts": {}, "recent": []},
        "pendingApprovals": [],
        "verifiedProgress": None,
    }
    if thread.dojo_id is None:
        projects = TeachingArtifacts.query.filter_by(
            owner_id=user.id, dojo_id=None, self_workspace_id=None,
        ).filter(TeachingArtifacts.status != "ARCHIVED").order_by(
            TeachingArtifacts.updated.desc()
        ).limit(20).all()
        snapshot["artifacts"]["recent"] = [
            artifact_view(row, include_content=False) for row in projects
        ]
        snapshot["generationCollection"] = "projects"
        return snapshot

    dojo = dojo_for_user(user, thread.dojo_id, teacher=True)
    module = (
        DojoModules.query.filter_by(
            dojo_id=dojo.dojo_id,
            module_index=thread.module_index,
        ).first()
        if thread.module_index is not None
        else None
    )
    snapshot["course"] = {
        "id": dojo.dojo_id,
        "referenceId": dojo.reference_id,
        "name": dojo.name,
        "description": dojo.description,
        "access": "public" if dojo.type == "public" else "private",
        "official": bool(dojo.official),
        "repositoryBacked": bool(dojo.repository),
        "showScoreboard": bool(dojo.show_scoreboard),
        "moduleCount": DojoModules.query.filter_by(dojo_id=dojo.dojo_id).count(),
        "modules": [
            {
                "index": item.module_index,
                "id": item.id,
                "name": item.name,
                "description": item.description,
                "showChallenges": bool(item.show_challenges),
                "showScoreboard": bool(item.show_scoreboard),
                "challenges": [
                    {
                        "id": challenge.id,
                        "name": challenge.name,
                        "required": bool(challenge.required),
                        "exerciseMode": challenge.exercise_mode,
                    }
                    for challenge in item.challenges[:100]
                    if is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"
                ],
            }
            for item in dojo.modules[:100]
        ],
        "selectedModule": (
            {
                "index": module.module_index,
                "id": module.id,
                "name": module.name,
                "description": module.description,
                "challenges": [
                    {
                        "id": challenge.id,
                        "challengeId": challenge.challenge_id,
                        "name": challenge.name or challenge.id,
                        "required": bool(challenge.required),
                        "exerciseMode": challenge.exercise_mode,
                    }
                    for challenge in module.challenges[:200]
                    if is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"
                ],
            }
            if module
            else None
        ),
    }

    material_query = TeachingMaterials.query.filter_by(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
    )
    recent_materials = (
        material_query.order_by(TeachingMaterials.updated.desc()).limit(10).all()
    )
    focused_material_ids = {row.id for row in recent_materials}
    recent_material_views = []
    for row in recent_materials:
        revision = (
            TeachingMaterialRevisions.query.filter_by(material_id=row.id)
            .order_by(TeachingMaterialRevisions.revision.desc())
            .first()
        )
        analysis = (
            (revision.metadata_json or {}).get("analysis")
            if revision is not None
            else None
        )
        detailed_analysis = row.id in focused_material_ids
        analysis_view = _material_analysis_view(
            analysis,
            detailed=detailed_analysis,
        )
        chapters = analysis_view.pop("chapterCandidates")
        recent_material_views.append(
            {
                "id": row.id,
                "title": row.title,
                "filename": row.filename,
                "status": row.status,
                "analysisStatus": revision.status if revision else None,
                "revision": revision.revision if revision else None,
                "analysis": analysis_view,
                "chapterCandidates": [
                    {
                        "index": index,
                        "title": str(chapter.get("title") or f"章节 {index + 1}")[:128],
                        "description": str(
                            chapter.get("description") or chapter.get("summary") or ""
                        )[:500],
                        "objectives": [
                            str(objective)[:220]
                            for objective in (
                                chapter.get("objectives")
                                if isinstance(chapter.get("objectives"), list)
                                else []
                            )[:4]
                        ],
                        **(
                            {}
                            if detailed_analysis
                            else {"description": "", "objectives": []}
                        ),
                    }
                    for index, chapter in enumerate(chapters[:50])
                    if isinstance(chapter, dict)
                ],
            }
        )
    snapshot["materials"] = {
        "statusCounts": _status_counts(
            material_query,
            TeachingMaterials.status,
            TeachingMaterials.id,
        ),
        "focusedIds": sorted(focused_material_ids),
        "recent": recent_material_views,
    }
    candidate_query = TeachingCandidateSets.query.filter_by(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
    )
    snapshot["candidateSets"] = {
        "statusCounts": _status_counts(
            candidate_query,
            TeachingCandidateSets.status,
            TeachingCandidateSets.id,
        )
    }
    artifact_query = TeachingArtifacts.query.filter_by(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
    )
    artifact_rows = (
        artifact_query.order_by(TeachingArtifacts.created.desc()).limit(50).all()
    )

    def artifact_thread_id(row):
        candidate = row.candidate
        candidate_set = candidate.candidate_set if candidate is not None else None
        return candidate_set.thread_id if candidate_set is not None else None

    current_conversation_artifacts = [
        row for row in artifact_rows if artifact_thread_id(row) == thread.id
    ]
    other_artifacts = [
        row for row in artifact_rows if artifact_thread_id(row) != thread.id
    ]

    def artifact_context_view(row):
        return {
            "id": row.id,
            "title": row.title,
            "type": row.artifact_type,
            "status": row.status,
            "revision": row.current_revision,
            "created": _timestamp(row.created),
            "updated": _timestamp(row.updated),
            "currentConversation": artifact_thread_id(row) == thread.id,
            "publishedChallengeId": row.published_challenge_id,
        }

    snapshot["artifacts"] = {
        "statusCounts": _status_counts(
            artifact_query,
            TeachingArtifacts.status,
            TeachingArtifacts.id,
        ),
        "currentConversation": [
            artifact_context_view(row) for row in current_conversation_artifacts[:10]
        ],
        "recent": [
            artifact_context_view(row)
            for row in (current_conversation_artifacts + other_artifacts)[:10]
        ],
    }
    assignment_query = TeachingAssignments.query.filter_by(dojo_id=dojo.dojo_id)
    recent_assignments = (
        assignment_query.order_by(TeachingAssignments.updated.desc()).limit(10).all()
    )
    snapshot["assignments"] = {
        "statusCounts": _status_counts(
            assignment_query,
            TeachingAssignments.status,
            TeachingAssignments.id,
        ),
        "recent": [
            {
                "id": assignment.id,
                "title": assignment.title,
                "kind": assignment.kind,
                "status": assignment.status,
                "moduleIndex": assignment.module_index,
                "itemCount": len(assignment.items),
            }
            for assignment in recent_assignments
        ],
    }
    recent_drafts = (
        LearningDrafts.query.filter_by(
            author_id=user.id,
            dojo_id=dojo.dojo_id,
        )
        .filter(LearningDrafts.status != "DELETED")
        .order_by(LearningDrafts.updated.desc())
        .limit(10)
        .all()
    )
    recent_authoring_jobs = (
        LearningAuthoringJobs.query.filter_by(
            author_id=user.id,
            dojo_id=dojo.dojo_id,
        )
        .order_by(LearningAuthoringJobs.updated.desc())
        .limit(10)
        .all()
    )
    snapshot["nativeAuthoring"] = {
        "recentDrafts": [
            {
                "id": row.id,
                "title": str((row.spec or {}).get("name") or row.brief)[:240],
                "status": row.status,
                "moduleIndex": row.module_index,
                "validationStatus": (row.validation or {}).get("status"),
                "publishedChallengeId": row.published_challenge_id,
                "runtimeEnvironment": (row.spec or {}).get("runtimeEnvironment", "linux"),
            }
            for row in recent_drafts
        ],
        "recentJobs": [
            {
                "id": row.id,
                "draftId": row.draft_id,
                "title": row.title,
                "kind": row.kind,
                "status": row.status,
                "stage": row.stage,
                "progress": row.progress,
            }
            for row in recent_authoring_jobs
        ],
    }
    job_query = TeachingJobs.query.filter_by(
        owner_id=user.id,
        dojo_id=dojo.dojo_id,
    )
    snapshot["jobs"] = {
        "statusCounts": _status_counts(
            job_query,
            TeachingJobs.status,
            TeachingJobs.id,
        ),
        "recent": [
            {
                "id": row.id,
                "kind": row.kind,
                "status": row.status,
                "stage": row.stage,
                "progress": row.progress,
            }
            for row in job_query.order_by(TeachingJobs.updated.desc()).limit(10).all()
        ],
    }
    classroom_query = TeachingSessions.query.filter_by(dojo_id=dojo.dojo_id)
    snapshot["classrooms"] = {
        "statusCounts": _status_counts(
            classroom_query,
            TeachingSessions.status,
            TeachingSessions.id,
        ),
        "recent": [
            {
                "id": row.id,
                "title": row.title,
                "status": row.status,
                "moduleIndex": row.module_index,
                "started": _timestamp(row.started),
                "ended": _timestamp(row.ended),
            }
            for row in classroom_query.order_by(TeachingSessions.updated.desc())
            .limit(10)
            .all()
        ],
    }
    pending = (
        TeachingAgentActions.query.filter_by(status="AWAITING_APPROVAL")
        .order_by(TeachingAgentActions.created.desc())
        .limit(500)
        .all()
    )
    snapshot["pendingApprovals"] = [
        {
            "id": row.id,
            "type": row.action_type,
            "riskLevel": row.risk_level,
            "targetType": row.target_type,
            "targetId": row.target_id,
            "title": (row.request_json or {}).get("title"),
            "sourceJobId": (row.request_json or {}).get("sourceJobId"),
        }
        for row in pending
        if (row.request_json or {}).get("dojoId") == dojo.dojo_id
    ][:50]
    snapshot["verifiedProgress"] = _agent_progress_snapshot(dojo)
    return snapshot


def _agent_tool_platform_observation(tool, facts):
    if not isinstance(facts, dict):
        return None
    if tool == "dojo.select":
        return {"scope": facts.get("scope"), "course": facts.get("course")}
    if tool == "progress.read":
        return facts.get("verifiedProgress")
    if tool.startswith("material."):
        return {
            "materials": facts.get("materials"),
            "jobs": facts.get("jobs"),
            "pendingApprovals": facts.get("pendingApprovals"),
        }
    if tool.startswith("candidate."):
        return {
            "candidateSets": facts.get("candidateSets"),
            "jobs": facts.get("jobs"),
        }
    if tool.startswith("artifact."):
        return {
            "artifacts": facts.get("artifacts"),
            "jobs": facts.get("jobs"),
            "pendingApprovals": facts.get("pendingApprovals"),
        }
    if tool.startswith("job."):
        return facts.get("jobs")
    if tool.startswith("approval."):
        return facts.get("pendingApprovals")
    if tool.startswith("classroom."):
        return {
            "classrooms": facts.get("classrooms"),
            "pendingApprovals": facts.get("pendingApprovals"),
        }
    return None


def _generation_batch_dashboard_view(batch, dojo, module):
    counts = dict(batch.counts or {})
    requested_count = int(batch.requested_count or 0)
    created_count = int(counts.get("created") or 0)
    validated_count = int(counts.get("validated") or 0)
    failed_count = int(counts.get("failed") or 0)
    status = str(batch.status or "QUEUED").lower()
    next_action = (
        "retry_failed"
        if status in {"partial_success", "failed"} and failed_count
        else "review_results"
        if status == "needs_review"
        else "open_task"
        if status in {"queued", "generating", "validating"}
        else "view_history"
    )
    started_at = batch.confirmed or batch.created
    ended_at = batch.completed or datetime.datetime.utcnow()
    return {
        "id": batch.id,
        "kind": "generation_batch",
        "status": status,
        "course": {
            "id": dojo.dojo_id,
            "referenceId": dojo.reference_id,
            "name": dojo.name,
        }
        if dojo is not None
        else None,
        "module": {
            "index": batch.module_index,
            "id": module.id if module is not None else None,
            "name": module.name if module is not None else None,
        },
        "requestedCount": requested_count,
        "createdCount": created_count,
        "validatedCount": validated_count,
        "failedCount": failed_count,
        "threadId": batch.thread_id,
        "nextAction": next_action,
        "reviewUrl": (
            f"/teacher/courses?dojo={dojo.reference_id}&tab=questions&batchId={batch.id}"
            if dojo is not None
            else None
        ),
        "elapsedSeconds": max(0, int((ended_at - started_at).total_seconds())),
        "updated": _timestamp(batch.updated),
    }


def _generation_batch_task_view(batch, dojo, module):
    result = _generation_batch_dashboard_view(batch, dojo, module)
    review_url = result.get("reviewUrl")
    items = []
    for item in batch.items:
        spec = item.spec if isinstance(item.spec, dict) else {}
        item_review_url = review_url
        if item_review_url and item.draft_id:
            separator = "&" if "?" in item_review_url else "?"
            item_review_url = (
                f"{item_review_url}{separator}selectedId={quote(str(item.draft_id), safe='')}"
            )
        items.append(
            {
                "id": item.id,
                "itemIndex": item.item_index,
                "title": str(
                    spec.get("title") or f"独立 CTF 题目 {item.item_index}"
                )[:180],
                "difficulty": str(spec.get("difficulty") or "按要求递进")[:80],
                "status": str(item.status or "PLANNED").lower(),
                "failure": redact_text(item.error, limit=500)
                if item.error
                else None,
                "resultTarget": (
                    {"kind": "link", "href": item_review_url}
                    if item_review_url and item.draft_id
                    else None
                ),
            }
        )
    result.update(
        {
            "items": items,
            "created": _timestamp(batch.created),
            "completed": _timestamp(batch.completed),
        }
    )
    return result


def _job_collection_result(job):
    raw_result = job.result if isinstance(job.result, dict) else {}
    if "_generationCheckpoint" in raw_result:
        checkpoint = raw_result.get("_generationCheckpoint") or {}
        raw_result = {
            "checkpointStage": "generated",
            "requestHash": checkpoint.get("requestHash"),
        }
    result = {}
    for key in (
        "artifactId",
        "assignmentId",
        "candidateSetId",
        "challengeId",
        "draftId",
        "environmentId",
        "generationMode",
        "materialId",
        "materializationJobId",
    ):
        value = raw_result.get(key)
        if value not in (None, ""):
            result[key] = value
    for key, limit in (("title", 240), ("summary", 500)):
        value = str(raw_result.get(key) or "").strip()
        if value:
            result[key] = value[:limit]
    return result


def _job_collection_target(job, result, dojo, module, materialization_job):
    payload = job.payload if isinstance(job.payload, dict) else {}
    kind = str(job.kind or "")
    artifact_id = result.get("artifactId") or payload.get("artifactId")
    candidate_set_id = result.get("candidateSetId") or payload.get(
        "candidateSetId"
    )
    if kind in {"candidate.generate", "self.candidate.generate"}:
        if (
            artifact_id
            and materialization_job is not None
            and str(materialization_job.status or "").upper() == "SUCCEEDED"
        ):
            return {
                "kind": "link",
                "href": f"/teacher/artifacts/{quote(str(artifact_id), safe='')}",
            }
        if candidate_set_id:
            return {
                "kind": "candidate",
                "candidateSetId": str(candidate_set_id),
            }
    if artifact_id:
        return {
            "kind": "link",
            "href": f"/teacher/artifacts/{quote(str(artifact_id), safe='')}",
        }
    if dojo is None:
        return {"kind": "conversation"}
    query = {"dojo": dojo.reference_id}
    if kind == "learning.authoring":
        query["tab"] = "questions"
        draft_id = result.get("draftId") or payload.get("draftId")
        if draft_id:
            query["selectedId"] = str(draft_id)
    elif result.get("materialId") or payload.get("materialId"):
        query.update(
            {
                "tab": "courseware",
                "material": result.get("materialId") or payload.get("materialId"),
            }
        )
    elif result.get("assignmentId") or payload.get("assignmentId"):
        query.update(
            {
                "tab": "labs",
                "assignment": result.get("assignmentId")
                or payload.get("assignmentId"),
            }
        )
    elif result.get("challengeId") or payload.get("challengeId"):
        query.update(
            {
                "tab": "labs",
                "challenge": result.get("challengeId") or payload.get("challengeId"),
            }
        )
    elif kind == "agent.chat":
        return {"kind": "conversation"}
    else:
        query["tab"] = "labs" if kind.startswith("learning.") else "overview"
    if module is not None:
        query["module"] = module.id
    return {"kind": "link", "href": f"/teacher/courses?{urlencode(query)}"}


def _job_collection_view(job, dojo, module, materialization_job):
    result = _job_collection_result(job)
    payload = job.payload if isinstance(job.payload, dict) else {}
    display_job = materialization_job or job
    execution_payload = display_job.payload if isinstance(display_job.payload, dict) else {}
    status = display_job.status
    stage = display_job.stage
    updated = display_job.updated
    completed = display_job.completed
    progress = int(job.progress or 0)
    if materialization_job is not None:
        progress = (
            100
            if str(status or "").upper() == "SUCCEEDED"
            else max(50, min(99, 50 + int(materialization_job.progress or 0) // 2))
        )
    if str(status or "").upper() in {"QUEUED", "RUNNING", "CANCEL_REQUESTED"}:
        progress = min(99, max(0, progress))
        if str(stage or "").lower() in {"complete", "completed"}:
            stage = "finalizing"
    title = str(
        result.get("title")
        or payload.get("title")
        or payload.get("brief")
        or payload.get("instruction")
        or ""
    ).strip()[:240]
    view = {
        "id": job.id,
        "kind": job.kind,
        "title": title or None,
        "artifactType": payload.get("artifactType"),
        "taskListHidden": bool(payload.get("taskListHidden")),
        "status": status,
        "stage": stage,
        "progress": progress,
        "traceId": job.trace_id,
        "executionId": display_job.trace_id,
        "executionStarted": execution_payload.get("manualRetryStartedAt") or _timestamp(job.created),
        "dojoId": job.dojo_id,
        "moduleIndex": job.module_index,
        "threadId": job.thread_id,
        "attemptCount": display_job.attempt_count,
        "maxAttempts": display_job.max_attempts,
        "recovery": public_recovery(display_job),
        "result": result,
        "error": _job_failure_message(display_job),
        "failureMessage": _job_failure_message(display_job),
        "created": _timestamp(job.created),
        "updated": _timestamp(updated),
        "completed": _timestamp(completed),
        "resultTarget": _job_collection_target(
            job,
            result,
            dojo,
            module,
            materialization_job,
        ),
        "course": (
            {
                "id": dojo.dojo_id,
                "referenceId": dojo.reference_id,
                "name": dojo.name,
            }
            if dojo is not None
            else None
        ),
    }
    if payload.get("harnessVersion") and not payload.get("harnessInternal"):
        view.update(job_view(job))
    if job.kind == "learning.authoring":
        try:
            batch_index = min(5, max(1, int(payload.get("batchIndex") or 1)))
        except (TypeError, ValueError):
            batch_index = 1
        try:
            batch_count = max(batch_index, int(payload.get("batchCount") or 1))
        except (TypeError, ValueError):
            batch_count = batch_index
        view["batch"] = {
            "id": str(payload.get("batchId") or "")[:128] or None,
            "index": batch_index,
            "count": min(5, batch_count),
            "topic": str(payload.get("batchTopic") or "")[:80] or None,
        }
    return view


def _dashboard_learning_change(dojo, *, refresh=False):
    key = f"teaching-dashboard-learning:v3:{dojo.dojo_id}"
    cached = None if refresh else cache.get(key)
    if isinstance(cached, dict):
        return None if cached.get("empty") else cached
    analytics = build_course_learning_analytics(dojo, summary_only=True)
    summary = analytics.get("summary") or {}
    evidence = analytics.get("dataQuality") or {}
    if not any(
        int(summary.get(field) or 0)
        for field in ("highRiskCount", "watchCount", "stalledCount")
    ):
        cache.set(key, {"empty": True}, timeout=45)
        return None
    result = {
        "course": {
            "id": dojo.dojo_id,
            "referenceId": dojo.reference_id,
            "name": dojo.name,
        },
        "highRiskCount": int(summary.get("highRiskCount") or 0),
        "watchCount": int(summary.get("watchCount") or 0),
        "stalledCount": int(summary.get("stalledCount") or 0),
        "unknownCount": int(summary.get("unknownCount") or 0),
        "evidenceCount": int(evidence.get("evidenceEventCount") or 0),
        "studentCount": int(summary.get("studentCount") or 0),
        "confidence": (
            "low"
            if float(summary.get("averageEvidenceConfidence") or 0) < 45
            else "medium"
            if float(summary.get("averageEvidenceConfidence") or 0) < 75
            else "high"
        ),
        "updatedAt": evidence.get("generatedAt"),
        "nextAction": "review_learning",
        "href": f"/teacher/courses?dojo={dojo.reference_id}&tab=students",
    }
    cache.set(key, result, timeout=45)
    return result


def _dashboard_learning_candidates(dojos, limit=8):
    dojo_by_id = {dojo.dojo_id: dojo for dojo in dojos}
    dojo_ids = list(dojo_by_id)
    if not dojo_ids:
        return [], 0
    facts = {
        dojo_id: {
            "attempts": 0,
            "activeAttempts": 0,
            "oldestActiveAt": None,
            "events": 0,
            "concernEvents": 0,
            "skillEvidence": 0,
            "lowSkills": 0,
            "solves": 0,
            "latestAt": None,
        }
        for dojo_id in dojo_ids
    }

    def update_latest(row, value):
        if value is not None and (
            row["latestAt"] is None or value > row["latestAt"]
        ):
            row["latestAt"] = value

    attempt_rows = (
        db.session.query(
            LearningAttempts.dojo_id,
            func.count(LearningAttempts.id),
            func.max(LearningAttempts.started),
            func.sum(
                case((LearningAttempts.status == "ACTIVE", 1), else_=0)
            ),
            func.min(
                case(
                    (LearningAttempts.status == "ACTIVE", LearningAttempts.started),
                    else_=None,
                )
            ),
        )
        .filter(LearningAttempts.dojo_id.in_(dojo_ids))
        .group_by(LearningAttempts.dojo_id)
        .all()
    )
    for dojo_id, count, latest_at, active_count, oldest_active_at in attempt_rows:
        row = facts[dojo_id]
        row["attempts"] = int(count or 0)
        row["activeAttempts"] = int(active_count or 0)
        row["oldestActiveAt"] = oldest_active_at
        update_latest(row, latest_at)

    concern_event_types = (
        "terminal.command.failed",
        "lab.reset.requested",
        "lab.interrupted",
        "simulation.interrupted",
    )
    evidence_rows = (
        db.session.query(
            LearningAttempts.dojo_id,
            func.count(LearningEvidenceEvents.id),
            func.max(LearningEvidenceEvents.occurred),
            func.sum(
                case(
                    (LearningEvidenceEvents.event_type.in_(concern_event_types), 1),
                    else_=0,
                )
            ),
        )
        .join(
            LearningEvidenceEvents,
            LearningEvidenceEvents.attempt_id == LearningAttempts.id,
        )
        .filter(LearningAttempts.dojo_id.in_(dojo_ids))
        .group_by(LearningAttempts.dojo_id)
        .all()
    )
    for dojo_id, count, latest_at, concern_count in evidence_rows:
        row = facts[dojo_id]
        row["events"] = int(count or 0)
        row["concernEvents"] = int(concern_count or 0)
        update_latest(row, latest_at)

    skill_rows = (
        db.session.query(
            LearningSkillStates.dojo_id,
            func.sum(LearningSkillStates.evidence_count),
            func.max(LearningSkillStates.updated),
            func.sum(
                case(
                    (
                        (LearningSkillStates.evidence_count > 0)
                        & (LearningSkillStates.mastery < 60),
                        1,
                    ),
                    else_=0,
                )
            ),
        )
        .filter(LearningSkillStates.dojo_id.in_(dojo_ids))
        .group_by(LearningSkillStates.dojo_id)
        .all()
    )
    for dojo_id, evidence_count, latest_at, low_skill_count in skill_rows:
        row = facts[dojo_id]
        row["skillEvidence"] = int(evidence_count or 0)
        row["lowSkills"] = int(low_skill_count or 0)
        update_latest(row, latest_at)

    solve_rows = (
        db.session.query(
            DojoChallenges.dojo_id,
            func.count(func.distinct(Solves.id)),
            func.max(Solves.date),
        )
        .join(Solves, Solves.challenge_id == DojoChallenges.challenge_id)
        .filter(DojoChallenges.dojo_id.in_(dojo_ids))
        .group_by(DojoChallenges.dojo_id)
        .all()
    )
    for dojo_id, count, latest_at in solve_rows:
        row = facts[dojo_id]
        row["solves"] = int(count or 0)
        update_latest(row, latest_at)

    now = datetime.datetime.utcnow()
    stale_before = now - datetime.timedelta(days=7)
    candidates = []
    for dojo_id, row in facts.items():
        activity_count = (
            row["attempts"]
            + row["events"]
            + row["skillEvidence"]
            + row["solves"]
        )
        if activity_count <= 0:
            continue
        stale_active = (
            row["activeAttempts"]
            if row["oldestActiveAt"] is not None
            and row["oldestActiveAt"] <= stale_before
            else 0
        )
        concern_score = (
            row["lowSkills"] * 8
            + stale_active * 5
            + row["concernEvents"] * 2
        )
        candidates.append(
            (
                concern_score,
                row["lowSkills"],
                stale_active,
                row["latestAt"] or datetime.datetime.min,
                activity_count,
                dojo_by_id[dojo_id],
            )
        )
    candidates.sort(key=lambda item: item[:-1], reverse=True)
    return [item[-1] for item in candidates[:limit]], len(candidates)


def _dashboard_learning_changes(dojos, limit=8, *, refresh=False):
    candidates, candidate_count = _dashboard_learning_candidates(dojos, limit=limit)
    changes = []
    for dojo in candidates:
        try:
            change = _dashboard_learning_change(dojo, refresh=refresh)
        except Exception:
            logger.exception(
                "Unable to build dashboard learning change for dojo %s",
                dojo.dojo_id,
            )
            continue
        if change is not None:
            changes.append(change)
    changes.sort(
        key=lambda item: (
            int(item.get("highRiskCount") or 0),
            int(item.get("stalledCount") or 0),
            int(item.get("watchCount") or 0),
            int(item.get("evidenceCount") or 0),
            str(item.get("updatedAt") or ""),
        ),
        reverse=True,
    )
    return changes[:limit], {
        "totalCandidateCourses": candidate_count,
        "analyzedCourseCount": len(candidates),
        "resultCount": min(limit, len(changes)),
        "truncated": candidate_count > len(candidates),
        "limit": limit,
    }


def _artifact_job_query(artifact_id, owner_id):
    return TeachingJobs.query.filter(
        TeachingJobs.owner_id == owner_id,
        TeachingJobs.kind.in_(["artifact.materialize", "artifact.revise"]),
        or_(
            TeachingJobs.payload["artifactId"].astext == artifact_id,
            TeachingJobs.result["artifactId"].astext == artifact_id,
        ),
    )


def _job_activity_sources(job, view):
    event_job = job
    event_jobs = [job]
    if (job.payload or {}).get("harnessVersion"):
        seen = {job.id}
        for _ in range(20):
            next_id = (event_job.payload or {}).get("harnessNextJobId")
            if not next_id or next_id in seen:
                break
            next_job = TeachingJobs.query.filter_by(
                id=next_id, owner_id=job.owner_id, thread_id=job.thread_id,
            ).first()
            if next_job is None:
                break
            seen.add(next_id)
            event_jobs.append(next_job)
            event_job = next_job
    child_id = (view.get("result") or {}).get("materializationJobId")
    if child_id and job.kind in ("candidate.generate", "self.candidate.generate"):
        child = TeachingJobs.query.filter_by(
            id=child_id, owner_id=job.owner_id, kind="artifact.materialize"
        ).first()
        if child is not None:
            event_jobs = [child]
    if job.thread_id and (job.payload or {}).get("harnessVersion"):
        known_ids = {source.id for source in event_jobs}
        children = TeachingJobs.query.filter(
            TeachingJobs.owner_id == job.owner_id,
            TeachingJobs.thread_id == job.thread_id,
            TeachingJobs.payload["harnessRootJobId"].astext == job.id,
        ).order_by(TeachingJobs.created, TeachingJobs.id).all()
        event_jobs.extend(child for child in children if child.id not in known_ids)
    return event_jobs


def _job_activity_view(job, *, after_sequence=None, event_stream_id=None):
    view = job_view(job)
    event_job = job
    event_jobs = [job]
    if (job.payload or {}).get("harnessVersion"):
        seen = {job.id}
        for _ in range(20):
            next_id = (event_job.payload or {}).get("harnessNextJobId")
            if not next_id or next_id in seen:
                break
            next_job = TeachingJobs.query.filter_by(
                id=next_id, owner_id=job.owner_id, thread_id=job.thread_id,
            ).first()
            if next_job is None:
                break
            seen.add(next_id)
            event_jobs.append(next_job)
            event_job = next_job
    child_id = (view.get("result") or {}).get("materializationJobId")
    if child_id and job.kind in ("candidate.generate", "self.candidate.generate"):
        child = TeachingJobs.query.filter_by(
            id=child_id, owner_id=job.owner_id, kind="artifact.materialize"
        ).first()
        if child is not None:
            event_jobs = [child]
    messages = {
        "任务已持久化，等待执行": "已加入队列，等待开始",
        "Worker 已获取任务租约": "已分配执行资源，准备开始",
        "保存候选与 revision": "正在保存生成结果和新版本",
    }
    stream_id = hashlib.sha256("|".join(source.id for source in event_jobs).encode()).hexdigest()[:24]
    sequence_counts = [
        db.session.query(func.max(TeachingJobEvents.sequence))
        .filter(TeachingJobEvents.job_id == source.id)
        .scalar() or 0
        for source in event_jobs
    ]
    last_sequence = sum(sequence_counts)
    reset = (
        after_sequence is None
        or event_stream_id != stream_id
        or after_sequence > last_sequence
    )
    cursor = 0 if reset else after_sequence
    events = []
    offset = 0
    for source, count in zip(event_jobs, sequence_counts):
        if offset + count <= cursor:
            offset += count
            continue
        for event in job_events_view(source.id, after_sequence=max(0, cursor - offset)):
            events.append({
                **event,
                "id": f"{source.id}:{event['sequence']}",
                "sourceJobId": source.id,
                "sourceSequence": event["sequence"],
                "sequence": offset + event["sequence"],
                "message": messages.get(event["message"], event["message"]),
            })
        offset += count
    return {
        "job": view,
        "events": events,
        "eventStreamId": stream_id,
        "lastSequence": last_sequence,
        "reset": reset,
    }


def _artifact_progress_view(artifact, user):
    job = _artifact_job_query(artifact.id, user.id).order_by(
        case((TeachingJobs.status.in_(_ARTIFACT_ACTIVE_JOB_STATUSES), 0), else_=1),
        TeachingJobs.updated.desc(),
        TeachingJobs.created.desc(),
        TeachingJobs.id.desc(),
    ).first()
    if job is not None and (job.payload or {}).get("taskListHidden"):
        parent_id = (job.payload or {}).get("parentGenerationJobId")
        parent = TeachingJobs.query.filter_by(id=parent_id, owner_id=user.id).first() if parent_id else None
        if parent is not None and parent.kind in ("candidate.generate", "self.candidate.generate"):
            result = job_view(parent).get("result") or {}
            if result.get("materializationJobId") == job.id and result.get("artifactId") == artifact.id:
                job = parent
    activity = _job_activity_view(job) if job is not None else {"job": None, "events": []}
    return {
        "artifactId": artifact.id,
        "artifactStatus": artifact.status,
        "currentRevision": artifact.current_revision,
        "job": {**activity["job"], "events": activity["events"]} if activity["job"] else None,
    }
