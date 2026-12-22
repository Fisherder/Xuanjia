"""Generation option selection and refinement routes."""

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
    GenerationOptionConflict,
    MAX_AGENT_LOOP_STEPS,
    MAX_MESSAGE_CHARS,
    _body,
    _error,
    _ok,
    _timestamp,
    teaching_namespace,
)
from .helpers_attachments import (
    _agent_request_context,
    _mark_thread_attachments_referenced,
    _material_dependency_ids,
    _message_attachment_views,
)
from .helpers_core import (
    _current_user,
    _require_teacher,
    _unique_idempotency,
)
from .helpers_context import (
    _thread_for_owner,
    _thread_view,
)
from .helpers_dashboard import (
    _teacher_agent_context,
)

def _serialize_teacher_agent_history(messages, bundles, current_message_id=None, limit=48000):
    conversation = []
    sources = []
    option_sources = {}
    for bundle in bundles:
        for option in bundle["options"]:
            selection = bundle.get("selection") or {}
            source = {
                "ref": f'option:{bundle["sourceMessageId"]}:{option["id"]}',
                "kind": "generation-option",
                "authorship": "model",
                "sourceMessageId": bundle["sourceMessageId"],
                "sourceJobId": bundle["sourceJobId"],
                "optionId": option["id"],
                "title": option["title"],
                "content": option["rewrittenPrompt"],
                "originalRequest": bundle["originalRequest"],
                "selected": selection.get("optionId") == option["id"],
                "intentDecision": bundle.get("intentDecision"),
                "selectionMessageId": selection.get("selectionMessageId")
                if selection.get("optionId") == option["id"] else None,
            }
            option_sources[(str(bundle["sourceMessageId"]), option["id"])] = source
            sources.append(source)
    remaining = limit
    for message in sorted(messages, key=lambda item: item["id"], reverse=True):
        if message["id"] == current_message_id:
            continue
        metadata = message.get("metadata") or {}
        role = message["role"]
        origin = "teacher-authored" if role == "user" else "model-authored"
        text = str(message.get("content") or "")
        source_ref = f'message:{message["id"]}'
        selection_event = role == "user" and metadata.get("client") == "generation-option-selection"
        if selection_event:
            source = option_sources.get((str(metadata.get("sourceMessageId")), str(metadata.get("optionId"))))
            verified = source is not None and source["selectionMessageId"] == message["id"]
            role = "assistant"
            origin = "model-draft-selection" if verified else "unverified-selection-event"
            source_ref = source["ref"] if verified else None
            text = "教师当时选择了模型方案；方案正文不是教师原创要求。" if verified else "旧方案选择的来源无法验证，不能作为新需求。"
        if len(text) > remaining:
            continue
        remaining -= len(text)
        conversation.append({
            "id": message["id"], "role": role, "origin": origin,
            "sourceRef": source_ref, "content": text,
            **({"selectionEvent": {"authorship": "teacher", "sourceRef": source_ref}}
               if origin == "model-draft-selection" else {}),
        })
        if not selection_event:
            sources.append({
                "ref": source_ref,
                "kind": "teacher-message" if role == "user" else "assistant-message",
                "authorship": "teacher" if role == "user" else "model",
                "messageId": message["id"],
                "content": text,
                **({"intentDecision": metadata["intentDecision"]}
                   if role == "assistant" and isinstance(metadata.get("intentDecision"), dict) else {}),
            })
    conversation.reverse()
    return {
        "conversation": conversation,
        "requestProvenance": {
            "version": "teacher-request-v1",
            "currentMessageId": current_message_id,
            "sources": sources,
        },
    }


def _teacher_agent_history_context(user, thread, recent_messages, current_message_id=None):
    from ....agent_runtime.tool_plan import message_metadata
    messages = [{
        "id": message.id, "role": message.role, "content": message.content,
        "metadata": message_metadata(message, thread_id=thread.id),
    } for message in recent_messages]
    bundles = []
    for message in messages:
        metadata = message["metadata"]
        options = metadata.get("generationOptions")
        if message["role"] != "assistant" or not isinstance(options, dict):
            continue
        options = options.get("options")
        if not isinstance(options, list) or not options or not isinstance(options[0], dict):
            continue
        try:
            verified = _generation_option_context(user, thread, message["id"], options[0].get("id"))
        except ValueError:
            continue
        bundles.append({
            "sourceMessageId": message["id"],
            "sourceJobId": verified["sourceJob"].id,
            "originalRequest": str(verified['sourcePayload'].get("prompt") or ""),
            "options": verified["bundle"]["options"],
            "selection": verified["selection"],
            "intentDecision": metadata.get("intentDecision"),
        })
    from ....agent_runtime.workbench import attach_generated_file_sources
    return attach_generated_file_sources(
        _serialize_teacher_agent_history(messages, bundles, current_message_id),
        messages, user.id, thread.id,
    )


def _generation_option_context(
    user,
    thread,
    source_message_id,
    option_id,
    *,
    require_selected=False,
    require_current=False,
    lock=False,
):
    from ....agent_runtime.tool_plan import freeze_plan, message_metadata, source_plan
    try:
        source_message_id = int(source_message_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("请选择当前对话中有效的生成方案。") from exc
    normalized_option_id = str(option_id or "").strip()
    source_query = TeachingAgentMessages.query.filter_by(
        id=source_message_id,
        thread_id=thread.id,
        user_id=user.id,
        role="assistant",
    )
    if lock:
        TeachingAgentThreads.query.filter_by(id=thread.id, user_id=user.id).with_for_update().populate_existing().one()
        source_query = source_query.populate_existing().with_for_update()
    source_message = source_query.first()
    if source_message is None:
        raise ValueError("没有找到这组生成方案，请刷新对话后重试。")
    plan = source_plan(source_message)
    metadata = message_metadata(source_message, plan)
    if require_current and metadata.get("generationRefinement"):
        raise GenerationOptionConflict("这一轮方案已提交修改，请等待并选择后续的新方案。")
    if metadata.get("pending") is not False:
        raise ValueError("生成方案仍在准备中，请稍后再选择。")
    source_job = TeachingJobs.query.filter_by(
        id=str(metadata.get("jobId") or ""),
        owner_id=user.id,
        thread_id=thread.id,
        kind="agent.chat",
        status="SUCCEEDED",
    ).first()
    if source_job is None:
        raise ValueError("生成方案的来源任务尚未完成。")
    bundle = metadata.get('generationOptions') if plan else validated_generation_options(
        source_job, {"generationOptions": metadata.get("generationOptions")},
    )
    if bundle is None:
        raise ValueError("这组生成方案未通过完整性校验，请重新提出生成要求。")
    if lock and plan is None:
        plan = freeze_plan(source_message, source_job=source_job, generation_options=bundle)
        metadata = message_metadata(source_message, plan)
    scope = metadata.get('generationScope')
    if require_current and scope and (scope['dojoId'] != thread.dojo_id or scope['moduleIndex'] != thread.module_index):
        raise GenerationOptionConflict('这组方案的目标课程或章节已变化，请回到原范围或重新提出要求。')
    option = next(
        (item for item in bundle["options"] if item["id"] == normalized_option_id),
        None,
    )
    if option is None:
        raise ValueError("所选生成方案不存在。")

    selection = metadata.get("generationSelection")
    selection = selection if isinstance(selection, dict) else None
    if require_selected and (
        selection is None
        or str(selection.get("optionId") or "") != option["id"]
        or str(selection.get("status") or "").upper() not in {"SELECTED", "STARTED"}
    ):
        raise ValueError("请先在三套候选方案中选择一套，再开始正式生成。")
    return {
        "sourceMessage": source_message,
        "sourceJob": source_job,
        "bundle": bundle,
        "option": option,
        "selection": selection,
        'metadata': metadata,
        'plan': plan,
        'sourcePayload': metadata.get('generationRequest') or source_job.payload or {},
    }


def _generation_option_proposal(user, thread, context):
    bundle = context["bundle"]
    option = context["option"]
    target_tool = bundle["targetTool"]
    if thread.dojo_id is None and target_tool != "candidate.generate":
        raise ValueError("实践题需要目标课程；课件与演示可保存到生成项目合集。")

    if target_tool == "candidate.generate":
        arguments = {
            "prompt": option["rewrittenPrompt"],
            "artifactType": bundle["artifactType"],
            "candidateCount": 1,
            "sourceRefs": bundle["sourceRefs"],
        }
    else:
        dojo = dojo_for_user(user, thread.dojo_id, teacher=True)
        base_arguments = bundle.get("baseArguments") or {}
        module = _course_tool_module(
            dojo,
            base_arguments,
            fallback_index=thread.module_index,
        )
        arguments = {
            "brief": option["rewrittenPrompt"],
            "moduleIndex": module.module_index,
        }
        if base_arguments.get("challengeCount") is not None:
            arguments["challengeCount"] = base_arguments["challengeCount"]
        if base_arguments.get("difficulty"):
            arguments["difficulty"] = base_arguments["difficulty"]
        if isinstance(base_arguments.get("constraints"), dict):
            arguments["constraints"] = base_arguments["constraints"]

    risk = AGENT_TOOL_SCHEMAS.get(target_tool, ("R1", set()))[0]
    return {
        "tool": target_tool,
        "riskLevel": risk,
        "arguments": arguments,
        "reason": (f"教师已选择“{option['title']}”，按该方案的完整提示词正式生成。"),
        "requiresConfirmation": risk == "R3",
    }


def _confirmed_challenge_generation_plan(arguments, raw_plan):
    requested_count = int(arguments.get("challengeCount") or 1)
    constraints = dict(arguments.get("constraints") or {})
    existing_topics = constraints.get("batchTopics")
    fallback_topics = (
        [str(item or "").strip() for item in existing_topics]
        if isinstance(existing_topics, list)
        else []
    )
    supplied_plan = raw_plan is not None
    if raw_plan is None:
        items = [
            {
                "itemIndex": index,
                "title": (
                    fallback_topics[index - 1]
                    if len(fallback_topics) == requested_count
                    else f"独立 CTF 题目 {index}"
                ),
                "difficulty": str(arguments.get("difficulty") or "按要求递进")[:80],
            }
            for index in range(1, requested_count + 1)
        ]
    else:
        if not isinstance(raw_plan, dict):
            raise ValueError("生成确认计划必须是一个对象。")
        try:
            confirmed_count = int(raw_plan.get("requestedCount"))
        except (TypeError, ValueError) as exc:
            raise ValueError("生成确认计划缺少有效题目数量。") from exc
        if confirmed_count != requested_count:
            raise ValueError("确认计划中的题目数量与原始任务契约不一致。")
        raw_items = raw_plan.get("items")
        if not isinstance(raw_items, list) or len(raw_items) != requested_count:
            raise ValueError(f"确认计划必须包含恰好 {requested_count} 个独立题目规格。")
        items = []
        for index, raw_item in enumerate(raw_items, start=1):
            if not isinstance(raw_item, dict):
                raise ValueError("每个题目计划都必须包含标题和难度。")
            title = str(raw_item.get("title") or "").strip()
            if not 2 <= len(title) <= 80:
                raise ValueError("每个拟生成题目的标题需包含 2 到 80 个字符。")
            difficulty = str(raw_item.get("difficulty") or "按要求递进").strip()[:80]
            items.append(
                {
                    "itemIndex": index,
                    "title": title,
                    "difficulty": difficulty or "按要求递进",
                }
            )
    titles = [item["title"] for item in items]
    if len(set(titles)) != requested_count:
        raise ValueError("独立题目的拟定标题不能重复。")
    if supplied_plan:
        constraints["batchTopics"] = titles
        constraints["difficultyByItem"] = [item["difficulty"] for item in items]
    return (
        {**arguments, **({"constraints": constraints} if supplied_plan else {})},
        {
            "requestedCount": requested_count,
            "independence": "independent_challenges",
            "exerciseMode": "CTF",
            "publishMode": "draft",
            "items": items,
        },
    )


def select_teacher_generation(user, thread_id, message_id, option_id):
    try:
        _require_teacher(user)
        thread = _thread_for_owner(thread_id, user)
        if thread.status != "ACTIVE":
            return _error(
                "请先恢复这个对话，再选择生成方案。",
                409,
                code="THREAD_ARCHIVED",
            )
        context = _generation_option_context(
            user,
            thread,
            message_id,
            option_id,
            require_current=True,
            lock=True,
        )
        source_message = context["sourceMessage"]
        option = context["option"]
        metadata = dict(context['metadata'])
        existing = metadata.get("generationSelection")
        existing = existing if isinstance(existing, dict) else None
        if existing is not None:
            if str(existing.get("optionId") or "") != option["id"]:
                raise GenerationOptionConflict(
                    "已经选择了另一套方案；如需更换，请重新提出生成要求。"
                )
            proposal = _generation_option_proposal(user, thread, context)
            return _ok(
                {
                    "thread": _thread_view(thread, include_messages=True),
                    "proposal": proposal,
                    "selection": existing,
                    "sourceJobId": context["sourceJob"].id,
                    "deduplicated": True,
                }
            )

        proposal = _generation_option_proposal(user, thread, context)
        selection_message = TeachingAgentMessages(
            thread_id=thread.id,
            user_id=user.id,
            role="user",
            content=(
                f"按“{option['title']}”正式生成：\n\n{option['rewrittenPrompt']}"
            )[:MAX_MESSAGE_CHARS],
            metadata_json={
                "client": "generation-option-selection",
                "sourceMessageId": source_message.id,
                "optionId": option["id"],
            },
        )
        db.session.add(selection_message)
        db.session.flush()
        selection = {
            "optionId": option["id"],
            "title": option["title"],
            "targetTool": context["bundle"]["targetTool"],
            "status": "SELECTED",
            "selectionMessageId": selection_message.id,
            "selectedAt": _timestamp(datetime.datetime.utcnow()),
        }
        metadata["generationSelection"] = selection
        from ....agent_runtime.generation_events import record_generation
        record_generation(context, 'selected', selection)
        source_message.metadata_json = metadata
        thread.updated = datetime.datetime.utcnow()
        db.session.commit()
        return _ok(
            {
                "thread": _thread_view(thread, include_messages=True),
                "proposal": proposal,
                "selection": selection,
                "sourceJobId": context["sourceJob"].id,
                "deduplicated": False,
            }
        )
    except ScopeError as exc:
        db.session.rollback()
        return _error(exc, 404, code="NOT_FOUND")
    except GenerationOptionConflict as exc:
        db.session.rollback()
        return _error(exc, 409, code="GENERATION_OPTION_ALREADY_SELECTED")
    except ValueError as exc:
        db.session.rollback()
        return _error(exc, 400, code="INVALID_GENERATION_OPTION")


@teaching_namespace.route(
    "/threads/<string:thread_id>/messages/<int:message_id>/generation-options/"
    "<string:option_id>/select"
)
class TeachingGenerationOptionSelection(Resource):
    @authed_only
    def post(self, thread_id, message_id, option_id):
        return select_teacher_generation(_current_user(), thread_id, message_id, option_id)


@teaching_namespace.route(
    "/threads/<string:thread_id>/messages/<int:message_id>/generation-options/refine"
)
class TeachingGenerationOptionsRefinement(Resource):
    @authed_only
    def post(self, thread_id, message_id):
        user = _current_user()
        try:
            _require_teacher(user)
            thread = _thread_for_owner(thread_id, user)
            if thread.status != "ACTIVE":
                return _error("请先恢复这个对话，再修改方案。", 409, code="THREAD_ARCHIVED")
            body = _body()
            context = _generation_option_context(user, thread, message_id, "option-1", lock=True)
            source = context["sourceMessage"]
            metadata = dict(context['metadata'])
            request_key = _unique_idempotency(user.id, "generation-refinement")
            existing = TeachingJobs.query.filter_by(idempotency_key=request_key, owner_id=user.id).first()
            if existing is not None:
                recorded = metadata.get('generationRefinement') or {}
                saved = recorded.get('request') or (existing.payload or {}).get("generationRefinement") or {}
                if (existing.kind != "agent.chat" or existing.thread_id != thread.id
                        or (recorded.get('jobId') and recorded['jobId'] != existing.id)
                        or saved.get("sourceMessageId") != source.id
                        or str(body.get("content") or "").replace("\x00", "").strip() != saved.get("feedback", [None])[-1]):
                    raise GenerationOptionConflict("同一发送请求的来源或修改内容不一致，请刷新后重试。")
                return _ok({"thread": _thread_view(thread, include_messages=True),
                            "job": job_view(existing), "deduplicated": True}, 202)
            previous = metadata.get("generationRefinement") or {}
            if previous:
                raise GenerationOptionConflict("这一轮已提交修改，请使用后续的新方案；失败任务可以重试。")
            if context["selection"]:
                raise GenerationOptionConflict("这一轮已经选定，请在生成结果上继续修改，或新建对话。")
            source_payload = context['sourcePayload']
            refinement = generation_refinement_request(source_payload, source.id, context["bundle"], body.get("content"))
            constraints, incoming_refs = _agent_request_context(body, user, thread)
            constraints = {**scrub_payload(source_payload.get("constraints") or {}), **constraints}
            source_refs = list(context["bundle"]["sourceRefs"])
            for ref in incoming_refs:
                if ref not in source_refs:
                    source_refs.append(ref)
            user_message = TeachingAgentMessages(
                thread_id=thread.id, user_id=user.id, role="user",
                content=refinement["feedback"][-1],
                metadata_json={"client": "generation-options-refinement", "sourceMessageId": source.id,
                               "generationRound": refinement["round"]},
            )
            db.session.add(user_message)
            db.session.flush()
            attachments = _message_attachment_views(user, source_refs)
            if attachments:
                user_message.metadata_json = {**user_message.metadata_json, "attachments": attachments}
                _mark_thread_attachments_referenced(thread, [item["id"] for item in attachments], user_message.id)
            payload = {
                "prompt": generation_refinement_prompt(refinement),
                "phase": thread.phase, "constraints": constraints, "sourceRefs": source_refs,
                "allowDegraded": False, "generationRefinement": refinement,
                "context": {
                    "thread": scrub_payload(thread.context or {}),
                    "platformFacts": _teacher_agent_context(user, thread),
                    "conversation": [],
                    "requestProvenance": {"version": "teacher-request-v1", "currentMessageId": user_message.id, "sources": []},
                    "agentLoop": {"depth": 0, "maxDepth": MAX_AGENT_LOOP_STEPS, "trace": []},
                },
            }
            dependencies = _material_dependency_ids(user.id, source_refs)
            if dependencies:
                payload["dependsOnJobIds"] = dependencies
            job, _ = enqueue_job(owner_id=user.id, kind="agent.chat", idempotency_key=request_key,
                                 payload=payload, dojo_id=thread.dojo_id, module_index=thread.module_index,
                                 thread_id=thread.id, priority=80, publish=False, commit=False)
            assistant = TeachingAgentMessages(
                thread_id=thread.id, user_id=user.id, role="assistant",
                content=f"正在结合原始要求和 {len(refinement['feedback'])} 次修改，准备第 {refinement['round']} 轮的三个新方案；不会开始正式生成…",
                metadata_json={"pending": True, "presentation": "activity", "jobId": job.id,
                               "jobKind": job.kind, "jobStatus": job.status, "agentRootJobId": job.id,
                               "generationRound": refinement["round"], "refinementSourceMessageId": source.id},
            )
            db.session.add(assistant)
            metadata["generationRefinement"] = {"status": "SUPERSEDED", "jobId": job.id,
                                                "feedbackMessageId": user_message.id, "nextRound": refinement["round"],
                                                'request': refinement, 'requestKey': request_key}
            from ....agent_runtime.generation_events import record_generation
            record_generation(context, 'refined', metadata['generationRefinement'])
            source.metadata_json = metadata
            thread.updated = datetime.datetime.utcnow()
            db.session.commit()
            publish_pending_outbox(job_id=job.id)
            return _ok({"thread": _thread_view(thread, include_messages=True), "job": job_view(job),
                        "deduplicated": False}, 202)
        except IntegrityError:
            db.session.rollback()
            return _error("并发提交已被拦截，请刷新对话查看任务，避免重复发送。", 409, code="GENERATION_OPTION_CONFLICT")
        except (ScopeError, ValueError) as exc:
            db.session.rollback()
            conflict = isinstance(exc, GenerationOptionConflict)
            return _error(exc, 404 if isinstance(exc, ScopeError) else 409 if conflict else 400,
                          code="NOT_FOUND" if isinstance(exc, ScopeError) else "GENERATION_OPTION_CONFLICT" if conflict else "INVALID_REQUEST")


def _course_tool_module(
    dojo,
    arguments,
    *,
    required=True,
    fallback_index=None,
    lock=False,
):
    raw_index = arguments.get("moduleIndex")
    if raw_index is None:
        raw_index = fallback_index
    module = None
    if raw_index is not None:
        try:
            module_index = int(raw_index)
        except (TypeError, ValueError) as exc:
            raise ValueError("章节序号无效，请重新指定目标章节。") from exc
        query = DojoModules.query.filter_by(
            dojo_id=dojo.dojo_id,
            module_index=module_index,
        )
        if lock:
            query = query.with_for_update()
        module = query.first()
    if module is None and required:
        raise ValueError("没有找到指定章节，请确认课程中存在该章节。")
    return module
