"""Core user authz, course content snapshots, and upload security helpers."""

import codecs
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
    ATTENTION_CONTENT_STATES,
    COURSE_DEMO_ARTIFACT_TYPES,
    QUESTION_ARTIFACT_TYPES,
    _timestamp,
)
from .helpers_attachments import (
    _content_state,
)

def _current_user():
    user = get_current_user()
    if user is None:
        raise ScopeError("Authentication required")
    return user


def _teacher_dojos(user, *, eager=False, include_modules=False):
    hidden_ids = set(str(get_config(f"course_catalog_hidden_user_{user.id}", "") or "").split(","))
    query = Dojos.query
    if getattr(user, "type", None) != "admin":
        query = query.join(DojoAdmins).filter(DojoAdmins.user_id == user.id)
    if eager:
        # The teacher shell serializes course membership, modules and
        # challenges.  Loading those collections in three bounded queries
        # avoids a query per course/module on accounts with larger catalogs.
        query = query.options(
            selectinload(Dojos.users),
            selectinload(Dojos.modules).selectinload(DojoModules.challenges),
        )
    elif include_modules:
        query = query.options(selectinload(Dojos.modules))
    return [
        dojo for dojo in query.order_by(Dojos.name, Dojos.dojo_id).all()
        if str(dojo.dojo_id) not in hidden_ids
    ]


def _dojo_shell_view(dojo):
    return {
        "id": dojo.dojo_id,
        "referenceId": dojo.reference_id,
        "name": dojo.name,
        "access": "public" if dojo.type == "public" else "private",
        "modules": [
            {
                "index": module.module_index,
                "id": module.id,
                "name": module.name,
            }
            for module in dojo.modules
        ],
    }


def _require_teacher(user):
    if getattr(user, "type", None) == "admin":
        return
    if not DojoAdmins.query.filter_by(user_id=user.id).first():
        raise ScopeError("Teacher permission required")


def _artifact_student_safe_for_user(artifact, user):
    # A personal artifact is private to its owner, but the owner still needs the
    # complete authoring payload (workspace identity, lineage and revision
    # content) to open and continue working on it.  The student-safe projection
    # is for enrolled learners viewing somebody else's published course
    # artifact; applying it to the owner made a successfully materialized
    # personal artifact look incomplete to both the UI and lifecycle clients.
    if artifact.owner_id == user.id:
        return False
    if getattr(user, "type", None) == "admin":
        return False
    if artifact.dojo_id is not None and DojoAdmins.query.filter_by(
        dojo_id=artifact.dojo_id,
        user_id=user.id,
    ).first():
        return False
    return True


def _dojo_view(dojo, *, include_modules=True):
    student_count = sum(1 for membership in dojo.users if membership.type != "admin")
    challenge_count = sum(
        1
        for module in dojo.modules
        for challenge in module.challenges
        if is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"
    )
    result = {
        "id": dojo.dojo_id,
        "referenceId": dojo.reference_id,
        "name": dojo.name,
        "description": dojo.description,
        "access": "public" if dojo.type == "public" else "private",
        "official": bool(dojo.official),
        "repositoryBacked": bool(dojo.repository),
        "studentCount": student_count,
        "moduleCount": len(dojo.modules),
        "challengeCount": challenge_count,
    }
    result["modules"] = (
        [
            {
                "index": module.module_index,
                "id": module.id,
                "name": module.name,
                "description": module.description,
                "challenges": [
                    {
                        "id": challenge.id,
                        "challengeId": challenge.challenge_id,
                        "index": challenge.challenge_index,
                        "name": challenge.name or challenge.id,
                        "required": bool(challenge.required),
                        "exerciseMode": challenge.exercise_mode,
                        "icon": catalog_icon(challenge),
                        "url": f"/{dojo.reference_id}/{module.id}/{challenge.id}",
                    }
                    for challenge in module.challenges
                    if is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"
                ],
            }
            for module in dojo.modules
        ]
        if include_modules
        else []
    )
    return result


def _content_count(items):
    states = [item["state"] for item in items]
    return {
        "total": len(items),
        "draft": sum(state not in {"published", "archived", "deleted"} for state in states),
        "published": sum(state == "published" for state in states),
        "needsAttention": sum(state in ATTENTION_CONTENT_STATES for state in states),
    }


def _question_course_order(item):
    position = item.get("sortOrder")
    return (
        item.get("moduleIndex") is None,
        int(item.get("moduleIndex") or 0),
        position is None,
        int(position or 0),
        str(item.get("created") or ""),
        str(item.get("id") or ""),
    )


def _course_question_people(published_ids, drafts):
    profiles = (
        {
            row.challenge_id: row
            for row in LearningChallengeProfiles.query.filter(
                LearningChallengeProfiles.challenge_id.in_(published_ids)
            ).all()
        }
        if published_ids
        else {}
    )
    owner_ids = {
        draft.author_id for draft in drafts if draft.author_id is not None
    } | {
        profile.author_id
        for profile in profiles.values()
        if profile.author_id is not None
    }
    owner_names = (
        {
            row.id: str(row.name or "课程教师")
            for row in Users.query.filter(Users.id.in_(owner_ids)).all()
        }
        if owner_ids
        else {}
    )
    return profiles, owner_names


def _course_question_list_inputs(dojos, drafts_by_dojo):
    # Only courses with legacy runtime references use the richer question view.
    dojo_ids = [dojo.dojo_id for dojo in dojos if any(
        draft.published_challenge_id is None and is_runtime_reference(draft)
        for draft in drafts_by_dojo[dojo.dojo_id]
    )]
    if not dojo_ids:
        return {}

    modules_by_dojo = defaultdict(dict)
    for module in DojoModules.query.filter(DojoModules.dojo_id.in_(dojo_ids)).all():
        modules_by_dojo[module.dojo_id][module.module_index] = module
    challenges_by_dojo = defaultdict(list)
    published_ids = []
    for challenge in DojoChallenges.query.filter(
        DojoChallenges.dojo_id.in_(dojo_ids)
    ).options(joinedload(DojoChallenges.module)).all():
        challenges_by_dojo[challenge.dojo_id].append(challenge)
        if _course_question_published(challenge):
            published_ids.append(challenge.challenge_id)
    unpublished_by_dojo = {
        dojo_id: [draft for draft in drafts_by_dojo[dojo_id] if draft.published_challenge_id is None]
        for dojo_id in dojo_ids
    }
    profiles, owner_names = _course_question_people(
        published_ids, [draft for drafts in unpublished_by_dojo.values() for draft in drafts],
    )
    return {
        dojo_id: (
            modules_by_dojo[dojo_id], challenges_by_dojo[dojo_id],
            unpublished_by_dojo[dojo_id], profiles, owner_names,
        )
        for dojo_id in dojo_ids
    }


def _course_question_published(challenge):
    return is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"


def _course_question_list_views(dojo, *, inputs=None):
    if inputs is None:
        modules = {module.module_index: module for module in dojo.modules}
        challenges = DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id).all()
        drafts = (
            LearningDrafts.query.filter_by(dojo_id=dojo.dojo_id)
            .filter(~LearningDrafts.status.in_(("DELETED", "ARCHIVED")))
            .filter(LearningDrafts.published_challenge_id.is_(None))
            .all()
        )
    else:
        modules, challenges, drafts, profiles, owner_names = inputs
    challenge_index = {(row.module_index, row.id): row for row in challenges}
    published = [challenge for challenge in challenges if _course_question_published(challenge)]
    published_ids = [challenge.challenge_id for challenge in published]
    if inputs is None:
        profiles, owner_names = _course_question_people(published_ids, drafts)
    rows = []
    for challenge in published:
        module = modules.get(challenge.module_index)
        profile = profiles.get(challenge.challenge_id)
        rows.append(
            {
                "id": f"challenge:{challenge.challenge_id}",
                "kind": "published",
                "challengeId": challenge.id,
                "challengeNumericId": challenge.challenge_id,
                "draftId": None,
                "title": challenge.name or challenge.id,
                "summary": str(challenge.description or "")[:1200],
                "moduleIndex": challenge.module_index,
                "sortOrder": challenge.challenge_index,
                "moduleId": module.id if module else None,
                "moduleName": module.name if module else "未分配章节",
                "status": "PUBLISHED",
                "state": "published",
                "required": bool(challenge.required),
                "exerciseMode": str(challenge.exercise_mode or "CONTAINER").upper(),
                "icon": catalog_icon(challenge),
                "revision": profile.version if profile is not None else 1,
                "validationStatus": str(
                    ((profile.validation or {}).get("status") if profile else None)
                    or "PUBLISHED"
                ).upper(),
                "needsAttention": False,
                "ownerName": owner_names.get(
                    profile.author_id if profile is not None else None,
                    "课程教师",
                ),
                "updated": _timestamp(profile.updated) if profile is not None else None,
                "href": (
                    f"/{dojo.reference_id}/{module.id}/{challenge.id}"
                    if module
                    else f"/{dojo.reference_id}"
                ),
            }
        )
    represented_runtime_ids = set(published_ids)
    for draft in drafts:
        spec = draft.spec if isinstance(draft.spec, dict) else {}
        runtime = challenge_index.get((draft.module_index, str(spec.get("id") or "")))
        runtime = runtime if runtime and runtime_reference_matches(draft, runtime) else None
        if runtime and runtime.challenge_id in represented_runtime_ids:
            continue
        if runtime:
            represented_runtime_ids.add(runtime.challenge_id)
        validation = draft.validation if isinstance(draft.validation, dict) else {}
        module = modules.get(draft.module_index)
        state = "draft" if runtime else _content_state(draft.status, validation)
        rows.append(
            {
                "id": draft.id,
                "kind": "draft",
                "challengeId": runtime.id if runtime else None,
                "challengeNumericId": runtime.challenge_id if runtime else None,
                "draftId": draft.id,
                "title": str(runtime.name if runtime else spec.get("name") or draft.brief or "未命名题目草稿")[:240],
                "summary": str(runtime.description if runtime else spec.get("description") or draft.brief or "")[:1200],
                "moduleIndex": draft.module_index,
                "sortOrder": runtime.challenge_index if runtime else None,
                "moduleId": module.id if module else None,
                "moduleName": module.name if module else "未分配章节",
                "status": "DRAFT" if runtime else draft.status,
                "state": state,
                "required": bool(runtime.required) if runtime else bool(spec.get("required", True)),
                "exerciseMode": str(
                    runtime.exercise_mode if runtime else spec.get("exerciseMode") or spec.get("mode") or "CONTAINER"
                ).upper(),
                "icon": catalog_icon(runtime) if runtime else "fa-file-alt",
                "runtimeManaged": bool(runtime),
                "revision": draft.revision,
                "validationStatus": "NOT_APPLICABLE" if runtime else str(validation.get("status") or "PENDING"),
                "needsAttention": state in ATTENTION_CONTENT_STATES,
                "ownerName": owner_names.get(draft.author_id, "课程教师"),
                "updated": _timestamp(draft.updated),
                "created": _timestamp(draft.created),
                "href": runtime_url(runtime) if runtime else (
                    f"/teacher/courses?dojo={dojo.reference_id}"
                    f"&tab=questions&selectedId={draft.id}&view=library"
                ),
            }
        )
    return rows


def _course_content_snapshot(
    dojo,
    *,
    as_of=None,
    published_questions=None,
    drafts=None,
    artifacts=None,
    batches=None,
    batch_count=None,
    question_inputs=None,
):
    as_of = as_of or datetime.datetime.utcnow()
    if published_questions is None:
        published_questions = [
            challenge
            for challenge in DojoChallenges.query.filter_by(
                dojo_id=dojo.dojo_id
            ).all()
            if is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"
        ]
    if drafts is None:
        drafts = (
            LearningDrafts.query.filter_by(dojo_id=dojo.dojo_id)
            .filter(~LearningDrafts.status.in_(("DELETED", "ARCHIVED")))
            .order_by(LearningDrafts.updated.desc())
            .all()
        )
    unpublished_drafts = [draft for draft in drafts if draft.published_challenge_id is None]
    question_items = [
        {
            "objectType": "question",
            "objectId": f"challenge:{challenge.challenge_id}",
            "moduleIndex": challenge.module_index,
            "title": challenge.name or challenge.id,
            "state": "published",
            "updated": None,
            "nextAction": "open",
            "href": (
                f"/teacher/courses?dojo={dojo.reference_id}"
                f"&tab=questions&selectedId=challenge:{challenge.challenge_id}"
            ),
        }
        for challenge in published_questions
    ] + [
        {
            "objectType": "question",
            "objectId": draft.id,
            "moduleIndex": draft.module_index,
            "title": str((draft.spec or {}).get("name") or draft.brief or "题目草稿")[:240],
            "state": _content_state(draft.status, draft.validation),
            "updated": draft.updated,
            "nextAction": (
                "retry_validation"
                if _content_state(draft.status, draft.validation) == "failed"
                else "review"
            ),
            "href": (
                f"/teacher/courses?dojo={dojo.reference_id}"
                f"&tab=questions&selectedId={draft.id}"
            ),
        }
        for draft in unpublished_drafts
    ]
    if any(is_runtime_reference(draft) for draft in unpublished_drafts):
        question_items = [
            {
                "objectType": "question",
                "objectId": item["id"],
                "moduleIndex": item["moduleIndex"],
                "title": item["title"],
                "state": item["state"],
                "updated": datetime.datetime.fromisoformat(item["updated"].removesuffix("Z")) if item["updated"] else None,
                "nextAction": "retry_validation" if item["needsAttention"] else "open",
                "href": item["href"],
            }
            for item in _course_question_list_views(dojo, inputs=question_inputs)
        ]

    if artifacts is None:
        artifacts = (
            TeachingArtifacts.query.filter_by(dojo_id=dojo.dojo_id)
            .filter(
                TeachingArtifacts.status != "ARCHIVED",
                # Personal self-learning artifacts have a separate review and
                # visibility lifecycle.  They must not inflate the normal
                # courseware counts shown by a teacher course workspace.
                TeachingArtifacts.self_workspace_id.is_(None),
            )
            .order_by(TeachingArtifacts.updated.desc())
            .all()
        )
    demo_items = []
    courseware_items = []
    for artifact in artifacts:
        if (
            artifact.artifact_type in QUESTION_ARTIFACT_TYPES
        ):
            continue
        item = {
            "objectType": (
                "demo"
                if artifact.artifact_type in COURSE_DEMO_ARTIFACT_TYPES
                else "courseware"
            ),
            "objectId": artifact.id,
            "moduleIndex": artifact.module_index,
            "title": artifact.title,
            "state": _content_state(artifact.status),
            "updated": artifact.updated,
            "nextAction": (
                "retry_generation"
                if _content_state(artifact.status) == "failed"
                else "review"
                if _content_state(artifact.status) == "needs_review"
                else "open"
            ),
            "href": f"/teacher/artifacts/{artifact.id}",
        }
        if artifact.artifact_type in COURSE_DEMO_ARTIFACT_TYPES:
            demo_items.append(item)
        else:
            courseware_items.append(item)

    if batches is None:
        batches = (
            TeachingGenerationBatches.query.filter_by(dojo_id=dojo.dojo_id)
            .order_by(TeachingGenerationBatches.updated.desc())
            .limit(100)
            .all()
        )
    if batch_count is None:
        batch_count = len(batches)
    batch_attention = [
        {
            "objectType": "generation_batch",
            "objectId": batch.id,
            "moduleIndex": batch.module_index,
            "title": str((batch.plan or {}).get("brief") or "批量生成题目")[:240],
            "state": str(batch.status or "").lower(),
            "updated": batch.updated,
            "nextAction": (
                "retry_failed"
                if batch.status in {"PARTIAL_SUCCESS", "FAILED"}
                else "review_results"
            ),
            "href": (
                f"/teacher/courses?dojo={dojo.reference_id}"
                "&tab=questions&view=library"
            ),
        }
        for batch in batches
        if batch.status in {"NEEDS_REVIEW", "PARTIAL_SUCCESS", "FAILED"}
    ]
    attention = [
        item
        for item in question_items + courseware_items + demo_items
        if item["state"] in ATTENTION_CONTENT_STATES
    ] + batch_attention
    attention.sort(
        key=lambda item: item.get("updated") or datetime.datetime.min,
        reverse=True,
    )

    recent_activity = [
        {
            **{key: value for key, value in item.items() if key != "updated"},
            "updated": _timestamp(item.get("updated")),
        }
        for item in sorted(
            [
                item
                for item in question_items + courseware_items + demo_items
                if item.get("updated") is not None
            ],
            key=lambda item: item["updated"],
            reverse=True,
        )[:12]
    ]
    counts = {
        "questions": _content_count(question_items),
        "courseware": _content_count(courseware_items),
        "demos": _content_count(demo_items),
    }
    count_totals = {
        key: sum(int(value.get(key) or 0) for value in counts.values())
        for key in ("total", "draft", "published", "needsAttention")
    }
    first_attention = attention[0] if attention else None
    if count_totals["total"] == 0:
        readiness = {
            "state": "empty",
            "title": "还没有可发布内容",
            "description": "先准备一份课件、一道题目或一个演示，再进入审阅与发布。",
            "nextAction": "create_content",
            "href": f"/teacher/courses?dojo={dojo.reference_id}&tab=courseware",
        }
    elif count_totals["needsAttention"]:
        readiness = {
            "state": "needs_attention",
            "title": f"{count_totals['needsAttention']} 项需要处理",
            "description": "先处理失败、部分成功或待审核内容，再安排发布。",
            "nextAction": (
                first_attention.get("nextAction") if first_attention else "review"
            ),
            "href": first_attention.get("href") if first_attention else None,
        }
    elif count_totals["draft"]:
        readiness = {
            "state": "review",
            "title": f"{count_totals['draft']} 项尚未发布",
            "description": "内容已保存为草稿，请逐项检查学生可见内容后发布。",
            "nextAction": "review_drafts",
            "href": f"/teacher/courses?dojo={dojo.reference_id}&tab=questions",
        }
    else:
        readiness = {
            "state": "ready",
            "title": f"{count_totals['published']} 项已对学生可见",
            "description": "当前没有待处理草稿或失败任务，可以继续关注学习证据。",
            "nextAction": "review_learning",
            "href": f"/teacher/courses?dojo={dojo.reference_id}&tab=students",
        }
    readiness["counts"] = count_totals
    evidence_count = sum(value["total"] for value in counts.values()) + int(batch_count)
    definitions = {
        "total": "已发布事实与尚未发布草稿的去重总数",
        "draft": "尚未发布且未归档的内容数",
        "published": "学生当前可见的有效内容数",
        "needsAttention": "等待审核、部分成功或失败且需要教师处理的内容数",
    }
    return {
        "counts": counts,
        "attention": [
            {
                **{key: value for key, value in item.items() if key != "updated"},
                "updated": _timestamp(item.get("updated")),
            }
            for item in attention[:50]
        ],
        "recentActivity": recent_activity,
        "publishReadiness": readiness,
        "evidence": {
            "asOf": _timestamp(as_of),
            "timeRange": "course_lifetime",
            "evidenceCount": evidence_count,
            "definitions": definitions,
        },
    }


def _dojo_summary_views(dojos):
    dojo_ids = [dojo.dojo_id for dojo in dojos]
    if not dojo_ids:
        return []
    student_counts = dict(
        db.session.query(DojoUsers.dojo_id, func.count(DojoUsers.user_id))
        .filter(DojoUsers.dojo_id.in_(dojo_ids), DojoUsers.type != "admin")
        .group_by(DojoUsers.dojo_id)
        .all()
    )
    module_counts = dict(
        db.session.query(DojoModules.dojo_id, func.count(DojoModules.module_index))
        .filter(DojoModules.dojo_id.in_(dojo_ids))
        .group_by(DojoModules.dojo_id)
        .all()
    )
    published_by_dojo = {dojo_id: [] for dojo_id in dojo_ids}
    challenge_rows = DojoChallenges.query.filter(
        DojoChallenges.dojo_id.in_(dojo_ids)
    ).options(
        load_only(
            DojoChallenges.dojo_id,
            DojoChallenges.module_index,
            DojoChallenges.challenge_index,
            DojoChallenges.challenge_id,
            DojoChallenges.id,
            DojoChallenges.name,
            DojoChallenges.data,
        )
    ).all()
    for challenge in challenge_rows:
        if _course_question_published(challenge):
            published_by_dojo[challenge.dojo_id].append(challenge)
    draft_by_dojo = {dojo_id: [] for dojo_id in dojo_ids}
    for draft in LearningDrafts.query.filter(
        LearningDrafts.dojo_id.in_(dojo_ids),
        ~LearningDrafts.status.in_(("DELETED", "ARCHIVED")),
    ).options(
        # The dashboard never renders the authoring conversation, candidate
        # payloads or source constraints. Those JSON documents can be much
        # larger than the summary itself, so skip them on every refresh.
        load_only(
            LearningDrafts.id,
            LearningDrafts.dojo_id,
            LearningDrafts.module_index,
            LearningDrafts.author_id,
            LearningDrafts.status,
            LearningDrafts.brief,
            LearningDrafts.spec,
            LearningDrafts.validation,
            LearningDrafts.revision,
            LearningDrafts.published_challenge_id,
            LearningDrafts.created,
            LearningDrafts.updated,
        )
    ).all():
        draft_by_dojo[draft.dojo_id].append(draft)
    artifact_by_dojo = {dojo_id: [] for dojo_id in dojo_ids}
    for artifact in TeachingArtifacts.query.filter(
        TeachingArtifacts.dojo_id.in_(dojo_ids),
        TeachingArtifacts.status != "ARCHIVED",
        TeachingArtifacts.self_workspace_id.is_(None),
    ).options(
        load_only(
            TeachingArtifacts.id,
            TeachingArtifacts.dojo_id,
            TeachingArtifacts.module_index,
            TeachingArtifacts.artifact_type,
            TeachingArtifacts.title,
            TeachingArtifacts.status,
            TeachingArtifacts.updated,
        )
    ).all():
        artifact_by_dojo[artifact.dojo_id].append(artifact)
    batch_by_dojo = {dojo_id: [] for dojo_id in dojo_ids}
    for batch in TeachingGenerationBatches.query.filter(
        TeachingGenerationBatches.dojo_id.in_(dojo_ids),
        TeachingGenerationBatches.status.in_(
            ("NEEDS_REVIEW", "PARTIAL_SUCCESS", "FAILED")
        ),
    ).options(
        load_only(
            TeachingGenerationBatches.id,
            TeachingGenerationBatches.dojo_id,
            TeachingGenerationBatches.module_index,
            TeachingGenerationBatches.status,
            TeachingGenerationBatches.plan,
            TeachingGenerationBatches.updated,
        )
    ).all():
        batch_by_dojo[batch.dojo_id].append(batch)
    batch_counts = dict(
        db.session.query(
            TeachingGenerationBatches.dojo_id,
            func.count(TeachingGenerationBatches.id),
        )
        .filter(TeachingGenerationBatches.dojo_id.in_(dojo_ids))
        .group_by(TeachingGenerationBatches.dojo_id)
        .all()
    )
    question_inputs = _course_question_list_inputs(dojos, draft_by_dojo)
    as_of = datetime.datetime.utcnow()
    summaries = []
    for dojo in dojos:
        published_questions = published_by_dojo[dojo.dojo_id]
        content = _course_content_snapshot(
            dojo,
            as_of=as_of,
            published_questions=published_questions,
            drafts=draft_by_dojo[dojo.dojo_id],
            artifacts=artifact_by_dojo[dojo.dojo_id],
            batches=batch_by_dojo[dojo.dojo_id],
            batch_count=batch_counts.get(dojo.dojo_id, 0),
            question_inputs=question_inputs.get(dojo.dojo_id),
        )
        summaries.append(
            {
            "id": dojo.dojo_id,
            "referenceId": dojo.reference_id,
            "name": dojo.name,
            "description": dojo.description,
            "access": "public" if dojo.type == "public" else "private",
            "official": bool(dojo.official),
            "repositoryBacked": bool(dojo.repository),
            "studentCount": int(student_counts.get(dojo.dojo_id, 0)),
            "moduleCount": int(module_counts.get(dojo.dojo_id, 0)),
            "challengeCount": len(published_questions),
            "counts": content["counts"],
            "attention": content["attention"],
            "publishReadiness": content["publishReadiness"],
            "recentActivity": content["recentActivity"],
            "evidence": content["evidence"],
            "modules": [],
            }
        )
    return summaries


def _management_audit(user, action, resource_type, resource_id, details=None):
    db.session.add(
        LearningAuditEvents(
            actor_id=user.id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            outcome="ALLOW",
            details=details or {},
        )
    )


def _active_resource_job(user, *, dojo_id=None, resource_key=None, resource_id=None):
    query = TeachingJobs.query.filter(
        TeachingJobs.owner_id == user.id,
        TeachingJobs.status.in_(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]),
    )
    if dojo_id is not None:
        query = query.filter(TeachingJobs.dojo_id == dojo_id)
    for job in query.order_by(TeachingJobs.created.desc()).limit(300).all():
        if resource_key is None or str(
            (job.payload or {}).get(resource_key) or ""
        ) == str(resource_id):
            return job
    return None


def _managed_module(dojo, module_index):
    try:
        module_index = int(module_index)
    except (TypeError, ValueError) as exc:
        raise ValueError("章节编号无效。") from exc
    module = DojoModules.query.filter_by(
        dojo_id=dojo.dojo_id,
        module_index=module_index,
    ).first()
    if module is None:
        raise ScopeError("未找到章节。")
    return module


def _module_slug(value, fallback):
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (slug or fallback)[:32].rstrip("-")


def _automatic_course_slug(name):
    base = _module_slug(name, "course")[:23].rstrip("-") or "course"
    return f"{base}-{secrets.token_hex(4)}"


def _unique_idempotency(user_id, prefix):
    return _supplied_idempotency(user_id, prefix, request.headers.get("Idempotency-Key"))


def _supplied_idempotency(user_id, prefix, supplied=None):
    supplied = str(supplied or "").strip()
    if supplied:
        supplied = supplied[:96]
    else:
        supplied = uuid.uuid4().hex
    return f"{prefix}:{user_id}:{supplied}"


def _safe_material_filename(value):
    leaf = unicodedata.normalize("NFC", str(value or "")).replace("\\", "/").split("/")[-1]
    leaf = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", leaf).strip(" .")
    suffix = pathlib.Path(leaf).suffix.lower()
    stem = leaf[: -len(suffix)] if suffix else leaf
    return f"{stem[:180].strip(' .') or 'material'}{suffix}"


def _material_leaf_name(filename):
    return (
        unicodedata.normalize("NFC", str(filename or ""))
        .replace("\\", "/")
        .split("/")[-1]
        .strip()
        .lower()
    )


def _is_plain_text_source_material(suffix, filename=""):
    from ._namespace import ALLOWED_MATERIAL_FILENAMES, SOURCE_CODE_MATERIAL_SUFFIXES

    normalized_suffix = str(suffix or "").lower()
    if normalized_suffix in SOURCE_CODE_MATERIAL_SUFFIXES:
        return True
    leaf = _material_leaf_name(filename)
    return bool(leaf and leaf in ALLOWED_MATERIAL_FILENAMES)


def _is_valid_utf8_text_sample(raw):
    sample = raw[:8192]
    if not sample or b"\x00" in sample:
        return False
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    try:
        decoder.decode(sample, final=len(raw) <= 8192)
        return True
    except UnicodeDecodeError:
        return False


def _valid_material_signature(suffix, raw, *, filename=""):
    if suffix == ".pdf":
        return raw.startswith(b"%PDF-")
    if suffix in {".docx", ".pptx", ".xlsx"}:
        return raw.startswith(b"PK\x03\x04")
    if suffix in {".doc", ".ppt", ".xls"}:
        return raw.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if suffix == ".png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return raw.startswith(b"\xff\xd8\xff")
    if suffix == ".webp":
        return len(raw) >= 12 and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
    if suffix == ".gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".bmp":
        return raw.startswith(b"BM")
    if _is_plain_text_source_material(suffix, filename):
        return _is_valid_utf8_text_sample(raw)
    return False


def _scan_material_security(suffix, raw, *, filename=""):
    if _is_plain_text_source_material(suffix, filename):
        if not _is_valid_utf8_text_sample(raw):
            raise ValueError("Plain-text source material must be valid UTF-8 without null bytes")
        return {
            "scanner": "aisecedu-static-v1",
            "status": "PASS",
            "activeContent": False,
            "checkedBytes": len(raw),
        }
    lowered = raw.lower()
    if suffix == ".pdf" and any(
        marker in lowered
        for marker in (b"/javascript", b"/launch", b"/embeddedfile", b"/openaction")
    ):
        raise ValueError("PDF active content is not allowed")
    if suffix in {".doc", ".ppt", ".xls"} and any(
        marker in lowered
        for marker in (b"vba", b"autoopen", b"document_open", b"shell.application")
    ):
        raise ValueError("Legacy Office active content is not allowed")
    if suffix in {".docx", ".pptx", ".xlsx"}:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) > 10000:
                    raise ValueError("Office archive contains too many entries")
                expanded = sum(entry.file_size for entry in entries)
                if expanded > 250 * 1024 * 1024:
                    raise ValueError("Office archive expands beyond the safety limit")
                for entry in entries:
                    normalized = pathlib.PurePosixPath(entry.filename)
                    if normalized.is_absolute() or ".." in normalized.parts:
                        raise ValueError("Office 文件包含不安全的内部路径；请另存为新文件或导出 PDF 后重试。")
                    name = entry.filename.lower()
                    if any(
                        marker in name
                        for marker in ("vbaproject.bin", "/embeddings/", "/activex/")
                    ):
                        raise ValueError(
                            "Office embedded active content is not allowed"
                        )
                    if entry.file_size <= 2 * 1024 * 1024 and name.endswith(
                        (".xml", ".rels")
                    ):
                        content = archive.read(entry).lower()
                        if b'targetmode="external"' in content:
                            raise ValueError(
                                "Office external relationships are not allowed"
                            )
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid Office document archive") from exc
    return {
        "scanner": "aisecedu-static-v1",
        "status": "PASS",
        "activeContent": False,
        "checkedBytes": len(raw),
    }


def _status_counts(query, status_column, id_column):
    return {
        str(status or "UNKNOWN"): int(count)
        for status, count in query.with_entities(
            status_column,
            func.count(id_column),
        )
        .group_by(status_column)
        .all()
    }


def _attempt_is_completed(attempt):
    return attempt.status in {"SOLVED", "SUBMITTED"}
