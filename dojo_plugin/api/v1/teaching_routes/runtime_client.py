"""Scoped client routes for companion agent-runtime workspaces."""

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
    MAX_MESSAGE_CHARS,
    SelfLearningReviewStateConflict,
    _body,
    _error,
    _ok,
    teaching_namespace,
)
from .helpers_core import (
    _require_teacher,
    _unique_idempotency,
)
from .helpers_context import (
    _queue_personal_artifact_review,
    _require_workspace_capacity,
    _self_learning_artifact_type,
    _student_generation_grounding,
    _student_generation_payload,
    _workspace_activity_view,
    _workspace_view,
)
from .runtime_host import (
    _service_scoped_candidate_set,
    _service_scoped_workspace,
    _service_session,
)

@teaching_namespace.route("/runtime/client/self-workspace")
class AgentRuntimeClientSelfWorkspace(Resource):
    @bypass_csrf_protection
    def get(self):
        try:
            user, scope, _ = _service_session("self-learning:write")
            workspace = _service_scoped_workspace(user, scope)
            return _ok(
                {
                    "workspace": _workspace_view(workspace, include_usage=True),
                    "activity": _workspace_activity_view(workspace),
                }
            )
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 401, code="INVALID_SESSION")


@teaching_namespace.route("/runtime/client/self-workspace/generate")
class AgentRuntimeClientSelfGenerate(Resource):
    @bypass_csrf_protection
    def post(self):
        try:
            user, scope, _ = _service_session("self-learning:write")
            workspace = _service_scoped_workspace(user, scope, lock=True)
            body = _body()
            prompt = str(body.get("prompt") or workspace.goal).strip()
            if not prompt or len(prompt) > MAX_MESSAGE_CHARS:
                return _error(
                    "A learning prompt of at most 16000 characters is required"
                )
            artifact_type = _self_learning_artifact_type(
                body.get("artifactType")
                or (workspace.state or {}).get("artifactType")
            )
            _require_workspace_capacity(workspace, "candidateSets")
            _require_workspace_capacity(workspace, "modelTokens")
            if artifact_type in COMPLEX_ARTIFACT_TYPES:
                _require_workspace_capacity(workspace, "complexScenes")
            try:
                count = int(body.get("candidateCount") or 1)
            except (TypeError, ValueError) as exc:
                raise ValueError("Candidate count must be an integer") from exc
            if count not in {1, 2, 3, 4}:
                raise ValueError("Candidate count must be between 1 and 4")
            candidate_mode = "multiple" if count > 1 else "single"
            generation_reason = "explicit_self_learning_request"
            grounding = _student_generation_grounding(user, workspace, prompt)
            candidate_set = create_candidate_set(
                owner_id=user.id,
                dojo_id=workspace.dojo_id,
                module_index=workspace.module_index,
                thread_id=workspace.thread_id,
                kind=artifact_type,
                request_json={
                    "prompt": prompt,
                    "candidateCount": count,
                    "candidateMode": candidate_mode,
                    "generationReason": generation_reason,
                    "personal": True,
                },
                source_refs=grounding["sourceRefs"],
                self_workspace_id=workspace.id,
            )
            db.session.commit()
            job, _ = enqueue_job(
                owner_id=user.id,
                kind="self.candidate.generate",
                idempotency_key=_unique_idempotency(
                    user.id, "global-agent-self-generate"
                ),
                payload=_student_generation_payload(
                    grounding,
                    {
                        "candidateSetId": candidate_set.id,
                        "workspaceId": workspace.id,
                        "prompt": prompt,
                        "artifactType": artifact_type,
                        "candidateCount": count,
                        "candidateMode": candidate_mode,
                        "generationReason": generation_reason,
                        "personal": True,
                        "securitySpecialization": True,
                        "allowDegraded": bool(body.get("allowDegraded")),
                    },
                ),
                dojo_id=workspace.dojo_id,
                module_index=workspace.module_index,
                thread_id=workspace.thread_id,
                priority=120,
            )
            return _ok(
                {
                    "candidateSet": candidate_set_view(candidate_set),
                    "job": job_view(job),
                },
                202,
            )
        except (AgentRuntimeAuthError, ScopeError, ValueError, OverflowError) as exc:
            db.session.rollback()
            return _error(
                exc,
                429
                if isinstance(exc, OverflowError)
                else 401
                if isinstance(exc, AgentRuntimeAuthError)
                else 400,
                code="QUOTA_EXCEEDED"
                if isinstance(exc, OverflowError)
                else "INVALID_REQUEST",
            )


@teaching_namespace.route("/runtime/client/jobs/<string:job_id>")
class AgentRuntimeClientJob(Resource):
    @bypass_csrf_protection
    def get(self, job_id):
        try:
            user, scope, _ = _service_session("self-learning:write")
            job = TeachingJobs.query.filter_by(id=job_id, owner_id=user.id).first()
            if job is None:
                raise ScopeError("Job not found")
            if scope.workspace_id and (job.payload or {}).get("workspaceId") not in {
                scope.workspace_id,
            }:
                raise ScopeError("Job not found")
            return _ok({"job": job_view(job), "events": job_events_view(job.id)})
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @bypass_csrf_protection
    def delete(self, job_id):
        try:
            user, scope, _ = _service_session("self-learning:write")
            job = TeachingJobs.query.filter_by(id=job_id, owner_id=user.id).first()
            if job is None:
                raise ScopeError("Job not found")
            if (
                scope.workspace_id
                and (job.payload or {}).get("workspaceId") != scope.workspace_id
            ):
                raise ScopeError("Job not found")
            cancel_job(job, user.id)
            return _ok({"job": job_view(job)})
        except (AgentRuntimeAuthError, ScopeError, PermissionError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/runtime/client/candidate-sets/<string:candidate_set_id>")
class AgentRuntimeClientCandidateSet(Resource):
    @bypass_csrf_protection
    def get(self, candidate_set_id):
        try:
            user, scope, _ = _service_session("self-learning:write")
            item = _service_scoped_candidate_set(candidate_set_id, user, scope)
            return _ok({"candidateSet": candidate_set_view(item, include_content=True)})
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route(
    "/runtime/client/candidate-sets/<string:candidate_set_id>/derive"
)
class AgentRuntimeClientCandidateDerive(Resource):
    @bypass_csrf_protection
    def post(self, candidate_set_id):
        try:
            user, scope, _ = _service_session("self-learning:write")
            workspace = _service_scoped_workspace(user, scope, lock=True)
            source = _service_scoped_candidate_set(candidate_set_id, user, scope)
            body = _body()
            instruction = str(body.get("instruction") or "").strip()
            if not instruction or len(instruction) > MAX_MESSAGE_CHARS:
                return _error(
                    "A derivation instruction of at most 16000 characters is required"
                )
            candidate_ids = list(body.get("candidateIds") or [])[:4]
            rows = TeachingArtifactCandidates.query.filter(
                TeachingArtifactCandidates.candidate_set_id == source.id,
                TeachingArtifactCandidates.id.in_(candidate_ids),
            ).all()
            if not rows:
                return _error("Select at least one source candidate")
            _require_workspace_capacity(workspace, "candidateSets")
            _require_workspace_capacity(workspace, "modelTokens")
            artifact_type = _self_learning_artifact_type(source.kind)
            if artifact_type in COMPLEX_ARTIFACT_TYPES:
                _require_workspace_capacity(workspace, "complexScenes")
            count = max(2, min(4, int(body.get("candidateCount") or 3)))
            grounding = _student_generation_grounding(user, workspace, instruction)
            candidate_refs = [
                {
                    "type": "candidate",
                    "id": row.id,
                    "contentHash": content_hash(row.content),
                }
                for row in rows
            ]
            derived = create_candidate_set(
                owner_id=user.id,
                dojo_id=workspace.dojo_id,
                module_index=workspace.module_index,
                thread_id=workspace.thread_id,
                kind=artifact_type,
                request_json={
                    "instruction": instruction,
                    "parentSetId": source.id,
                    "personal": True,
                },
                source_refs=[*candidate_refs, *grounding["sourceRefs"]],
                self_workspace_id=workspace.id,
            )
            db.session.commit()
            job, _ = enqueue_job(
                owner_id=user.id,
                kind="self.candidate.generate",
                idempotency_key=_unique_idempotency(
                    user.id, "global-agent-self-derive"
                ),
                payload=_student_generation_payload(
                    grounding,
                    {
                        "candidateSetId": derived.id,
                        "workspaceId": workspace.id,
                        "prompt": instruction,
                        "artifactType": artifact_type,
                        "candidateCount": count,
                        "sourceCandidates": [
                            {"id": row.id, "title": row.title, "content": row.content}
                            for row in rows
                        ],
                        "sourceRefs": [*candidate_refs, *grounding["sourceRefs"]],
                        "personal": True,
                        "allowDegraded": bool(body.get("allowDegraded")),
                    },
                ),
                dojo_id=workspace.dojo_id,
                module_index=workspace.module_index,
                thread_id=workspace.thread_id,
                priority=120,
            )
            return _ok(
                {"candidateSet": candidate_set_view(derived), "job": job_view(job)}, 202
            )
        except (AgentRuntimeAuthError, ScopeError, ValueError, OverflowError) as exc:
            db.session.rollback()
            return _error(
                exc,
                429
                if isinstance(exc, OverflowError)
                else 404
                if isinstance(exc, ScopeError)
                else 400,
                code="QUOTA_EXCEEDED"
                if isinstance(exc, OverflowError)
                else "INVALID_REQUEST",
            )


@teaching_namespace.route("/runtime/client/candidates/<string:candidate_id>/select")
class AgentRuntimeClientCandidateSelect(Resource):
    @bypass_csrf_protection
    def post(self, candidate_id):
        try:
            user, scope, _ = _service_session("self-learning:write")
            candidate = TeachingArtifactCandidates.query.filter_by(
                id=candidate_id
            ).first()
            if candidate is None:
                raise ScopeError("Candidate not found")
            candidate_set = _service_scoped_candidate_set(
                candidate.candidate_set_id,
                user,
                scope,
            )
            selected, candidate_set = select_candidate(candidate.id, user)
            return _ok(
                {
                    "candidateId": selected.id,
                    "candidateSet": candidate_set_view(candidate_set),
                }
            )
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route(
    "/runtime/client/candidates/<string:candidate_id>/materialize"
)
class AgentRuntimeClientCandidateMaterialize(Resource):
    @bypass_csrf_protection
    def post(self, candidate_id):
        try:
            user, scope, _ = _service_session("artifact:personal")
            candidate = TeachingArtifactCandidates.query.filter_by(
                id=candidate_id
            ).first()
            if candidate is None:
                raise ScopeError("Candidate not found")
            candidate_set = _service_scoped_candidate_set(candidate.candidate_set_id, user, scope)
            workspace = _service_scoped_workspace(user, scope, lock=True)
            _require_workspace_capacity(workspace, "artifacts")
            _require_workspace_capacity(workspace, "storageBytes")
            artifact, revision = materialize_candidate(
                candidate.id,
                user,
                title=_body().get("title"),
            )
            job, created = enqueue_job(
                owner_id=user.id,
                kind="artifact.materialize",
                idempotency_key=f"self-candidate-materialize:{user.id}:{candidate.id}",
                payload={
                    "artifactId": artifact.id,
                    "workspaceId": scope.workspace_id,
                    "expectedRevision": revision.revision,
                    "artifactType": artifact.artifact_type,
                    "title": artifact.title,
                    "plan": revision.content,
                    "requestPrompt": candidate_request_prompt(candidate_set),
                    "allowDegraded": bool(_body().get("allowDegraded")),
                },
                dojo_id=artifact.dojo_id,
                module_index=artifact.module_index,
                thread_id=candidate.candidate_set.thread_id,
                priority=110,
            )
            artifact.status = "GENERATING"
            db.session.commit()
            return _ok(
                {
                    "artifact": artifact_view(artifact),
                    "job": job_view(job),
                    "created": created,
                },
                202,
            )
        except (AgentRuntimeAuthError, ScopeError, OverflowError) as exc:
            db.session.rollback()
            return _error(
                exc,
                429 if isinstance(exc, OverflowError) else 404,
                code="QUOTA_EXCEEDED"
                if isinstance(exc, OverflowError)
                else "NOT_FOUND",
            )


@teaching_namespace.route("/runtime/client/artifacts/<string:artifact_id>")
class AgentRuntimeClientArtifact(Resource):
    @bypass_csrf_protection
    def get(self, artifact_id):
        try:
            user, scope, _ = _service_session("artifact:personal")
            artifact = TeachingArtifacts.query.filter_by(
                id=artifact_id,
                owner_id=user.id,
                self_workspace_id=scope.workspace_id,
            ).first()
            if artifact is None:
                raise ScopeError("Artifact not found")
            return _ok({"artifact": artifact_view(artifact)})
        except (AgentRuntimeAuthError, ScopeError) as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @bypass_csrf_protection
    def post(self, artifact_id):
        try:
            user, scope, _ = _service_session("artifact:personal")
            workspace = _service_scoped_workspace(user, scope, lock=True)
            artifact = TeachingArtifacts.query.filter_by(
                id=artifact_id,
                owner_id=user.id,
                self_workspace_id=workspace.id,
            ).first()
            if artifact is None:
                raise ScopeError("Artifact not found")
            body = _body()
            instruction = str(body.get("instruction") or "").strip()
            if not instruction or len(instruction) > MAX_MESSAGE_CHARS:
                return _error(
                    "A revision instruction of at most 16000 characters is required"
                )
            expected = int(body.get("expectedRevision") or artifact.current_revision)
            if expected != artifact.current_revision:
                return _error(
                    f"Artifact is now at revision {artifact.current_revision}",
                    409,
                    code="REVISION_CONFLICT",
                )
            _require_workspace_capacity(workspace, "modelTokens")
            _require_workspace_capacity(workspace, "storageBytes")
            job, _ = enqueue_job(
                owner_id=user.id,
                kind="artifact.revise",
                idempotency_key=_unique_idempotency(
                    user.id, "global-agent-self-revise"
                ),
                payload={
                    "artifactId": artifact.id,
                    "workspaceId": workspace.id,
                    "expectedRevision": expected,
                    "instruction": instruction,
                    "currentContent": artifact_view(artifact)["revision"]["content"],
                    "artifactType": artifact.artifact_type,
                    "allowDegraded": bool(body.get("allowDegraded")),
                },
                dojo_id=artifact.dojo_id,
                module_index=artifact.module_index,
                thread_id=workspace.thread_id,
                priority=115,
            )
            return _ok({"job": job_view(job)}, 202)
        except (AgentRuntimeAuthError, ScopeError, OverflowError, ValueError) as exc:
            db.session.rollback()
            return _error(
                exc,
                429
                if isinstance(exc, OverflowError)
                else 404
                if isinstance(exc, ScopeError)
                else 400,
                code="QUOTA_EXCEEDED"
                if isinstance(exc, OverflowError)
                else "INVALID_REQUEST",
            )


@teaching_namespace.route("/runtime/client/self-workspace/submit")
class AgentRuntimeClientSelfSubmit(Resource):
    @bypass_csrf_protection
    def post(self):
        try:
            user, scope, _ = _service_session("artifact:personal")
            workspace = _service_scoped_workspace(user, scope, lock=True)
            artifact = TeachingArtifacts.query.filter_by(
                id=_body().get("artifactId"),
                owner_id=user.id,
                self_workspace_id=workspace.id,
            ).first()
            if artifact is None or workspace.dojo_id is None:
                raise ScopeError("A course-bound personal artifact is required")
            action = _queue_personal_artifact_review(
                workspace, artifact, actor_id=user.id
            )
            db.session.commit()
            return _ok({"actionId": action.id, "status": action.status}, 202)
        except (AgentRuntimeAuthError, ScopeError) as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except SelfLearningReviewStateConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="REVIEW_STATE_CONFLICT")


@teaching_namespace.route("/authoring-standards")
class AuthoringStandards(Resource):
    @authed_only
    def get(self):
        from ....authoring_standards import resolve, provenance, StandardsError
        try:
            user = get_current_user()
            _require_teacher(user)
            reference = request.args.get("dojo")
            dojo = dojo_for_user(user, reference, teacher=True) if reference else None
            bundle = resolve(course_id=dojo.dojo_id if dojo else None, question_type=request.args.get("type", "general"), assignment_id=request.args.get("assignment"))
            return _ok({"standards": bundle, "provenance": provenance(bundle)})
        except ScopeError as error:
            return _error(str(error), 403)
        except (StandardsError, ValueError) as error:
            return _error(str(error), 400)
