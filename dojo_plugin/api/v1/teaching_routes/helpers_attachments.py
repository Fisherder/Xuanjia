"""Attachment, digest locking, and request context helpers."""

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
    CONTENT_STATE_ALIASES,
    MAX_AGENT_CONTEXT_BYTES,
    _json_size,
    _timestamp,
)

def _thread_attachment_entries(thread):
    context = thread.context if isinstance(thread.context, dict) else {}
    raw_entries = context.get("pendingAttachments")
    if not isinstance(raw_entries, list):
        return []
    return [
        dict(item)
        for item in raw_entries[-20:]
        if isinstance(item, dict) and str(item.get("id") or "").strip()
    ]


def _material_original_filename(material):
    metadata = material.metadata_json if isinstance(material.metadata_json, dict) else {}
    original = str(metadata.get("originalFilename") or "").strip()
    original = re.split(r"[/\\]", original)[-1]
    original = re.sub(r"[\x00-\x1f\x7f]", "", original).strip()[:240]
    return original or material.filename


def _lock_material_digest(owner_id, digest):
    if db.engine.dialect.name != "postgresql":
        return
    lock_key = int.from_bytes(
        hashlib.sha256(f"{owner_id}:{digest}".encode()).digest()[:8],
        "big",
        signed=True,
    )
    db.session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    )


def _lock_agent_tool_request(idempotency_key):
    """Serialize one tool key before checking or causing any side effects."""
    if db.engine.dialect.name != "postgresql":
        return True
    lock_key = int.from_bytes(
        hashlib.sha256(f"agent-tool:{idempotency_key}".encode()).digest()[:8],
        "big",
        signed=True,
    )
    return bool(db.session.execute(
        text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    ).scalar())


def _agent_tool_request_fingerprint(thread_id, tool, arguments, generation_plan, body):
    raw_selection = body.get("generationSelection")
    selection = (
        {
            "sourceMessageId": str(raw_selection.get("sourceMessageId") or ""),
            "optionId": str(raw_selection.get("optionId") or ""),
        }
        if isinstance(raw_selection, dict)
        else None
    )
    request_identity = {
        "threadId": thread_id,
        "tool": tool,
        "arguments": arguments,
        "generationPlan": generation_plan,
        "generationSelection": selection,
        "sourceJobId": str(body.get("sourceJobId") or "").strip(),
    }
    return hashlib.sha256(
        json.dumps(
            request_identity,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _same_agent_tool_request(action, thread_id, tool, arguments, generation_plan, fingerprint):
    if action.thread_id != thread_id:
        return False
    stored = action.request_json or {}
    if stored.get("requestFingerprint"):
        return stored["requestFingerprint"] == fingerprint
    # Historical actions predate the fingerprint. Match their recorded inputs;
    # an ambiguous replay must not execute or return an unrelated old result.
    return (
        stored.get("tool") == tool
        and stored.get("arguments") == arguments
        and stored.get("generationPlan") == generation_plan
    )


def _material_attachment_view(material, *, entry=None, revision=None, job=None):
    entry = entry if isinstance(entry, dict) else {}
    owner = getattr(material, "owner", None)
    return {
        "id": material.id,
        "dojoId": material.dojo_id,
        "title": material.title,
        "filename": _material_original_filename(material),
        "mimeType": material.mime_type,
        "size": material.size,
        "status": material.status,
        "analysisStatus": revision.status if revision is not None else None,
        "intentStatus": entry.get("status"),
        "analysisJobId": entry.get("analysisJobId") or (job.id if job else None),
        "placement": entry.get("placement"),
        "ownerName": str(getattr(owner, "name", None) or "课程教师"),
        "created": _timestamp(material.created),
        "updated": _timestamp(material.updated),
        "downloadUrl": (
            f"/pwncollege_api/v1/teaching/materials/{material.id}/download"
        ),
        "previewUrl": (
            f"/pwncollege_api/v1/teaching/materials/{material.id}/preview"
        ),
        "previewMode": _material_preview_mode(material),
    }


def _material_preview_mode(material):
    """Return the safe browser preview mode for an uploaded course material."""

    mime_type = str(material.mime_type or "").split(";", 1)[0].strip().lower()
    if not mime_type:
        mime_type = str(mimetypes.guess_type(_material_original_filename(material))[0] or "")
    if mime_type == "application/pdf":
        return "pdf"
    if mime_type in {
        "image/avif",
        "image/bmp",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
    }:
        return "image"
    if mime_type.startswith("audio/"):
        return "audio"
    if mime_type.startswith("video/"):
        return "video"
    if mime_type.startswith("text/") or mime_type in {
        "application/json",
        "application/xml",
        "application/yaml",
        "application/x-yaml",
    }:
        return "text"
    return "extracted"


def _artifact_list_views(artifacts, user=None):
    """Return useful list metadata without sending complete private revisions."""
    artifacts = list(artifacts or [])
    if not artifacts:
        return []
    artifact_ids = [item.id for item in artifacts]
    revisions = (
        TeachingArtifactRevisions.query.filter(
            TeachingArtifactRevisions.artifact_id.in_(artifact_ids)
        )
        .order_by(
            TeachingArtifactRevisions.artifact_id,
            TeachingArtifactRevisions.revision.desc(),
        )
        .all()
    )
    latest = {}
    for revision in revisions:
        latest.setdefault(revision.artifact_id, revision)
    owner_ids = {item.owner_id for item in artifacts if item.owner_id is not None}
    owner_names = (
        {
            row.id: str(row.name or "课程教师")
            for row in Users.query.filter(Users.id.in_(owner_ids)).all()
        }
        if owner_ids
        else {}
    )

    def first_text(value):
        if isinstance(value, list):
            for item in value:
                text_value = first_text(item)
                if text_value:
                    return text_value
            return ""
        if isinstance(value, dict):
            for key in ("title", "name", "goal", "objective", "description", "text"):
                text_value = str(value.get(key) or "").strip()
                if text_value:
                    return text_value
            return ""
        return str(value or "").strip()

    rows = []
    for artifact in artifacts:
        data = artifact_view(artifact, include_content=False)
        revision = latest.get(artifact.id)
        content = revision.content if revision and isinstance(revision.content, dict) else {}
        experience = (
            content.get("experience")
            if isinstance(content.get("experience"), dict)
            else {}
        )
        objectives = content.get("objectives") or content.get("learningObjectives") or []
        objective = first_text(objectives)
        if not objective:
            objective = first_text(content.get("summary") or content.get("description"))
        duration = (
            content.get("durationMinutes")
            or content.get("estimatedDurationMinutes")
            or experience.get("durationMinutes")
            or experience.get("estimatedDurationMinutes")
        )
        try:
            duration = max(1, min(1440, int(duration))) if duration is not None else None
        except (TypeError, ValueError):
            duration = None
        source_refs = list(revision.source_refs or []) if revision else []
        material_count = sum(
            1
            for source in source_refs
            if isinstance(source, dict) and source.get("type") == "material"
        )
        artifact_count = sum(
            1
            for source in source_refs
            if isinstance(source, dict) and source.get("type") == "artifact"
        )
        data.update(
            {
                "state": _content_state(
                    artifact.status,
                    revision.validation if revision else None,
                ),
                "objective": objective[:360],
                "durationMinutes": duration,
                "ownerName": owner_names.get(artifact.owner_id, "课程教师"),
                "canEdit": (
                    artifact.owner_id == user.id
                    and artifact.status not in {"ARCHIVED", "DELETED"}
                    if user is not None
                    else None
                ),
                "studentAvailable": artifact.status == "PUBLISHED",
                "sourceSummary": {
                    "count": len(source_refs),
                    "materialCount": material_count,
                    "artifactCount": artifact_count,
                    "label": (
                        f"来自 {material_count} 份课程资料"
                        if material_count
                        else "直接创建"
                    ),
                },
            }
        )
        rows.append(data)
    return rows


def _material_lineage_impact(material):
    artifacts = (
        TeachingArtifacts.query.filter_by(dojo_id=material.dojo_id)
        .filter(TeachingArtifacts.status != "ARCHIVED")
        .all()
        if material.dojo_id is not None
        else []
    )
    if not artifacts:
        return {"affectedCount": 0, "publishedCount": 0, "artifacts": []}
    by_id = {item.id: item for item in artifacts}
    revisions = TeachingArtifactRevisions.query.filter(
        TeachingArtifactRevisions.artifact_id.in_(by_id)
    ).all()
    affected_ids = set()
    for revision in revisions:
        for source in revision.source_refs or []:
            if not isinstance(source, dict):
                continue
            source_id = str(source.get("id") or source.get("materialId") or "")
            if source.get("type") == "material" and source_id == material.id:
                affected_ids.add(revision.artifact_id)
    affected = [by_id[item_id] for item_id in affected_ids if item_id in by_id]
    affected.sort(key=lambda item: item.updated or item.created, reverse=True)
    return {
        "affectedCount": len(affected),
        "publishedCount": sum(item.status == "PUBLISHED" for item in affected),
        "artifacts": [
            {
                "id": item.id,
                "title": item.title,
                "type": item.artifact_type,
                "status": item.status,
                "currentRevision": item.current_revision,
            }
            for item in affected[:20]
        ],
    }


def _material_jobs(owner_id, material_ids, *, active_only=False):
    material_ids = {str(item) for item in material_ids if str(item or "").strip()}
    if not material_ids:
        return {}
    query = TeachingJobs.query.filter_by(owner_id=owner_id, kind="material.analyze")
    if active_only:
        query = query.filter(
            TeachingJobs.status.in_(("QUEUED", "RUNNING", "CANCEL_REQUESTED"))
        )
    rows = query.order_by(TeachingJobs.created.desc()).limit(500).all()
    result = {}
    for row in rows:
        material_id = str((row.payload or {}).get("materialId") or "")
        if material_id in material_ids and material_id not in result:
            result[material_id] = row
    return result


def _thread_attachment_views(thread, user):
    entries = _thread_attachment_entries(thread)
    ids = [str(item["id"]) for item in entries]
    if not ids:
        return []
    materials = TeachingMaterials.query.filter(
        TeachingMaterials.id.in_(ids),
        TeachingMaterials.owner_id == user.id,
        TeachingMaterials.status != "ARCHIVED",
    ).all()
    by_id = {material.id: material for material in materials}
    revisions = (
        TeachingMaterialRevisions.query.filter(
            TeachingMaterialRevisions.material_id.in_(ids)
        )
        .order_by(
            TeachingMaterialRevisions.material_id,
            TeachingMaterialRevisions.revision.desc(),
        )
        .all()
    )
    latest = {}
    for revision in revisions:
        latest.setdefault(revision.material_id, revision)
    jobs = _material_jobs(user.id, ids)
    return [
        _material_attachment_view(
            by_id[str(entry["id"])],
            entry=entry,
            revision=latest.get(str(entry["id"])),
            job=jobs.get(str(entry["id"])),
        )
        for entry in entries
        if str(entry["id"]) in by_id
    ]


def _remember_thread_attachment(thread, material, job, *, status):
    entries = [
        item
        for item in _thread_attachment_entries(thread)
        if str(item.get("id")) != material.id
    ]
    entries.append(
        {
            "id": material.id,
            "status": status,
            "analysisJobId": job.id if job is not None else None,
            "uploadedAt": _timestamp(datetime.datetime.utcnow()),
        }
    )
    context = {**(thread.context or {}), "pendingAttachments": entries[-20:]}
    if _json_size(context) > MAX_AGENT_CONTEXT_BYTES:
        raise ValueError("Thread attachment context exceeds 64 KiB")
    thread.context = context


def _mark_thread_attachments_referenced(thread, material_ids, message_id):
    material_ids = {str(item) for item in material_ids}
    changed = False
    entries = []
    for raw in _thread_attachment_entries(thread):
        item = dict(raw)
        if str(item.get("id")) in material_ids and item.get("status") in {
            "AWAITING_INTENT",
            "ACTIVE",
            "REFERENCED",
        }:
            item["status"] = "ACTIVE"
            item["messageId"] = message_id
            item["referencedAt"] = _timestamp(datetime.datetime.utcnow())
            changed = True
        entries.append(item)
    if changed:
        thread.context = {**(thread.context or {}), "pendingAttachments": entries}


def _mark_thread_attachment_placed(thread, material_id, placement):
    entries = []
    for raw in _thread_attachment_entries(thread):
        item = dict(raw)
        if str(item.get("id")) == str(material_id):
            item["status"] = "PLACED"
            item["placement"] = placement
            item["resolvedAt"] = _timestamp(datetime.datetime.utcnow())
        entries.append(item)
    thread.context = {**(thread.context or {}), "pendingAttachments": entries}


def _mark_thread_attachments_consumed(thread, material_ids, *, operation, job_id=None):
    material_ids = {str(item) for item in material_ids if str(item or "").strip()}
    if not material_ids:
        return
    entries = []
    now = _timestamp(datetime.datetime.utcnow())
    for raw in _thread_attachment_entries(thread):
        item = dict(raw)
        if str(item.get("id")) in material_ids:
            item["status"] = "USED"
            item["operation"] = str(operation or "generation")[:80]
            item["resolvedAt"] = now
            if job_id:
                item["resultJobId"] = str(job_id)
        entries.append(item)
    thread.context = {**(thread.context or {}), "pendingAttachments": entries}


def _material_dependency_ids(owner_id, source_refs):
    material_ids = [
        str(item.get("id"))
        for item in (source_refs or [])
        if isinstance(item, dict)
        and item.get("type") == "material"
        and item.get("id")
    ]
    return [
        job.id
        for job in _material_jobs(owner_id, material_ids, active_only=True).values()
    ]


def _message_attachment_views(user, source_refs):
    material_ids = [
        str(item.get("id"))
        for item in (source_refs or [])
        if isinstance(item, dict)
        and item.get("type") == "material"
        and item.get("id")
    ]
    if not material_ids:
        return []
    materials = TeachingMaterials.query.filter(
        TeachingMaterials.id.in_(material_ids),
        TeachingMaterials.owner_id == user.id,
        TeachingMaterials.status != "ARCHIVED",
    ).all()
    by_id = {material.id: material for material in materials}
    return [
        _material_attachment_view(by_id[material_id])
        for material_id in material_ids
        if material_id in by_id
    ]


def _agent_request_context(body, user, thread, *, include_thread_attachments=True):
    raw_constraints = body.get("constraints") or {}
    if not isinstance(raw_constraints, dict):
        raise ValueError("Constraints must be an object")
    constraints = scrub_payload(raw_constraints)

    raw_refs_value = body.get("sourceRefs") or []
    if not isinstance(raw_refs_value, list):
        raise ValueError("Source references must be an array")
    raw_refs = list(raw_refs_value)
    if include_thread_attachments:
        raw_refs.extend(unreferenced_attachment_refs(_thread_attachment_entries(thread)))
    if len(raw_refs) > 100:
        raise ValueError("At most 100 source references are allowed")
    refs = []
    material_ids = []
    seen = set()
    for ref in raw_refs:
        if not isinstance(ref, dict) or ref.get("type") != "material":
            raise ValueError("Only material source references are supported")
        material_id = str(ref.get("id") or "")
        if not material_id or material_id in seen:
            continue
        seen.add(material_id)
        material_ids.append(material_id)
        refs.append({"type": "material", "id": material_id})
    if material_ids:
        owned = {
            row.id
            for row in TeachingMaterials.query.filter(
                TeachingMaterials.id.in_(material_ids),
                TeachingMaterials.owner_id == user.id,
                or_(
                    TeachingMaterials.dojo_id == thread.dojo_id,
                    TeachingMaterials.dojo_id.is_(None),
                ),
                TeachingMaterials.status != "ARCHIVED",
            ).all()
        }
        if owned != set(material_ids):
            raise ScopeError("Source material not found")
    if not material_ids and singular_material_reference_requested(body.get("content")):
        raise ValueError("请先在“引用资料”中选择所说的那份文件，或在本次消息重新上传。")
    if (
        _json_size({"constraints": constraints, "sourceRefs": refs})
        > MAX_AGENT_CONTEXT_BYTES
    ):
        raise ValueError("Agent context exceeds 64 KiB")
    return constraints, refs


def _content_state(status, validation=None):
    normalized = str(status or "").strip().upper()
    validation_status = str(
        (validation or {}).get("status")
        if isinstance(validation, dict)
        else ""
    ).upper()
    if validation_status in {"BLOCK", "BLOCKED", "FAILED", "FAIL"}:
        return "failed"
    if normalized in CONTENT_STATE_ALIASES:
        return CONTENT_STATE_ALIASES[normalized]
    return "unknown"
