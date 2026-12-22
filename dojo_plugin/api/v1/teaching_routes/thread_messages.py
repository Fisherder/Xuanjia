"""Teacher thread messaging and generation start handlers."""

import datetime
import hashlib
import re

from flask import request
from flask_restx import Resource
from CTFd.models import db
from CTFd.utils.decorators import authed_only

from .... import config
from ....agent_runtime.conversation import (
    HARNESS_VERSION,
    ConversationConflict,
    prepare_turn_submission,
    submission_fingerprint,
)
from ....agent_runtime.session_events import (
    replay_session_messages,
    session_history_replayable,
)
from ....coursework_observation import assignment_agent_observation
from ....models import (
    TeachingAgentActions,
    TeachingAgentMessages,
    TeachingAgentThreads,
    TeachingJobs,
    TeachingMaterials,
)
from ....agent_runtime.ordinary_debate_candidate import REASON as ORDINARY_DEBATE_REASON
from ....agent_runtime.ordinary_lesson_plan import GENERATION_REASON as ORDINARY_PLAN_REASON
from ....agent_runtime.artifacts import (
    add_card,
    create_candidate_set,
)
from ....agent_runtime.jobs import (
    AGENT_TOOL_SCHEMAS,
    enqueue_job,
    job_view,
    publish_pending_outbox,
)
from ....agent_runtime.materials import (
    course_material_grounding_requested,
    freeze_selected_material_refs,
)
from ....agent_runtime.teacher_documents import requests_debate_candidates, requests_lesson_plan_candidates
from ....agent_runtime import course_policy, grading_turn, ordinary_courseware, ordinary_material_turn, teaching_workshop
from ....agent_runtime.upstream_turn import ordinary_teaching_course, upstream_enabled
from ....agent_runtime.scope import (
    ScopeError,
    build_scope,
)
from ....learning.evidence import scrub_payload

from ._namespace import (
    COURSE_TOOL_NAMES,
    DEFAULT_THREAD_TITLES,
    GENERATION_OPTION_ARTIFACT_TYPES,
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
    _mark_thread_attachments_consumed,
    _mark_thread_attachments_referenced,
    _material_dependency_ids,
    _material_jobs,
    _message_attachment_views,
    _remember_thread_attachment,
    _thread_attachment_entries,
)
from .helpers_core import (
    _current_user,
    _require_teacher,
    _supplied_idempotency,
    _teacher_dojos,
)
from .helpers_context import (
    _bounded_agent_fact,
    _thread_for_owner,
    _thread_title_from_message,
    _thread_view,
)
from .helpers_dashboard import (
    _agent_tool_platform_observation,
    _teacher_agent_context,
)
from .thread_options import (
    _generation_option_context,
    _teacher_agent_history_context,
    select_teacher_generation,
)
from .teacher_tools import (
    execute_teacher_tool,
)

def start_teacher_generation(user, thread_id, arguments, request_key):
    message_id = arguments.get("sourceMessageId")
    option_id = arguments.get("optionId")
    response = select_teacher_generation(user, thread_id, message_id, option_id)
    value, status = response if isinstance(response, tuple) else (response, 200)
    if status >= 400 or not value.get("success"):
        return response
    data = value["data"]
    proposal = data["proposal"]
    selection = {"sourceMessageId": message_id, "optionId": option_id}
    if proposal["tool"] == "candidate.generate":
        args = proposal["arguments"]
        return submit_teacher_message(user, thread_id, {
            "agentContinuation": True, "action": "generate", "content": args["prompt"],
            "artifactType": args["artifactType"], "candidateMode": "single",
            "candidateCount": args.get("candidateCount") or 1,
            "sourceRefs": args.get("sourceRefs") or [], "generationSelection": selection,
        }, request_key)
    return execute_teacher_tool(user, {
        "threadId": thread_id, "tool": proposal["tool"], "arguments": proposal["arguments"],
        "sourceJobId": data["sourceJobId"], "generationSelection": selection,
    }, request_key)


def _agent_continuation_context(user, thread, body):
    from ....agent_runtime.tool_plan import message_metadata, source_plan, progress
    try:
        source_message_id = int(body.get("sourceMessageId"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Agent continuation requires a source message") from exc
    source_message = TeachingAgentMessages.query.filter_by(
        id=source_message_id,
        thread_id=thread.id,
        user_id=user.id,
        role="assistant",
    ).first()
    if source_message is None:
        raise ValueError("Agent continuation source was not found")
    plan = source_plan(source_message)
    metadata = message_metadata(source_message, plan)
    if metadata.get("pending") is not False:
        raise ValueError("Agent continuation source is not complete")
    source_job = TeachingJobs.query.filter_by(
        id=str(metadata.get("jobId") or ""),
        owner_id=user.id,
        thread_id=thread.id,
        kind="agent.chat",
        status="SUCCEEDED",
    ).first()
    if source_job is None:
        raise ValueError("Agent continuation source job is not complete")
    from ....agent_runtime.workbench import require_execution_mode
    from ....agent_runtime.model_inputs import request_payload
    require_execution_mode(source_job.result or metadata)

    proposals = metadata.get("toolProposals")
    proposals = proposals if isinstance(proposals, list) else []
    raw_indexes = body.get("proposalIndexes")
    raw_indexes = raw_indexes if isinstance(raw_indexes, list) else []
    proposal_indexes = []
    for raw_index in raw_indexes[:8]:
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if index < 0 or index >= len(proposals) or index in proposal_indexes:
            continue
        proposal_indexes.append(index)
    if not proposal_indexes:
        raise ValueError("Agent continuation requires completed tool observations")

    try:
        source_depth = int(metadata.get("agentLoopDepth") or 0)
    except (TypeError, ValueError):
        source_depth = 0
    if source_depth >= MAX_AGENT_LOOP_STEPS - 1:
        raise ValueError("Agent reached the maximum number of autonomous steps")

    existing_trace = metadata.get("agentLoopTrace")
    existing_trace = existing_trace if isinstance(existing_trace, list) else []
    trace = [
        scrub_payload(item) for item in existing_trace[-32:] if isinstance(item, dict)
    ]
    current_facts = None
    for index in proposal_indexes:
        proposal = proposals[index] if isinstance(proposals[index], dict) else {}
        tool = str(proposal.get("tool") or "")
        if not tool:
            continue
        observation = {
            "step": source_depth,
            "tool": tool[:80],
            "status": "context-refreshed",
            "reason": str(proposal.get("reason") or "")[:500],
        }
        recorded = (metadata.get('toolExecutionResults') or {}).get(str(index)) or {}
        if plan and not recorded:
            phase = progress(plan) or {}
            first_unobserved = next((i for i in range(len(proposals)) if not (
                metadata.get('toolExecutionResults') or {}
            ).get(str(i))), None)
            if phase.get('state') != 'awaiting-action' or index != first_unobserved:
                raise ValueError(f'No completed tool observation is available for {tool}')
        if plan and recorded:
            if recorded.get('status') not in {'SUCCEEDED', 'REJECTED'}:
                raise ValueError(f'No completed tool observation is available for {tool}')
            observation['status'] = 'rejected' if recorded['status'] == 'REJECTED' else 'verified'
            observation['observation'] = _bounded_agent_fact(
                recorded.get('observations') or recorded.get('receipt') or recorded,
                text_limit=500, item_limit=12,
            )
        elif tool in COURSE_TOOL_NAMES:
            idempotency_prefix = (
                f"agent-tool:{user.id}:agent-proposal:{source_message.id}:{index}"
            )
            action = (
                TeachingAgentActions.query.filter(
                    TeachingAgentActions.thread_id == thread.id,
                    TeachingAgentActions.actor_id == user.id,
                    TeachingAgentActions.idempotency_key.like(f"{idempotency_prefix}%"),
                )
                .order_by(TeachingAgentActions.created.desc())
                .first()
            )
            if (
                action is None
                or (action.request_json or {}).get("tool") != tool
                or action.status
                not in {"APPROVED", "COMPLETED", "PENDING", "SUCCEEDED"}
            ):
                raise ValueError(
                    f"No verified execution result is available for {tool}"
                )
            observation.update(
                {
                    "status": "verified",
                    "actionId": action.id,
                    "actionStatus": action.status,
                    "observation": assignment_agent_observation(action.result or {})
                    if tool in {"assignment.read", "assignment.generate", "assignment.update"}
                    else _bounded_agent_fact(
                        action.result or {},
                        text_limit=500,
                        item_limit=12,
                    ),
                }
            )
        else:
            if current_facts is None:
                current_facts = _teacher_agent_context(user, thread)
            platform_observation = _agent_tool_platform_observation(
                tool,
                current_facts,
            )
            if platform_observation is not None:
                risk = AGENT_TOOL_SCHEMAS.get(tool, ("R3", set()))[0]
                observation.update(
                    {
                        "status": ("verified" if risk == "R0" else "platform-observed"),
                        "observation": _bounded_agent_fact(
                            platform_observation,
                            text_limit=500,
                            item_limit=12,
                        ),
                    }
                )
        trace.append(observation)
    if not trace:
        raise ValueError("Agent continuation did not contain a valid tool observation")

    root_job_id = str(metadata.get("agentRootJobId") or source_job.id)
    root_job = TeachingJobs.query.filter_by(
        id=root_job_id,
        owner_id=user.id,
        thread_id=thread.id,
        kind="agent.chat",
    ).first()
    if root_job is None:
        root_job = source_job
        root_job_id = source_job.id
    root_payload = root_job.payload or {}
    prompt = str(root_payload.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("Original teacher request is no longer available")
    return {
        "prompt": prompt,
        "chatBackend": root_payload.get("chatBackend"),
        "requestProvenance": (root_payload.get("context") or {}).get("requestProvenance"),
        "questionReply": (root_payload.get("context") or {}).get("questionReply"),
        "intentDecision": (source_job.result or {}).get("intentDecision"),
        "constraints": scrub_payload(root_payload.get("constraints") or {}),
        "sourceRefs": scrub_payload(root_payload.get("sourceRefs") or []),
        "allowDegraded": bool(root_payload.get("allowDegraded")),
        "agentLoop": {
            "depth": source_depth + 1,
            "maxDepth": MAX_AGENT_LOOP_STEPS,
            "rootJobId": root_job_id,
            "sourceMessageId": source_message.id,
            "trace": trace[-40:],
        },
    }


@teaching_namespace.route("/threads/<string:thread_id>/messages")
class TeachingThreadMessages(Resource):
    @authed_only
    def post(self, thread_id):
        return submit_teacher_message(_current_user(), thread_id, _body(), request.headers.get("Idempotency-Key"))


@teaching_namespace.route("/threads/<string:thread_id>/messages/<int:message_id>")
class TeachingThreadMessageEdit(Resource):
    @authed_only
    def patch(self, thread_id, message_id):
        body = _body()
        content, latest = body.get("content"), body.get("expectedLastMessageId")
        key = request.headers.get("Idempotency-Key")
        if type(latest) is not int or latest < 1 or not isinstance(content, str) or not content.strip() or not key:
            return _error("请填写要重发的内容并核对当前对话。")
        if len(content.strip()) > MAX_MESSAGE_CHARS:
            return _error(f"Message exceeds {MAX_MESSAGE_CHARS} characters", 413)
        result = submit_teacher_message(
            _current_user(), thread_id, {"content": content.strip()}, key, replacement=(message_id, latest),
        )
        if result[1] != 202:
            db.session.rollback()
        return result


@teaching_namespace.route("/threads/<string:thread_id>/messages/<int:message_id>/feedback")
class TeachingThreadReplyFeedback(Resource):
    @authed_only
    def patch(self, thread_id, message_id):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError:
            return _error("只有教师可以评价教学回复。", 403, code="FORBIDDEN")
        body = _body()
        value = body.get("value")
        if "value" not in body or value not in (None, "positive", "negative"):
            return _error("请选择有效的回复评价。")

        thread = (TeachingAgentThreads.query.filter_by(id=thread_id, user_id=user.id)
                  .filter(TeachingAgentThreads.status != "SUPERSEDED").with_for_update().first())
        if thread is None:
            return _error("未找到会话。", 404, code="NOT_FOUND")
        message = (TeachingAgentMessages.query.filter_by(
            id=message_id, thread_id=thread.id, user_id=user.id, role="assistant",
        ).with_for_update().first())
        if message is None or (message.metadata_json or {}).get("hidden"):
            db.session.rollback()
            return _error("未找到这条回复。", 404, code="NOT_FOUND")
        metadata = dict(message.metadata_json or {})
        if metadata.get("pending"):
            db.session.rollback()
            return _error("请等回复完成后再评价。", 409, code="REPLY_PENDING")

        if value is None:
            metadata.pop("replyFeedback", None)
        else:
            metadata["replyFeedback"] = value
        message.metadata_json = metadata
        db.session.commit()
        return _ok({"messageId": message_id, "feedback": value})


def submit_teacher_message(user, thread_id, body, request_key=None, *, replacement=None):
    try:
        from ....agent_runtime.workbench import execution_mode, require_execution_mode
        _require_teacher(user)
        thread = _thread_for_owner(thread_id, user)
        thread = TeachingAgentThreads.query.filter_by(id=thread.id, user_id=user.id).with_for_update().populate_existing().one()
        if thread.status != "ACTIVE":
            return _error(
                "Restore this conversation before sending another message",
                409,
                code="THREAD_ARCHIVED",
            )
        submission_key = _supplied_idempotency(user.id, "thread-message-edit" if replacement else "thread-message", request_key)
        dag_supported = hasattr(TeachingAgentMessages, "parent_message_id") and hasattr(TeachingAgentMessages, "query")
        explicit_parent_id = None
        has_explicit_parent = False
        edit_identity = None
        if replacement is not None:
            message_id, latest = replacement
            edit_identity = {"messageId": message_id, "expectedLastMessageId": latest,
                             "contentSha256": hashlib.sha256(body["content"].encode("utf-8")).hexdigest()}
            existing = TeachingJobs.query.filter_by(owner_id=user.id, idempotency_key=submission_key).first()
            if existing is not None:
                if (existing.thread_id != thread.id or (existing.payload or {}).get("messageReplacement") != edit_identity):
                    raise ConversationConflict("这次重发的编号已被使用，请重新打开编辑。")
                db.session.commit()
                return _ok({"thread": _thread_view(thread, include_messages=True), "job": job_view(existing),
                            "candidateSetId": (existing.payload or {}).get("candidateSetId"), "deduplicated": True}, 202)
            # Non-destructive DAG branch: fork a sibling of the edited user message instead of rewinding/superseding history.
            if dag_supported:
                target_msg = TeachingAgentMessages.query.filter_by(
                    id=message_id, thread_id=thread.id, user_id=user.id, role="user",
                ).first()
                if target_msg is None:
                    raise ConversationConflict("未找到要编辑的历史消息。")
                explicit_parent_id = getattr(target_msg, "parent_message_id", None)
                has_explicit_parent = True
                merged_body = dict(body)
                merged_body["content"] = body["content"]
                if "contextPills" not in merged_body and getattr(target_msg, "context_pills_json", None):
                    merged_body["contextPills"] = list(target_msg.context_pills_json)
                body = merged_body
            else:
                from ....agent_runtime.message_edits import rewind_message

                body = rewind_message(thread, message_id, latest, body["content"])
        elif "parentMessageId" in body:
            raw_parent = body.get("parentMessageId")
            has_explicit_parent = True
            if raw_parent in (None, "", "root"):
                explicit_parent_id = None
            else:
                try:
                    explicit_parent_id = int(raw_parent)
                except (TypeError, ValueError) as exc:
                    raise ValueError("parentMessageId must be an integer") from exc
                if dag_supported:
                    parent_row = TeachingAgentMessages.query.filter_by(
                        id=explicit_parent_id, thread_id=thread.id, user_id=user.id,
                    ).first()
                    if parent_row is None:
                        raise ScopeError("Parent message not found")
        readonly_material_turn = ordinary_material_turn.requested(body)
        mode = execution_mode(body)
        if readonly_material_turn:
            course_id = body.get("dojoId") if body.get("dojoId") is not None else thread.dojo_id
            module_index = body.get("moduleIndex") if body.get("dojoId") is not None else thread.module_index
            if course_id is None:
                raise ValueError("请先选择已开通普通资料问答的课程。")
            try:
                course_scope = build_scope(user, role="teacher", dojo_id=course_id, module_index=module_index)
            except ScopeError:
                raise ScopeError("所选课程或章节不在当前教师授权范围。") from None
            ordinary_material_turn.require_course(course_scope.dojo_id)
        from ....agent_runtime import teacher_dsh_chat
        selected_course = None
        project_kind = None
        dispatch_fn = getattr(course_policy, "dispatch_intent", None)
        intent_route = (
            dispatch_fn(
                body.get("content") or "",
                artifact_type=body.get("artifactType"),
                skill=body.get("skill"),
                learning_pattern=body.get("learningPattern"),
            )
            if callable(dispatch_fn)
            else {"pipeline": "chat", "kind": None, "skill": None}
        )
        is_grading_turn = (
            not readonly_material_turn
            and not body.get("agentContinuation")
            and grading_turn.requested(thread, body, body.get("sourceRefs"), owner_id=user.id)
        )
        prior_demo_messages = []
        if not readonly_material_turn and not is_grading_turn and not body.get("agentContinuation"):
            try:
                recent_rows = (
                    TeachingAgentMessages.query.filter_by(thread_id=thread.id)
                    .filter(TeachingAgentMessages.role.in_(("user", "assistant")))
                    .order_by(TeachingAgentMessages.id.desc())
                    .limit(8)
                    .all()
                )
                recent_rows.reverse()
                prior_demo_messages = [
                    {"role": r.role, "content": str(r.content or "")}
                    for r in recent_rows
                    if str(r.content or "").strip()
                ]
            except Exception:
                prior_demo_messages = []
        interactive_demo_match = (
            course_policy.detect_interactive_demo_request(
                body.get("content") or "",
                artifact_type=body.get("artifactType"),
                skill=body.get("skill"),
                skills=body.get("skills") if isinstance(body.get("skills"), list) else None,
                learning_pattern=body.get("learningPattern"),
                execution_mode=body.get("executionMode"),
                prior_messages=prior_demo_messages,
            )
            if (
                not readonly_material_turn
                and not is_grading_turn
                and not body.get("agentContinuation")
                and body.get("questionReply") is None
            )
            else None
        )
        scoped_reply = course_policy.configured() and body.get("questionReply") is not None and not is_grading_turn
        if course_policy.configured() and not readonly_material_turn and not is_grading_turn and not scoped_reply and not interactive_demo_match and mode in {"auto", "execute"}:
            prompt = body.get("content")
            project_kind = course_policy.requested_kind(prompt)
            if project_kind:
                if any(body.get(field) for field in (
                    "agentContinuation", "action", "questionReply", "planSourceMessageId",
                    "generationSelection",
                )):
                    raise ValueError("请先完成上一项待确认操作后再继续。")
                course = body.get("dojoId") if body.get("dojoId") is not None else thread.dojo_id
                module = body.get("moduleIndex") if body.get("dojoId") is not None else thread.module_index
                if course is None:
                    courses = [dojo for dojo in _teacher_dojos(user, include_modules=True)
                               if course_policy.enabled(dojo.dojo_id)]
                    if len(courses) != 1:
                        raise ValueError("请在上下文中选择可生成教学项目的课程。")
                    course = courses[0].dojo_id
                    modules = courses[0].modules
                    module = modules[0].module_index if len(modules) == 1 else None
                selected_course = build_scope(user, role="teacher", dojo_id=course, module_index=module)
                if not course_policy.enabled(selected_course.dojo_id):
                    raise ValueError("请在上下文中选择已开通普通教学项目的课程。")
                if project_kind == "slide-deck":
                    ordinary_courseware.brief(prompt)
                else:
                    teacher_dsh_chat.validate_prompt(prompt)
        workshop = project_kind == "slide-deck"
        text_model = (
            None
            if readonly_material_turn or is_grading_turn or project_kind or scoped_reply or interactive_demo_match
            else teacher_dsh_chat.admit(thread, body, mode)
        )
        if text_model:
            mode = "execute" if text_model["formats"] else "ask"
        requested_action = str(body.get("action") or "").strip().lower()
        continuation = body.get("agentContinuation") is True
        if continuation and mode in {"ask", "plan"}:
            require_execution_mode(body)
        wait_for_job_ids = []
        if not continuation:
            existing, wait_for_job_ids = prepare_turn_submission(db.session, thread, body, submission_key)
            if (text_model or project_kind or scoped_reply) and existing is None and wait_for_job_ids:
                candidates = TeachingJobs.query.filter(TeachingJobs.id.in_(wait_for_job_ids)).all()
                wait_for_job_ids = [
                    row.id for row in candidates
                    if (
                        (row.kind == "agent.chat" and teacher_dsh_chat.PIN in (row.payload or {}))
                        or (course_policy.configured() and course_policy.valid(row))
                    )
                ]
            if existing is not None:
                response = _ok({"thread": _thread_view(thread, include_messages=True),
                                "job": job_view(existing), "candidateSetId": (existing.payload or {}).get("candidateSetId"),
                                "deduplicated": True}, 202)
                db.session.commit()
                return response
        continuation_context = None
        question_source = None
        question_context = None
        if body.get("questionReply") is not None:
            from ....agent_runtime.conversation import validated_question_answers, question_reply_context
            reply = body["questionReply"]
            if not isinstance(reply, dict) or continuation:
                raise ConversationConflict("问题回答格式不正确。")
            try:
                source_id = int(reply.get("sourceMessageId"))
            except (ValueError, TypeError) as exc:
                raise ConversationConflict("问题编号不正确，请刷新对话后再回答。") from exc
            question_source = TeachingAgentMessages.query.filter_by(
                id=source_id, thread_id=thread.id, user_id=user.id, role="assistant",
            ).first()
            if question_source is None or (question_source.metadata_json or {}).get("questionReplyJobId"):
                raise ConversationConflict("这组问题已回答或不属于当前对话。")
            question_meta = question_source.metadata_json or {}
            source_job = TeachingJobs.query.filter_by(id=str(question_meta.get("jobId") or ""), owner_id=user.id,
                                                      thread_id=thread.id, kind="agent.chat", status="SUCCEEDED").first()
            if source_job is None or question_meta.get("pending") is not False:
                raise ConversationConflict("问题尚未准备完成，请稍后再试。")
            answers = validated_question_answers(question_meta.get("questions"), reply)
            question_context = question_reply_context(source_job.payload or {}, question_meta["questions"], answers, source_job.result)
            if scoped_reply:
                if (course_policy.classify(source_job.kind, source_job.payload or {}) != "workshop"
                        or not course_policy.enabled(thread.dojo_id)
                        or (source_job.dojo_id, source_job.module_index) != (thread.dojo_id, thread.module_index)
                        or body.get("sourceRefs") or body.get("delivery") == "next-step"
                        or (body.get("dojoId") is not None and
                            (body.get("dojoId"), body.get("moduleIndex")) != (thread.dojo_id, thread.module_index))):
                    raise ConversationConflict("课程或问题已变化，请在原对话中重新确认。")
                project_kind, workshop = "slide-deck", True
            mode = "auto" if question_meta.get("intentDecision") else execution_mode(source_job.payload or {})
        selected_generation = None
        if continuation:
            if requested_action == "continue":
                continuation_context = _agent_continuation_context(
                    user, thread, body
                )
                content = continuation_context["prompt"]
                question_context = continuation_context.get("questionReply")
            elif requested_action == "generate":
                raw_selection = body.get("generationSelection")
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
                    prior = selected_generation["selection"] or {}
                    if prior.get("status") == "STARTED":
                        existing = TeachingJobs.query.filter_by(
                            id=prior.get("formalJobId"), owner_id=user.id,
                            thread_id=thread.id, kind="candidate.generate",
                        ).first()
                        if existing is None:
                            raise GenerationOptionConflict("已选方案的生成任务不存在，请联系管理员。")
                        return _ok({"thread": _thread_view(thread, include_messages=True),
                                    "job": job_view(existing), "candidateSetId": prior.get("candidateSetId"),
                                    "deduplicated": True}, 202)
                    content = selected_generation["option"]["rewrittenPrompt"]
                else:
                    content = str(body.get("content") or "").strip()
            else:
                raise ValueError("Agent continuation must name an explicit action")
        else:
            content = str(body.get("content") or "").strip()
            if not content and is_grading_turn:
                content = "批改上传的作业"
        if not content:
            return _error("Message content is required")
        if len(content) > MAX_MESSAGE_CHARS:
            return _error(f"Message exceeds {MAX_MESSAGE_CHARS} characters", 413)

        plan_context = None
        if body.get("planSourceMessageId") is not None:
            if continuation or mode not in {"auto", "execute"}:
                raise ConversationConflict("请通过自然语言明确希望继续制作哪份计划。")
            try:
                plan_message_id = int(body["planSourceMessageId"])
            except (ValueError, TypeError) as exc:
                raise ConversationConflict("计划编号不正确。") from exc
            plan_source = TeachingAgentMessages.query.filter_by(
                id=plan_message_id, thread_id=thread.id,
                user_id=user.id, role="assistant",
            ).first()
            plan_meta = (plan_source.metadata_json or {}) if plan_source else {}
            plan_job = TeachingJobs.query.filter_by(
                id=plan_meta.get("jobId"), owner_id=user.id, thread_id=thread.id,
                kind="agent.chat", status="SUCCEEDED",
            ).first() if plan_source else None
            if plan_job is None or plan_meta.get("executionMode") != "plan" or plan_meta.get("pending") is not False or plan_meta.get("questions"):
                raise ConversationConflict("这份计划尚未完成或不属于当前会话。")
            plan_context = {"messageId": plan_source.id, "answer": plan_source.content,
                            "plan": plan_meta.get("plan") or []}

        continuation_idempotency = None
        if continuation_context is not None:
            continuation_idempotency = _supplied_idempotency(user.id, "agent-loop", request_key)
            existing = TeachingJobs.query.filter_by(
                idempotency_key=continuation_idempotency,
                owner_id=user.id,
                thread_id=thread.id,
                kind="agent.chat",
            ).first()
            if existing is not None:
                return _ok(
                    {
                        "thread": _thread_view(thread, include_messages=True),
                        "job": job_view(existing),
                        "candidateSetId": None,
                        "deduplicated": True,
                    },
                    202,
                )

        if selected_course or body.get("dojoId") is not None:
            scope = selected_course or build_scope(
                user,
                role="teacher",
                dojo_id=body.get("dojoId"),
                module_index=body.get("moduleIndex"),
            )
            if selected_generation is not None and (
                scope.dojo_id != thread.dojo_id or scope.module_index != thread.module_index
            ):
                raise ConversationConflict("所选方案属于原课程和章节，请回到原对话范围后生成。")
            thread.dojo_id = scope.dojo_id
            thread.module_index = scope.module_index
        if thread.dojo_id is not None:
            build_scope(
                user,
                role="teacher",
                dojo_id=thread.dojo_id,
                module_index=thread.module_index,
            )

        direct_candidates = not workshop and not text_model and not is_grading_turn and not continuation and not question_context and not plan_context and mode in {"auto", "execute"}
        ordinary_plan = direct_candidates and (project_kind == "lesson-plan" or requests_lesson_plan_candidates(content))
        debate_proposals = direct_candidates and (project_kind == "debate" or requests_debate_candidates(content))
        ordinary_debate = debate_proposals or bool(
            selected_generation and selected_generation["bundle"]["artifactType"] == "debate"
            and ordinary_teaching_course(thread.dojo_id)
        )
        if debate_proposals and not ordinary_teaching_course(thread.dojo_id):
            raise ValueError("请先选择已开通普通辩论生成的课程。")
        if debate_proposals and body.get("delivery") == "next-step" and wait_for_job_ids:
            raise ConversationConflict("辩论候选需要独立任务，请选择“排队”发送。")
        if ordinary_debate and (not (upstream_enabled() or project_kind) or not config.HARNESS_DEEPSEEK_MODEL):
            raise ValueError("本课程的辩论生成服务暂未启用。")
        if ordinary_plan:
            if len(content) > 4000:
                raise ValueError("请将本轮普通教案要求缩减到 4000 字符以内。")
            if not ordinary_teaching_course(thread.dojo_id):
                raise ValueError("请先选择已开通普通教案生成的课程。")
            if not (upstream_enabled() or project_kind) or not config.HARNESS_DEEPSEEK_MODEL:
                raise ValueError("本课程的教学模型暂未启用。")
            if body.get("delivery") == "next-step" and wait_for_job_ids:
                raise ConversationConflict("制作教案候选需要独立任务，请选择“排队”发送。")

        resolved_parent_id = None
        resolved_branch_index = 0
        if dag_supported:
            if has_explicit_parent:
                resolved_parent_id = explicit_parent_id
            else:
                resolved_parent_id = getattr(thread, "active_leaf_message_id", None)
                if resolved_parent_id is None:
                    latest_row = (
                        TeachingAgentMessages.query.filter_by(thread_id=thread.id)
                        .order_by(TeachingAgentMessages.id.desc())
                        .first()
                    )
                    resolved_parent_id = latest_row.id if latest_row is not None else None
            sibling_query = TeachingAgentMessages.query.filter_by(thread_id=thread.id)
            if resolved_parent_id is None:
                sibling_query = sibling_query.filter(TeachingAgentMessages.parent_message_id.is_(None))
            else:
                sibling_query = sibling_query.filter(TeachingAgentMessages.parent_message_id == resolved_parent_id)
            siblings = sibling_query.all()
            if siblings:
                resolved_branch_index = max(int(getattr(item, "branch_index", 0) or 0) for item in siblings) + 1

        raw_pills = body.get("contextPills")
        context_pills = scrub_payload(raw_pills[:24]) if isinstance(raw_pills, list) else []

        user_message = None
        if not continuation:
            user_kwargs = {
                "thread_id": thread.id,
                "user_id": user.id,
                "role": "user",
                "content": content,
                "metadata_json": {"client": body.get("client") or "teacher-global"},
            }
            if dag_supported:
                user_kwargs.update(
                    parent_message_id=resolved_parent_id,
                    branch_index=resolved_branch_index,
                    status="COMPLETED",
                    context_pills_json=context_pills,
                )
            user_message = TeachingAgentMessages(**user_kwargs)
            db.session.add(user_message)
            db.session.flush()
            if thread.title in DEFAULT_THREAD_TITLES:
                thread.title = _thread_title_from_message(content)

        minimal_context = ordinary_plan or ordinary_debate or workshop or readonly_material_turn or is_grading_turn or interactive_demo_match or text_model
        if not minimal_context:
            if dag_supported and resolved_parent_id is not None:
                all_rows = (
                    TeachingAgentMessages.query.filter_by(thread_id=thread.id)
                    .order_by(TeachingAgentMessages.id)
                    .all()
                )
                by_id = {row.id: row for row in all_rows}
                chain = []
                seen_ids = set()
                cursor = resolved_parent_id
                while cursor is not None and cursor in by_id and cursor not in seen_ids:
                    seen_ids.add(cursor)
                    chain.append(by_id[cursor])
                    cursor = getattr(by_id[cursor], "parent_message_id", None)
                chain.reverse()
                recent_messages = chain[-30:]
            elif session_history_replayable(thread.id):
                # New conversations derive the model-visible history from the
                # same durable message events used to reconstruct the page.
                recent_messages = replay_session_messages(thread.id)[-30:]
            else:
                recent_messages = (
                    TeachingAgentMessages.query.filter_by(thread_id=thread.id)
                    .order_by(TeachingAgentMessages.id.desc())
                    .limit(30)
                    .all()
                )
            history_context = _teacher_agent_history_context(
                user, thread, recent_messages,
                user_message.id if user_message is not None else None,
            )
            if continuation_context and isinstance(continuation_context.get("requestProvenance"), dict):
                history_context["requestProvenance"] = continuation_context["requestProvenance"]
        if "learningPattern" in body:
            pattern_id = body["learningPattern"]
            if pattern_id in ("", None):
                thread.context = {**(thread.context or {}), "learningPattern": None}
            elif isinstance(pattern_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", pattern_id.strip()):
                thread.context = {**(thread.context or {}), "learningPattern": pattern_id.strip()}
            else:
                raise ValueError("请选择有效的学习模式。")
        platform_context = None if minimal_context else _teacher_agent_context(user, thread)
        generate = ordinary_plan or debate_proposals or (continuation and requested_action == "generate")
        if continuation_context is not None:
            constraints = continuation_context["constraints"]
            source_refs = continuation_context["sourceRefs"]
            allow_degraded = continuation_context["allowDegraded"]
            agent_loop = continuation_context["agentLoop"]
        elif selected_generation is not None:
            source_payload = selected_generation['sourcePayload']
            constraints = scrub_payload(source_payload.get("constraints") or {})
            source_refs = selected_generation["bundle"]["sourceRefs"]
            allow_degraded = bool(source_payload.get("allowDegraded"))
            agent_loop = {
                "depth": 0,
                "maxDepth": MAX_AGENT_LOOP_STEPS,
                "trace": [],
            }
        else:
            if text_model:
                constraints, source_refs = {}, []
            else:
                raw_refs = body.get("sourceRefs") if isinstance(body.get("sourceRefs"), list) else []
                library_refs = [
                    ref for ref in raw_refs
                    if isinstance(ref, dict) and str(ref.get("type") or "").strip().lower() == "library-item"
                ]
                non_library_refs = [
                    ref for ref in raw_refs
                    if not (isinstance(ref, dict) and str(ref.get("type") or "").strip().lower() == "library-item")
                ]
                ctx_body = {**body, "sourceRefs": non_library_refs} if library_refs else body
                if (project_kind or is_grading_turn) and not raw_refs:
                    constraints, source_refs = {}, []
                else:
                    try:
                        constraints, source_refs = _agent_request_context(
                            ctx_body, user, thread,
                            include_thread_attachments=not (ordinary_plan or ordinary_debate or readonly_material_turn or project_kind),
                        )
                    except ScopeError:
                        if readonly_material_turn:
                            raise ScopeError("本轮选择的资料不存在或不在当前课程授权范围。") from None
                        raise
                if library_refs:
                    frozen_library = freeze_selected_material_refs(user.id, thread.dojo_id, library_refs)
                    source_refs = [*source_refs, *frozen_library]
            allow_degraded = bool(body.get("allowDegraded"))
            agent_loop = {
                "depth": 0,
                "maxDepth": MAX_AGENT_LOOP_STEPS,
                "trace": [],
            }
        if (
            mode == "auto"
            and (body.get("executionMode") is None or body.get("materialQuestion") is True)
            and not continuation
            and not generate
            and not workshop
            and not project_kind
            and not readonly_material_turn
            and not is_grading_turn
            and not text_model
            and not question_context
            and not plan_context
            and not body.get("artifactType")
            and not body.get("skill")
            and source_refs
            and intent_route.get("pipeline") in {"ask", "chat"}
        ):
            mode = "ask"
        if ordinary_debate:
            selected_refs = (body.get("sourceRefs") or []) if debate_proposals else source_refs
            source_refs = freeze_selected_material_refs(user.id, thread.dojo_id, selected_refs)
            if not source_refs and course_material_grounding_requested(content):
                raise ValueError("请先选择本次辩论所用资料，再生成方案。")
            constraints = {}
        if user_message is not None:
            if question_context:
                user_message.metadata_json = {**(user_message.metadata_json or {}), "questionReply": question_context}
            attachments = _message_attachment_views(user, source_refs)
            if attachments:
                known_ids = {str(item["id"]) for item in _thread_attachment_entries(thread)}
                new_ids = [str(item["id"]) for item in attachments if str(item["id"]) not in known_ids]
                if new_ids:
                    new_materials = {
                        row.id: row for row in TeachingMaterials.query.filter(
                            TeachingMaterials.id.in_(new_ids),
                            TeachingMaterials.owner_id == user.id,
                        ).all()
                    }
                    analysis_jobs = _material_jobs(user.id, new_ids)
                    for material_id in new_ids:
                        material = new_materials.get(material_id)
                        if material is not None:
                            _remember_thread_attachment(
                                thread, material, analysis_jobs.get(material_id), status="ACTIVE",
                            )
                user_message.metadata_json = {
                    **(user_message.metadata_json or {}),
                    "attachments": attachments,
                }
                _mark_thread_attachments_referenced(
                    thread,
                    [item["id"] for item in attachments],
                    user_message.id,
                )
        dependency_ids = _material_dependency_ids(user.id, source_refs)
        candidate_set = None
        if generate:
            artifact_type = str(body.get("artifactType") or "").strip().lower()
            if ordinary_plan:
                if not source_refs and course_material_grounding_requested(content):
                    raise ValueError("请先在“引用资料”中选定本次教案使用的教材。")
                artifact_type = "lesson-plan"
            elif debate_proposals:
                artifact_type = "debate"
            elif selected_generation is not None:
                artifact_type = selected_generation["bundle"]["artifactType"]
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", artifact_type):
                raise ValueError(
                    "Model-planned generation requires a valid artifact type"
                )
            if (
                artifact_type in GENERATION_OPTION_ARTIFACT_TYPES
                and selected_generation is None and not debate_proposals
            ):
                raise ValueError(
                    "请先在智能体给出的三套候选方案中选择一套，再开始正式生成。"
                )
            if ordinary_plan:
                count, generation_reason = 2, ORDINARY_PLAN_REASON
            elif debate_proposals:
                count, generation_reason = 3, ORDINARY_DEBATE_REASON
            elif selected_generation is not None:
                count = 1
                generation_reason = ORDINARY_DEBATE_REASON if ordinary_debate else "teacher_selected_prompt_option"
            else:
                try:
                    count = int(body.get("candidateCount") or 1)
                except (TypeError, ValueError) as exc:
                    raise ValueError("Candidate count must be an integer") from exc
                generation_reason = "model_planned"
            if count not in {1, 2, 3, 4}:
                raise ValueError("Candidate count must be between 1 and 4")
            generation_mode = "multiple" if count > 1 else "single"
            selection_provenance = (
                {
                    "sourceMessageId": selected_generation["sourceMessage"].id,
                    "sourceJobId": selected_generation["sourceJob"].id,
                    "optionId": selected_generation["option"]["id"],
                    "optionTitle": selected_generation["option"]["title"],
                }
                if selected_generation is not None
                else None
            )
            candidate_set = create_candidate_set(
                owner_id=user.id,
                dojo_id=thread.dojo_id,
                module_index=thread.module_index,
                thread_id=thread.id,
                kind=artifact_type,
                request_json={
                    "prompt": content,
                    "candidateCount": count,
                    "generationMode": generation_mode,
                    "generationReason": generation_reason,
                    "phase": thread.phase,
                    "constraints": constraints,
                    "generationSelection": selection_provenance,
                },
                source_refs=source_refs,
            )
            payload = {
                "candidateSetId": candidate_set.id,
                "prompt": content,
                "artifactType": artifact_type,
                "candidateCount": count,
                "generationMode": generation_mode,
                "generationReason": generation_reason,
                "phase": thread.phase,
                "constraints": constraints,
                "sourceRefs": source_refs,
                "allowDegraded": allow_degraded,
                "generationSelection": selection_provenance,
            }
            if dependency_ids:
                payload["dependsOnJobIds"] = dependency_ids
            if ordinary_plan or ordinary_debate:
                payload.update(ordinaryCandidateModel=config.HARNESS_DEEPSEEK_MODEL, constraints={}, allowDegraded=False)
                if user_message is not None:
                    payload.update(submissionFingerprint=submission_fingerprint(body), userMessageId=user_message.id)
                if wait_for_job_ids:
                    payload["waitForJobIds"] = wait_for_job_ids
            else:
                payload.update(conversation=history_context["conversation"], courseContext=platform_context)
            job_kind = "candidate.generate"
            assistant_text = (
                f"正在按你的要求准备 {count} 种实质不同的方案，完成后会在当前对话中给出可比较的结果。"
                if generation_mode == "multiple"
                else (
                    f"正在按已选择的“{selected_generation['option']['title']}”正式生成，"
                    "完成后会在当前对话中直接给出可预览、可继续修改的结果。"
                    if selected_generation is not None
                    else "正在按你的要求制作这项教学内容，完成后会在当前对话中直接给出可预览、可继续修改的结果。"
                )
            )
        elif interactive_demo_match:
            demo_spec = teaching_workshop.admit_interactive_demo(
                interactive_demo_match["prompt"],
                artifact_type=interactive_demo_match["artifactType"],
                plan_text=interactive_demo_match.get("planText"),
                original_prompt=interactive_demo_match.get("originalPrompt"),
                from_confirmation=bool(interactive_demo_match.get("fromConfirmation")),
                dojo_id=thread.dojo_id,
                module_index=thread.module_index,
            )
            payload = {
                "prompt": content,
                "executionMode": "execute",
                "artifactType": demo_spec["artifactType"],
                "title": demo_spec["title"],
                teaching_workshop.DEMO_PIN: demo_spec,
                "allowDegraded": False,
                "context": {"platformFacts": {"scope": {"dojoId": thread.dojo_id, "moduleIndex": thread.module_index}}},
            }
            job_kind = "agent.chat"
            assistant_text = "正在梳理演示脚本并生成交互演示…"
        elif workshop:
            from ....agent_runtime import teaching_workshop

            if body.get("delivery") == "next-step":
                raise ConversationConflict("教学创作需要独立任务，请选择“排队”发送。")
            brief = question_context["originalRequest"] if question_context else content
            payload = {"prompt": brief, "executionMode": "execute",
                       teaching_workshop.PIN: teaching_workshop.intake(brief, question_context), "allowDegraded": False,
                       "context": {"platformFacts": {"scope": {"dojoId": thread.dojo_id, "moduleIndex": thread.module_index}},
                                   "questionReply": question_context}}
            job_kind = "agent.chat"
            assistant_text = "正在理解教学要求。"
        elif is_grading_turn:
            grading_spec = grading_turn.admit(
                user,
                thread,
                {**body, "content": content},
                source_refs,
                question_context=question_context,
            )
            payload = {
                "prompt": content,
                "executionMode": "execute",
                "sourceRefs": source_refs,
                grading_turn.PIN: grading_spec,
                "allowDegraded": True,
            }
            if question_context:
                payload["context"] = {"questionReply": question_context}
            job_kind = "agent.chat"
            assistant_text = "正在读取作业材料并准备批改…"
        elif readonly_material_turn:
            pin = ordinary_material_turn.admit(user.id, thread.dojo_id, source_refs, content)
            payload = {
                "prompt": content, "executionMode": "ask", "chatBackend": "upstream",
                "sourceRefs": pin["refs"], ordinary_material_turn.PIN: pin,
                "allowDegraded": False,
            }
            job_kind = "agent.chat"
            assistant_text = "正在准备资料问答…"
        elif text_model:
            payload = {"prompt": content, "executionMode": mode, teacher_dsh_chat.PIN: text_model["model"]}
            if text_model["formats"]:
                payload.update(
                    chatBackend="upstream",
                    context={"platformFacts": {"scope": {"dojoId": thread.dojo_id, "moduleIndex": thread.module_index}}},
                    **{teacher_dsh_chat.DOCUMENT_FORMATS: text_model["formats"]},
                )
            job_kind = "agent.chat"
            assistant_text = "正在准备教学文档…" if text_model["formats"] else "正在准备教学答复…"
        else:
            payload = {
                "prompt": content,
                "executionMode": mode,
                "phase": thread.phase,
                "constraints": constraints,
                "sourceRefs": source_refs,
                "context": {
                    "thread": scrub_payload(thread.context or {}),
                    "platformFacts": platform_context,
                    "conversation": history_context["conversation"],
                    "requestProvenance": history_context["requestProvenance"],
                    "agentLoop": agent_loop,
                    "questionReply": question_context,
                    "approvedPlan": plan_context,
                    "priorIntentDecision": continuation_context.get("intentDecision") if continuation_context else None,
                },
                "allowDegraded": allow_degraded,
            }
            if dependency_ids:
                payload["dependsOnJobIds"] = dependency_ids
            job_kind = "agent.chat"
            if question_context:
                from ....agent_runtime.conversation import question_reply_prompt
                # Persist the complete teacher brief too, so later selection,
                # refinement and materialization keep the same original intent.
                payload["prompt"] = question_reply_prompt(question_context)
            if not continuation or (continuation_context or {}).get("chatBackend") == "upstream":
                payload["chatBackend"] = "upstream"
            assistant_text = "正在准备教学对话回复…"

        if job_kind == "agent.chat":
            if not workshop:
                payload["harnessVersion"] = HARNESS_VERSION
            if not continuation:
                payload["submissionFingerprint"] = submission_fingerprint(body)
                payload["userMessageId"] = user_message.id
            if wait_for_job_ids:
                payload["waitForJobIds"] = wait_for_job_ids
                payload["inputDelivery"] = body.get("delivery") or "after-current"
                payload["inputRevision"] = 0
                if body.get("delivery") == "next-step":
                    target = TeachingJobs.query.filter_by(id=body.get("expectedJobId"), owner_id=user.id, thread_id=thread.id).first()
                    if target is None:
                        raise ConversationConflict("运行中的任务已变化，请查看最新状态后再补充。")
                    payload["steeringRootJobId"] = str((target.payload or {}).get("harnessRootJobId") or target.id)
                    assistant_text = "已收到补充，将在当前操作结束后的下一个执行边界处理；你可以编辑或撤回。"
                else:
                    assistant_text = "已排队，前面的任务处理完后会继续；你可以编辑或撤回这条要求。"

        if edit_identity is not None:
            payload["messageReplacement"] = edit_identity
            payload["userMessageId"] = user_message.id

        assistant_kwargs = {
            "thread_id": thread.id,
            "user_id": user.id,
            "role": "assistant",
            "content": assistant_text,
            "metadata_json": {
                "pending": True,
                "presentation": "activity",
                "jobKind": job_kind,
                "jobStatus": "QUEUED",
                "executionMode": mode,
                "agentLoopDepth": int(agent_loop.get("depth") or 0),
                "agentLoopTrace": agent_loop.get("trace") or [],
                "agentRootJobId": agent_loop.get("rootJobId"),
            },
        }
        if dag_supported:
            assistant_kwargs.update(
                parent_message_id=user_message.id if user_message is not None else resolved_parent_id,
                branch_index=0,
                status="STREAMING",
            )
        assistant = TeachingAgentMessages(**assistant_kwargs)
        db.session.add(assistant)
        db.session.flush()
        if dag_supported and hasattr(thread, "active_leaf_message_id"):
            thread.active_leaf_message_id = assistant.id
        candidate_card = None
        if candidate_set:
            candidate_card = add_card(
                assistant,
                card_type="candidate_set",
                object_type="candidate_set",
                object_id=candidate_set.id,
                state={
                    "status": "GENERATING",
                    "kind": artifact_type,
                    "candidateCount": count,
                    "generationMode": generation_mode,
                    "generationReason": generation_reason,
                },
                actions=["open", "regenerate", "cancel"],
            )
        db.session.flush()

        job, _ = enqueue_job(
            owner_id=user.id,
            kind=job_kind,
            idempotency_key=(
                continuation_idempotency
                or submission_key
            ),
            payload=payload,
            dojo_id=thread.dojo_id,
            module_index=thread.module_index,
            thread_id=thread.id,
            priority=30 if generate else 80,
            publish=False,
            commit=False,
        )
        if job_kind == "agent.chat":
            root_id = str(agent_loop.get("rootJobId") or job.id)
            job.payload = {**(job.payload or {}), "harnessRootJobId": root_id,
                           "harnessInternal": root_id != job.id, "taskListHidden": root_id != job.id}
            if payload.get("inputDelivery") == "next-step":
                queued = TeachingJobs.query.filter_by(owner_id=user.id, thread_id=thread.id, kind="agent.chat", status="QUEUED").all()
                for row in queued:
                    from ....agent_runtime.model_inputs import request_payload, revise_pending_input
                    row_payload = request_payload(row)
                    if row.id != job.id and row_payload.get("waitForJobIds") and not row_payload.get("harnessInternal") and row_payload.get("inputDelivery") != "next-step":
                        revise_pending_input(row, {**row_payload, "waitForJobIds": list(dict.fromkeys([*row_payload["waitForJobIds"], job.id]))}, reason="steering-order")
        if question_source is not None:
            question_source.metadata_json = {**(question_source.metadata_json or {}), "questionReplyJobId": job.id,
                                            "questionAnswers": question_context["answers"]}
        if candidate_card is not None:
            candidate_card.state = {
                **(candidate_card.state or {}),
                "jobId": job.id,
                "status": job.status,
                "stage": job.stage,
                "progress": job.progress,
            }
        elif job_kind != "agent.chat":
            add_card(
                assistant,
                card_type="job",
                object_type="job",
                object_id=job.id,
                state={
                    "status": job.status,
                    "stage": job.stage,
                    "progress": job.progress,
                    "kind": job.kind,
                    "artifactType": payload.get("artifactType"),
                },
                actions=["cancel", "retry"],
            )
        assistant.metadata_json = {
            "pending": True,
            "presentation": "activity",
            "jobId": job.id,
            "jobKind": job.kind,
            "jobStatus": job.status,
            "generationSelection": (
                selection_provenance if selected_generation is not None else None
            ),
            "agentLoopDepth": int(agent_loop.get("depth") or 0),
            "agentLoopTrace": agent_loop.get("trace") or [],
            "agentRootJobId": agent_loop.get("rootJobId") or job.id,
        }
        if selected_generation is not None:
            source_message = selected_generation["sourceMessage"]
            source_metadata = dict(selected_generation['metadata'])
            source_selection = dict(
                selected_generation['selection'] or {}
            )
            source_selection.update(
                {
                    "status": "STARTED",
                    "formalJobId": job.id,
                    "candidateSetId": candidate_set.id,
                    "startedAt": _timestamp(datetime.datetime.utcnow()),
                }
            )
            source_metadata["generationSelection"] = source_selection
            from ....agent_runtime.generation_events import record_generation
            record_generation(selected_generation, 'started', source_selection)
            source_message.metadata_json = source_metadata
        if generate:
            _mark_thread_attachments_consumed(
                thread,
                [
                    ref.get("id")
                    for ref in source_refs
                    if isinstance(ref, dict) and ref.get("type") == "material"
                ],
                operation=f"generate:{artifact_type}",
                job_id=job.id,
            )
        thread.updated = datetime.datetime.utcnow()
        db.session.commit()
        if not text_model:
            publish_pending_outbox(job_id=job.id)
        return _ok(
            {
                "thread": _thread_view(thread, include_messages=True),
                "job": job_view(job),
                "candidateSetId": candidate_set.id if candidate_set else None,
            },
            202,
        )
    except ConversationConflict as exc:
        db.session.rollback()
        return _error(exc, 409, code="TURN_CONFLICT")
    except (ScopeError, ValueError) as exc:
        db.session.rollback()
        return _error(
            exc,
            404 if isinstance(exc, ScopeError) else 400,
            code="NOT_FOUND" if isinstance(exc, ScopeError) else "INVALID_REQUEST",
        )
