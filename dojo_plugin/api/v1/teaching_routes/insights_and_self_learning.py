"""Learning analytics, interventions, and self-learning workspace routes."""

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
    _timestamp,
    teaching_namespace,
)
from .helpers_core import (
    _current_user,
    _unique_idempotency,
)
from .helpers_context import (
    _action_view,
    _queue_personal_artifact_review,
    _require_workspace_capacity,
    _self_learning_artifact_type,
    _student_generation_grounding,
    _student_generation_payload,
    _workspace_for_student,
    _workspace_view,
    _workspace_visibility_label,
)

def _learning_analytics_filters(dojo):
    filters = {
        "challengeId": str(request.args.get("challengeId") or "").strip() or None,
        "timeRange": str(request.args.get("timeRange") or "12w").strip().lower(),
    }
    try:
        if request.args.get("studentId") not in (None, ""):
            filters["studentId"] = int(request.args["studentId"])
        if request.args.get("moduleIndex") not in (None, ""):
            filters["moduleIndex"] = int(request.args["moduleIndex"])
    except (TypeError, ValueError) as exc:
        raise ValueError("学生和章节筛选值必须是整数") from exc
    if filters["timeRange"] not in {"7d", "30d", "90d", "12w", "lifetime"}:
        raise ValueError("时间范围必须是 7d、30d、90d、12w 或 lifetime")
    if filters.get("studentId") is not None:
        membership = DojoUsers.query.filter(
            DojoUsers.dojo_id == dojo.dojo_id,
            DojoUsers.user_id == filters["studentId"],
            DojoUsers.type != "admin",
        ).first()
        if membership is None:
            raise ScopeError("所选学生不在当前课程中")
    if filters.get("moduleIndex") is not None:
        module = DojoModules.query.filter_by(
            dojo_id=dojo.dojo_id,
            module_index=filters["moduleIndex"],
        ).first()
        if module is None:
            raise ScopeError("所选章节不在当前课程中")
    if filters["challengeId"]:
        challenge_query = DojoChallenges.query.filter_by(dojo_id=dojo.dojo_id)
        try:
            challenge_numeric_id = int(filters["challengeId"])
        except (TypeError, ValueError):
            challenge_numeric_id = None
        if challenge_numeric_id is not None:
            challenge_query = challenge_query.filter(
                or_(
                    DojoChallenges.challenge_id == challenge_numeric_id,
                    DojoChallenges.id == filters["challengeId"],
                )
            )
        else:
            challenge_query = challenge_query.filter(
                DojoChallenges.id == filters["challengeId"]
            )
        if challenge_query.first() is None:
            raise ScopeError("所选题目不在当前课程中")
    return filters


@teaching_namespace.route("/insights/<string:dojo_id>")
class TeachingInsights(Resource):
    @authed_only
    def get(self, dojo_id):
        from ....learning.insights import course_insights
        try:
            dojo = dojo_for_user(_current_user(), dojo_id, teacher=True)
            return {"success": True, "data": course_insights(dojo, request.args)}, 200, {"Cache-Control": "private, no-store"}
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc)


@teaching_namespace.route("/insights/<string:dojo_id>/evidence/<int:student_id>")
class TeachingInsightsEvidence(Resource):
    @authed_only
    def get(self, dojo_id, student_id):
        from ....learning.insights import student_task_evidence
        try:
            dojo = dojo_for_user(_current_user(), dojo_id, teacher=True)
            result = student_task_evidence(dojo, student_id, str(request.args.get("taskKey") or ""), before=request.args.get("before"), limit=request.args.get("limit", 30))
            return {"success": True, "data": result}, 200, {"Cache-Control": "private, no-store"}
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError) as exc:
            return _error(exc)


@teaching_namespace.route("/insights/<string:dojo_id>/checks/<int:student_id>/<int:receipt_id>")
class TeachingInsightsCodingChecks(Resource):
    @authed_only
    def get(self, dojo_id, student_id, receipt_id):
        from ....learning.insights import coding_check_page
        try:
            dojo = dojo_for_user(_current_user(), dojo_id, teacher=True)
            result = coding_check_page(dojo, student_id, str(request.args.get("taskKey") or ""), receipt_id, offset=request.args.get("offset", 0), result_filter=request.args.get("filter", "failed"))
            return {"success": True, "data": result}, 200, {"Cache-Control": "private, no-store"}
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError) as exc:
            return _error(exc)


@teaching_namespace.route("/insights/<string:dojo_id>/followups")
class TeachingInsightsFollowups(Resource):
    @authed_only
    def post(self, dojo_id):
        from ....learning.insights import create_followup
        try:
            user = _current_user()
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            return _ok(create_followup(dojo, user, _body()), 201)
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc)


@teaching_namespace.route("/insights/<string:dojo_id>/followups/<string:identity>/review")
class TeachingInsightsFollowupReview(Resource):
    @authed_only
    def post(self, dojo_id, identity):
        from ....learning.insights import review_followup
        try:
            user = _current_user()
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            return _ok(review_followup(dojo, user, identity, _body()))
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc)


@teaching_namespace.route("/insights/<string:dojo_id>/export")
class TeachingInsightsExport(Resource):
    @authed_only
    def get(self, dojo_id):
        from ....learning.insights import course_insights
        try:
            dojo = dojo_for_user(_current_user(), dojo_id, teacher=True)
            report = course_insights(dojo, request.args)
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["玄甲学情", _learning_export_cell(dojo.name), report["asOf"]])
        writer.writerow(["活动范围", report["scope"]["label"], "累计完成截至快照时间，不受活动时间筛选影响"])
        writer.writerow(["学生ID", "学生", "学习状态", "累计完成必修", "必修总数", "期间活动记录", "最近学习记录"] + [_learning_export_cell(t["name"]) for t in report["tasks"]])
        for student in report["students"]:
            cells = {c["taskKey"]: c for c in student["cells"]}
            writer.writerow([student["userId"], _learning_export_cell(student["name"]), student["statusLabel"], student["completed"], student["required"], student["periodRecords"], student["lastActivity"] or "暂无记录"] + [cells.get(t["key"], {}).get("statusLabel", "尚未开始") for t in report["tasks"]])
        response = send_file(io.BytesIO(output.getvalue().encode("utf-8-sig")), mimetype="text/csv; charset=utf-8", as_attachment=True, download_name=f"learning-insights-{secure_filename(dojo.reference_id)}.csv", max_age=0)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Analytics-As-Of"] = report["asOf"]
        return response


@teaching_namespace.route("/progress/<string:dojo_id>")
class TeachingProgress(Resource):
    @authed_only
    def get(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            filters = _learning_analytics_filters(dojo)
            return _ok(build_course_learning_analytics(dojo, filters=filters))
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc)


def _learning_export_cell(value):
    text_value = "" if value is None else str(value)
    return f"'{text_value}" if text_value.startswith(("=", "+", "-", "@")) else text_value


@teaching_namespace.route("/progress/<string:dojo_id>/export")
class TeachingProgressExport(Resource):
    @authed_only
    def get(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            filters = _learning_analytics_filters(dojo)
            analytics = build_course_learning_analytics(dojo, filters=filters)
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc)
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        scope_filters = (analytics.get("scope") or {}).get("filters") or {}
        writer.writerow(["玄甲学情分析导出"])
        writer.writerow(["课程", _learning_export_cell(dojo.name or dojo.id)])
        writer.writerow(["统计时间", analytics.get("asOf") or ""])
        writer.writerow(["定义版本", analytics.get("definitionVersion") or ""])
        writer.writerow(["学生筛选", scope_filters.get("studentId") or "全部学生"])
        writer.writerow(
            [
                "章节筛选",
                scope_filters.get("moduleIndex")
                if scope_filters.get("moduleIndex") is not None
                else "全部章节",
            ]
        )
        writer.writerow(["题目筛选", scope_filters.get("challengeId") or "全部题目"])
        writer.writerow(["时间范围", scope_filters.get("timeRange") or "12w"])
        writer.writerow([])
        writer.writerow(
            [
                "学生ID",
                "学生",
                "关注状态",
                "风险分",
                "真实完成率",
                "已完成必修题",
                "必修题总数",
                "能力掌握度",
                "能力置信度",
                "过程评分",
                "证据充分度",
                "证据条数",
                "最后活动",
            ]
        )
        for student in analytics.get("students") or []:
            writer.writerow(
                [
                    student.get("userId"),
                    _learning_export_cell(student.get("name")),
                    student.get("riskLevel"),
                    student.get("riskScore"),
                    student.get("verifiedCompletion"),
                    student.get("requiredSolved"),
                    student.get("requiredTotal"),
                    student.get("masteryScore"),
                    student.get("masteryConfidence"),
                    student.get("averageProcessScore"),
                    student.get("evidenceConfidence"),
                    student.get("evidenceCount"),
                    student.get("lastActivity"),
                ]
            )
        response = send_file(
            io.BytesIO(output.getvalue().encode("utf-8-sig")),
            mimetype="text/csv; charset=utf-8",
            as_attachment=True,
            download_name=(
                f"learning-{secure_filename(dojo.reference_id)}-"
                f"{datetime.date.today().isoformat()}.csv"
            ),
            max_age=0,
        )
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Analytics-Scope"] = json.dumps(
            scope_filters,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        response.headers["X-Analytics-As-Of"] = analytics.get("asOf") or ""
        return response


def _intervention_student(dojo, student_id):
    membership = DojoUsers.query.filter(
        DojoUsers.dojo_id == dojo.dojo_id,
        DojoUsers.user_id == student_id,
        DojoUsers.type != "admin",
    ).first()
    if membership is None:
        raise ScopeError("学生不在当前课程中")
    analytics = build_course_learning_analytics(dojo)
    student = next(
        (
            item
            for item in analytics.get("students", [])
            if int(item.get("userId")) == student_id
        ),
        None,
    )
    if student is None:
        raise ScopeError("未找到学生学情")
    return student


@teaching_namespace.route("/progress/<string:dojo_id>/interventions")
class TeachingProgressInterventions(Resource):
    @authed_only
    def post(self, dojo_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            body = _body()
            student_id = int(body.get("studentId"))
            plan = str(body.get("plan") or "").strip()
            title = str(body.get("title") or "学习干预").strip()
            kind = str(body.get("kind") or "TEACHER_PLAN").strip().upper()
            follow_up_days = int(body.get("followUpDays") or 7)
            if not plan:
                return _error("请填写具体干预计划")
            if len(plan) > 4000:
                return _error("干预计划不能超过 4000 个字符")
            if not title or len(title) > 160:
                return _error("干预标题需为 1 至 160 个字符")
            if len(kind) > 48:
                return _error("干预类型不能超过 48 个字符")
            if follow_up_days < 1 or follow_up_days > 60:
                return _error("复查周期需为 1 至 60 天")
            student = _intervention_student(dojo, student_id)
            started_at = datetime.datetime.utcnow()
            follow_up_at = started_at + datetime.timedelta(days=follow_up_days)
            baseline = learning_intervention_snapshot(student)
            baseline["capturedAt"] = _timestamp(started_at)
            intervention_id = f"{dojo.dojo_id}:{uuid.uuid4().hex}"
            event = LearningAuditEvents(
                actor_id=user.id,
                action="teacher.intervention.started",
                resource_type="learning_intervention",
                resource_id=intervention_id,
                outcome="OPEN",
                details={
                    "dojoId": dojo.dojo_id,
                    "studentId": student_id,
                    "title": title,
                    "kind": kind,
                    "plan": plan,
                    "followUpAt": _timestamp(follow_up_at),
                    "baseline": baseline,
                },
            )
            db.session.add(event)
            db.session.commit()
            return _ok(
                {
                    "interventionId": intervention_id,
                    "eventId": event.id,
                    "status": "tracking",
                    "startedAt": _timestamp(event.created),
                    "followUpAt": _timestamp(follow_up_at),
                },
                201,
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError):
            return _error("学生或复查周期格式不正确")


@teaching_namespace.route(
    "/progress/<string:dojo_id>/interventions/<string:intervention_id>/review"
)
class TeachingProgressInterventionReview(Resource):
    @authed_only
    def post(self, dojo_id, intervention_id):
        user = _current_user()
        try:
            dojo = dojo_for_user(user, dojo_id, teacher=True)
            started = LearningAuditEvents.query.filter_by(
                action="teacher.intervention.started",
                resource_type="learning_intervention",
                resource_id=intervention_id,
            ).first()
            details = (
                started.details
                if started is not None and isinstance(started.details, dict)
                else {}
            )
            if (
                started is None
                or not intervention_id.startswith(f"{dojo.dojo_id}:")
                or str(details.get("dojoId")) != str(dojo.dojo_id)
            ):
                raise ScopeError("未找到干预记录")
            student_id = int(details.get("studentId"))
            body = _body()
            teacher_outcome = str(
                body.get("teacherOutcome") or "UNCERTAIN"
            ).strip().upper()
            if teacher_outcome not in {
                "IMPROVED",
                "UNCHANGED",
                "DECLINED",
                "UNCERTAIN",
            }:
                return _error("复查判断不受支持")
            note = str(body.get("note") or "").strip()
            if len(note) > 2000:
                return _error("复查说明不能超过 2000 个字符")
            student = _intervention_student(dojo, student_id)
            reviewed_at = datetime.datetime.utcnow()
            current = learning_intervention_snapshot(student)
            current["capturedAt"] = _timestamp(reviewed_at)
            review = LearningAuditEvents(
                actor_id=user.id,
                action="teacher.intervention.reviewed",
                resource_type="learning_intervention",
                resource_id=intervention_id,
                outcome="REVIEWED",
                details={
                    "dojoId": dojo.dojo_id,
                    "studentId": student_id,
                    "teacherOutcome": teacher_outcome,
                    "note": note,
                    "current": current,
                },
            )
            db.session.add(review)
            db.session.commit()
            return _ok(
                {
                    "interventionId": intervention_id,
                    "eventId": review.id,
                    "status": "reviewed",
                    "reviewedAt": _timestamp(review.created),
                },
                201,
            )
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except (TypeError, ValueError):
            return _error("干预记录格式不正确")


@teaching_namespace.route("/self-learning/workspaces")
class SelfLearningWorkspaceCollection(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        rows = (
            SelfLearningWorkspaces.query.filter(
                SelfLearningWorkspaces.student_id == user.id,
                SelfLearningWorkspaces.status != "ARCHIVED",
            )
            .order_by(SelfLearningWorkspaces.updated.desc())
            .limit(100)
            .all()
        )
        artifacts = (
            TeachingArtifacts.query.filter(
                TeachingArtifacts.owner_id == user.id,
                TeachingArtifacts.self_workspace_id.in_([row.id for row in rows] or [""]),
                TeachingArtifacts.status != "ARCHIVED",
            )
            .order_by(TeachingArtifacts.updated.desc())
            .all()
        )
        by_workspace = {}
        for artifact in artifacts:
            by_workspace.setdefault(artifact.self_workspace_id, []).append(artifact)
        workspaces = []
        for row in rows:
            versions = by_workspace.get(row.id) or []
            latest = versions[0] if versions else None
            view = _workspace_view(row)
            view.update(
                {
                    "artifact": (
                        {
                            **artifact_view(latest, include_content=False),
                            "url": f"/learning/artifacts/{quote(latest.id)}?returnTo=/learning/extend",
                            "capabilities": artifact_capabilities(latest, user),
                        }
                        if latest
                        else None
                    ),
                    "versionCount": sum(
                        max(1, int(artifact.current_revision or 1))
                        for artifact in versions
                    ),
                    "visibility": (
                        _workspace_visibility_label(row)
                    ),
                }
            )
            workspaces.append(view)
        return _ok({"workspaces": workspaces})

    @authed_only
    def post(self):
        user = _current_user()
        body = _body()
        goal = str(body.get("goal") or "").strip()
        if not goal:
            return _error("Learning goal is required")
        try:
            mode = str(body.get("mode") or "learning-path").strip()
            if mode not in {
                "learning-path",
                "slides",
                "attack-defense-scene",
                "simulation",
                "quiz",
                "debate",
            }:
                raise ValueError("Unsupported self-learning mode")
            attempt = None
            if body.get("attemptId"):
                attempt = LearningAttempts.query.filter_by(
                    id=str(body.get("attemptId")),
                    user_id=user.id,
                ).first()
                if attempt is None:
                    raise ScopeError("Learning attempt not found")
            dojo_id = body.get("dojoId")
            module_index = body.get("moduleIndex")
            if attempt is not None:
                if dojo_id is not None and int(dojo_id) != attempt.dojo_id:
                    raise ScopeError("Learning attempt course mismatch")
                if (
                    module_index is not None
                    and int(module_index) != attempt.module_index
                ):
                    raise ScopeError("Learning attempt module mismatch")
                dojo_id = attempt.dojo_id
                module_index = attempt.module_index
            scope = build_scope(
                user,
                role="student",
                dojo_id=dojo_id,
                module_index=module_index,
            )
            thread = TeachingAgentThreads(
                user_id=user.id,
                dojo_id=scope.dojo_id,
                module_index=scope.module_index,
                title=str(body.get("title") or goal)[:240],
                phase="SELF_LEARNING",
                context={"personal": True},
            )
            db.session.add(thread)
            db.session.flush()
            workspace = SelfLearningWorkspaces(
                student_id=user.id,
                dojo_id=scope.dojo_id,
                module_index=scope.module_index,
                thread_id=thread.id,
                title=str(body.get("title") or goal)[:240],
                goal=goal[:16000],
                status="ACTIVE",
                quota={
                    "candidateSets": 20,
                    "artifacts": 30,
                    "complexScenes": 3,
                    "modelTokens": 500000,
                    "storageBytes": 104857600,
                    "labMinutes": 120,
                },
                state={
                    "privacy": "PERSONAL_DRAFT",
                    "artifactType": mode,
                    "attemptId": attempt.id if attempt else None,
                    "challengeId": attempt.challenge_id if attempt else None,
                },
            )
            db.session.add(workspace)
            db.session.commit()
            return _ok(
                {"workspace": _workspace_view(workspace, include_usage=True)}, 201
            )
        except (ScopeError, ValueError) as exc:
            db.session.rollback()
            return _error(exc, 403 if isinstance(exc, ScopeError) else 400)


@teaching_namespace.route("/self-learning/workspaces/<string:workspace_id>/generate")
class SelfLearningGenerate(Resource):
    @authed_only
    def post(self, workspace_id):
        user = _current_user()
        try:
            workspace = _workspace_for_student(workspace_id, user, lock=True)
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
                idempotency_key=_unique_idempotency(user.id, "self-generate"),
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
        except (ScopeError, ValueError, OverflowError) as exc:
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


@teaching_namespace.route("/self-learning/workspaces/<string:workspace_id>/submit")
class SelfLearningSubmit(Resource):
    @authed_only
    def post(self, workspace_id):
        user = _current_user()
        try:
            workspace = _workspace_for_student(workspace_id, user, lock=True)
            artifact = artifact_for_user(str(_body().get("artifactId") or ""), user)
            if artifact.self_workspace_id != workspace.id:
                raise ScopeError("Artifact does not belong to this workspace")
            action = _queue_personal_artifact_review(
                workspace, artifact, actor_id=user.id
            )
            db.session.commit()
            return _ok(
                {
                    "workspace": _workspace_view(workspace),
                    "artifact": artifact_view(artifact),
                    "action": _action_view(action),
                },
                202,
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except SelfLearningReviewStateConflict as exc:
            db.session.rollback()
            return _error(exc, 409, code="REVIEW_STATE_CONFLICT")
