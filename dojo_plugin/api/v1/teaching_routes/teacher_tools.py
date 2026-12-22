"""Teacher course/skill tool execution and receipt routes."""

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
    COURSE_NAVIGATION_TOOLS,
    COURSE_TOOL_NAMES,
    GenerationOptionConflict,
    MAX_AGENT_CONTEXT_BYTES,
    SKILL_TOOL_NAMES,
    _body,
    _error,
    _json_size,
    _ok,
    logger,
    teaching_namespace,
)
from .helpers_attachments import (
    _agent_tool_request_fingerprint,
    _lock_agent_tool_request,
    _same_agent_tool_request,
)
from .helpers_core import (
    _current_user,
    _require_teacher,
    _supplied_idempotency,
)
from .helpers_context import (
    _action_view,
    _thread_for_owner,
    _thread_view,
)
from .thread_options import (
    _confirmed_challenge_generation_plan,
    _generation_option_context,
    _generation_option_proposal,
)

def _course_tool_arguments(tool, raw_arguments):
    schema = AGENT_TOOL_SCHEMAS.get(tool)
    if tool not in COURSE_TOOL_NAMES or schema is None:
        raise ValueError("Unsupported course tool")
    risk, allowed_keys = schema
    raw_arguments = raw_arguments if isinstance(raw_arguments, dict) else {}
    arguments = {
        key: scrub_payload(raw_arguments[key], key)
        for key in allowed_keys
        if key in raw_arguments
    }
    if _json_size(arguments) > MAX_AGENT_CONTEXT_BYTES:
        raise ValueError("Course tool arguments exceed 64 KiB")
    return risk, arguments


def _practice_challenge_constraints(brief, raw_constraints):
    from ....runtime_profiles import authoring_runtime_constraints

    constraints = dict(raw_constraints) if isinstance(raw_constraints, dict) else {}
    requested_mode = str(
        constraints.get("exerciseMode")
        or constraints.pop("exercise_mode", None)
        or "CONTAINER"
    ).strip().upper()
    constraints["exerciseMode"] = (
        requested_mode
        if requested_mode in {"CONTAINER", "SIMULATION", "HYBRID"}
        else "CONTAINER"
    )
    if constraints["exerciseMode"] == "CONTAINER":
        constraints.pop("simulation", None)
    return authoring_runtime_constraints(brief, constraints)


def _challenge_material_grounding_requested(brief):
    """Return whether an unreferenced request explicitly means course files.

    Merely creating a question inside a course must not silently bind every
    historical file in that course.  Doing so can carry an unrelated handout
    into a new topic and make the build and review agents fight over two
    incompatible specifications.  Explicit message attachments are handled
    separately; this helper only recognizes an intentional all-course-files
    request.
    """

    return course_material_grounding_requested(brief)


def _challenge_batch_item_brief(brief, batch_id, index, count, topic=None):
    if count <= 1:
        return str(brief or "").strip()
    item_label = str(topic or f"批次独立题 {index}").strip()
    return (
        f"独立 CTF {index}/{count}：{item_label}\n\n"
        f"批次执行契约：这是批次 {batch_id} 中第 {index} 道、也是本次调用唯一需要"
        "构建的题目。必须产出一份独立草稿、一套独立隔离环境、一条独立解题路径"
        "和一个独立动态 Flag。原始要求中的总题量只描述整批数量，绝不能实现为本题"
        "内部的关卡数、小问数或共用最终 Flag。\n"
        + (
            f"本题唯一分配主题：{item_label}。题名、核心漏洞、入口、证据、解题动作和 "
            "Flag 获取路径都必须围绕这个主题，不得混入同批其他题的主题。\n"
            if topic
            else "本题必须与同批其他题在核心漏洞、入口、证据、解题动作和 Flag 获取路径上实质不同。\n"
        )
        + f"\n教师对整批题目的原始要求（仅作为共同约束）：\n{str(brief or '').strip()}"
    )


def _course_tool_assignment(dojo, arguments):
    assignment_id = str(arguments.get("assignmentId") or "").strip()
    if not assignment_id:
        raise ValueError("assignmentId is required")
    assignment = TeachingAssignments.query.filter_by(
        id=assignment_id,
        dojo_id=dojo.dojo_id,
    ).first()
    if assignment is None:
        raise ValueError("Target assignment was not found")
    return assignment


def _course_tool_members(dojo):
    rows = (
        DojoUsers.query.filter_by(dojo_id=dojo.dojo_id)
        .order_by(DojoUsers.type, DojoUsers.user_id)
        .limit(1000)
        .all()
    )
    return [
        {
            "username": row.user.name,
            "role": "teacher" if row.type == "admin" else "student",
        }
        for row in rows
        if row.user is not None
    ]


def _course_tool_snapshot(dojo, *, include_members=False):
    result = {
        "id": dojo.dojo_id,
        "referenceId": dojo.reference_id,
        "slug": dojo.id,
        "name": dojo.name or dojo.id or dojo.reference_id,
        "description": dojo.description,
        "access": "public" if dojo.type == "public" else "private",
        "official": bool(dojo.official),
        "repositoryBacked": bool(dojo.repository),
        "showScoreboard": bool(dojo.show_scoreboard),
        "url": f"/{dojo.reference_id}",
        "studioUrl": f"/teacher/courses?{urlencode({'dojo': dojo.reference_id, 'tab': 'questions'})}",
        "settingsUrl": f"/dojo/{dojo.reference_id}/admin/",
        "modules": [
            {
                "index": module.module_index,
                "id": module.id,
                "name": module.name or module.id,
                "description": module.description,
                "showChallenges": bool(module.show_challenges),
                "showScoreboard": bool(module.show_scoreboard),
                "url": f"/{dojo.reference_id}/{module.id}",
                "resources": [
                    {
                        "index": resource.resource_index,
                        "type": resource.type,
                        "name": resource.name,
                        "materialId": (resource.data or {}).get("materialId"),
                    }
                    for resource in module.resources[:200]
                ],
                "challenges": [
                    {
                        "id": challenge.id,
                        "name": challenge.name or challenge.id,
                        "required": bool(challenge.required),
                        "exerciseMode": challenge.exercise_mode,
                        "url": (f"/{dojo.reference_id}/{module.id}/{challenge.id}"),
                    }
                    for challenge in module.challenges[:200]
                    if is_supported_exercise(challenge) and (challenge.data or {}).get("publication_state") != "DRAFT"
                ],
            }
            for module in dojo.modules[:200]
        ],
    }
    if include_members:
        result["members"] = _course_tool_members(dojo)
    return result


def _course_tool_message(tool, result):
    course = result.get("course") or {}
    module = result.get("module") or {}
    challenge = result.get("challenge") or {}
    assignment = result.get("assignment") or {}
    material = result.get("material") or {}
    skill = result.get("skill") or {}
    if tool == "skill.list":
        return f"你的账号有 {len(result.get('skills') or [])} 项已启用技能。"
    if tool == "skill.read":
        return f"已读取技能“{skill.get('name')}”。"
    if tool == "skill.create":
        return f"已创建技能“{skill.get('name')}”，下次对话即可使用。"
    if tool == "skill.update":
        return f"已更新技能“{skill.get('name')}”。"
    if tool == "skill.toggle":
        return f"技能“{skill.get('name')}”已{'启用' if skill.get('enabled') else '停用'}。"
    if tool == "skill.import":
        return f"已将内置技能“{skill.get('name')}”加入你的账号。"
    if tool == "skill.delete":
        return f"已删除技能“{result.get('deleted')}”。"
    if tool == "course.list":
        courses = result.get("courses") or []
        names = "、".join(
            str(item.get("name") or item.get("slug") or "未命名课程")
            for item in courses[:8]
        )
        suffix = f"：{names}" if names else "。"
        return f"你当前可以管理 {len(courses)} 门课程{suffix}"
    if tool == "course.read":
        return (
            f"已读取课程“{course.get('name')}”："
            f"{len(course.get('modules') or [])} 个章节。"
        )
    if tool == "course.members":
        members = result.get("members") or []
        teachers = sum(1 for item in members if item.get("role") == "teacher")
        return f"课程当前有 {teachers} 名教师、{len(members) - teachers} 名学生。"
    if tool == "course.create":
        if module:
            return (
                f"已创建课程“{course.get('name')}”和内容章节“{module.get('name')}”，"
                "并将当前对话切换到该章节。"
            )
        return (
            f"已创建课程“{course.get('name')}”，并将当前对话切换到该课程。"
            "你可以继续让我创建章节、上传课件或生成题目。"
        )
    if tool == "course.update":
        return f"已更新课程“{course.get('name')}”的设置。"
    if tool == "course.sync":
        return f"已从课程仓库同步“{course.get('name')}”。"
    if tool == "course.promote":
        return f"已将“{course.get('name')}”设为推荐课程。"
    if tool == "course.delete":
        return f"已删除课程“{result.get('deletedCourseName')}”及其课程关联数据。"
    if tool == "course.member.add":
        member = result.get("member") or {}
        return f"已将 {member.get('username')} 加入课程，角色为 {member.get('role')}。"
    if tool == "course.member.remove":
        return f"已将 {result.get('removedUsername')} 从课程成员中移除。"
    if tool == "module.create":
        return f"已在课程中创建章节“{module.get('name')}”。"
    if tool == "module.update":
        return f"已更新章节“{module.get('name')}”。"
    if tool == "module.delete":
        return (
            f"已删除章节“{result.get('deletedModuleName')}”及其中 "
            f"{result.get('deletedChallengeCount', 0)} 道题目。"
        )
    if tool == "material.add_to_module":
        return (
            f"已将文件“{material.get('title') or material.get('filename')}”添加到"
            f"课程“{course.get('name')}”的章节“{module.get('name')}”资料中。"
        )
    if tool == "challenge.generate":
        count = max(1, min(5, int(result.get("challengeCount") or 1)))
        return (
            f"已在章节“{module.get('name')}”启动 {count} 道独立 CTF 实践题的生成任务。"
            "生成、构建和验证进度会显示在当前任务详情中。"
        )
    if tool == "challenge.revise":
        count = max(1, min(5, int(result.get("challengeCount") or 1)))
        return (
            f"已启动 {count} 道 CTF 实践题的统一修订。"
            "每道题都会独立重新构建并执行可用性验证。"
        )
    if tool == "challenge.publish":
        return (
            f"已发布 CTF 实践题“{challenge.get('name') or challenge.get('id')}”。"
            "题目现在可从课程题目列表打开，后台将继续执行独立解题验证。"
        )
    if tool == "challenge.delete":
        return (
            f"已永久删除题目“{challenge.get('name') or challenge.get('id')}”"
            "及其关联草稿。"
        )
    if tool == "assignment.list":
        rows = result.get("assignments") or []
        return f"当前课程共有 {len(rows)} 项作业或测验。"
    if tool == "assignment.read":
        return f"已读取“{assignment.get('title')}”的题目、发布和提交状态。"
    if tool == "assignment.submissions":
        rows = result.get("students") or []
        graded = sum(1 for row in rows if row.get("status") == "GRADED")
        return f"“{assignment.get('title')}”已有 {graded}/{len(rows)} 名学生完成批改。"
    if tool == "assignment.generate":
        count = int(result.get("questionCount") or 0)
        return (
            f"已生成包含 {count} 道独立题目的作业草稿“{assignment.get('title')}”，"
            "题量已核对，请预览后再发布给学生。"
        )
    if tool == "assignment.publish":
        return f"已发布“{assignment.get('title')}”，学生现在可以在任务中心作答。"
    if tool == "assignment.close":
        return (
            f"已关闭“{assignment.get('title')}”，学生仍可查看历史结果但不能继续提交。"
        )
    if tool == "assignment.update":
        return f"已更新作业“{assignment.get('title')}”的内容与发布设置。"
    if tool == "assignment.delete":
        return f"已删除作业“{result.get('deletedAssignmentTitle')}”。"
    if tool == "assignment.grade.override":
        return f"已由教师复核并更新“{assignment.get('title')}”的一份提交成绩。"
    return "操作成功。"


def _course_tool_destination_label(tool):
    if tool.startswith("skill."):
        return "返回 AI 共创"
    if tool == "material.add_to_module":
        return "打开章节资料"
    if tool.startswith("assignment."):
        return "打开作业与批改"
    if tool in {"course.list", "course.delete"}:
        return "打开课程管理"
    if tool == "course.create":
        return "管理新课程"
    if tool in {"course.members", "course.member.add", "course.member.remove"}:
        return "管理课程成员"
    if tool.startswith("module.") or tool.startswith("challenge."):
        return "打开题目管理"
    if tool in {"course.read"}:
        return "打开课程总览"
    return "打开课程管理"


def _record_failed_course_tool(
    *, user, thread, tool, risk, arguments, idempotency_key, error
):
    if thread is None or not idempotency_key or tool not in COURSE_TOOL_NAMES:
        return
    try:
        action = TeachingAgentActions.query.filter_by(
            idempotency_key=idempotency_key,
            actor_id=user.id,
        ).first()
        if action is None:
            action = TeachingAgentActions(
                thread_id=thread.id,
                actor_id=user.id,
                action_type=f"agent-{tool}"[:80],
                risk_level=risk,
                target_type=(
                    "course"
                    if tool.startswith("course.")
                    else "module"
                    if tool.startswith("module.")
                    else "challenge"
                    if tool.startswith("challenge.")
                    else "material"
                    if tool.startswith("material.")
                    else "assignment"
                ),
                target_id=None,
                status="FAILED",
                idempotency_key=idempotency_key,
                request_json={
                    "dojoId": thread.dojo_id,
                    "tool": tool,
                    "arguments": arguments,
                },
                result={},
            )
            db.session.add(action)
        action.status = "FAILED"
        action.error = redact_text(error, limit=4000)
        action.completed = datetime.datetime.utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception("Unable to persist failed course tool audit")


@teaching_namespace.route("/agent-tools/execute")
class GlobalAgentToolExecution(Resource):
    @authed_only
    def post(self):
        return execute_teacher_tool(_current_user(), _body(), request.headers.get("Idempotency-Key"))


def _skill_tool_argument_schema(tool, raw_arguments):
    schema = AGENT_TOOL_SCHEMAS.get(tool)
    if tool not in SKILL_TOOL_NAMES or schema is None:
        raise ValueError("Unsupported skill tool")
    risk, allowed_keys = schema
    raw_arguments = raw_arguments if isinstance(raw_arguments, dict) else {}
    arguments = {
        key: scrub_payload(raw_arguments[key], key)
        for key in allowed_keys
        if key in raw_arguments
    }
    if _json_size(arguments) > MAX_AGENT_CONTEXT_BYTES:
        raise ValueError("Skill tool arguments exceed 64 KiB")
    if tool != "skill.list":
        arguments = _skill_tool_arguments(arguments, require_name=True)
    return risk, arguments


def _skill_tool_arguments(arguments, *, require_name=False):
    arguments = arguments if isinstance(arguments, dict) else {}
    payload = {}
    markdown = str(arguments.get("skillMarkdown") or "").strip()
    if markdown:
        name, description, instructions = parse_skill_text(markdown)
        model_invocable, user_invocable = skill_invocation_from_markdown(markdown)
        payload.update({
            "name": name,
            "description": description,
            "instructions": instructions,
            "model_invocable": model_invocable,
            "user_invocable": user_invocable,
        })
    if arguments.get("name"):
        payload["name"] = arguments.get("name")
    for key in ("description", "instructions", "references", "enabled"):
        if arguments.get(key) is not None:
            payload[key] = arguments.get(key)
    for public_key, internal_key in (
        ("modelInvocable", "model_invocable"),
        ("userInvocable", "user_invocable"),
    ):
        if internal_key in arguments:
            payload[internal_key] = arguments[internal_key]
        if public_key in arguments:
            payload[internal_key] = arguments[public_key]
    if require_name and not payload.get("name"):
        raise ValueError("技能需要 name（或完整 SKILL.md 正文）")
    return payload


def teacher_tool_receipt(action, thread, *, deduplicated=False, accepted=False):
    view = _action_view(action)
    execution = view.get('execution') or {}
    data = {'action': view, 'result': view.get('result') or {},
            'thread': _thread_view(thread, include_messages=True), 'deduplicated': deduplicated}
    if execution.get('jobId'):
        job = TeachingJobs.query.filter_by(id=execution['jobId'], owner_id=action.actor_id).first()
        if job:
            data['job'] = job_view(job)
    receipt = execution.get('result') or {}
    data['message'] = receipt.get('message') or ('操作已提交，正在后台执行。' if view['status'] == 'EXECUTING'
                                               else _course_tool_message((action.request_json or {}).get('tool'), data['result']))
    return _ok(data, 202 if accepted or view['status'] == 'EXECUTING' else 200)


@teaching_namespace.route('/agent-tools/actions/<string:action_id>')
class TeacherToolCommand(Resource):
    @authed_only
    def get(self, action_id):
        user = _current_user()
        try:
            _require_teacher(user)
            action = TeachingAgentActions.query.filter_by(id=action_id, actor_id=user.id).first()
            if action is None or not (action.request_json or {}).get('tool'):
                raise ScopeError('Operation not found')
            thread = _thread_for_owner(action.thread_id, user)
            return teacher_tool_receipt(action, thread)
        except ScopeError as exc:
            return _error(exc, 404, code='NOT_FOUND')


def execute_teacher_tool(user, body, request_key=None):
    tool = str(body.get("tool") or "")
    thread = None
    risk = "R0"
    arguments = {}
    idempotency_key = None
    selected_generation = None
    confirmed_generation_plan = None
    approval_reference = None
    if tool in COURSE_NAVIGATION_TOOLS:
        return _error("Navigation tools must be opened from the conversation card")
    try:
        _require_teacher(user)
        thread = _thread_for_owner(str(body.get("threadId") or ""), user)
        raw_arguments = body.get("arguments")
        proposal_source_refs = []
        if tool == "assignment.generate" and body.get("sourceJobId"):
            source_job = TeachingJobs.query.filter_by(id=str(body["sourceJobId"]), owner_id=user.id, thread_id=thread.id, kind="agent.chat", status="SUCCEEDED").first()
            if source_job is None:
                raise ScopeError("创作来源任务不存在或尚未完成。")
            proposal_source_refs = (source_job.payload or {}).get("sourceRefs") or []
        if tool == "challenge.generate":
            source_job_id = str(body.get("sourceJobId") or "").strip()
            if source_job_id:
                source_job = TeachingJobs.query.filter_by(
                    id=source_job_id,
                    owner_id=user.id,
                    thread_id=thread.id,
                    kind="agent.chat",
                    status="SUCCEEDED",
                ).first()
                if source_job is None:
                    raise ValueError("出题请求的来源任务不存在或尚未完成。")
                raw_source_refs = (source_job.payload or {}).get("sourceRefs")
                if isinstance(raw_source_refs, list):
                    proposal_source_refs = scrub_payload(raw_source_refs)
            raw_selection = body.get("generationSelection")
            if not isinstance(raw_selection, dict):
                raise ValueError(
                    "请先在智能体给出的三套 CTF 方案中选择一套，再开始正式生成。"
                )
            if isinstance(raw_selection, dict):
                selected_generation = _generation_option_context(
                    user,
                    thread,
                    raw_selection.get("sourceMessageId"),
                    raw_selection.get("optionId"),
                    require_selected=True,
                    require_current=True,
                    lock=True,
                )
                trusted_proposal = _generation_option_proposal(
                    user,
                    thread,
                    selected_generation,
                )
                if trusted_proposal["tool"] != tool:
                    raise ValueError("所选方案不是 CTF 实践题生成方案。")
                raw_arguments = trusted_proposal["arguments"]
                proposal_source_refs = selected_generation['bundle']['sourceRefs']
            raw_arguments, confirmed_generation_plan = (
                _confirmed_challenge_generation_plan(
                    raw_arguments,
                    body.get("generationPlan"),
                )
            )
        if tool in SKILL_TOOL_NAMES:
            risk, arguments = _skill_tool_argument_schema(tool, raw_arguments)
        else:
            risk, arguments = _course_tool_arguments(tool, raw_arguments)
        if risk == "R3" and body.get("confirmed") is not True:
            return _error(
                "Explicit confirmation is required for this course change",
                409,
                code="CONFIRMATION_REQUIRED",
            )

        idempotency_key = _supplied_idempotency(user.id, "agent-tool", request_key)
        request_fingerprint = _agent_tool_request_fingerprint(
            thread.id, tool, arguments, confirmed_generation_plan, body,
        )
        if selected_generation and (selected_generation['selection'] or {}).get('commandActionId'):
            original = TeachingAgentActions.query.filter_by(id=selected_generation['selection']['commandActionId'], actor_id=user.id, thread_id=thread.id).first()
            if original is None or (original.request_json or {}).get('requestFingerprint') != request_fingerprint:
                raise GenerationOptionConflict('这个方案已经接收另一份生成计划，请查看原任务或重新提出要求。')
            response = teacher_tool_receipt(original, thread, deduplicated=True)
            db.session.rollback()
            return response
        if not _lock_agent_tool_request(idempotency_key):
            db.session.rollback()
            return _error(
                "同一操作仍在执行，请稍后用原编号重试。",
                409,
                code="OPERATION_IN_PROGRESS",
            )
        existing = TeachingAgentActions.query.filter_by(
            idempotency_key=idempotency_key,
            actor_id=user.id,
        ).first()
        if existing is not None:
            if not _same_agent_tool_request(
                existing, thread.id, tool, arguments,
                confirmed_generation_plan, request_fingerprint,
            ):
                db.session.rollback()
                return _error(
                    "这条操作编号已用于不同的请求，请使用新的编号重试。",
                    409,
                    code="IDEMPOTENCY_CONFLICT",
                )
            if action_execution(existing):
                response = teacher_tool_receipt(existing, thread, deduplicated=True)
                db.session.rollback()
                return response
            if existing.status not in {
                "APPROVED",
                "COMPLETED",
                "PENDING",
                "SUCCEEDED",
            }:
                db.session.rollback()
                return _error(
                    existing.error or "上一次操作未完成，请修正后重试。",
                    409,
                    code="PREVIOUS_ATTEMPT_FAILED",
                )
            response = _ok(
                {
                    "action": _action_view(existing),
                    "result": existing.result or {},
                    "thread": _thread_view(thread, include_messages=True),
                    "deduplicated": True,
                    "message": _course_tool_message(
                        tool,
                        existing.result or {},
                    ),
                },
            )
            db.session.rollback()
            return response

        operation = proposal_operation(request_key)
        if operation is not None:
            thread = TeachingAgentThreads.query.filter_by(
                id=thread.id, user_id=user.id,
            ).with_for_update().populate_existing().one()
            if thread.status != 'ACTIVE':
                raise ApprovalJournalError('请先恢复这个对话。', 'THREAD_ARCHIVED')
            message_id, proposal_index = operation
            source = TeachingAgentMessages.query.filter_by(
                id=message_id, thread_id=thread.id, user_id=user.id, role='assistant',
            ).with_for_update().populate_existing().first()
            from ....agent_runtime.tool_plan import message_metadata
            metadata = message_metadata(source) if source else {}
            raw_proposals = metadata.get('toolProposals')
            proposals = raw_proposals if isinstance(raw_proposals, list) else []
            if metadata.get('pending') is not False or proposal_index >= len(proposals):
                raise ApprovalJournalError('操作提议不存在或尚未完成。', 'PROPOSAL_NOT_READY')
            proposal = proposals[proposal_index]
            if not isinstance(proposal, dict) or proposal.get('tool') != tool:
                raise ApprovalJournalError('执行操作与提议不一致。', 'APPROVAL_REQUEST_CHANGED')
            normalize = _skill_tool_argument_schema if tool in SKILL_TOOL_NAMES else _course_tool_arguments
            _, proposed_arguments = normalize(tool, proposal.get('arguments'))
            if proposed_arguments != arguments:
                raise ApprovalJournalError('执行参数与批准请求不一致。', 'APPROVAL_REQUEST_CHANGED')
            if proposal.get('requiresConfirmation') is True:
                approval_reference = require_approved(
                    proposal_request(thread.id, message_id, proposal_index, proposal),
                    body.get('approvalRequest'),
                )

        dojo = None
        if tool not in {"course.list", "course.create"} | SKILL_TOOL_NAMES:
            placement_reference = (
                str(arguments.get("referenceId") or "").strip()
                if tool == "material.add_to_module"
                else ""
            )
            if placement_reference:
                # File placement is intentionally atomic: an unscoped global
                # conversation may name any course the teacher can manage, and
                # this operation both places the original file and moves the
                # conversation into that trusted course/module scope.
                dojo = dojo_for_user(user, placement_reference, teacher=True)
                arguments["referenceId"] = dojo.reference_id
            else:
                if thread.dojo_id is None:
                    raise ValueError("Please select a target course first")
                dojo = dojo_for_user(user, thread.dojo_id, teacher=True)

        action = TeachingAgentActions(
            thread_id=thread.id,
            actor_id=user.id,
            action_type=f"agent-{tool}"[:80],
            risk_level=risk,
            target_type=(
                "course"
                if tool.startswith("course.")
                else "module"
                if tool.startswith("module.")
                else "challenge"
                if tool.startswith("challenge.")
                else "material"
                if tool.startswith("material.")
                else "skill"
                if tool.startswith("skill.")
                else "assignment"
            ),
            target_id=(dojo.reference_id if dojo is not None else None),
            status="RUNNING",
            idempotency_key=idempotency_key,
            request_json={
                "dojoId": dojo.dojo_id if dojo is not None else None,
                "tool": tool,
                "arguments": arguments,
                "requestFingerprint": request_fingerprint,
                **(
                    {"generationPlan": confirmed_generation_plan}
                    if confirmed_generation_plan is not None
                    else {}
                ),
            },
            result={},
        )
        db.session.add(action)
        db.session.flush()
        job = admit_teacher_tool(action, user, {
            'kind': 'teacher-tool', 'tool': tool, 'arguments': arguments, 'risk': risk,
            'request': action.request_json, 'approvalRequest': approval_reference,
            'scope': {'dojoId': dojo.dojo_id if dojo else None,
                      'threadDojoId': thread.dojo_id, 'moduleIndex': thread.module_index},
            'sourceRefs': proposal_source_refs,
            'generationPlan': confirmed_generation_plan,
            'generationSelection': ({'sourceMessageId': selected_generation['sourceMessage'].id,
                                     'optionId': body['generationSelection']['optionId']}
                                    if selected_generation else None),
        })
        if selected_generation:
            from ....agent_runtime.generation_events import record_generation
            admitted = {**selected_generation['selection'], 'commandActionId': action.id, 'commandJobId': job.id}
            record_generation(selected_generation, 'admitted', admitted)
        action.status = 'EXECUTING'
        db.session.commit()
        try:
            publish_pending_outbox(job_id=job.id)
        except Exception:
            logger.exception('Durable tool delivery will be retried from its saved outbox')
        return teacher_tool_receipt(action, thread, deduplicated=False, accepted=True)
    except ApprovalJournalError as exc:
        db.session.rollback()
        return _error(exc, exc.status, code=exc.code)
    except (ScopeError, PermissionError) as exc:
        db.session.rollback()
        _record_failed_course_tool(
            user=user,
            thread=thread,
            tool=tool,
            risk=risk,
            arguments=arguments,
            idempotency_key=idempotency_key,
            error=exc,
        )
        return _error(exc, 403, code="FORBIDDEN")
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        _record_failed_course_tool(
            user=user,
            thread=thread,
            tool=tool,
            risk=risk,
            arguments=arguments,
            idempotency_key=idempotency_key,
            error=exc,
        )
        return _error(exc, 409, code="INVALID_REQUEST")
    except Exception as exc:
        db.session.rollback()
        _record_failed_course_tool(
            user=user,
            thread=thread,
            tool=tool,
            risk=risk,
            arguments=arguments,
            idempotency_key=idempotency_key,
            error=exc,
        )
        logger.exception("Global Agent course tool failed: %s", tool)
        return _error(
            "Course operation failed without changing the requested course",
            500,
            code="COURSE_TOOL_FAILED",
        )
