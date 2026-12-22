"""Candidate sets, artifact ordering, and bulk artifact management routes."""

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
    ArtifactBulkDeleteError,
    COURSEWARE_EXCLUDED_ARTIFACT_TYPES,
    COURSE_DEMO_ARTIFACT_TYPES,
    DemoOrderError,
    _ARTIFACT_ACTIVE_JOB_STATUSES,
    _body,
    _error,
    _ok,
    logger,
    teaching_namespace,
)
from .helpers_attachments import (
    _lock_agent_tool_request,
    _material_dependency_ids,
)
from .helpers_core import (
    _current_user,
    _management_audit,
    _require_teacher,
    _supplied_idempotency,
    _unique_idempotency,
)
from .helpers_context import (
    _candidate_generation_job,
    _candidate_set_for_user,
    _require_workspace_capacity,
    _workspace_for_student,
)

@teaching_namespace.route("/candidate-sets/<string:candidate_set_id>")
class CandidateSet(Resource):
    @authed_only
    def get(self, candidate_set_id):
        try:
            item = _candidate_set_for_user(candidate_set_id, _current_user())
            return _ok({"candidateSet": candidate_set_view(item, include_content=True)})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


def _derive_ordinary_debate(user, source, candidate_ids, rows, instruction, count, request_key):
    build_scope(user, role="teacher", dojo_id=source.dojo_id, module_index=source.module_index)
    scoped = course_policy.configured() and course_policy.enabled(source.dojo_id)
    if not ordinary_teaching_course(source.dojo_id) or not (upstream_enabled() or scoped) or not config.HARNESS_DEEPSEEK_MODEL:
        raise ValueError("本课程的普通辩论生成服务不可用。")
    if scoped and source.source_refs:
        raise ValueError("当前联调环境只支持派生未引用课程资料的辩论方案。")
    by_id = {row.id: row for row in rows}
    if (not isinstance(candidate_ids, list) or not 1 <= len(candidate_ids) <= 4
            or any(not isinstance(key, str) or key not in by_id for key in candidate_ids)
            or len(set(candidate_ids)) != len(candidate_ids)):
        raise ValueError("请选择当前方案集中的一至四份不同方案。")
    rows = [by_id[key] for key in candidate_ids]
    operation = _supplied_idempotency(user.id, "candidate-derive", request_key)
    fingerprint = content_hash({"parent": source.id, "candidates": candidate_ids, "instruction": instruction, "count": count})
    if not _lock_agent_tool_request(operation):
        return _error("同一派生请求正在提交，请稍后重试。", 409, code="DERIVATION_IN_PROGRESS")
    existing = TeachingJobs.query.filter_by(owner_id=user.id, idempotency_key=operation).first()
    if existing is not None:
        prior = existing.payload or {}
        if (existing.kind != "candidate.generate" or existing.dojo_id != source.dojo_id
                or existing.thread_id != source.thread_id or prior.get("derivationFingerprint") != fingerprint):
            return _error("本次请求编号已用于其他派生要求。", 409, code="DERIVATION_CONFLICT")
        saved = _candidate_set_for_user(prior.get("candidateSetId"), user)
        return _ok({"candidateSet": candidate_set_view(saved), "job": job_view(existing), "deduplicated": True}, 202)
    refs = freeze_selected_material_refs(user.id, source.dojo_id, source.source_refs)
    if not refs and course_material_grounding_requested(instruction):
        raise ValueError("所选方案未引用教材，请先选择带有这些资料的原方案。")
    prompt = debate_derived_prompt(instruction, rows, refs)
    request_data = {
        "prompt": prompt, "candidateCount": count, "generationMode": "multiple", "generationReason": ORDINARY_DEBATE_REASON,
        "parentSetId": source.id, "selectedCandidateHashes": {row.id: content_hash(row.content) for row in rows},
        "instruction": instruction,
    }
    derived = create_candidate_set(
        owner_id=user.id, dojo_id=source.dojo_id, module_index=source.module_index,
        thread_id=source.thread_id, kind="debate", request_json=request_data, source_refs=refs,
    )
    payload = {"artifactType": "debate", "candidateSetId": derived.id, "prompt": prompt,
               "candidateCount": count, "generationMode": "multiple", "generationReason": ORDINARY_DEBATE_REASON,
               "ordinaryCandidateModel": config.HARNESS_DEEPSEEK_MODEL, "sourceRefs": refs,
               "allowDegraded": False, "derivationFingerprint": fingerprint}
    dependencies = _material_dependency_ids(user.id, refs)
    if dependencies:
        payload["dependsOnJobIds"] = dependencies
    job, _ = enqueue_job(owner_id=user.id, kind="candidate.generate", idempotency_key=operation,
                         dojo_id=source.dojo_id, module_index=source.module_index, thread_id=source.thread_id,
                         payload=payload, publish=False, commit=False)
    db.session.commit()
    publish_pending_outbox(job_id=job.id)
    return _ok({"candidateSet": candidate_set_view(derived), "job": job_view(job)}, 202)


@teaching_namespace.route("/candidate-sets/<string:candidate_set_id>/derive")
class CandidateSetDerive(Resource):
    @authed_only
    def post(self, candidate_set_id):
        user = _current_user()
        try:
            source = _candidate_set_for_user(candidate_set_id, user)
            body = _body()
            instruction = str(body.get("instruction") or "").strip()
            if not instruction:
                return _error("Natural-language instruction is required")
            candidate_ids = body.get("candidateIds") or []
            if not isinstance(candidate_ids, list) or any(not isinstance(key, str) for key in candidate_ids):
                return _error("请选择有效的来源方案。")
            rows = TeachingArtifactCandidates.query.filter(
                TeachingArtifactCandidates.candidate_set_id == source.id,
                TeachingArtifactCandidates.id.in_(candidate_ids),
            ).all()
            if not rows:
                return _error("Select at least one source candidate")
            try:
                count = max(2, min(4, int(body.get("candidateCount") or 3)))
            except (ValueError, TypeError, OverflowError):
                return _error("候选数量须为整数。")
            if source.kind == "debate" and source.self_workspace_id is None and (
                ordinary_teaching_course(source.dojo_id) or (source.request_json or {}).get("generationReason") == ORDINARY_DEBATE_REASON
            ):
                return _derive_ordinary_debate(user, source, candidate_ids, rows, instruction, count,
                                               request.headers.get("Idempotency-Key"))
            derived = create_candidate_set(
                owner_id=user.id,
                dojo_id=source.dojo_id,
                module_index=source.module_index,
                thread_id=source.thread_id,
                kind=source.kind,
                request_json={"instruction": instruction, "parentSetId": source.id},
                source_refs=[
                    {
                        "type": "candidate",
                        "id": row.id,
                        "contentHash": content_hash(row.content),
                    }
                    for row in rows
                ],
                self_workspace_id=source.self_workspace_id,
            )
            db.session.commit()
            job, _ = enqueue_job(
                owner_id=user.id,
                kind=(
                    "self.candidate.generate"
                    if source.self_workspace_id
                    else "candidate.generate"
                ),
                idempotency_key=_unique_idempotency(user.id, "candidate-derive"),
                payload={
                    "candidateSetId": derived.id,
                    "prompt": instruction,
                    "artifactType": source.kind,
                    "candidateCount": count,
                    "sourceCandidates": [
                        {"id": row.id, "title": row.title, "content": row.content}
                        for row in rows
                    ],
                    "allowDegraded": bool(body.get("allowDegraded")),
                },
                dojo_id=source.dojo_id,
                module_index=source.module_index,
                thread_id=source.thread_id,
            )
            return _ok(
                {"candidateSet": candidate_set_view(derived), "job": job_view(job)},
                202,
            )
        except (ScopeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc, 403 if isinstance(exc, ScopeError) else 400)


@teaching_namespace.route("/candidates/<string:candidate_id>/select")
class CandidateSelect(Resource):
    @authed_only
    def post(self, candidate_id):
        try:
            candidate, candidate_set = select_candidate(candidate_id, _current_user())
            return _ok(
                {
                    "candidateId": candidate.id,
                    "candidateSet": candidate_set_view(candidate_set),
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/candidates/<string:candidate_id>/materialize")
class CandidateMaterialize(Resource):
    @authed_only
    def post(self, candidate_id):
        user = _current_user()
        body = _body()
        try:
            candidate = TeachingArtifactCandidates.query.filter_by(
                id=candidate_id
            ).first()
            if candidate is None:
                raise ScopeError("Candidate not found")
            candidate_set = _candidate_set_for_user(candidate.candidate_set_id, user)
            if candidate_set.self_workspace_id:
                workspace = _workspace_for_student(
                    candidate_set.self_workspace_id,
                    user,
                    lock=True,
                )
                _require_workspace_capacity(workspace, "artifacts")
                _require_workspace_capacity(workspace, "storageBytes")
            artifact, revision = materialize_candidate(
                candidate_id,
                user,
                title=body.get("title"),
                commit=False,
            )
            parent_generation_job = _candidate_generation_job(candidate_set, user)
            job, created = enqueue_job(
                owner_id=user.id,
                kind="artifact.materialize",
                idempotency_key=f"candidate-materialize:{user.id}:{candidate.id}",
                payload={
                    "artifactId": artifact.id,
                    "candidateSetId": candidate_set.id,
                    "parentGenerationJobId": (
                        parent_generation_job.id if parent_generation_job else None
                    ),
                    "expectedRevision": revision.revision,
                    "artifactType": artifact.artifact_type,
                    "title": artifact.title,
                    "plan": revision.content,
                    "requestPrompt": candidate_request_prompt(candidate_set),
                    "sourceRefs": list(candidate_set.source_refs or []),
                    "allowDegraded": bool(body.get("allowDegraded")),
                },
                dojo_id=artifact.dojo_id,
                module_index=artifact.module_index,
                thread_id=(
                    candidate.candidate_set.thread_id
                    if candidate.candidate_set
                    else None
                ),
                priority=25,
            )
            if job.status in {"QUEUED", "RUNNING", "CANCEL_REQUESTED"}:
                artifact.status = "GENERATING"
            if parent_generation_job:
                parent_generation_job.result = {
                    **(
                        parent_generation_job.result
                        if isinstance(parent_generation_job.result, dict)
                        else {}
                    ),
                    "candidateSetId": candidate_set.id,
                    "generationMode": "single",
                    "artifactId": artifact.id,
                    "materializationJobId": job.id,
                }
                _sync_parent_generation_state(job)
            db.session.commit()
            return _ok(
                {
                    "artifact": artifact_view(artifact),
                    "revisionId": revision.id,
                    "job": job_view(job),
                    "created": created,
                },
                202,
            )
        except ordinary_courseware.CoursewareConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="ORDINARY_COURSEWARE_CONFLICT")
        except OrdinaryDebateError as exc:
            db.session.rollback()
            return _error(exc, 409, code="ORDINARY_DEBATE_CONFLICT")
        except OrdinaryLessonPlanError as exc:
            db.session.rollback()
            return _error(exc, 409, code="ORDINARY_LESSON_PLAN_CANDIDATE_REQUIRED")
        except (ScopeError, OverflowError) as exc:
            return _error(
                exc,
                429 if isinstance(exc, OverflowError) else 404,
                code="QUOTA_EXCEEDED"
                if isinstance(exc, OverflowError)
                else "NOT_FOUND",
            )


@teaching_namespace.route("/artifacts")
class Artifacts(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        query = TeachingArtifacts.query.filter(
            TeachingArtifacts.owner_id == user.id,
            TeachingArtifacts.status != "ARCHIVED",
        )
        try:
            dojo_id = request.args.get("dojoId", type=int)
            if dojo_id is not None:
                dojo_for_user(user, dojo_id, teacher=True)
                query = query.filter(TeachingArtifacts.dojo_id == dojo_id)
            if request.args.get("scope") == "projects":
                _require_teacher(user)
                return _ok(project_collection_view(
                    query, user.id,
                    search=request.args.get("q", ""),
                    artifact_type=request.args.get("type", ""),
                    generation_status=request.args.get("status", ""),
                    limit=request.args.get("limit", default=200, type=int),
                    offset=request.args.get("offset", default=0, type=int),
                ))
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_FILTER")
        rows = query.order_by(TeachingArtifacts.updated.desc()).limit(200).all()
        return _ok(
            {"artifacts": [artifact_view(row, include_content=False) for row in rows]}
        )


@teaching_namespace.route("/artifacts/<string:artifact_id>/course")
class ArtifactCourseBinding(Resource):
    @authed_only
    def post(self, artifact_id):
        user = _current_user()
        try:
            _require_teacher(user)
            artifact = artifact_for_user(artifact_id, user)
            body = _body()
            if artifact.self_workspace_id is not None or artifact.dojo_id is not None:
                raise ValueError("只有生成项目合集中的独立作品可以关联课程。")
            if artifact.status in {"ARCHIVED", "DELETED", "GENERATING", "PUBLISHED"}:
                raise ValueError("请等待作品生成完成后再关联课程。")
            if body.get("expectedRevision") != artifact.current_revision:
                return _error("版本已经变化，请刷新后重试。", 409, code="REVISION_CONFLICT")
            dojo = dojo_for_user(user, body.get("dojoId"), teacher=True)
            module_index = body.get("moduleIndex")
            module = next((item for item in dojo.modules if item.module_index == module_index), None)
            if module is None:
                raise ValueError("请选择该课程中真实存在的章节。")
            artifact.dojo_id = dojo.dojo_id
            artifact.module_index = module.module_index
            artifact.updated = datetime.datetime.utcnow()
            _management_audit(user, "artifact.bind_course", "teaching_artifact", artifact.id,
                              {"dojoId": dojo.dojo_id, "moduleIndex": module.module_index})
            db.session.commit()
            return _ok({"artifact": artifact_view(artifact, include_content=False)})
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")


@teaching_namespace.route("/artifacts/bulk-delete")
class ArtifactBulkDelete(Resource):
    @authed_only
    def post(self):
        user = _current_user()
        try:
            _require_teacher(user)
            body = _body()
            project_scope = body.get("scope") == "projects"
            dojo = None
            if body.get("scope") not in (None, "projects"):
                raise ArtifactBulkDeleteError("管理范围无效。")
            if not project_scope:
                try:
                    dojo_id = int(body.get("dojoId"))
                except (TypeError, ValueError) as exc:
                    raise ArtifactBulkDeleteError("课程标识无效，请刷新页面后重试。") from exc
                dojo = dojo_for_user(user, dojo_id, teacher=True)
            requested_ids = body.get("artifactIds")
            if not isinstance(requested_ids, list) or not 1 <= len(requested_ids) <= 100:
                raise ArtifactBulkDeleteError("请选择 1 至 100 项未发布内容。")
            artifact_ids = []
            seen_ids = set()
            for value in requested_ids:
                artifact_id = str(value or "").strip()
                if not artifact_id or len(artifact_id) > 48:
                    raise ArtifactBulkDeleteError("课件标识无效，请刷新页面后重试。")
                if artifact_id not in seen_ids:
                    seen_ids.add(artifact_id)
                    artifact_ids.append(artifact_id)

            artifacts = (
                TeachingArtifacts.query.filter(
                    TeachingArtifacts.id.in_(artifact_ids),
                    TeachingArtifacts.owner_id == user.id,
                    TeachingArtifacts.dojo_id.is_(None) if project_scope else TeachingArtifacts.dojo_id == dojo.dojo_id,
                    TeachingArtifacts.self_workspace_id.is_(None),
                    TeachingArtifacts.status.notin_(("ARCHIVED", "DELETED")),
                )
                .order_by(TeachingArtifacts.id)
                .with_for_update()
                .all()
            )
            if len(artifacts) != len(artifact_ids):
                raise ArtifactBulkDeleteError(
                    "列表已变化或包含不可管理的内容，请刷新后重新选择。",
                    409,
                )
            non_courseware_types = COURSEWARE_EXCLUDED_ARTIFACT_TYPES
            if not project_scope and any(row.artifact_type in non_courseware_types for row in artifacts):
                raise ArtifactBulkDeleteError("批量删除仅适用于课程课件与教案。", 409)
            if any(row.status == "PUBLISHED" for row in artifacts):
                raise ArtifactBulkDeleteError("已发布内容不能混入未发布内容批量删除。", 409)
            if any(row.published_challenge_id is not None for row in artifacts):
                raise ArtifactBulkDeleteError("选中的内容已发布为题目，请到题目管理中处理。", 409)

            active_artifact_ids = {
                str(reference)
                for references in TeachingJobs.query.filter(
                    TeachingJobs.owner_id == user.id,
                    TeachingJobs.status.in_(_ARTIFACT_ACTIVE_JOB_STATUSES),
                    or_(
                        TeachingJobs.payload["artifactId"].as_string().in_(artifact_ids),
                        TeachingJobs.result["artifactId"].as_string().in_(artifact_ids),
                    ),
                )
                .with_entities(TeachingJobs.payload["artifactId"].as_string(), TeachingJobs.result["artifactId"].as_string())
                .all()
                for reference in references if reference
            }
            if any(
                row.status in {"GENERATING", "VALIDATING", "PUBLISHING"}
                or row.id in active_artifact_ids
                for row in artifacts
            ):
                raise ArtifactBulkDeleteError(
                    "有内容仍在生成或检查，请等待任务结束后再删除；本次未删除任何内容。",
                    409,
                )

            now = datetime.datetime.utcnow()
            for artifact in artifacts:
                artifact.status = "ARCHIVED"
                artifact.updated = now
            _management_audit(
                user,
                "artifact.manage.bulk_delete",
                "project_collection" if project_scope else "dojo",
                str(user.id) if project_scope else dojo.reference_id,
                {
                    "dojoId": None if project_scope else dojo.dojo_id,
                    "deletedCount": len(artifacts),
                    "artifactIds": artifact_ids,
                },
            )
            db.session.commit()
            return _ok(
                {
                    "deletedCount": len(artifacts),
                    "artifactIds": artifact_ids,
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ArtifactBulkDeleteError as exc:
            db.session.rollback()
            return _error(exc, exc.status_code, code="INVALID_REQUEST")
        except (TypeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")
        except Exception:
            db.session.rollback()
            logger.exception("Failed to bulk delete courseware artifacts")
            return _error(
                "批量删除失败，列表未发生变化。",
                500,
                code="INTERNAL_ERROR",
            )


@teaching_namespace.route("/artifacts/order")
class ArtifactOrder(Resource):
    @authed_only
    def patch(self):
        user = _current_user()
        try:
            _require_teacher(user)
            body = _body()
            dojo_id = int(body.get("dojoId"))
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            requested_modules = body.get("modules")
            if not isinstance(requested_modules, list):
                raise DemoOrderError("演示排序数据格式不正确。")

            module_indexes = {
                row.module_index
                for row in DojoModules.query.filter_by(dojo_id=dojo.dojo_id).all()
            }
            artifacts = (
                TeachingArtifacts.query.filter(
                    TeachingArtifacts.owner_id == user.id,
                    TeachingArtifacts.dojo_id == dojo.dojo_id,
                    TeachingArtifacts.artifact_type.in_(COURSE_DEMO_ARTIFACT_TYPES),
                    TeachingArtifacts.status != "ARCHIVED",
                )
                .with_for_update()
                .all()
            )
            artifact_by_id = {row.id: row for row in artifacts}
            seen_artifacts = set()
            seen_modules = set()
            requested_positions = []

            for requested_module in requested_modules:
                if not isinstance(requested_module, dict):
                    raise DemoOrderError("演示排序数据格式不正确。")
                raw_module_index = requested_module.get("moduleIndex")
                module_index = (
                    None
                    if raw_module_index is None or raw_module_index == ""
                    else int(raw_module_index)
                )
                if module_index is not None and module_index not in module_indexes:
                    raise DemoOrderError("目标章节不存在，请刷新页面后重试。", 409)
                module_key = "unassigned" if module_index is None else module_index
                if module_key in seen_modules:
                    raise DemoOrderError("同一章节不能重复出现在排序数据中。")
                seen_modules.add(module_key)
                items = requested_module.get("items")
                if not isinstance(items, list):
                    raise DemoOrderError("演示排序数据格式不正确。")
                for sort_order, item in enumerate(items):
                    artifact_id = str(
                        item.get("id") if isinstance(item, dict) else item or ""
                    )
                    if artifact_id not in artifact_by_id:
                        raise DemoOrderError("演示列表已变化，请刷新页面后重试。", 409)
                    if artifact_id in seen_artifacts:
                        raise DemoOrderError("同一个演示不能重复排序。")
                    seen_artifacts.add(artifact_id)
                    requested_positions.append(
                        {
                            "artifact": artifact_by_id[artifact_id],
                            "moduleIndex": module_index,
                            "sortOrder": sort_order,
                        }
                    )

            if seen_artifacts != set(artifact_by_id):
                raise DemoOrderError("演示列表已变化，请刷新页面后重试。", 409)
            active_artifact_ids = {
                str((job.payload or {}).get("artifactId") or "")
                for job in TeachingJobs.query.filter(
                    TeachingJobs.owner_id == user.id,
                    TeachingJobs.dojo_id == dojo.dojo_id,
                    TeachingJobs.status.in_(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]),
                )
                .order_by(TeachingJobs.created.desc())
                .limit(300)
                .all()
            }
            if any(
                row.status in {"GENERATING", "VALIDATING", "PUBLISHING"}
                or row.id in active_artifact_ids
                for row in artifacts
            ):
                raise DemoOrderError("有演示仍在生成或验证，请完成后再调整顺序。", 409)

            changed = []
            for position in requested_positions:
                artifact = position["artifact"]
                module_index = position["moduleIndex"]
                sort_order = position["sortOrder"]
                if (
                    artifact.module_index != module_index
                    or artifact.sort_order != sort_order
                ):
                    changed.append(artifact.id)
                artifact.module_index = module_index
                artifact.sort_order = sort_order

            _management_audit(
                user,
                "artifact.manage.reorder",
                "dojo",
                dojo.reference_id,
                {
                    "dojoId": dojo.dojo_id,
                    "changedCount": len(changed),
                    "artifactIds": changed[:200],
                },
            )
            db.session.commit()
            return _ok(
                {
                    "changedCount": len(changed),
                    "positions": [
                        {
                            "artifactId": position["artifact"].id,
                            "moduleIndex": position["moduleIndex"],
                            "sortOrder": position["sortOrder"],
                        }
                        for position in requested_positions
                    ],
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError) as exc:
            db.session.rollback()
            status_code = exc.status_code if isinstance(exc, DemoOrderError) else 400
            return _error(exc, status_code, code="INVALID_REQUEST")
        except Exception:
            db.session.rollback()
            logger.exception("Failed to reorder course demos")
            return _error(
                "保存演示顺序失败，现有章节和顺序未发生变化。",
                500,
                code="INTERNAL_ERROR",
            )
