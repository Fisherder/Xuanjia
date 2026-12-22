"""Managed course CRUD, content, join code, and module routes."""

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
    DojoChallengeVisibilities,
    DojoChallenges,
    DojoMembers,
    DojoModuleVisibilities,
    DojoModules,
    DojoResourceVisibilities,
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
    LearningItemProgress,
    LearningSimulationRuns,
    LearningSkillStates,
    LearningSolutionRuns,
    LessonAnchorDiscussions,
    LessonCheckpoints,
    MaterialLibraryImports,
    ModelInvocations,
    ObjectiveMappings,
    SelfLearningWorkspaces,
    StudentCourseNotes,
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
    COURSEWARE_EXCLUDED_ARTIFACT_TYPES,
    COURSE_DEMO_ARTIFACT_TYPES,
    _body,
    _error,
    _ok,
    _timestamp,
    logger,
    teaching_namespace,
)
from .helpers_attachments import (
    _artifact_list_views,
    _material_attachment_view,
)
from .helpers_core import (
    _automatic_course_slug,
    _content_count,
    _course_content_snapshot,
    _course_question_list_views,
    _current_user,
    _dojo_summary_views,
    _dojo_view,
    _managed_module,
    _management_audit,
    _module_slug,
    _question_course_order,
    _require_teacher,
    _teacher_dojos,
)
from .helpers_context import (
    _generation_batch_view,
)

@teaching_namespace.route("/courses")
class ManagedCourseCollection(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            page, page_size = _course_content_page_args()
            filters = course_catalog.filters(request.args)
            summaries = _dojo_summary_views(_teacher_dojos(user))
            result = course_catalog.page(summaries, filters, page, page_size)
            result["asOf"] = _timestamp(datetime.datetime.utcnow())
            return _ok(result)
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_REQUEST")
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")

    @authed_only
    def post(self):
        user = _current_user()
        try:
            body = _body()
            name = str(body.get("name") or "").strip()
            description = str(body.get("description") or "").strip()
            requested_slug = str(body.get("slug") or "").strip().lower()
            access = str(body.get("access") or "private").strip().lower()
            if not 1 <= len(name) <= 128:
                raise ValueError("课程名称需包含 1–128 个字符。")
            if len(description) > 24000:
                raise ValueError("课程简介不能超过 24,000 个字符。")
            if requested_slug and not re.fullmatch(
                r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?",
                requested_slug,
            ):
                raise ValueError("课程标识需由 1–32 个小写字母、数字或连字符组成。")
            if access not in {"private", "public"}:
                raise ValueError("课程可见范围必须为私有或公开。")
            slug = requested_slug or _automatic_course_slug(name)
            dojo = Dojos(
                id=slug,
                name=name,
                description=description or None,
                type="public" if access == "public" else "course",
                private_key=secrets.token_hex(32),
            )
            ensure_course_join_code(dojo)
            dojo.admins = [DojoAdmins(user=user)]
            db.session.add(dojo)
            db.session.flush()

            initial_module = None
            initial_module_name = str(body.get("initialModuleName") or "").strip()
            if initial_module_name:
                requested_initial_module_id = (
                    str(body.get("initialModuleId") or "").strip().lower()
                )
                initial_description = str(
                    body.get("initialModuleDescription") or ""
                ).strip()
                if not 1 <= len(initial_module_name) <= 128:
                    raise ValueError("首章名称需包含 1–128 个字符。")
                if requested_initial_module_id and not re.fullmatch(
                    r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?",
                    requested_initial_module_id,
                ):
                    raise ValueError("首章标识需由 1–32 个小写字母、数字或连字符组成。")
                if len(initial_description) > 24000:
                    raise ValueError("首章简介不能超过 24,000 个字符。")
                initial_module_id = requested_initial_module_id or _module_slug(
                    initial_module_name,
                    "chapter-1",
                )
                initial_module = DojoModules(
                    dojo=dojo,
                    module_index=0,
                    id=initial_module_id,
                    name=initial_module_name,
                    description=initial_description or None,
                    show_scoreboard=True,
                    show_challenges=True,
                )
                db.session.add(initial_module)
                db.session.flush()

            _management_audit(
                user,
                "course.manage.create",
                "dojo",
                dojo.reference_id,
                {
                    "dojoId": dojo.dojo_id,
                    "access": access,
                    "initialModule": initial_module.id if initial_module else None,
                },
            )
            db.session.commit()
            clear_challenges()
            result = {"course": _dojo_view(dojo)}
            if initial_module is not None:
                result["module"] = {
                    "index": initial_module.module_index,
                    "id": initial_module.id,
                    "name": initial_module.name,
                    "description": initial_module.description,
                }
            return _ok(result, 201)
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")
        except Exception:
            db.session.rollback()
            logger.exception("Unable to create managed course")
            return _error(
                "创建课程失败，未保存任何内容。", 500, code="COURSE_CREATE_FAILED"
            )


def _course_content_page_args():
    try:
        page = max(1, int(request.args.get("page") or 1))
        page_size = min(100, max(1, int(request.args.get("pageSize") or 30)))
    except (TypeError, ValueError) as exc:
        raise ValueError("分页参数必须为正整数。") from exc
    return page, page_size


@teaching_namespace.route("/courses/<string:dojo_id>/content")
class ManagedCourseContentCollection(Resource):
    @authed_only
    def get(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            kind = str(request.args.get("kind") or "courseware").strip().lower()
            if kind not in {
                "materials",
                "courseware",
                "demos",
                "artifacts",
                "questions",
            }:
                raise ValueError("内容类型必须为资料、课件、题目或演示。")
            page, page_size = _course_content_page_args()
            search = str(request.args.get("q") or "").strip()[:240]
            status = str(request.args.get("status") or "").strip().upper()
            artifact_type = str(request.args.get("type") or "").strip().lower()
            source_filter = str(request.args.get("source") or "").strip().lower()
            if source_filter not in {"", "material", "artifact", "direct"}:
                raise ValueError("来源筛选参数无效。")
            sort = str(request.args.get("sort") or (
                "course_order" if kind == "questions" else "updated_desc"
            )).strip().lower()
            module_index = request.args.get("moduleIndex")
            required_filter = str(request.args.get("required") or "").strip().lower()
            mode_filter = str(request.args.get("mode") or "").strip().upper()

            if kind == "questions":
                if required_filter not in {"", "required", "optional"}:
                    raise ValueError("题目要求筛选参数无效。")
                all_items = _course_question_list_views(dojo)
                counts = _content_count(all_items)
                normalized_search = search.casefold()
                normalized_status = status.lower()
                filtered_items = []
                for item in all_items:
                    if normalized_search and normalized_search not in " ".join(
                        (
                            str(item.get("title") or ""),
                            str(item.get("summary") or ""),
                            str(item.get("moduleName") or ""),
                        )
                    ).casefold():
                        continue
                    if normalized_status:
                        if normalized_status == "needs_attention":
                            if not item.get("needsAttention"):
                                continue
                        elif normalized_status == "unpublished":
                            if item.get("state") == "published":
                                continue
                        elif str(item.get("state") or "").lower() != normalized_status:
                            continue
                    if module_index == "unassigned":
                        if item.get("moduleIndex") is not None:
                            continue
                    elif module_index not in (None, ""):
                        try:
                            if int(item.get("moduleIndex")) != int(module_index):
                                continue
                        except (TypeError, ValueError) as exc:
                            raise ValueError("章节筛选参数无效。") from exc
                    if required_filter == "required" and not item.get("required"):
                        continue
                    if required_filter == "optional" and item.get("required"):
                        continue
                    if mode_filter and str(item.get("exerciseMode") or "").upper() != mode_filter:
                        continue
                    filtered_items.append(item)

                if sort == "title_asc":
                    filtered_items.sort(
                        key=lambda item: str(item.get("title") or "").casefold()
                    )
                elif sort == "updated_asc":
                    filtered_items.sort(key=lambda item: str(item.get("updated") or ""))
                elif sort == "course_order":
                    filtered_items.sort(key=_question_course_order)
                else:
                    filtered_items.sort(
                        key=lambda item: str(item.get("updated") or ""),
                        reverse=True,
                    )
                total = len(filtered_items)
                total_pages = max(1, (total + page_size - 1) // page_size)
                page = min(page, total_pages)
                items = filtered_items[(page - 1) * page_size : page * page_size]

            elif kind == "materials":
                query = TeachingMaterials.query.filter_by(dojo_id=dojo.dojo_id).filter(
                    TeachingMaterials.status != "ARCHIVED"
                )
                if search:
                    term = f"%{search}%"
                    query = query.filter(
                        or_(
                            TeachingMaterials.title.ilike(term),
                            TeachingMaterials.filename.ilike(term),
                        )
                    )
                if status:
                    query = query.filter(TeachingMaterials.status == status)
                if sort == "title_asc":
                    query = query.order_by(
                        func.lower(TeachingMaterials.title).asc(),
                        TeachingMaterials.updated.desc(),
                    )
                elif sort == "updated_asc":
                    query = query.order_by(TeachingMaterials.updated.asc())
                else:
                    query = query.order_by(TeachingMaterials.updated.desc())
                total = query.order_by(None).count()
                total_pages = max(1, (total + page_size - 1) // page_size)
                page = min(page, total_pages)
                rows = query.offset((page - 1) * page_size).limit(page_size).all()
                items = [_material_attachment_view(row) for row in rows]
            else:
                demo_types = COURSE_DEMO_ARTIFACT_TYPES
                non_courseware_types = COURSEWARE_EXCLUDED_ARTIFACT_TYPES
                query = TeachingArtifacts.query.filter_by(dojo_id=dojo.dojo_id).filter(
                    TeachingArtifacts.status != "ARCHIVED",
                    TeachingArtifacts.self_workspace_id.is_(None),
                )
                if kind == "demos":
                    query = query.filter(TeachingArtifacts.artifact_type.in_(demo_types))
                elif kind == "courseware":
                    query = query.filter(
                        TeachingArtifacts.artifact_type.notin_(non_courseware_types)
                    )
                if artifact_type:
                    query = query.filter(
                        TeachingArtifacts.artifact_type == artifact_type
                    )
                if search:
                    query = query.filter(TeachingArtifacts.title.ilike(f"%{search}%"))
                if status == "UNPUBLISHED":
                    query = query.filter(TeachingArtifacts.status != "PUBLISHED")
                elif status:
                    query = query.filter(TeachingArtifacts.status == status)
                if module_index == "unassigned":
                    query = query.filter(TeachingArtifacts.module_index.is_(None))
                elif module_index not in (None, ""):
                    try:
                        query = query.filter(
                            TeachingArtifacts.module_index == int(module_index)
                        )
                    except (TypeError, ValueError) as exc:
                        raise ValueError("章节筛选参数无效。") from exc
                if sort == "title_asc":
                    query = query.order_by(
                        func.lower(TeachingArtifacts.title).asc(),
                        TeachingArtifacts.updated.desc(),
                    )
                elif sort == "updated_asc":
                    query = query.order_by(TeachingArtifacts.updated.asc())
                elif sort == "course_order":
                    query = query.order_by(
                        TeachingArtifacts.module_index.is_(None),
                        TeachingArtifacts.module_index.asc(),
                        TeachingArtifacts.sort_order.asc(),
                        TeachingArtifacts.updated.desc(),
                    )
                else:
                    query = query.order_by(TeachingArtifacts.updated.desc())
                if source_filter:
                    filtered_views = []
                    for item in _artifact_list_views(query.all(), user=user):
                        source_summary = item.get("sourceSummary") or {}
                        if source_filter == "material" and source_summary.get("materialCount", 0):
                            filtered_views.append(item)
                        elif source_filter == "artifact" and source_summary.get("artifactCount", 0):
                            filtered_views.append(item)
                        elif source_filter == "direct" and source_summary.get("count", 0) == 0:
                            filtered_views.append(item)
                    total = len(filtered_views)
                    total_pages = max(1, (total + page_size - 1) // page_size)
                    page = min(page, total_pages)
                    items = filtered_views[(page - 1) * page_size : page * page_size]
                else:
                    total = query.order_by(None).count()
                    total_pages = max(1, (total + page_size - 1) // page_size)
                    page = min(page, total_pages)
                    rows = query.offset((page - 1) * page_size).limit(page_size).all()
                    items = _artifact_list_views(rows, user=user)

            as_of = datetime.datetime.utcnow()
            applied_filters = {
                "q": search,
                "status": status or None,
                "type": artifact_type or None,
                "source": source_filter or None,
                "moduleIndex": (
                    "unassigned"
                    if module_index == "unassigned"
                    else int(module_index)
                    if module_index not in (None, "")
                    else None
                ),
                "sort": sort,
                "required": required_filter or None,
                "mode": mode_filter or None,
            }
            return _ok(
                {
                    "kind": kind,
                    "courseContext": {
                        "id": dojo.dojo_id,
                        "referenceId": dojo.reference_id,
                        "name": dojo.name,
                        "role": "teacher",
                    },
                    "scope": {
                        "kind": f"course-content-{kind}",
                        "courseId": dojo.reference_id,
                        "filters": applied_filters,
                    },
                    "items": items,
                    "pagination": course_catalog.pagination(page, page_size, total),
                    "counts": counts if kind == "questions" else None,
                    "filters": applied_filters,
                    "evidence": {
                        "asOf": _timestamp(as_of),
                        "evidenceCount": int(total),
                        "definition": "当前课程中符合服务端筛选条件且未归档的内容记录数。",
                    },
                    "asOf": _timestamp(as_of),
                }
            )
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_REQUEST")
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/courses/<string:dojo_id>/workspace")
class ManagedCourseWorkspace(Resource):
    @authed_only
    def get(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            loaded_dojo = (
                Dojos.query.options(
                    selectinload(Dojos.users),
                    selectinload(Dojos.modules).selectinload(DojoModules.challenges),
                )
                .filter_by(dojo_id=dojo.dojo_id)
                .first()
            )
            as_of = datetime.datetime.utcnow()
            snapshot = _course_content_snapshot(loaded_dojo, as_of=as_of)
            demo_types = COURSE_DEMO_ARTIFACT_TYPES
            non_courseware_types = COURSEWARE_EXCLUDED_ARTIFACT_TYPES
            include_collections = (
                str(request.args.get("includeCollections") or "1") != "0"
            )
            materials = []
            courseware_artifacts = []
            demo_artifacts = []
            batches = []
            if include_collections:
                materials = (
                    TeachingMaterials.query.filter_by(dojo_id=dojo.dojo_id)
                    .filter(TeachingMaterials.status != "ARCHIVED")
                    .order_by(TeachingMaterials.updated.desc())
                    .limit(30)
                    .all()
                )
                courseware_artifacts = (
                    TeachingArtifacts.query.filter_by(dojo_id=dojo.dojo_id)
                    .filter(
                        TeachingArtifacts.status != "ARCHIVED",
                        TeachingArtifacts.self_workspace_id.is_(None),
                    )
                    .filter(
                        TeachingArtifacts.artifact_type.notin_(
                            non_courseware_types
                        )
                    )
                    .order_by(TeachingArtifacts.updated.desc())
                    .limit(30)
                    .all()
                )
                demo_artifacts = (
                    TeachingArtifacts.query.filter_by(dojo_id=dojo.dojo_id)
                    .filter(
                        TeachingArtifacts.status != "ARCHIVED",
                        TeachingArtifacts.self_workspace_id.is_(None),
                    )
                    .filter(TeachingArtifacts.artifact_type.in_(demo_types))
                    .order_by(TeachingArtifacts.updated.desc())
                    .limit(30)
                    .all()
                )
                batches = (
                    TeachingGenerationBatches.query.filter_by(
                        owner_id=user.id,
                        dojo_id=dojo.dojo_id,
                    )
                    .order_by(TeachingGenerationBatches.updated.desc())
                    .limit(100)
                    .all()
                )
            artifacts = courseware_artifacts + demo_artifacts
            course = _dojo_view(loaded_dojo)
            course["counts"] = snapshot["counts"]
            return _ok(
                {
                    "course": course,
                    "courseContext": {
                        "id": dojo.dojo_id,
                        "referenceId": dojo.reference_id,
                        "name": dojo.name,
                        "role": "teacher",
                    },
                    "scope": {
                        "kind": "course",
                        "courseId": dojo.reference_id,
                        "dojoId": dojo.dojo_id,
                    },
                    "modules": course["modules"],
                    "counts": snapshot["counts"],
                    "attention": snapshot["attention"],
                    "publishReadiness": snapshot["publishReadiness"],
                    "permissions": {
                        "canManage": True,
                        "canCreate": True,
                        "canPublish": True,
                        "canViewStudentData": True,
                    },
                    "recentActivity": snapshot["recentActivity"],
                    "materials": [
                        _material_attachment_view(material) for material in materials
                    ],
                    "artifacts": _artifact_list_views(artifacts, user=user),
                    "contentCollections": {
                        "endpoint": f"/pwncollege_api/v1/teaching/courses/{dojo.reference_id}/content",
                        "defaultPageSize": 30,
                        "serverPaginated": True,
                    },
                    "generationBatches": [
                        _generation_batch_view(batch) for batch in batches
                    ],
                    "learning": (
                        build_course_learning_analytics(loaded_dojo)
                        if str(request.args.get("includeLearning") or "0") == "1"
                        else None
                    ),
                    "evidence": snapshot["evidence"],
                    "asOf": _timestamp(as_of),
                    "statusDefinitions": {
                        "draft": "尚未发布",
                        "queued": "等待执行",
                        "generating": "正在生成",
                        "validating": "正在验证",
                        "needs_review": "等待审核",
                        "partial_success": "部分成功",
                        "published": "已发布",
                        "failed": "需要修复",
                        "cancelled": "已取消",
                        "unknown": "状态未知，需要复核",
                    },
                }
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/courses/<string:dojo_id>/join-code")
class ManagedCourseJoinCode(Resource):
    @authed_only
    def post(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            regenerate = _body().get("regenerate") is True
            previous = course_join_code(dojo)
            code = ensure_course_join_code(dojo, regenerate=regenerate)
            changed = code != previous
            if changed:
                _management_audit(
                    user,
                    (
                        "course.join_code.rotate"
                        if previous
                        else "course.join_code.generate"
                    ),
                    "dojo",
                    dojo.reference_id,
                    {"dojoId": dojo.dojo_id},
                )
                db.session.commit()
            return _ok(
                {
                    "courseId": dojo.reference_id,
                    "courseName": dojo.name or dojo.id,
                    "code": format_course_code(code),
                    "regenerated": bool(regenerate and changed),
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except Exception:
            db.session.rollback()
            logger.exception("Unable to prepare course join code")
            return _error(
                "课程码暂时无法生成，请稍后重试。",
                500,
                code="COURSE_CODE_FAILED",
            )


@teaching_namespace.route("/courses/<string:dojo_id>")
class ManagedCourse(Resource):
    @authed_only
    def patch(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            body = _body()
            if "name" in body:
                name = str(body.get("name") or "").strip()
                if not 1 <= len(name) <= 128:
                    raise ValueError("课程名称需包含 1-128 个字符。")
                dojo.name = name
            if "description" in body:
                description = str(body.get("description") or "").strip()
                if len(description) > 24000:
                    raise ValueError("课程简介不能超过 24,000 个字符。")
                dojo.description = description or None
            if not any(key in body for key in ("name", "description")):
                raise ValueError("没有可更新的课程字段。")
            _management_audit(
                user,
                "course.manage.update",
                "dojo",
                dojo.reference_id,
                {
                    "dojoId": dojo.dojo_id,
                    "fields": sorted(set(body) & {"name", "description"}),
                },
            )
            db.session.commit()
            clear_challenges()
            return _ok({"course": _dojo_view(dojo)})
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")

    @authed_only
    def delete(self, dojo_id):
        user = _current_user()
        cleanup_workspaces = []
        cleanup_storage_keys = set()
        cleanup_course_path = None
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            active_teaching_job = TeachingJobs.query.filter(
                TeachingJobs.dojo_id == dojo.dojo_id,
                TeachingJobs.status.in_(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]),
            ).first()
            active_authoring_job = LearningAuthoringJobs.query.filter(
                LearningAuthoringJobs.dojo_id == dojo.dojo_id,
                LearningAuthoringJobs.status.in_(["QUEUED", "RUNNING"]),
            ).first()
            if active_teaching_job is not None or active_authoring_job is not None:
                raise ValueError("课程仍有生成或验证任务，请等待任务结束后再删除。")

            material_ids = [
                row.id
                for row in TeachingMaterials.query.filter_by(dojo_id=dojo.dojo_id).all()
            ]
            cleanup_storage_keys.update(
                row.storage_key
                for row in TeachingMaterials.query.filter_by(dojo_id=dojo.dojo_id).all()
                if row.storage_key
            )
            if material_ids:
                cleanup_storage_keys.update(
                    row.storage_key
                    for row in TeachingMaterialRevisions.query.filter(
                        TeachingMaterialRevisions.material_id.in_(material_ids)
                    ).all()
                    if row.storage_key
                )
            try:
                from ....utils import get_all_containers

                cleanup_workspaces = list(get_all_containers(dojo))
            except Exception:
                logger.warning(
                    "Unable to enumerate course workspaces before deletion",
                    exc_info=True,
                )

            deleted_name = dojo.name or dojo.id
            deleted_reference = dojo.reference_id
            internal_id = dojo.dojo_id
            challenge_ids = [
                row.challenge_id
                for row in DojoChallenges.query.filter_by(dojo_id=internal_id).all()
                if row.challenge_id is not None
            ]
            cleanup_course_path = (
                pathlib.Path(config.DOJOS_DIR) / ".learning" / dojo.hex_dojo_id
            )
            _management_audit(
                user,
                "course.manage.delete",
                "dojo",
                deleted_reference,
                {"dojoId": internal_id, "name": deleted_name},
            )
            DojoUsers.query.filter_by(dojo_id=internal_id).delete(
                synchronize_session=False
            )
            Dojos.query.filter_by(dojo_id=internal_id).delete(synchronize_session=False)
            db.session.flush()
            if challenge_ids:
                referenced = {
                    challenge_id
                    for (challenge_id,) in db.session.query(DojoChallenges.challenge_id)
                    .filter(DojoChallenges.challenge_id.in_(challenge_ids))
                    .all()
                }
                orphan_ids = set(challenge_ids) - referenced
                if orphan_ids:
                    Challenges.query.filter(Challenges.id.in_(orphan_ids)).delete(
                        synchronize_session=False
                    )
            db.session.commit()

            storage_root = pathlib.Path(config.AGENT_RUNTIME_STORAGE_ROOT).resolve()
            for storage_key in cleanup_storage_keys:
                candidate = (storage_root / storage_key).resolve()
                if storage_root in candidate.parents:
                    try:
                        candidate.unlink(missing_ok=True)
                    except OSError:
                        logger.warning(
                            "Course deleted but a material file could not be removed",
                            exc_info=True,
                        )
            for workspace in cleanup_workspaces:
                try:
                    workspace.remove(force=True)
                except Exception:
                    logger.warning(
                        "Course deleted but a workspace could not be stopped",
                        exc_info=True,
                    )
            if cleanup_course_path is not None:
                shutil.rmtree(cleanup_course_path, ignore_errors=True)
            clear_challenges()
            clear_standings()
            return _ok(
                {
                    "deleted": True,
                    "course": {"referenceId": deleted_reference, "name": deleted_name},
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")
        except Exception:
            db.session.rollback()
            logger.exception("Unable to delete managed course %s", dojo_id)
            return _error(
                "删除课程失败，课程数据未发生变化。", 500, code="COURSE_DELETE_FAILED"
            )


def _unique_module_id(dojo, name, requested_id=""):
    existing_ids = {
        row.id
        for row in DojoModules.query.filter_by(dojo_id=dojo.dojo_id)
        .options(load_only(DojoModules.id))
        .all()
    }
    if requested_id:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?", requested_id):
            raise ValueError("章节标识需由 1–32 个小写字母、数字或连字符组成。")
        if requested_id in existing_ids:
            raise ValueError("课程中已存在相同标识的章节。")
        return requested_id

    fallback = f"chapter-{len(existing_ids) + 1}"
    base = _module_slug(name, fallback) or fallback
    candidate = base
    suffix = 2
    while candidate in existing_ids:
        token = f"-{suffix}"
        candidate = f"{base[: 32 - len(token)].rstrip('-') or 'chapter'}{token}"
        suffix += 1
    return candidate


def _resolve_module_order(modules, raw_order):
    if not isinstance(raw_order, list) or not raw_order:
        raise ValueError("请提供完整的章节排序列表。")
    if len(raw_order) != len(modules):
        raise ValueError("章节排序列表长度与当前课程章节数量不一致。")

    by_id = {str(module.id): module for module in modules}
    by_index = {int(module.module_index): module for module in modules}
    ordered = []
    seen = set()

    for entry in raw_order:
        module = None
        if isinstance(entry, dict):
            entry_id = entry.get("id")
            entry_idx = entry.get("index", entry.get("moduleIndex"))
            if entry_id is not None and str(entry_id) in by_id:
                module = by_id[str(entry_id)]
            elif entry_idx is not None:
                try:
                    module = by_index.get(int(entry_idx))
                except (TypeError, ValueError):
                    module = None
        elif isinstance(entry, int) and not isinstance(entry, bool):
            module = by_index.get(entry)
        else:
            raw_str = str(entry or "").strip()
            if raw_str in by_id:
                module = by_id[raw_str]
            elif raw_str.isdigit():
                module = by_index.get(int(raw_str))

        if module is None:
            raise ValueError(f"章节排序项无效：{entry}")
        key = int(module.module_index)
        if key in seen:
            raise ValueError("章节排序列表包含重复章节。")
        seen.add(key)
        ordered.append(module)

    if len(seen) != len(modules):
        raise ValueError("章节排序列表必须包含当前课程的全部章节。")
    return ordered


def _remap_module_index_tables(dojo_id, index_pairs):
    fk_tables = (
        DojoModuleVisibilities.__table__,
        DojoChallengeVisibilities.__table__,
        DojoResourceVisibilities.__table__,
        LearningAttempts.__table__,
        LearningSolutionRuns.__table__,
        LearningSimulationRuns.__table__,
    )
    soft_tables = (
        (LearningDrafts.__table__, "dojo_id"),
        (LearningAuthoringJobs.__table__, "dojo_id"),
        (TeachingArtifacts.__table__, "dojo_id"),
        (TeachingAssignments.__table__, "dojo_id"),
        (TeachingAgentThreads.__table__, "dojo_id"),
        (TeachingJobs.__table__, "dojo_id"),
        (TeachingGenerationBatches.__table__, "dojo_id"),
        (TeachingCandidateSets.__table__, "dojo_id"),
        (TeachingSessions.__table__, "dojo_id"),
        (SelfLearningWorkspaces.__table__, "dojo_id"),
        (ObjectiveMappings.__table__, "dojo_id"),
        (LearningItemProgress.__table__, "dojo_id"),
        (StudentCourseNotes.__table__, "dojo_id"),
        (LessonCheckpoints.__table__, "dojo_id"),
        (LessonAnchorDiscussions.__table__, "dojo_id"),
        (MaterialLibraryImports.__table__, "course_id"),
    )
    for src_index, dst_index in index_pairs:
        for table in fk_tables:
            db.session.execute(
                table.update()
                .where(table.c.dojo_id == dojo_id)
                .where(table.c.module_index == src_index)
                .values(module_index=dst_index)
            )
        for table, dojo_col in soft_tables:
            db.session.execute(
                table.update()
                .where(table.c[dojo_col] == dojo_id)
                .where(table.c.module_index == src_index)
                .values(module_index=dst_index)
            )


def _apply_module_reorder(dojo, ordered_modules):
    if all(int(module.module_index) == pos for pos, module in enumerate(ordered_modules)):
        return False

    dojo_id = dojo.dojo_id
    module_table = DojoModules.__table__
    challenge_table = DojoChallenges.__table__
    resource_table = DojoResources.__table__

    old_indices = [int(module.module_index) for module in ordered_modules]
    base_temp = max(old_indices, default=0) + len(ordered_modules) + 1000
    plan = [
        (int(module.module_index), base_temp + pos, pos, module)
        for pos, module in enumerate(ordered_modules)
    ]

    challenges_by_module = defaultdict(list)
    for row in (
        DojoChallenges.query.filter_by(dojo_id=dojo_id)
        .order_by(DojoChallenges.module_index, DojoChallenges.challenge_index)
        .all()
    ):
        challenges_by_module[int(row.module_index)].append(
            {
                "dojo_id": dojo_id,
                "challenge_index": row.challenge_index,
                "challenge_id": row.challenge_id,
                "id": row.id,
                "name": row.name,
                "description": row.description,
                "required": row.required,
                "data": row.data,
            }
        )

    resources_by_module = defaultdict(list)
    for row in (
        DojoResources.query.filter_by(dojo_id=dojo_id)
        .order_by(DojoResources.module_index, DojoResources.resource_index)
        .all()
    ):
        resources_by_module[int(row.module_index)].append(
            {
                "dojo_id": dojo_id,
                "resource_index": row.resource_index,
                "type": row.type,
                "name": row.name,
                "data": row.data,
            }
        )

    module_snapshots = [
        (
            old_idx,
            temp_idx,
            new_idx,
            {
                "dojo_id": dojo_id,
                "id": module.id,
                "name": module.name,
                "description": module.description,
                "data": module.data,
            },
        )
        for old_idx, temp_idx, new_idx, module in plan
    ]

    # Composite PK/FK rows on (dojo_id, module_index) are staged through disjoint
    # high module_index values so swaps never collide with PK or (dojo_id, id) uniqueness.
    db.session.execute(
        module_table.insert(),
        [
            {
                **snap,
                "module_index": temp_idx,
                "id": f"__reord_{temp_idx}"[:32],
            }
            for _old_idx, temp_idx, _new_idx, snap in module_snapshots
        ],
    )
    temp_challenges = [
        {**ch, "module_index": temp_idx}
        for old_idx, temp_idx, _new_idx, _snap in module_snapshots
        for ch in challenges_by_module[old_idx]
    ]
    if temp_challenges:
        db.session.execute(challenge_table.insert(), temp_challenges)
    temp_resources = [
        {**res, "module_index": temp_idx}
        for old_idx, temp_idx, _new_idx, _snap in module_snapshots
        for res in resources_by_module[old_idx]
    ]
    if temp_resources:
        db.session.execute(resource_table.insert(), temp_resources)

    _remap_module_index_tables(
        dojo_id, [(old_idx, temp_idx) for old_idx, temp_idx, _new_idx, _snap in module_snapshots]
    )

    for old_idx, _temp_idx, _new_idx, _snap in module_snapshots:
        db.session.execute(
            challenge_table.delete()
            .where(challenge_table.c.dojo_id == dojo_id)
            .where(challenge_table.c.module_index == old_idx)
        )
        db.session.execute(
            resource_table.delete()
            .where(resource_table.c.dojo_id == dojo_id)
            .where(resource_table.c.module_index == old_idx)
        )
        db.session.execute(
            module_table.delete()
            .where(module_table.c.dojo_id == dojo_id)
            .where(module_table.c.module_index == old_idx)
        )

    db.session.execute(
        module_table.insert(),
        [
            {**snap, "module_index": new_idx}
            for _old_idx, _temp_idx, new_idx, snap in module_snapshots
        ],
    )
    final_challenges = [
        {**ch, "module_index": new_idx}
        for old_idx, _temp_idx, new_idx, _snap in module_snapshots
        for ch in challenges_by_module[old_idx]
    ]
    if final_challenges:
        db.session.execute(challenge_table.insert(), final_challenges)
    final_resources = [
        {**res, "module_index": new_idx}
        for old_idx, _temp_idx, new_idx, _snap in module_snapshots
        for res in resources_by_module[old_idx]
    ]
    if final_resources:
        db.session.execute(resource_table.insert(), final_resources)

    _remap_module_index_tables(
        dojo_id, [(temp_idx, new_idx) for _old_idx, temp_idx, new_idx, _snap in module_snapshots]
    )

    for _old_idx, temp_idx, _new_idx, _snap in module_snapshots:
        db.session.execute(
            challenge_table.delete()
            .where(challenge_table.c.dojo_id == dojo_id)
            .where(challenge_table.c.module_index == temp_idx)
        )
        db.session.execute(
            resource_table.delete()
            .where(resource_table.c.dojo_id == dojo_id)
            .where(resource_table.c.module_index == temp_idx)
        )
        db.session.execute(
            module_table.delete()
            .where(module_table.c.dojo_id == dojo_id)
            .where(module_table.c.module_index == temp_idx)
        )
    return True


def _reorder_course_modules(dojo_id):
    user = _current_user()
    try:
        dojo = dojo_for_user(user, dojo_id, teacher=True)
        body = _body()
        raw_order = body.get("moduleOrder")
        if raw_order is None:
            raw_order = body.get("modules")
        if (
            TeachingJobs.query.filter(
                TeachingJobs.dojo_id == dojo.dojo_id,
                TeachingJobs.status.in_(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]),
            ).first()
            or LearningAuthoringJobs.query.filter(
                LearningAuthoringJobs.dojo_id == dojo.dojo_id,
                LearningAuthoringJobs.status.in_(["QUEUED", "RUNNING"]),
            ).first()
        ):
            raise ValueError("课程仍有进行中的生成或验证任务，请等待任务结束后再调整章节顺序。")

        modules = (
            DojoModules.query.filter_by(dojo_id=dojo.dojo_id)
            .order_by(DojoModules.module_index)
            .with_for_update()
            .all()
        )
        ordered = _resolve_module_order(modules, raw_order)
        changed = _apply_module_reorder(dojo, ordered)
        if changed:
            _management_audit(
                user,
                "module.manage.reorder",
                "dojo",
                dojo.reference_id,
                {
                    "dojoId": dojo.dojo_id,
                    "moduleOrder": [module.id for module in ordered],
                },
            )
            db.session.commit()
            clear_challenges()
        db.session.expire_all()
        reloaded = (
            Dojos.query.options(
                selectinload(Dojos.users),
                selectinload(Dojos.modules).selectinload(DojoModules.challenges),
            )
            .filter_by(dojo_id=dojo.dojo_id)
            .first()
        )
        return _ok(
            {
                "changed": bool(changed),
                "modules": _dojo_view(reloaded or dojo)["modules"],
            }
        )
    except ScopeError as exc:
        db.session.rollback()
        return _error(exc, 404, code="NOT_FOUND")
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        return _error(exc, 409, code="INVALID_REQUEST")
    except Exception:
        db.session.rollback()
        logger.exception("Unable to reorder modules for course %s", dojo_id)
        return _error(
            "调整章节顺序失败，章节数据未发生变化。", 500, code="MODULE_REORDER_FAILED"
        )


@teaching_namespace.route("/courses/<string:dojo_id>/modules")
class ManagedCourseModuleCollection(Resource):
    @authed_only
    def get(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            return _ok({"modules": _dojo_view(dojo)["modules"]})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def post(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            body = _body()
            name = str(body.get("name") or "").strip()
            description = str(body.get("description") or "").strip()
            requested_id = str(body.get("id") or "").strip().lower()
            if not 1 <= len(name) <= 128:
                raise ValueError("章节名称需包含 1–128 个字符。")
            if len(description) > 24000:
                raise ValueError("章节简介不能超过 24,000 个字符。")
            module_id = _unique_module_id(dojo, name, requested_id)
            last_index = (
                db.session.query(func.max(DojoModules.module_index))
                .filter(DojoModules.dojo_id == dojo.dojo_id)
                .scalar()
            )
            next_index = (int(last_index) + 1) if last_index is not None else 0
            module = DojoModules(
                dojo=dojo,
                module_index=next_index,
                id=module_id,
                name=name,
                description=description or None,
                show_scoreboard=True,
                show_challenges=True,
            )
            db.session.add(module)
            db.session.flush()
            _management_audit(
                user,
                "module.manage.create",
                "dojo_module",
                f"{dojo.reference_id}/{module.id}",
                {"dojoId": dojo.dojo_id, "moduleIndex": module.module_index},
            )
            db.session.commit()
            clear_challenges()
            return _ok(
                {
                    "module": {
                        "index": module.module_index,
                        "id": module.id,
                        "name": module.name,
                        "description": module.description,
                        "challenges": [],
                    }
                },
                201,
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")
        except Exception:
            db.session.rollback()
            logger.exception("Unable to create module for course %s", dojo_id)
            return _error(
                "创建章节失败，未保存任何内容。", 500, code="MODULE_CREATE_FAILED"
            )


@teaching_namespace.route("/courses/<string:dojo_id>/modules/reorder")
class ManagedCourseModuleReorder(Resource):
    @authed_only
    def post(self, dojo_id):
        return _reorder_course_modules(dojo_id)

    @authed_only
    def patch(self, dojo_id):
        return _reorder_course_modules(dojo_id)


@teaching_namespace.route("/courses/<string:dojo_id>/catalog/order")
class ManagedCourseCatalogOrder(Resource):
    @authed_only
    def post(self, dojo_id):
        return _reorder_course_modules(dojo_id)


@teaching_namespace.route("/courses/<string:dojo_id>/modules/<int:module_index>")
class ManagedCourseModule(Resource):
    @authed_only
    def patch(self, dojo_id, module_index):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            module = _managed_module(dojo, module_index)
            body = _body()
            if "name" in body:
                name = str(body.get("name") or "").strip()
                if not 1 <= len(name) <= 128:
                    raise ValueError("章节名称需包含 1-128 个字符。")
                module.name = name
            if "description" in body:
                description = str(body.get("description") or "").strip()
                if len(description) > 24000:
                    raise ValueError("章节简介不能超过 24,000 个字符。")
                module.description = description or None
            if not any(key in body for key in ("name", "description")):
                raise ValueError("没有可更新的章节字段。")
            _management_audit(
                user,
                "module.manage.update",
                "dojo_module",
                f"{dojo.reference_id}/{module.id}",
                {"dojoId": dojo.dojo_id, "moduleIndex": module.module_index},
            )
            db.session.commit()
            clear_challenges()
            return _ok(
                {
                    "module": {
                        "index": module.module_index,
                        "id": module.id,
                        "name": module.name,
                        "description": module.description,
                    }
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")

    @authed_only
    def delete(self, dojo_id, module_index):
        user = _current_user()
        cleanup_packages = []
        cleanup_workspaces = []
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            module = _managed_module(dojo, module_index)
            if (
                TeachingJobs.query.filter(
                    TeachingJobs.dojo_id == dojo.dojo_id,
                    TeachingJobs.module_index == module.module_index,
                    TeachingJobs.status.in_(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]),
                ).first()
                or LearningAuthoringJobs.query.filter(
                    LearningAuthoringJobs.dojo_id == dojo.dojo_id,
                    LearningAuthoringJobs.module_index == module.module_index,
                    LearningAuthoringJobs.status.in_(["QUEUED", "RUNNING"]),
                ).first()
            ):
                raise ValueError("该章节仍有生成或验证任务，请等待任务结束后再删除。")

            deleted_name = module.name or module.id
            deleted_count = len(module.challenges)
            affected_users = set()
            for challenge in list(module.challenges):
                module_id = module.id
                challenge_id = challenge.id
                from ....learning.authoring import delete_published_challenge

                deletion = delete_published_challenge(challenge, user)
                affected_users.update(deletion.pop("_affectedUserIds", []))
                package_root = deletion.pop("_packageRoot", None)
                if package_root:
                    cleanup_packages.append(package_root)
                cleanup_workspaces.append((dojo, module_id, challenge_id))
            if affected_users:
                from ....learning.assessment import rebuild_skill_states

                rebuild_skill_states(dojo.dojo_id, sorted(affected_users))
            TeachingArtifacts.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=module.module_index,
            ).update({"module_index": None}, synchronize_session=False)
            TeachingAssignments.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=module.module_index,
            ).update({"module_index": None}, synchronize_session=False)
            TeachingAgentThreads.query.filter_by(
                dojo_id=dojo.dojo_id,
                module_index=module.module_index,
            ).update({"module_index": None}, synchronize_session=False)
            _management_audit(
                user,
                "module.manage.delete",
                "dojo_module",
                f"{dojo.reference_id}/{module.id}",
                {
                    "dojoId": dojo.dojo_id,
                    "moduleIndex": module.module_index,
                    "name": deleted_name,
                    "challengeCount": deleted_count,
                },
            )
            db.session.delete(module)
            db.session.commit()

            from ....learning.authoring import remove_generated_package_assets
            from ..learning import _stop_deleted_challenge_workspaces

            for package_root in cleanup_packages:
                try:
                    remove_generated_package_assets(package_root)
                except (OSError, ValueError):
                    logger.warning(
                        "Module deleted but generated assets could not be removed",
                        exc_info=True,
                    )
            for cleanup in cleanup_workspaces:
                try:
                    _stop_deleted_challenge_workspaces(*cleanup)
                except Exception:
                    logger.warning(
                        "Module deleted but a challenge workspace could not be stopped",
                        exc_info=True,
                    )
            clear_challenges()
            clear_standings()
            return _ok(
                {
                    "deleted": True,
                    "module": {"index": module_index, "name": deleted_name},
                    "deletedChallengeCount": deleted_count,
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (PermissionError, ValueError, IntegrityError) as exc:
            db.session.rollback()
            return _error(exc, 409, code="INVALID_REQUEST")
        except Exception:
            db.session.rollback()
            logger.exception(
                "Unable to delete managed module %s/%s", dojo_id, module_index
            )
            return _error(
                "删除章节失败，章节数据未发生变化。", 500, code="MODULE_DELETE_FAILED"
            )
