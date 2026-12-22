"""DSH plugin metadata and agent-runtime host session/lesson routes."""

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
    AGENT_RUNTIME_TARGETS,
    LessonPayloadTooLarge,
    MAX_LESSON_ARTIFACTS,
    MAX_LESSON_BYTES,
    MAX_SESSION_EVENT_BYTES,
    _body,
    _error,
    _ok,
    _timestamp,
    teaching_namespace,
)
from .helpers_core import (
    _current_user,
    _require_teacher,
)
from .helpers_context import (
    _require_workspace_capacity,
    _workspace_for_student,
    _workspace_usage,
)
from .materials import (
    _material_source_path,
)

@teaching_namespace.route("/dsh/plugins")
class DshPluginsResource(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        from ....agent_runtime.dsh_client import list_dsh_plugins

        return _ok(list_dsh_plugins())


@teaching_namespace.route("/runtime/launch")
class AgentRuntimeLaunch(Resource):
    @authed_only
    def post(self):
        user = _current_user()
        body = _body()
        role = str(body.get("role") or "student").lower()
        target = str(
            body.get("target") or ("/prep" if role == "teacher" else "/security-learn")
        )
        dojo_id = body.get("dojoId")
        module_index = body.get("moduleIndex")
        workspace_id = body.get("workspaceId")
        try:
            if role not in AGENT_RUNTIME_TARGETS or not AGENT_RUNTIME_TARGETS[
                role
            ].fullmatch(target):
                return _error("Unsupported preview target", 400, code="INVALID_TARGET")
            if course_policy.configured():
                if workspace_id is not None or not target.startswith("/prep/"):
                    raise ScopeError("This development entry only opens ordinary teaching previews")
                resource_id = target.rstrip("/").rsplit("/", 1)[-1]
                allowed_preview_types = {
                    "lesson-plan",
                    "debate",
                    "slide-deck",
                    "interactive-lesson",
                    "simulation",
                    "attack-defense-scene",
                    "learning-flow",
                    "quiz",
                    "assessment",
                    "courseware",
                    "grade-sheet",
                }
                if role == "student":
                    artifact = artifact_for_viewer(resource_id, user)
                    if (
                        artifact.artifact_type not in allowed_preview_types
                        or artifact.status != "PUBLISHED"
                        or artifact.self_workspace_id is not None
                        or not course_policy.enabled(artifact.dojo_id)
                    ):
                        raise ScopeError("Artifact not found")
                else:
                    _require_teacher(user)
                    artifact = artifact_for_viewer(resource_id, user)
                    if artifact.self_workspace_id is not None or artifact.artifact_type not in allowed_preview_types:
                        raise ScopeError("Artifact not found")
                    if artifact.dojo_id is None:
                        if artifact.owner_id != user.id and getattr(user, "type", None) != "admin":
                            raise ScopeError("Artifact not found")
                        dojo_id = None
                        module_index = None
                    else:
                        target_dojo = dojo_id if dojo_id is not None else artifact.dojo_id
                        target_module = module_index if module_index is not None else artifact.module_index
                        scope = build_scope(
                            user,
                            role="teacher",
                            dojo_id=target_dojo,
                            module_index=target_module,
                        )
                        if (artifact.dojo_id, artifact.module_index) != (scope.dojo_id, scope.module_index):
                            raise ScopeError("Artifact not found")
                        dojo_id = scope.dojo_id
                        module_index = scope.module_index
                if artifact.artifact_type in {"simulation", "attack-defense-scene"}:
                    revision = current_artifact_revision(artifact)
                    if revision is None or not isinstance(revision.content, dict):
                        raise ScopeError("当前仿真尚未生成可预览版本。")
            if role == "teacher":
                _require_teacher(user)
                if dojo_id is None:
                    if not target.startswith("/prep/"):
                        return _error("请选择生成项目合集中的作品进行预览。", 400, code="PROJECT_REQUIRED")
                    artifact = artifact_for_user(target.rstrip("/").rsplit("/", 1)[-1], user)
                    if artifact.owner_id != user.id or artifact.dojo_id is not None or artifact.self_workspace_id is not None:
                        raise ScopeError("Artifact not found")
                    module_index = None
            elif target.rstrip("/") == "/security-learn" and not body.get(
                "workspaceId"
            ):
                return _error(
                    "Student self-learning sessions require a personal workspace",
                    400,
                    code="WORKSPACE_SCOPE_REQUIRED",
                )
            elif role == "student" and target.startswith("/prep/"):
                artifact_id = target.rstrip("/").rsplit("/", 1)[-1]
                artifact = artifact_for_viewer(artifact_id, user)
                if artifact.owner_id != user.id and artifact.status != "PUBLISHED":
                    raise ScopeError("Artifact not found")
                dojo_id = artifact.dojo_id
                module_index = artifact.module_index
                workspace_id = artifact.self_workspace_id
            scope = build_scope(
                user,
                role=role,
                dojo_id=dojo_id,
                module_index=module_index,
                workspace_id=workspace_id,
            )
            token, expires = mint_launch_ticket(user, scope, target=target)
            query = urlencode({"ticket": token})
            return _ok(
                {
                    "launchUrl": f"{config.AGENT_RUNTIME_PUBLIC_ORIGIN}/api/integration/exchange?{query}",
                    "expires": _timestamp(expires),
                },
                201,
            )
        except (ScopeError, AgentRuntimeAuthError) as exc:
            return _error(exc, 403)


@teaching_namespace.route("/runtime/exchange")
class AgentRuntimeExchange(Resource):
    @bypass_csrf_protection
    def post(self):
        try:
            require_service_auth()
            token = str(_body().get("ticket") or "")
            user, scope, session_token, target = exchange_launch_ticket(token)
            return _ok(
                {
                    "sessionToken": session_token,
                    "expiresIn": config.AGENT_RUNTIME_SESSION_TTL_SECONDS,
                    "target": target,
                    "user": {"id": user.id, "name": user.name},
                    "scope": scope.as_dict(),
                }
            )
        except AgentRuntimeAuthError as exc:
            db.session.rollback()
            return _error(exc, 401, code="INVALID_TICKET")


@teaching_namespace.route("/runtime/introspect")
class AgentRuntimeIntrospect(Resource):
    @bypass_csrf_protection
    def post(self):
        try:
            require_service_auth()
            user, scope, session_id = verify_session_token(bearer_session_token())
            model_quota = {"limited": False, "available": True}
            if scope.role == "student" and scope.workspace_id:
                workspace = _service_scoped_workspace(user, scope)
                usage = _workspace_usage(workspace)
                limit = int((workspace.quota or {}).get("modelTokens", 0))
                used = int(usage.get("modelTokens", 0))
                model_quota = {
                    "limited": limit > 0,
                    "limit": limit,
                    "used": used,
                    "remaining": max(0, limit - used) if limit > 0 else None,
                    "available": limit <= 0 or used < limit,
                }
            return _ok(
                {
                    "active": True,
                    "sessionId": session_id,
                    "user": {"id": user.id, "name": user.name},
                    "scope": scope.as_dict(),
                    "ordinaryTeachingImageAllowed": ordinary_teaching_image_allowed(user, scope, model_quota),
                    "modelQuota": model_quota,
                }
            )
        except (AgentRuntimeAuthError, ScopeError) as exc:
            db.session.rollback()
            return _error(exc, 401, code="INVALID_SESSION")


@teaching_namespace.route("/runtime/usage")
class AgentRuntimeUsage(Resource):
    @bypass_csrf_protection
    def post(self):
        try:
            require_service_auth()
            user, scope, session_id = verify_session_token(bearer_session_token())
            assert_capability(
                scope,
                "agent:chat" if scope.role == "teacher" else "self-learning:chat",
            )
            body = _body()
            external_id = str(body.get("id") or "").strip()[:128]
            source = str(body.get("source") or "global-agent-runtime")[:80]
            provider = str(body.get("providerId") or "unknown")[:80]
            model = str(body.get("modelId") or "unknown")[:160]
            if not external_id:
                return _error("Usage id is required")
            raw_usage = (
                body.get("usage") if isinstance(body.get("usage"), dict) else body
            )
            usage = {
                key: max(0, int(raw_usage.get(key) or 0))
                for key in (
                    "inputTokens",
                    "outputTokens",
                    "cacheReadTokens",
                    "cacheCreationTokens",
                    "reasoningTokens",
                )
            }
            tokens = usage["inputTokens"] + usage["outputTokens"]
            request_hash = hashlib.sha256(
                f"{session_id}:{external_id}".encode("utf-8")
            ).hexdigest()
            if db.engine.dialect.name == "postgresql":
                db.session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": (f"global-agent-usage:{request_hash}:{source[:80]}")},
                )
            existing = ModelInvocations.query.filter_by(
                request_hash=request_hash,
                route=f"global-agent-runtime:{source}"[:128],
            ).first()
            if existing:
                return _ok({"accepted": True, "deduplicated": True})
            workspace = None
            quota_exceeded = False
            if scope.role == "student":
                workspace = _service_scoped_workspace(user, scope, lock=True)
                limit = int((workspace.quota or {}).get("modelTokens", 0))
                if tokens and limit > 0:
                    used = int(_workspace_usage(workspace).get("modelTokens", 0))
                    quota_exceeded = used + tokens > limit
            invocation = ModelInvocations(
                owner_id=user.id,
                route=f"global-agent-runtime:{source}"[:128],
                provider=provider,
                actual_model=model,
                model_version=str(body.get("modelString") or model)[:80],
                parameters={
                    "source": source,
                    "role": scope.role,
                    "workspaceId": workspace.id if workspace else None,
                    "sessionId": session_id,
                    "kind": str(body.get("kind") or "llm")[:32],
                    "quotaExceeded": quota_exceeded,
                },
                usage=usage,
                request_hash=request_hash,
                status="SUCCEEDED",
                degraded=False,
            )
            db.session.add(invocation)
            db.session.commit()
            if quota_exceeded:
                return _error(
                    "Personal model token quota reached",
                    429,
                    code="QUOTA_EXCEEDED",
                )
            return _ok({"accepted": True, "invocationId": invocation.id}, 201)
        except (AgentRuntimeAuthError, ScopeError, OverflowError, ValueError) as exc:
            db.session.rollback()
            return _error(
                exc,
                429
                if isinstance(exc, OverflowError)
                else 401
                if isinstance(exc, AgentRuntimeAuthError)
                else 404
                if isinstance(exc, ScopeError)
                else 400,
                code=(
                    "QUOTA_EXCEEDED"
                    if isinstance(exc, OverflowError)
                    else "INVALID_SESSION"
                    if isinstance(exc, AgentRuntimeAuthError)
                    else "NOT_FOUND"
                    if isinstance(exc, ScopeError)
                    else "INVALID_REQUEST"
                ),
            )


@teaching_namespace.route("/runtime/jobs/<string:job_id>/model-events")
class AgentRuntimeModelEvents(Resource):
    @bypass_csrf_protection
    def post(self, job_id):
        try:
            require_service_auth()
            return _ok(record_model_event(job_id, _body()), 201)
        except AgentRuntimeAuthError:
            db.session.rollback()
            return _error("Model job not found", 404, code="NOT_FOUND")
        except ModelJournalError as exc:
            db.session.rollback()
            return _error(exc, exc.status, code="MODEL_EVENT_REJECTED")


@teaching_namespace.route("/runtime/jobs/<string:job_id>/material")
class AgentRuntimeJobMaterial(Resource):
    @bypass_csrf_protection
    def get(self, job_id):
        try:
            require_service_auth()
            job = TeachingJobs.query.filter_by(
                id=job_id
            ).filter(TeachingJobs.kind.in_(("material.analyze", "material.enrich"))).first()
            if job is None or job.status not in {"RUNNING", "QUEUED"}:
                raise ScopeError("Material job not found")
            material = TeachingMaterials.query.filter_by(
                id=job.payload.get("materialId"),
                owner_id=job.owner_id,
            ).first()
            if material is None or material.storage_key != job.payload.get(
                "storageKey"
            ):
                raise ScopeError("Material job not found")
            if job.kind == "material.enrich":
                revision = TeachingMaterialRevisions.query.filter_by(
                    id=job.payload.get("revisionId"), material_id=material.id,
                    status="READY",
                ).first()
                if revision is None:
                    return _error("资料原文索引尚未就绪", 409, code="MATERIAL_INDEX_NOT_READY")
                rows = (
                    db.session.query(TeachingMaterialChunks.content)
                    .filter_by(revision_id=revision.id)
                    .order_by(TeachingMaterialChunks.ordinal)
                    .all()
                )
                indexed_text = "".join(content for (content,) in rows)
                coverage = ((revision.metadata_json or {}).get("analysis") or {}).get("coverage") or {}
                extracted_chars = coverage.get("extractedCharacters")
                if (
                    not indexed_text.strip()
                    or (isinstance(extracted_chars, int) and extracted_chars != len(indexed_text))
                ):
                    return _error("资料原文索引不完整", 409, code="MATERIAL_INDEX_INCOMPLETE")
                return send_file(
                    io.BytesIO(indexed_text.encode("utf-8")),
                    mimetype="text/plain; charset=utf-8",
                    as_attachment=True,
                    download_name=material.filename + ".txt",
                    conditional=False,
                )
            if job.payload.get("localExtraction"):
                return _error(
                    "资料原文仅由后台索引 Worker 处理。",
                    409,
                    code="MATERIAL_INDEX_WORKER_REQUIRED",
                )
            try:
                source = _material_source_path(material)
            except ValueError as exc:
                raise ScopeError("Material file not found") from exc
            return send_file(
                source,
                mimetype=material.mime_type,
                as_attachment=True,
                download_name=material.filename,
                conditional=False,
            )
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


def _service_session(capability):
    require_service_auth()
    user, scope, session_id = verify_session_token(bearer_session_token())
    assert_capability(scope, capability)
    return user, scope, session_id


def _service_lesson_session():
    require_service_auth()
    user, scope, session_id = verify_session_token(bearer_session_token())
    assert_capability(
        scope,
        "artifact:write" if scope.role == "teacher" else "artifact:personal",
    )
    return user, scope, session_id


def _lesson_payload_size(lesson):
    if not isinstance(lesson, dict):
        raise ValueError("Lesson must be an object")
    artifacts = lesson.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("Lesson artifacts must be an array")
    if len(artifacts) > MAX_LESSON_ARTIFACTS:
        raise LessonPayloadTooLarge("Lesson contains more than 200 artifacts")
    size = len(
        json.dumps(
            lesson,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    if size > MAX_LESSON_BYTES:
        raise LessonPayloadTooLarge("Lesson payload exceeds 8 MiB")
    return size


def _lesson_artifact(
    artifact_id,
    user,
    scope,
    *,
    allow_submitted_review=False,
    allow_published_view=False,
):
    may_view = (
        allow_submitted_review and scope.role == "teacher"
    ) or (
        allow_published_view and scope.role == "student" and not scope.workspace_id
    )
    artifact = (
        artifact_for_viewer(artifact_id, user)
        if may_view
        else artifact_for_user(artifact_id, user)
    )
    if scope.workspace_id and artifact.self_workspace_id != scope.workspace_id:
        raise ScopeError("Lesson not found")
    if scope.dojo_id is not None and artifact.dojo_id != scope.dojo_id:
        raise ScopeError("Lesson not found")
    if scope.role == "teacher" and scope.dojo_id is None and (
        artifact.owner_id != user.id or artifact.dojo_id is not None or artifact.self_workspace_id is not None
    ):
        raise ScopeError("Lesson not found")
    return artifact


def _lesson_summary(artifact, *, student_safe=False):
    content = (
        artifact_view(artifact, student_safe=student_safe).get("revision") or {}
    ).get("content", {})
    lesson = (
        content.get("lesson") if isinstance(content.get("lesson"), dict) else content
    )
    return {
        "id": artifact.id,
        "title": artifact.title,
        "artifactCount": len(lesson.get("artifacts", [])),
        "updatedAt": int(artifact.updated.timestamp() * 1000),
    }


def _lesson_payload(artifact, *, student_safe=False):
    content = artifact_view(artifact, student_safe=student_safe)["revision"][
        "content"
    ]
    lesson = (
        content.get("lesson") if isinstance(content.get("lesson"), dict) else content
    )
    return {
        **lesson,
        "id": artifact.id,
        "__aiseceduRevision": artifact.current_revision,
    }


@teaching_namespace.route("/runtime/lessons")
class AgentRuntimeLessons(Resource):
    @bypass_csrf_protection
    def get(self):
        try:
            user, scope, _ = _service_lesson_session()
            student_safe = scope.role == "student" and not scope.workspace_id
            if scope.role == "student" and not scope.workspace_id:
                query = TeachingArtifacts.query.filter_by(
                    dojo_id=scope.dojo_id,
                    status="PUBLISHED",
                    self_workspace_id=None,
                )
            else:
                query = TeachingArtifacts.query.filter_by(owner_id=user.id)
            if scope.workspace_id:
                query = query.filter_by(self_workspace_id=scope.workspace_id)
            elif scope.dojo_id is not None:
                query = query.filter_by(dojo_id=scope.dojo_id)
            elif scope.role == "teacher":
                query = query.filter_by(dojo_id=None, self_workspace_id=None)
            rows = (
                query.filter(TeachingArtifacts.status != "ARCHIVED")
                .order_by(TeachingArtifacts.updated.desc())
                .all()
            )
            rows = [
                row
                for row in rows
                if isinstance(
                    _lesson_payload(row, student_safe=student_safe).get("artifacts"),
                    list,
                )
            ]
            return _ok(
                {
                    "lessons": [
                        _lesson_summary(row, student_safe=student_safe)
                        for row in rows
                    ]
                }
            )
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 401)

    @bypass_csrf_protection
    def post(self):
        try:
            user, scope, _ = _service_lesson_session()
            body = _body()
            lesson = (
                body.get("lesson") if isinstance(body.get("lesson"), dict) else body
            )
            lesson_size = _lesson_payload_size(lesson)
            title = str(lesson.get("title") or "").strip()
            if not title:
                return _error("Lesson title is required")
            if scope.role == "student":
                workspace = _service_scoped_workspace(user, scope, lock=True)
                _require_workspace_capacity(workspace, "artifacts")
                _require_workspace_capacity(workspace, "storageBytes", lesson_size)
            now_ms = int(datetime.datetime.utcnow().timestamp() * 1000)
            artifact = TeachingArtifacts(
                owner_id=user.id,
                dojo_id=scope.dojo_id,
                module_index=scope.module_index,
                self_workspace_id=scope.workspace_id,
                artifact_type="interactive-lesson",
                title=title[:240],
                status="PERSONAL_DRAFT" if scope.role == "student" else "DRAFT",
                current_revision=1,
            )
            db.session.add(artifact)
            db.session.flush()
            normalized = {
                **lesson,
                "id": artifact.id,
                "createdAt": int(lesson.get("createdAt") or now_ms),
                "updatedAt": now_ms,
                "__aiseceduRevision": 1,
            }
            revision = TeachingArtifactRevisions(
                artifact_id=artifact.id,
                revision=1,
                content=normalized,
                content_hash=content_hash(normalized),
                source_refs=[],
                validation={"status": "PENDING"},
                created_by=user.id,
                instruction="创建课件",
            )
            db.session.add(revision)
            db.session.commit()
            return _ok({"id": artifact.id, "lesson": normalized}, 201)
        except (
            AgentRuntimeAuthError,
            ScopeError,
            ValueError,
            OverflowError,
            LessonPayloadTooLarge,
        ) as exc:
            db.session.rollback()
            return _error(
                exc,
                413
                if isinstance(exc, LessonPayloadTooLarge)
                else 429
                if isinstance(exc, OverflowError)
                else 401
                if isinstance(exc, (AgentRuntimeAuthError, ScopeError))
                else 400,
                code=(
                    "PAYLOAD_TOO_LARGE"
                    if isinstance(exc, LessonPayloadTooLarge)
                    else "QUOTA_EXCEEDED"
                    if isinstance(exc, OverflowError)
                    else "INVALID_REQUEST"
                ),
            )


def _studio_agent_policy(user, scope, artifact, revision):
    """Project current service policy only for the existing Studio owner."""
    if (artifact.self_workspace_id is not None
            or (scope.module_index is not None and artifact.module_index != scope.module_index)
            or revision is None or type(revision.revision) is not int or revision.revision < 1
            or revision.revision != artifact.current_revision):
        raise ScopeError("Courseware studio not found")
    ordinary = ordinary_teaching_course(artifact.dojo_id)
    model = config.HARNESS_DEEPSEEK_MODEL if ordinary else None
    enabled = not ordinary or bool(
        model and upstream_enabled() and os.getenv("HARNESS_INTERNAL_URL", "").strip()
        and os.getenv("HARNESS_SERVICE_SECRET", "").strip()
    )
    return {
        "mode": "ordinary-harness" if ordinary else "legacy",
        "ownerId": user.id,
        "artifactId": artifact.id,
        "revision": revision.revision,
        "model": model if enabled else None,
        "enabled": enabled,
    }


@teaching_namespace.route("/runtime/lessons/<string:artifact_id>/studio")
class AgentRuntimeCoursewareStudio(Resource):
    @bypass_csrf_protection
    def get(self, artifact_id):
        try:
            user, scope, _ = _service_lesson_session()
            if scope.role != "teacher":
                raise ScopeError("Courseware studio not found")
            artifact = _lesson_artifact(artifact_id, user, scope)
            if artifact.owner_id != user.id or artifact.status == "ARCHIVED":
                raise ScopeError("Courseware studio not found")
            if course_policy.configured() and (
                not course_policy.enabled(artifact.dojo_id)
                or artifact.self_workspace_id is not None or scope.module_index != artifact.module_index
            ):
                raise ScopeError("Courseware studio not found")
            read_scope = {"ownerId": user.id, "status": artifact.status}
            policy_requested = request.args.get("agentPolicy") == "1"
            current = current_artifact_revision(artifact) if policy_requested else None
            if policy_requested:
                policy = _studio_agent_policy(user, scope, artifact, current)
                wanted = request.args.getlist("revision")
                if wanted and (len(wanted) != 1 or wanted[0] != str(policy["revision"])):
                    return _error(
                        "课件版本已变化，请重新打开当前版后继续。", 409, code="REVISION_CONFLICT",
                    )
                read_scope["agentPolicy"] = policy
            if request.args.get("authorize") == "1":
                return _ok(read_scope)
            lesson = _lesson_payload(artifact)
            requested = request.args.get("revision", type=int) if not policy_requested else None
            if requested is not None:
                revision = TeachingArtifactRevisions.query.filter_by(
                    artifact_id=artifact.id, revision=requested,
                ).first()
                if revision is None:
                    raise ScopeError("Revision not found")
                content = revision.content
                prior = content.get("lesson") if isinstance(content.get("lesson"), dict) else content
                lesson = {**prior, "id": artifact.id, "__aiseceduRevision": requested}
            rows = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
            ).order_by(TeachingArtifactRevisions.revision.desc()).limit(100).all()
            if not policy_requested:
                current = current_artifact_revision(artifact)
            return _ok({
                **read_scope,
                "lesson": lesson,
                "canPublish": artifact.dojo_id is not None and artifact.self_workspace_id is None,
                "sourceRefs": current.source_refs if current else [],
                "revisions": [{"revision": row.revision, "instruction": row.instruction,
                               "created": row.created.isoformat() + "Z"} for row in rows],
            })
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/runtime/lessons/<string:artifact_id>")
class AgentRuntimeLesson(Resource):
    @bypass_csrf_protection
    def get(self, artifact_id):
        try:
            user, scope, _ = _service_lesson_session()
            artifact = _lesson_artifact(
                artifact_id,
                user,
                scope,
                allow_submitted_review=True,
                allow_published_view=True,
            )
            if course_policy.configured() and artifact.artifact_type in {"simulation", "attack-defense-scene"}:
                revision = current_artifact_revision(artifact)
                if revision is None or not isinstance(revision.content, dict):
                    raise ScopeError("当前仿真尚未生成可预览版本。")
            lesson = _lesson_payload(
                artifact,
                student_safe=scope.role == "student" and not scope.workspace_id,
            )
            if not isinstance(lesson.get("artifacts"), list):
                return _error(
                    "Lesson is still being materialized", 409, code="NOT_READY"
                )
            return _ok({"lesson": lesson})
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @bypass_csrf_protection
    def put(self, artifact_id):
        try:
            body = _body()
            user, scope, _ = _service_lesson_session()
            artifact = _lesson_artifact(artifact_id, user, scope)
            lesson = (
                body.get("lesson") if isinstance(body.get("lesson"), dict) else body
            )
            if course_policy.configured():
                current = current_artifact_revision(artifact)
                if (scope.role != "teacher" or artifact.owner_id != user.id
                        or not course_policy.enabled(artifact.dojo_id)
                        or artifact.self_workspace_id is not None or scope.module_index != artifact.module_index
                        or artifact.artifact_type != "slide-deck" or current is None
                        or (current.content or {}).get(ordinary_courseware.PIN) != ordinary_courseware.CONTRACT):
                    raise ScopeError("Courseware studio not found")

            lesson_size = _lesson_payload_size(lesson)
            if scope.role == "student":
                workspace = _service_scoped_workspace(user, scope, lock=True)
                _require_workspace_capacity(workspace, "storageBytes", lesson_size)
            expected = int(
                lesson.get("__aiseceduRevision") or body.get("expectedRevision") or 0
            )
            if expected != artifact.current_revision:
                return _error(
                    f"Lesson is now at revision {artifact.current_revision}",
                    409,
                    code="REVISION_CONFLICT",
                )
            normalized_lesson = {
                **lesson,
                "id": artifact.id,
                "updatedAt": int(datetime.datetime.utcnow().timestamp() * 1000),
                "__aiseceduRevision": expected + 1,
            }
            current_content = artifact_view(artifact)["revision"]["content"]
            if isinstance(current_content.get("lesson"), dict):
                stored_lesson = dict(normalized_lesson)
                stored_lesson.pop("__aiseceduRevision", None)
                normalized = {**current_content, "lesson": stored_lesson}
            else:
                normalized = normalized_lesson
            revision = create_revision(
                artifact,
                user,
                expected_revision=expected,
                instruction=str(body.get("instruction") or "编辑教学内容")[:16000],
                content=normalized,
            )
            artifact.title = str(normalized_lesson.get("title") or artifact.title)[:240]
            db.session.commit()
            return _ok({"lesson": normalized_lesson, "revisionId": revision.id})
        except RevisionConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="REVISION_CONFLICT")
        except (
            AgentRuntimeAuthError,
            ScopeError,
            ValueError,
            OverflowError,
            LessonPayloadTooLarge,
        ) as exc:
            db.session.rollback()
            return _error(
                exc,
                413
                if isinstance(exc, LessonPayloadTooLarge)
                else 429
                if isinstance(exc, OverflowError)
                else 404
                if isinstance(exc, (AgentRuntimeAuthError, ScopeError))
                else 400,
                code=(
                    "PAYLOAD_TOO_LARGE"
                    if isinstance(exc, LessonPayloadTooLarge)
                    else "QUOTA_EXCEEDED"
                    if isinstance(exc, OverflowError)
                    else "NOT_FOUND"
                ),
            )

    @bypass_csrf_protection
    def delete(self, artifact_id):
        try:
            user, scope, _ = _service_lesson_session()
            artifact = _lesson_artifact(artifact_id, user, scope)
            if artifact.status in {"PUBLISHED", "VALIDATING"}:
                return _error("Published or validating lessons cannot be deleted", 409)
            artifact.status = "ARCHIVED"
            artifact.updated = datetime.datetime.utcnow()
            db.session.commit()
            return _ok({"deleted": True})
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/runtime/events")
class AgentRuntimeEvents(Resource):
    @bypass_csrf_protection
    def post(self):
        try:
            user, scope, session_id = _service_session("evidence:append")
            body = _body()
            workspace = _workspace_for_student(scope.workspace_id, user, lock=True)
            event_id = str(body.get("id") or uuid.uuid4().hex)[:128]
            event_type = str(body.get("type") or "interaction")[:80]
            event = {
                "id": event_id,
                "type": event_type,
                "occurred": body.get("occurred")
                or _timestamp(datetime.datetime.utcnow()),
                "payload": scrub_payload(
                    body.get("payload") if isinstance(body.get("payload"), dict) else {}
                ),
                "sessionId": session_id,
            }
            if (
                len(
                    json.dumps(
                        event["payload"],
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                )
                > MAX_SESSION_EVENT_BYTES
            ):
                return _error("Evidence payload exceeds 64 KiB", 413)
            state = dict(workspace.state or {})
            events = list(state.get("evidence") or [])
            if any(item.get("id") == event["id"] for item in events):
                return _ok({"accepted": True, "deduplicated": True})
            events.append(event)
            state["evidence"] = events[-1000:]
            attempt_id = state.get("attemptId")
            if attempt_id:
                attempt = LearningAttempts.query.filter_by(
                    id=attempt_id,
                    user_id=user.id,
                ).first()
                if (
                    attempt is not None
                    and (
                        workspace.dojo_id is None
                        or attempt.dojo_id == workspace.dojo_id
                    )
                    and (
                        workspace.module_index is None
                        or attempt.module_index == workspace.module_index
                    )
                ):
                    append_evidence(
                        attempt,
                        f"agent_runtime.{event_type}"[:80],
                        {
                            **event["payload"],
                            "eventId": event_id,
                            "workspaceId": workspace.id,
                            "clientOccurred": event["occurred"],
                            "engagementOnly": True,
                        },
                        source="GLOBAL_AGENT",
                        trust_level=1,
                    )
            workspace.state = state
            workspace.updated = datetime.datetime.utcnow()
            db.session.commit()
            return _ok({"accepted": True}, 201)
        except (AgentRuntimeAuthError, ScopeError) as exc:
            db.session.rollback()
            return _error(exc, 401)


def _service_scoped_workspace(user, scope, *, lock=False):
    if scope.role != "student" or not scope.workspace_id:
        raise ScopeError("A student self-learning scope is required")
    query = SelfLearningWorkspaces.query.filter_by(
        id=scope.workspace_id,
        student_id=user.id,
    )
    if lock:
        query = query.with_for_update()
    workspace = query.first()
    if workspace is None:
        raise ScopeError("Self-learning workspace not found")
    return workspace


def _service_scoped_candidate_set(candidate_set_id, user, scope):
    item = TeachingCandidateSets.query.filter_by(
        id=candidate_set_id,
        owner_id=user.id,
    ).first()
    if item is None:
        raise ScopeError("Candidate set not found")
    if scope.workspace_id and item.self_workspace_id != scope.workspace_id:
        raise ScopeError("Candidate set not found")
    if scope.dojo_id is not None and item.dojo_id != scope.dojo_id:
        raise ScopeError("Candidate set not found")
    return item
