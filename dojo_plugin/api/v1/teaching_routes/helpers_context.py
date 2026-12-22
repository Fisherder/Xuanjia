"""Thread, candidate, workspace, and generation batch helpers."""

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
    COMPLEX_ARTIFACT_TYPES,
    SELF_LEARNING_ARTIFACT_TYPES,
    SelfLearningReviewStateConflict,
    _timestamp,
)
from .helpers_core import (
    _require_teacher,
)

def _thread_for_owner(thread_id, user):
    thread = TeachingAgentThreads.query.filter_by(
        id=thread_id,
        user_id=user.id,
    ).first()
    if thread is None or thread.status == "SUPERSEDED":
        raise ScopeError("Thread not found")
    return thread


def _thread_title_from_message(content):
    """Create a stable, readable sidebar title from the first user turn."""

    title = re.sub(r"\s+", " ", str(content or "")).strip().strip("。！？!?；;")
    if not title:
        return "新教学对话"
    return f"{title[:38]}…" if len(title) > 38 else title


def _thread_card_views(cards):
    job_card_ids = {
        str(card.object_id)
        for card in cards
        if card.card_type == "job" and card.object_id
    }
    legacy_action_ids = {
        str(card.object_id)
        for card in cards
        if card.card_type == "course_operation"
        and (card.state or {}).get("tool") == "challenge.generate"
        and card.object_id
    }
    filters = []
    if job_card_ids:
        filters.append(TeachingJobs.id.in_(job_card_ids))
    if legacy_action_ids:
        filters.append(TeachingJobs.action_id.in_(legacy_action_ids))
    jobs = (
        TeachingJobs.query.filter(
            TeachingJobs.kind == "learning.authoring",
            or_(*filters),
        )
        .order_by(TeachingJobs.created.desc())
        .all()
        if filters
        else []
    )
    jobs_by_id = {str(job.id): job for job in jobs}
    jobs_by_action = {}
    for job in jobs:
        if job.action_id:
            jobs_by_action.setdefault(str(job.action_id), job)

    legacy_ids = {
        str((job.payload or {}).get("legacyJobId"))
        for job in jobs
        if (job.payload or {}).get("legacyJobId")
    }
    legacy_titles = {
        str(row.id): row.title
        for row in (
            LearningAuthoringJobs.query.filter(
                LearningAuthoringJobs.id.in_(legacy_ids)
            ).all()
            if legacy_ids
            else []
        )
    }
    draft_ids = {
        str((job.result or {}).get("draftId"))
        for job in jobs
        if isinstance(job.result, dict) and (job.result or {}).get("draftId")
    }
    drafts_by_id = {
        str(row.id): row
        for row in (
            LearningDrafts.query.filter(LearningDrafts.id.in_(draft_ids)).all()
            if draft_ids
            else []
        )
    }

    views = []
    for card in cards:
        legacy_card = (
            card.card_type == "course_operation"
            and (card.state or {}).get("tool") == "challenge.generate"
        )
        job = (
            jobs_by_action.get(str(card.object_id))
            if legacy_card
            else jobs_by_id.get(str(card.object_id))
            if card.card_type == "job"
            else None
        )
        if job is None:
            views.append(
                {
                    "id": card.id,
                    "type": card.card_type,
                    "objectType": card.object_type,
                    "objectId": card.object_id,
                    "revisionId": card.revision_id,
                    "state": card.state,
                    "actions": card.actions,
                    "created": _timestamp(card.created),
                }
            )
            continue

        presented = job_view(job)
        legacy_id = str((job.payload or {}).get("legacyJobId") or "")
        result = dict(presented.get("result") or {})
        draft = drafts_by_id.get(str(result.get("draftId") or ""))
        if draft is not None:
            spec = draft.spec if isinstance(draft.spec, dict) else {}
            result["title"] = str(
                spec.get("name") or legacy_titles.get(legacy_id) or "CTF 实践题"
            )[:240]
            result["summary"] = str(
                spec.get("description")
                or draft.brief
                or "题目草稿已生成并通过可用性检查。"
            )[:500]
            presented = {**presented, "result": result}
        title = (
            result.get("title")
            or (job.payload or {}).get("title")
            or legacy_titles.get(legacy_id)
            or (card.state or {}).get("title")
            or "生成 CTF 实践题"
        )
        status = str(presented.get("status") or "").upper()
        actions = (
            ["open", "result"]
            if status == "SUCCEEDED"
            else ["open", "retry"]
            if status in {"FAILED", "CANCELED"}
            else ["open", "cancel"]
        )
        views.append(
            {
                "id": card.id,
                "type": "job",
                "objectType": "job",
                "objectId": job.id,
                "revisionId": card.revision_id,
                "state": {
                    **(card.state or {}),
                    **presented,
                    "title": title,
                    "artifactType": "question-set",
                },
                "actions": actions,
                "created": _timestamp(card.created),
            }
        )
    return views


def _thread_view(
    thread,
    *,
    include_messages=False,
    message_count=None,
    latest_message=None,
    message_rows=None,
):
    result = {
        "id": thread.id,
        "title": thread.title,
        "status": thread.status,
        "pinned": bool(thread.pinned),
        "archivedAt": _timestamp(thread.archived_at),
        "phase": thread.phase,
        "dojoId": thread.dojo_id,
        "moduleIndex": thread.module_index,
        "context": thread.context,
        "created": _timestamp(thread.created),
        "updated": _timestamp(thread.updated),
    }
    if message_count is not None:
        result["messageCount"] = int(message_count)
    if latest_message is not None:
        result["latestMessage"] = re.sub(
            r"\s+", " ", str(latest_message or "")
        ).strip()[:120]
    if include_messages:
        result["historySource"] = (
            "session-events" if message_rows is not None else "legacy-messages"
        )
        result["lastEventSequence"] = (
            db.session.query(func.max(TeachingAgentSessionEvents.sequence))
            .filter_by(thread_id=thread.id)
            .scalar() or 0
        )
        result["pendingTurns"] = pending_turns(db.session, thread)
        jobs = TeachingJobs.query.filter_by(owner_id=thread.user_id, thread_id=thread.id, kind="agent.chat").order_by(TeachingJobs.created.desc()).limit(100).all()
        result["harnessJobs"] = [job_view(job) for job in jobs if (job.payload or {}).get("harnessVersion") and not (job.payload or {}).get("harnessInternal")]
        messages = message_rows if message_rows is not None else (
            TeachingAgentMessages.query.filter_by(thread_id=thread.id)
            .order_by(TeachingAgentMessages.id)
            .all()
        )
        message_ids = [message.id for message in messages]
        cards = (
            ConversationCards.query.filter(
                ConversationCards.message_id.in_(message_ids)
            )
            .order_by(ConversationCards.created)
            .all()
            if message_ids
            else []
        )
        by_message = {}
        for card, card_view in zip(cards, _thread_card_views(cards)):
            by_message.setdefault(card.message_id, []).append(card_view)
        approval_metadata = message_approval_metadata(thread.id, messages)
        result["messages"] = [
            {
                "id": message.id,
                "role": message.role,
                "content": message.content,
                "metadata": approval_metadata[message.id],
                "created": _timestamp(message.created),
                "cards": by_message.get(message.id, []),
            }
            for message in messages
        ]
    return result


def _thread_list_views(rows):
    """Add message counts and previews without issuing one query per thread."""

    if not rows:
        return []
    thread_ids = [row.id for row in rows]
    counts = dict(
        db.session.query(
            TeachingAgentMessages.thread_id,
            func.count(TeachingAgentMessages.id),
        )
        .filter(TeachingAgentMessages.thread_id.in_(thread_ids))
        .group_by(TeachingAgentMessages.thread_id)
        .all()
    )
    latest_ids = [
        message_id
        for _, message_id in (
            db.session.query(
                TeachingAgentMessages.thread_id,
                func.max(TeachingAgentMessages.id),
            )
            .filter(TeachingAgentMessages.thread_id.in_(thread_ids))
            .group_by(TeachingAgentMessages.thread_id)
            .all()
        )
        if message_id is not None
    ]
    latest = {
        message.thread_id: message.content
        for message in (
            TeachingAgentMessages.query.filter(
                TeachingAgentMessages.id.in_(latest_ids)
            ).all()
            if latest_ids
            else []
        )
    }
    return [
        _thread_view(
            row,
            message_count=counts.get(row.id, 0),
            latest_message=latest.get(row.id, ""),
        )
        for row in rows
    ]


def _candidate_set_for_user(candidate_set_id, user):
    item = TeachingCandidateSets.query.filter_by(
        id=candidate_set_id,
        owner_id=user.id,
    ).first()
    if item is None:
        raise ScopeError("Candidate set not found")
    return item


def _candidate_generation_job(candidate_set, user):
    if (
        str((candidate_set.request_json or {}).get("generationMode") or "").lower()
        != "single"
    ):
        return None
    recent = (
        TeachingJobs.query.filter_by(
            owner_id=user.id,
            kind=(
                "self.candidate.generate"
                if candidate_set.self_workspace_id
                else "candidate.generate"
            ),
        )
        .order_by(TeachingJobs.created.desc())
        .limit(50)
        .all()
    )
    return next(
        (
            row
            for row in recent
            if (row.payload or {}).get("candidateSetId") == candidate_set.id
            or (
                isinstance(row.result, dict)
                and row.result.get("candidateSetId") == candidate_set.id
            )
        ),
        None,
    )


def _job_for_user(job_id, user):
    job = TeachingJobs.query.filter_by(id=job_id, owner_id=user.id).first()
    if job is None:
        raise ScopeError("Job not found")
    return job


def _workspace_for_student(workspace_id, user, *, lock=False):
    query = SelfLearningWorkspaces.query.filter_by(
        id=workspace_id,
        student_id=user.id,
    )
    if lock:
        query = query.with_for_update()
    workspace = query.first()
    if workspace is None:
        raise ScopeError("Self-learning workspace not found")
    return workspace


def _workspace_usage(workspace):
    candidate_sets = TeachingCandidateSets.query.filter_by(
        self_workspace_id=workspace.id
    ).all()
    artifacts = TeachingArtifacts.query.filter_by(self_workspace_id=workspace.id).all()
    artifact_ids = [item.id for item in artifacts]
    revisions = (
        TeachingArtifactRevisions.query.filter(
            TeachingArtifactRevisions.artifact_id.in_(artifact_ids)
        ).all()
        if artifact_ids
        else []
    )
    storage_bytes = sum(
        len(
            json.dumps(
                revision.content or {},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        for revision in revisions
    )
    jobs = TeachingJobs.query.filter_by(owner_id=workspace.student_id).all()
    workspace_jobs = [
        job for job in jobs if (job.payload or {}).get("workspaceId") == workspace.id
    ]
    job_ids = [job.id for job in workspace_jobs]
    invocations = [
        invocation
        for invocation in ModelInvocations.query.filter_by(
            owner_id=workspace.student_id
        ).all()
        if invocation.job_id in job_ids
        or (invocation.parameters or {}).get("workspaceId") == workspace.id
    ]
    token_count = 0
    for invocation in invocations:
        usage = invocation.usage or {}
        total = next(
            (
                usage.get(key)
                for key in ("total_tokens", "totalTokens", "totalTokenCount")
                if isinstance(usage.get(key), (int, float))
            ),
            None,
        )
        if total is None:
            total = sum(
                float(value)
                for key, value in usage.items()
                if isinstance(value, (int, float))
                and ("input" in key.lower() or "output" in key.lower())
                and "token" in key.lower()
            )
        token_count += int(total or 0)
    complex_scenes = sum(
        1 for item in candidate_sets if item.kind in COMPLEX_ARTIFACT_TYPES
    )
    state = workspace.state or {}
    return {
        "candidateSets": len(candidate_sets),
        "artifacts": len(artifacts),
        "complexScenes": complex_scenes,
        "modelTokens": token_count,
        "storageBytes": storage_bytes,
        "labMinutes": int(state.get("labMinutes") or 0),
    }


def _workspace_view(workspace, *, include_usage=False):
    result = {
        "id": workspace.id,
        "title": workspace.title,
        "goal": workspace.goal,
        "status": workspace.status,
        "dojoId": workspace.dojo_id,
        "moduleIndex": workspace.module_index,
        "threadId": workspace.thread_id,
        "quota": workspace.quota,
        "state": workspace.state,
        "submittedArtifactId": workspace.submitted_artifact_id,
        "created": _timestamp(workspace.created),
        "updated": _timestamp(workspace.updated),
    }
    if include_usage:
        usage = _workspace_usage(workspace)
        result["usage"] = usage
        result["remaining"] = {
            key: max(0, int(limit) - int(usage.get(key, 0)))
            for key, limit in (workspace.quota or {}).items()
            if isinstance(limit, (int, float))
        }
    return result


def _workspace_visibility_label(workspace):
    return {
        "SUBMITTED": "已提交教师",
        "APPROVED": "审核已通过",
        "CHANGES_REQUESTED": "需修改后再提交",
    }.get(str(workspace.status or "").upper(), "仅自己可见")


def _personal_artifact_visibility_label(artifact):
    return {
        "COURSE_CANDIDATE": "已提交教师审阅",
        "APPROVED_PERSONAL": "审核已通过（仍为个人成果）",
        "CHANGES_REQUESTED": "需修改后再提交",
    }.get(str(artifact.status or "").upper(), "仅自己可见")


def _queue_personal_artifact_review(workspace, artifact, *, actor_id):
    """Create one review action per artifact revision without rewinding decisions."""

    if (
        artifact.owner_id != actor_id
        or artifact.self_workspace_id != workspace.id
        or artifact.dojo_id != workspace.dojo_id
        or workspace.dojo_id is None
    ):
        raise ScopeError("A course-bound personal artifact is required")

    key = f"self-review:{workspace.id}:{artifact.id}:{artifact.current_revision}"
    action = TeachingAgentActions.query.filter_by(idempotency_key=key).first()
    if action is not None:
        if action.status == "AWAITING_APPROVAL":
            return action
        raise SelfLearningReviewStateConflict(
            "该成果的当前版本已完成审核；请先生成新版本，再重新提交。"
        )

    if (
        str(artifact.status or "").upper()
        not in PERSONAL_REVIEWABLE_ARTIFACT_STATUSES
    ):
        raise SelfLearningReviewStateConflict(
            "该成果当前不能提交教师审核；请先生成新版本后再试。"
        )

    action = TeachingAgentActions(
        thread_id=workspace.thread_id,
        actor_id=actor_id,
        action_type="review-self-artifact",
        risk_level="R3",
        target_type="self_workspace",
        target_id=workspace.id,
        status="AWAITING_APPROVAL",
        idempotency_key=key,
        request_json={
            "artifactId": artifact.id,
            "dojoId": workspace.dojo_id,
            "expectedRevision": artifact.current_revision,
        },
    )
    db.session.add(action)
    artifact.status = "COURSE_CANDIDATE"
    workspace.submitted_artifact_id = artifact.id
    workspace.status = "SUBMITTED"
    workspace.updated = datetime.datetime.utcnow()
    return action


def _workspace_activity_view(workspace):
    candidate_set = (
        TeachingCandidateSets.query.filter_by(
            owner_id=workspace.student_id,
            self_workspace_id=workspace.id,
        )
        .order_by(TeachingCandidateSets.updated.desc())
        .first()
    )
    artifact = (
        TeachingArtifacts.query.filter_by(
            owner_id=workspace.student_id,
            self_workspace_id=workspace.id,
        )
        .filter(TeachingArtifacts.status != "ARCHIVED")
        .order_by(TeachingArtifacts.updated.desc())
        .first()
    )
    jobs = [
        row
        for row in TeachingJobs.query.filter_by(owner_id=workspace.student_id)
        .order_by(TeachingJobs.updated.desc())
        .limit(200)
        .all()
        if (row.payload or {}).get("workspaceId") == workspace.id
    ]
    return {
        "latestCandidateSet": (
            candidate_set_view(candidate_set) if candidate_set is not None else None
        ),
        "latestArtifact": (
            artifact_view(artifact, include_content=False) if artifact is not None else None
        ),
        "latestJob": job_view(jobs[0]) if jobs else None,
        "latestJobEvents": job_events_view(jobs[0].id) if jobs else [],
        "recentJobs": [job_view(row) for row in jobs[:8]],
    }


def _student_generation_grounding(user, workspace, prompt):
    return build_student_course_grounding(
        user,
        workspace.dojo_id,
        module_index=workspace.module_index,
        prompt=prompt,
    )


def _student_generation_payload(grounding, payload):
    return {
        **payload,
        "sourceRefs": grounding["sourceRefs"],
        "sourceMaterials": grounding["sourceMaterials"],
        "materialContext": grounding["materialContext"],
        "materialDossier": grounding["materialDossier"],
        "courseContext": grounding["courseContext"],
    }


def _self_learning_artifact_type(value):
    artifact_type = str(value or "learning-path").strip().lower()
    if artifact_type == "slides":
        artifact_type = "slide-deck"
    if artifact_type not in SELF_LEARNING_ARTIFACT_TYPES:
        raise ValueError("Unsupported self-learning content type")
    return artifact_type


def _require_workspace_capacity(workspace, resource, amount=1):
    quota = int((workspace.quota or {}).get(resource, 0))
    if quota <= 0:
        return
    used = int(_workspace_usage(workspace).get(resource, 0))
    if used + amount > quota:
        raise OverflowError(f"Personal {resource} quota reached")


def _action_view(action):
    approval = TeachingAgentApprovals.query.filter_by(action_id=action.id).first()
    decision_event = recorded_decision(action.thread_id, f'action:{action.id}')
    execution = action_execution(action)
    execution_status = ({'SUCCEEDED': 'APPROVED', 'FAILED': 'EXECUTION_FAILED',
                         'CANCELED': 'EXECUTION_CANCELED'}.get(execution['status'], 'EXECUTING')
                        if execution else None)
    request_json = action.request_json or {}
    result = execution['result'] if execution and execution['status'] == 'SUCCEEDED' else action.result
    if execution and execution.get('kind') == 'teacher-tool' and execution['status'] == 'SUCCEEDED':
        receipt = execution['result'] or {}
        result = receipt.get('result') or {}
        execution_status = receipt.get('actionStatus') or 'COMPLETED'
        child_ids = receipt.get('childJobIds') or []
        if child_ids:
            children = TeachingJobs.query.filter(TeachingJobs.id.in_(child_ids), TeachingJobs.owner_id == action.actor_id).all()
            states = [child.status for child in children]
            execution_status = ('PENDING' if any(state in {'QUEUED', 'RUNNING', 'CANCEL_REQUESTED'} for state in states)
                                else 'SUCCEEDED' if len(states) == len(child_ids) and all(state == 'SUCCEEDED' for state in states)
                                else 'FAILED')
    return {
        "id": action.id,
        "threadId": action.thread_id,
        "actorId": action.actor_id,
        "type": action.action_type,
        "riskLevel": action.risk_level,
        "targetType": action.target_type,
        "targetId": action.target_id,
        "status": execution_status or (decision_event['decision'] if decision_event else action.status),
        "request": request_json,
        "sourceJobId": request_json.get("sourceJobId"),
        "title": request_json.get("title"),
        "result": result,
        "error": execution['error'] if execution else action.error,
        "execution": execution,
        "created": _timestamp(action.created),
        "completed": _timestamp(action.completed),
        "approval": (
            {
                "decision": decision_event['decision'],
                "approverId": decision_event['actorId'],
                "comment": decision_event['comment'],
                "created": decision_event['decidedAt'],
                "requestId": decision_event['requestId'],
                "requestSha256": decision_event['requestSha256'],
            }
            if decision_event else
            {
                "decision": approval.decision,
                "approverId": approval.approver_id,
                "comment": approval.comment,
                "created": _timestamp(approval.created),
            }
            if approval
            else None
        ),
        "approvalRequest": request_reference(action_request(action)),
    }


def _generation_batch_for_user(batch_id, user):
    batch = TeachingGenerationBatches.query.filter_by(
        id=str(batch_id or ""),
        owner_id=user.id,
    ).first()
    if batch is None:
        raise ScopeError("Generation batch not found")
    dojo_for_user(user, batch.dojo_id, teacher=True)
    return batch


def _generation_batch_view(batch):
    counts = dict(batch.counts or {})
    requested_count = int(batch.requested_count or 0)
    created_count = int(counts.get("created") or 0)
    validated_count = int(counts.get("validated") or 0)
    failed_count = int(counts.get("failed") or 0)
    module = DojoModules.query.filter_by(
        dojo_id=batch.dojo_id,
        module_index=batch.module_index,
    ).first()
    items = []
    for item in batch.items:
        task = item.task
        presented = job_view(task) if task is not None else None
        spec = item.spec if isinstance(item.spec, dict) else {}
        draft_spec = (
            item.draft.spec
            if item.draft is not None and isinstance(item.draft.spec, dict)
            else {}
        )
        raw_skills = (
            draft_spec.get("objectives")
            or draft_spec.get("tags")
            or spec.get("skills")
            or []
        )
        skills = []
        for raw_skill in raw_skills if isinstance(raw_skills, list) else []:
            if isinstance(raw_skill, dict):
                skill = str(
                    raw_skill.get("label")
                    or raw_skill.get("name")
                    or raw_skill.get("title")
                    or ""
                ).strip()
            else:
                skill = str(raw_skill or "").strip()
            if skill and skill not in skills:
                skills.append(skill[:120])
            if len(skills) == 4:
                break
        item_status = str(item.status or "PLANNED").upper()
        raw_validation = item.validation or {}
        if isinstance(raw_validation, dict):
            validation_status = str(
                raw_validation.get("status")
                or raw_validation.get("validation")
                or ""
            ).upper()
        else:
            validation_status = str(raw_validation or "").upper()
        if not validation_status and isinstance((presented or {}).get("result"), dict):
            validation_status = str(
                (presented or {}).get("result", {}).get("validation") or ""
            ).upper()
        if not validation_status and item_status == "NEEDS_REVIEW":
            validation_status = "PASS"
        environment_status = (
            "READY"
            if item.draft_id and item_status == "NEEDS_REVIEW"
            else "FAILED"
            if item_status == "FAILED"
            else "BUILDING"
            if item_status in {"GENERATING", "VALIDATING"}
            else "PENDING"
        )
        items.append(
            {
                "id": item.id,
                "itemIndex": item.item_index,
                "title": str(spec.get("title") or f"独立 CTF 题目 {item.item_index}"),
                "difficulty": str(spec.get("difficulty") or "按要求递进"),
                "status": str(item.status or "PLANNED").lower(),
                "taskId": item.task_id,
                "authoringJobId": item.authoring_job_id,
                "draftId": item.draft_id,
                "environmentId": (
                    (presented or {}).get("result", {}).get("environmentId")
                    if isinstance((presented or {}).get("result"), dict)
                    else None
                ),
                "environmentStatus": environment_status,
                "validation": raw_validation,
                "validationStatus": validation_status or "PENDING",
                "skills": skills,
                "failure": item.error,
                "resultTarget": (presented or {}).get("resultTarget"),
                "retryable": str(item.status or "").upper()
                in {"FAILED", "CANCELED"},
                "created": _timestamp(item.created),
                "updated": _timestamp(item.updated),
            }
        )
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
    first_draft = next((item["draftId"] for item in items if item["draftId"]), None)
    review_url = (
        f"/teacher/courses?dojo={batch.dojo.reference_id}&tab=questions"
        f"&batchId={batch.id}"
        + (f"&selectedId={first_draft}" if first_draft else "")
        if batch.dojo is not None
        else None
    )
    started_at = batch.confirmed or batch.created
    ended_at = batch.completed or datetime.datetime.utcnow()
    return {
        "id": batch.id,
        "operation": batch.operation,
        "status": status,
        "course": {
            "id": batch.dojo.dojo_id,
            "referenceId": batch.dojo.reference_id,
            "name": batch.dojo.name,
        },
        "module": {
            "index": batch.module_index,
            "id": module.id if module else None,
            "name": module.name if module else "已删除章节",
        },
        "threadId": batch.thread_id,
        "actionId": batch.action_id,
        "requestedCount": requested_count,
        "createdCount": created_count,
        "validatedCount": validated_count,
        "failedCount": failed_count,
        "actualCount": created_count,
        "independence": batch.independence,
        "exerciseMode": batch.exercise_mode,
        "publishMode": batch.publish_mode,
        "difficultyStrategy": batch.difficulty_strategy or {},
        "goal": str((batch.plan or {}).get("brief") or "生成独立 CTF 实践题")[:280],
        "items": items,
        "nextAction": next_action,
        "reviewUrl": review_url,
        "elapsedSeconds": max(0, int((ended_at - started_at).total_seconds())),
        "created": _timestamp(batch.created),
        "confirmed": _timestamp(batch.confirmed),
        "updated": _timestamp(batch.updated),
        "completed": _timestamp(batch.completed),
    }


def _action_for_teacher(action, user):
    """Keep teacher-private actions isolated while allowing course reviews."""

    if action is None:
        raise ScopeError("Action not found")
    _require_teacher(user)
    request_json = action.request_json or {}
    dojo = dojo_for_user(user, request_json.get("dojoId"), teacher=True)
    if action.action_type != "review-self-artifact":
        if action.actor_id != user.id:
            raise ScopeError("Action not found")
        return action

    if action.actor_id == user.id:
        raise ScopeError("Action not found")
    workspace = SelfLearningWorkspaces.query.filter_by(
        id=action.target_id,
        dojo_id=dojo.dojo_id,
        student_id=action.actor_id,
    ).first()
    if action.target_type != "self_workspace" or workspace is None:
        raise ScopeError("Action not found")
    return action


def _thread_for_artifact_action(artifact, user):
    thread_id = None
    if artifact.candidate_id:
        candidate = TeachingArtifactCandidates.query.filter_by(
            id=artifact.candidate_id
        ).first()
        if candidate and candidate.candidate_set:
            thread_id = candidate.candidate_set.thread_id
    thread = (
        TeachingAgentThreads.query.filter_by(id=thread_id, user_id=user.id).first()
        if thread_id
        else None
    )
    if thread is None:
        thread = (
            TeachingAgentThreads.query.filter_by(
                user_id=user.id,
                dojo_id=artifact.dojo_id,
                module_index=artifact.module_index,
                status="ACTIVE",
            )
            .order_by(TeachingAgentThreads.updated.desc())
            .first()
        )
    if thread is None:
        thread = TeachingAgentThreads(
            user_id=user.id,
            dojo_id=artifact.dojo_id,
            module_index=artifact.module_index,
            title=f"发布：{artifact.title}"[:240],
            phase="POST_CLASS",
            context={"createdFor": "artifact-publish"},
        )
        db.session.add(thread)
        db.session.flush()
    return thread


def _thread_for_dojo_action(user, dojo_id, module_index=None, title="教学操作"):
    thread = (
        TeachingAgentThreads.query.filter_by(
            user_id=user.id,
            dojo_id=dojo_id,
            module_index=module_index,
            status="ACTIVE",
        )
        .order_by(TeachingAgentThreads.updated.desc())
        .first()
    )
    if thread is None:
        thread = TeachingAgentThreads(
            user_id=user.id,
            dojo_id=dojo_id,
            module_index=module_index,
            title=str(title)[:240],
            phase="COURSE_SETUP",
            context={"createdFor": "confirmed-teaching-action"},
        )
        db.session.add(thread)
        db.session.flush()
    return thread


def _agent_progress_snapshot(dojo):
    challenges = DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id).all()
    challenge_ids = {row.challenge_id for row in challenges if row.challenge_id}
    required_ids = {row.challenge_id for row in challenges if row.challenge_id and row.required}
    enrolled = DojoUsers.query.filter(
        DojoUsers.dojo_id == dojo.dojo_id, DojoUsers.type != "admin",
    )
    verified_complete = 0
    if required_ids:
        completed = (
            db.session.query(Solves.user_id)
            .join(DojoUsers, DojoUsers.user_id == Solves.user_id)
            .filter(DojoUsers.dojo_id == dojo.dojo_id, DojoUsers.type != "admin",
                    Solves.challenge_id.in_(required_ids))
            .group_by(Solves.user_id)
            .having(func.count(func.distinct(Solves.challenge_id)) == len(required_ids))
        )
        verified_complete = completed.count()
    return {
        "challengeCount": len(challenge_ids),
        "requiredChallengeCount": len(required_ids),
        "studentCount": enrolled.count(),
        "verifiedCompleteCount": verified_complete,
    }


def _bounded_agent_fact(value, *, depth=0, text_limit=1000, item_limit=24):
    if isinstance(value, str):
        return value[:text_limit]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 4:
        return str(value)[:text_limit]
    if isinstance(value, list):
        return [
            _bounded_agent_fact(
                item,
                depth=depth + 1,
                text_limit=text_limit,
                item_limit=item_limit,
            )
            for item in value[:item_limit]
        ]
    if isinstance(value, dict):
        return {
            str(key)[:96]: _bounded_agent_fact(
                item,
                depth=depth + 1,
                text_limit=text_limit,
                item_limit=item_limit,
            )
            for key, item in list(value.items())[:item_limit]
        }
    return str(value)[:text_limit]


def _material_analysis_view(value, *, detailed=True):
    analysis = scrub_payload(value) if isinstance(value, dict) else {}
    functional_points = analysis.get("functionalPoints")
    if not isinstance(functional_points, list):
        functional_points = []
    knowledge_graph = analysis.get("knowledgeGraph")
    if not isinstance(knowledge_graph, dict):
        knowledge_graph = {}
    nodes = knowledge_graph.get("nodes")
    edges = knowledge_graph.get("edges")
    chapters = analysis.get("chapterCandidates")
    if not isinstance(nodes, list):
        nodes = []
    if not isinstance(edges, list):
        edges = []
    if not isinstance(chapters, list):
        chapters = []
    return {
        "summary": str(analysis.get("summary") or "")[:1200],
        "functionalPoints": [
            _bounded_agent_fact(item, text_limit=200, item_limit=4)
            for item in (functional_points[:10] if detailed else [])
        ],
        "knowledgeGraph": {
            "nodes": [
                _bounded_agent_fact(item, text_limit=160, item_limit=4)
                for item in (nodes[:12] if detailed else [])
            ],
            "edges": [
                _bounded_agent_fact(item, text_limit=160, item_limit=5)
                for item in (edges[:16] if detailed else [])
            ],
        },
        "chapterCandidates": [
            _bounded_agent_fact(item, text_limit=400, item_limit=8)
            for item in chapters[:12]
            if isinstance(item, dict)
        ],
    }
