"""Skills, threads, session events, and tool proposal routes."""

import datetime
import hashlib
import os
import re
import time

from flask import request
from flask_restx import Resource
from sqlalchemy import func, or_
from CTFd.models import db
from CTFd.utils.decorators import authed_only

from ....agent_runtime.conversation import ConversationConflict
from ....agent_runtime.session_events import (
    project_session_events,
    replay_session_messages,
    session_history_origin,
    session_history_replayable,
)
from ....agent_runtime.approval_journal import (
    ApprovalJournalError,
    decide as decide_approval,
    proposal_request,
    record_execution,
    recorded_decision,
)
from ....agent_runtime.approved_actions import ApprovedActionError, apply_action
from ....models import (
    TeachingAgentActions,
    TeachingAgentEventOutbox,
    TeachingAgentMessages,
    TeachingAgentSessionEvents,
    TeachingAgentThreads,
    TeachingArtifactRevisions,
    TeachingArtifacts,
    TeachingCourseProjects,
    TeachingJobs,
)
from ....agent_runtime.skills import (
    builtin_catalog,
    create_skill,
    delete_skill,
    import_builtin,
    list_skills,
    owned_skill,
    parse_skill_text,
    skill_invocation_from_markdown,
    skill_view,
    update_skill,
)
from ....agent_runtime.jobs import (
    cancel_job,
    job_view,
    publish_pending_outbox,
)
from ....agent_runtime.scope import (
    ScopeError,
    build_scope,
    dojo_for_user,
)
from ....learning.evidence import scrub_payload

from ._namespace import (
    MAX_AGENT_CONTEXT_BYTES,
    _body,
    _error,
    _json_size,
    _ok,
    _timestamp,
    logger,
    teaching_namespace,
)
from .helpers_core import (
    _current_user,
    _require_teacher,
    _supplied_idempotency,
)
from .helpers_context import (
    _thread_for_owner,
    _thread_list_views,
    _thread_view,
)


def _is_postgresql():
    bind = getattr(db.session, "bind", None)
    if bind is None:
        raw = db.session() if callable(db.session) else db.session
        bind = getattr(raw, "bind", None) or raw.get_bind()
    return bind is not None and getattr(bind.dialect, "name", "") == "postgresql"


def _is_v3_linear_view_requested():
    view_param = str(request.args.get("view") or "").strip().lower()
    if view_param == "v3":
        return True
    if str(request.args.get("linear") or "").strip().lower() in {"1", "true", "yes"}:
        return True
    if str(request.headers.get("X-Workbench-Version") or "").strip().lower() == "v3":
        return True
    if str(request.args.get("dag") or "").strip().lower() in {"1", "true", "yes"}:
        return False
    return str(os.environ.get("AISECEDU_WORKBENCH_UI_VERSION") or "v4").strip().lower() == "v3"


def _active_branch_message_ids(rows, active_leaf_id):
    if not rows:
        return []
    by_id = {row.id: row for row in rows}
    leaf_id = active_leaf_id if active_leaf_id in by_id else rows[-1].id
    chain = []
    seen = set()
    cursor = leaf_id
    while cursor is not None and cursor in by_id and cursor not in seen:
        seen.add(cursor)
        chain.append(cursor)
        cursor = getattr(by_id[cursor], "parent_message_id", None)
    chain.reverse()
    if len(chain) == 1 and len(rows) > 1 and all(
        getattr(row, "parent_message_id", None) is None for row in rows
    ):
        return [row.id for row in rows]
    return chain


def _enrich_thread_view(thread, view_dict, *, message_rows=None, user=None, include_dag=False):
    view_dict["projectId"] = getattr(thread, "project_id", None)
    view_dict["activeLeafMessageId"] = getattr(thread, "active_leaf_message_id", None)
    view_dict["activeArtifactId"] = getattr(thread, "active_artifact_id", None)
    view_dict["activeArtifactRevision"] = getattr(thread, "active_artifact_revision", None)
    if not include_dag:
        return view_dict

    rows = (
        list(message_rows)
        if message_rows is not None
        else TeachingAgentMessages.query.filter_by(thread_id=thread.id)
        .order_by(TeachingAgentMessages.id)
        .all()
    )
    by_id = {row.id: row for row in rows}
    siblings_by_parent = {}
    for row in rows:
        parent_key = getattr(row, "parent_message_id", None)
        siblings_by_parent.setdefault(parent_key, []).append(row.id)

    enriched_messages = []
    for item in view_dict.get("messages") or []:
        row = by_id.get(item.get("id"))
        if row is None:
            enriched_messages.append(item)
            continue
        parent_id = getattr(row, "parent_message_id", None)
        sibling_ids = siblings_by_parent.get(parent_id, [row.id])
        enriched_messages.append(
            {
                **item,
                "parentMessageId": parent_id,
                "branchIndex": int(getattr(row, "branch_index", 0) or 0),
                "siblingIds": sibling_ids,
                "siblingCount": len(sibling_ids),
                "status": getattr(row, "status", "COMPLETED") or "COMPLETED",
                "reasoningTrace": getattr(row, "reasoning_trace_json", None),
                "toolCalls": getattr(row, "tool_calls_json", None) or [],
                "contextPills": getattr(row, "context_pills_json", None) or [],
                "artifactRevisionId": getattr(row, "artifact_revision_id", None),
            }
        )

    active_ids = _active_branch_message_ids(rows, getattr(thread, "active_leaf_message_id", None))
    view_dict["activeBranchMessageIds"] = active_ids
    if _is_v3_linear_view_requested():
        active_set = set(active_ids)
        view_dict["viewMode"] = "v3-linear"
        view_dict["dagMessages"] = enriched_messages
        view_dict["messages"] = [item for item in enriched_messages if item.get("id") in active_set]
    else:
        view_dict["viewMode"] = "v4-dag"
        view_dict["messages"] = enriched_messages

    active_job = (
        TeachingJobs.query.filter(
            TeachingJobs.thread_id == thread.id,
            TeachingJobs.status.in_(("QUEUED", "RUNNING")),
        )
        .order_by(TeachingJobs.created.desc())
        .first()
    )
    view_dict["activeRun"] = job_view(active_job) if active_job is not None else None
    view_dict["liveDot"] = active_job is not None

    artifact_ids = []
    if getattr(thread, "active_artifact_id", None):
        artifact_ids.append(thread.active_artifact_id)
    msg_ids = [row.id for row in rows]
    if msg_ids:
        rev_rows = TeachingArtifactRevisions.query.filter(
            TeachingArtifactRevisions.source_message_id.in_(msg_ids)
        ).all()
        for rev in rev_rows:
            if rev.artifact_id not in artifact_ids:
                artifact_ids.append(rev.artifact_id)
    for item in enriched_messages:
        for card in item.get("cards") or []:
            if card.get("objectType") == "artifact" and card.get("objectId"):
                if card["objectId"] not in artifact_ids:
                    artifact_ids.append(card["objectId"])
    bindings = []
    if artifact_ids:
        query = TeachingArtifacts.query.filter(TeachingArtifacts.id.in_(artifact_ids))
        if user is not None:
            query = query.filter(TeachingArtifacts.owner_id == user.id)
        for art in query.all():
            bindings.append(
                {
                    "artifactId": art.id,
                    "title": art.title,
                    "artifactType": art.artifact_type,
                    "status": art.status,
                    "currentRevision": art.current_revision,
                    "dojoId": art.dojo_id,
                    "moduleIndex": art.module_index,
                    "active": art.id == getattr(thread, "active_artifact_id", None),
                }
            )
    view_dict["artifactBindings"] = bindings
    return view_dict


def _enrich_thread_list_views(rows):
    views = _thread_list_views(rows)
    if not rows:
        return views
    thread_ids = [row.id for row in rows]
    active_ids = {
        tid
        for (tid,) in db.session.query(TeachingJobs.thread_id)
        .filter(
            TeachingJobs.thread_id.in_(thread_ids),
            TeachingJobs.status.in_(("QUEUED", "RUNNING")),
        )
        .distinct()
        .all()
    }
    row_by_id = {row.id: row for row in rows}
    for item in views:
        row = row_by_id.get(item.get("id"))
        if row is not None:
            item["projectId"] = getattr(row, "project_id", None)
            item["activeLeafMessageId"] = getattr(row, "active_leaf_message_id", None)
            item["activeArtifactId"] = getattr(row, "active_artifact_id", None)
            item["activeArtifactRevision"] = getattr(row, "active_artifact_revision", None)
            item["liveDot"] = row.id in active_ids
    return views


def _execute_prepare_classroom_proposal(user, thread, source_message, proposal_index, proposal, metadata, body):
    args = dict(proposal.get("arguments") or {}) if isinstance(proposal.get("arguments"), dict) else {}
    if isinstance(body.get("arguments"), dict):
        for key in ("dojoId", "moduleIndex", "artifactId", "expectedRevision", "contentHash", "title", "options"):
            if key in body["arguments"] and body["arguments"][key] is not None:
                args[key] = body["arguments"][key]
    dojo_id = args.get("dojoId") if args.get("dojoId") is not None else thread.dojo_id
    if dojo_id is None:
        raise ApprovedActionError("请先关联课程后再准备课堂。", "DOJO_REQUIRED", status=400)
    dojo = dojo_for_user(user, dojo_id, teacher=True)
    artifact_id = str(args.get("artifactId") or getattr(thread, "active_artifact_id", None) or "").strip() or None
    expected_revision = args.get("expectedRevision")
    if artifact_id and expected_revision is None:
        art = TeachingArtifacts.query.filter_by(
            id=artifact_id, owner_id=user.id, dojo_id=dojo.dojo_id,
        ).first()
        if art is not None:
            expected_revision = art.current_revision
    request_payload = {
        "dojoId": dojo.dojo_id,
        "moduleIndex": args.get("moduleIndex") if args.get("moduleIndex") is not None else thread.module_index,
        "artifactId": artifact_id,
        "expectedRevision": expected_revision,
        "contentHash": args.get("contentHash"),
        "title": args.get("title"),
        "options": args.get("options") if isinstance(args.get("options"), dict) else {},
        "tool": "classroom.prepare",
        "sourceMessageId": source_message.id,
        "proposalIndex": proposal_index,
    }
    idem_key = f"prepare-classroom:{user.id}:{thread.id}:{source_message.id}:{proposal_index}"
    action = TeachingAgentActions.query.filter_by(idempotency_key=idem_key).first()
    if action is None:
        action = TeachingAgentActions(
            thread_id=thread.id,
            actor_id=user.id,
            action_type="prepare-classroom",
            risk_level="R3",
            target_type="artifact" if artifact_id else "classroom",
            target_id=artifact_id or str(dojo.dojo_id),
            idempotency_key=idem_key,
            request_json=request_payload,
            status="APPROVED",
            result={},
        )
        db.session.add(action)
        db.session.flush()
    action_result, _ = apply_action(action, user, "APPROVED")
    action.status = "COMPLETED"
    action.result = action_result
    action.updated = datetime.datetime.utcnow()
    exec_results = dict(metadata.get("toolExecutionResults") or {})
    exec_results[str(proposal_index)] = {
        "status": "SUCCEEDED",
        "tool": "classroom.prepare",
        "actionId": action.id,
        "sessionId": action_result.get("sessionId"),
        "artifactId": action_result.get("artifactId"),
        "artifactRevision": action_result.get("artifactRevision"),
        "receipt": action_result,
    }
    metadata["toolExecutionResults"] = exec_results
    return action, action_result

@teaching_namespace.route("/skills")
class TeachingSkills(Resource):
    @authed_only
    def get(self):
        from ....agent_runtime.skills import merged_skill_catalog
        try:
            user = _current_user()
            _require_teacher(user)
            # Merge account + cached :ro builtin skills locally to eliminate circular CTFd -> Agent-Runtime -> CTFd deadlock
            return _ok(merged_skill_catalog(user))
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except Exception as exc:
            logger.warning("Unable to read agent skill catalog: %s", exc)
            return _error("技能目录暂时不可用，请稍后重试。", 503, code="SKILL_CATALOG_UNAVAILABLE")


@teaching_namespace.route("/agent-skills/resolve")
class TeachingAgentSkillsResolve(Resource):
    def get(self):
        from ....agent_runtime.auth import AgentRuntimeAuthError, require_service_auth
        from ....agent_runtime.skills import (
            resolve_for_runtime,
            runtime_skill_body,
            runtime_skill_catalog,
            runtime_skill_resource,
        )

        try:
            require_service_auth()
        except AgentRuntimeAuthError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        owner = str(request.args.get("ownerId") or "").strip()
        if not owner.isdigit():
            return _error("ownerId is required", 400)
        owner_id = int(owner)
        view = str(request.args.get("view") or "legacy").strip()
        if view == "legacy":
            return _ok({"ownerId": owner_id, "skills": resolve_for_runtime(owner_id)})
        if view == "catalog":
            return _ok({"ownerId": owner_id, "skills": runtime_skill_catalog(owner_id)})
        try:
            name = str(request.args.get("name") or "").strip()
            audience = str(request.args.get("audience") or "model").strip()
            if view == "body":
                return _ok({"ownerId": owner_id, "skill": runtime_skill_body(owner_id, name, audience)})
            if view == "resource":
                path = str(request.args.get("path") or "").strip()
                return _ok({"ownerId": owner_id, "resource": runtime_skill_resource(owner_id, name, path, audience)})
        except LookupError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_REQUEST")
        return _error("unknown skill view", 400, code="INVALID_REQUEST")


@teaching_namespace.route("/agent-skills")
class TeachingAgentSkillsIndex(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            return _ok({
                "skills": [skill_view(item, include_instructions=False) for item in list_skills(user)],
                "builtinCatalog": builtin_catalog(),
                "limits": {
                    "maxInstructionsBytes": 96_000,
                    "maxReferenceBytes": 64_000,
                    "maxReferences": 12,
                },
            })
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")

    @authed_only
    def post(self):
        user = _current_user()
        try:
            _require_teacher(user)
            body = _body()
            markdown = str(body.get("skillMarkdown") or "").strip()
            if markdown:
                name, description, instructions = parse_skill_text(markdown)
                model_invocable, user_invocable = skill_invocation_from_markdown(markdown)
            else:
                name = body.get("name")
                description = body.get("description")
                instructions = body.get("instructions")
                model_invocable = body.get("modelInvocable", True)
                user_invocable = body.get("userInvocable", True)
            skill = create_skill(
                user,
                name=name,
                description=description,
                instructions=instructions,
                references=body.get("references"),
                model_invocable=model_invocable,
                user_invocable=user_invocable,
            )
            return _ok({"skill": skill_view(skill)}, 201)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except (ValueError, LookupError) as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")


@teaching_namespace.route("/agent-skills/catalog")
class TeachingAgentSkillsCatalog(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
            installed = {item.name for item in list_skills(user)}
            return _ok({
                "catalog": [
                    {**item, "installed": item["name"] in installed}
                    for item in builtin_catalog()
                ]
            })
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")


@teaching_namespace.route("/agent-skills/import")
class TeachingAgentSkillsImport(Resource):
    @authed_only
    def post(self):
        user = _current_user()
        try:
            _require_teacher(user)
            skill = import_builtin(user, _body().get("name"))
            return _ok({"skill": skill_view(skill, include_instructions=False)}, 201)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except LookupError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            return _error(exc, 400, code="INVALID_REQUEST")


@teaching_namespace.route("/agent-skills/<string:name>")
class TeachingAgentSkillsItem(Resource):
    @authed_only
    def get(self, name):
        user = _current_user()
        try:
            _require_teacher(user)
            return _ok({"skill": skill_view(owned_skill(user, name))})
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except LookupError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def patch(self, name):
        user = _current_user()
        try:
            _require_teacher(user)
            body = _body()
            markdown = str(body.get("skillMarkdown") or "").strip()
            if markdown:
                parsed_name, description, instructions = parse_skill_text(markdown)
                if parsed_name != name:
                    raise ValueError("技能正文中的 name 必须与当前技能一致")
                model_invocable, user_invocable = skill_invocation_from_markdown(markdown)
                skill = update_skill(
                    user,
                    name,
                    description=description,
                    instructions=instructions,
                    model_invocable=model_invocable,
                    user_invocable=user_invocable,
                )
            else:
                skill = update_skill(
                    user,
                    name,
                    description=body.get("description"),
                    instructions=body.get("instructions"),
                    references=body.get("references"),
                    enabled=body.get("enabled"),
                    model_invocable=body.get("modelInvocable"),
                    user_invocable=body.get("userInvocable"),
                )
            return _ok({"skill": skill_view(skill, include_instructions=False)})
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except LookupError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except ValueError as exc:
            db.session.rollback()
            return _error(exc, 400, code="INVALID_REQUEST")

    @authed_only
    def delete(self, name):
        user = _current_user()
        try:
            _require_teacher(user)
            skill = delete_skill(user, name)
            return _ok({"deleted": skill.name})
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        except LookupError as exc:
            return _error(exc, 404, code="NOT_FOUND")


@teaching_namespace.route("/threads")
class TeachingThreads(Resource):
    @authed_only
    def get(self):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        view = str(request.args.get("view") or "active").strip().lower()
        if view not in {"active", "archived", "all"}:
            return _error("Unknown conversation view")
        try:
            limit = int(request.args.get("limit") or 200)
            offset = int(request.args.get("offset") or 0)
        except (TypeError, ValueError):
            return _error("Invalid pagination parameters", 400, code="INVALID_REQUEST")
        if limit < 1 or limit > 200 or offset < 0:
            return _error("Pagination out of range", 400, code="INVALID_REQUEST")
        query = TeachingAgentThreads.query.filter_by(user_id=user.id).filter(
            TeachingAgentThreads.phase != "SELF_LEARNING"
        )
        if view == "active":
            query = query.filter(TeachingAgentThreads.status == "ACTIVE")
        elif view == "archived":
            query = query.filter(TeachingAgentThreads.status == "ARCHIVED")
        else:
            query = query.filter(
                TeachingAgentThreads.status.in_(("ACTIVE", "ARCHIVED"))
            )
        raw_dojo = request.args.get("dojoId")
        if raw_dojo is not None and str(raw_dojo).strip() != "":
            try:
                dojo = dojo_for_user(user, raw_dojo, teacher=True)
            except ScopeError as exc:
                return _error(exc, 404, code="NOT_FOUND")
            query = query.filter(TeachingAgentThreads.dojo_id == dojo.dojo_id)
        raw_project = str(request.args.get("projectId") or "").strip()
        if raw_project:
            project = TeachingCourseProjects.query.filter_by(
                id=raw_project, owner_id=user.id
            ).first()
            if project is None:
                return _error("Project not found", 404, code="NOT_FOUND")
            if project.dojo_id is not None:
                query = query.filter(
                    or_(
                        TeachingAgentThreads.project_id == project.id,
                        TeachingAgentThreads.dojo_id == project.dojo_id,
                    )
                )
            else:
                query = query.filter(TeachingAgentThreads.project_id == project.id)
        search = re.sub(r"\s+", " ", str(request.args.get("q") or "")).strip()[:120]
        if search:
            pattern = f"%{search}%"
            if _is_postgresql():
                ts_query = func.plainto_tsquery("simple", search)
                matching_message_threads = db.session.query(
                    TeachingAgentMessages.thread_id
                ).filter(
                    or_(
                        TeachingAgentMessages.search_tsv.op("@@")(ts_query),
                        TeachingAgentMessages.content.ilike(pattern),
                    )
                )
                query = query.filter(
                    or_(
                        TeachingAgentThreads.search_tsv.op("@@")(ts_query),
                        TeachingAgentThreads.title.ilike(pattern),
                        TeachingAgentThreads.id.in_(matching_message_threads),
                    )
                )
            else:
                matching_message_threads = db.session.query(
                    TeachingAgentMessages.thread_id
                ).filter(TeachingAgentMessages.content.ilike(pattern))
                query = query.filter(
                    or_(
                        TeachingAgentThreads.title.ilike(pattern),
                        TeachingAgentThreads.id.in_(matching_message_threads),
                    )
                )
        total = query.count()
        rows = (
            query.order_by(
                TeachingAgentThreads.pinned.desc(),
                TeachingAgentThreads.updated.desc(),
            )
            .offset(offset)
            .limit(limit)
            .all()
        )
        return _ok(
            {
                "threads": _enrich_thread_list_views(rows),
                "view": view,
                "query": search,
                "pagination": {
                    "limit": limit,
                    "offset": offset,
                    "total": total,
                    "hasMore": offset + len(rows) < total,
                },
            }
        )

    @authed_only
    def post(self):
        user = _current_user()
        try:
            _require_teacher(user)
        except ScopeError as exc:
            return _error(exc, 403, code="FORBIDDEN")
        body = _body()
        dojo_id = body.get("dojoId")
        module_index = body.get("moduleIndex")
        project_id = str(body.get("projectId") or "").strip() or None
        if project_id is not None:
            project = TeachingCourseProjects.query.filter_by(
                id=project_id, owner_id=user.id
            ).first()
            if project is None:
                return _error("Project not found", 404, code="NOT_FOUND")
            if dojo_id is None and project.dojo_id is not None:
                dojo_id = project.dojo_id
        if dojo_id is not None:
            try:
                dojo = dojo_for_user(user, dojo_id, teacher=True)
                module_index = build_scope(
                    user,
                    role="teacher",
                    dojo_id=dojo.dojo_id,
                    module_index=module_index,
                ).module_index
                dojo_id = dojo.dojo_id
            except ScopeError as exc:
                return _error(exc, 404, code="NOT_FOUND")
            except (ValueError, TypeError) as exc:
                return _error(exc, 400, code="INVALID_REQUEST")
        if project_id is None and dojo_id is not None:
            existing_project = TeachingCourseProjects.query.filter_by(
                owner_id=user.id, dojo_id=dojo_id
            ).first()
            if existing_project is not None:
                project_id = existing_project.id
        thread = TeachingAgentThreads(
            user_id=user.id,
            dojo_id=dojo_id,
            module_index=module_index,
            project_id=project_id,
            title=str(body.get("title") or "新教学对话")[:240],
            phase=str(body.get("phase") or "COURSE_SETUP")[:32],
            context=body.get("context")
            if isinstance(body.get("context"), dict)
            else {},
        )
        db.session.add(thread)
        db.session.commit()
        return _ok({"thread": _enrich_thread_view(thread, _thread_view(thread))}, 201)


@teaching_namespace.route("/threads/<string:thread_id>/fork")
class TeachingThreadFork(Resource):
    @authed_only
    def post(self, thread_id):
        from ....agent_runtime.branch import branch_message_snapshot, completed_branch_boundary
        import hashlib

        user = _current_user()
        try:
            _require_teacher(user)
            source = _thread_for_owner(thread_id, user)
            source = TeachingAgentThreads.query.filter_by(id=source.id, user_id=user.id).with_for_update().one()
            body = _body()
            requested = body.get("sourceMessageId")
            if requested is not None and (type(requested) is not int or requested < 1):
                raise ConversationConflict("请选择一条已完成的回复作为分支起点。")
            key = _supplied_idempotency(user.id, "thread-fork", request.headers.get("Idempotency-Key"))
            fork_id = "thread_fork_" + hashlib.sha256(f"{user.id}:{source.id}:{key}".encode()).hexdigest()[:32]
            existing = TeachingAgentThreads.query.filter_by(id=fork_id, user_id=user.id).first()
            if existing is not None:
                if (existing.context or {}).get("branch", {}).get("requestedMessageId") != requested:
                    raise ConversationConflict("同一分支请求的起点不同，请刷新后重试。")
                db.session.commit()
                return _ok({"thread": _thread_view(existing, include_messages=True), "deduplicated": True}, 201)
            messages = TeachingAgentMessages.query.filter_by(thread_id=source.id, user_id=user.id).order_by(TeachingAgentMessages.id).all()
            boundary = completed_branch_boundary(messages, requested)
            if boundary is None:
                raise ConversationConflict("当前没有可以继续的已完成回复，请等待本轮完成。")
            fork = TeachingAgentThreads(id=fork_id, user_id=user.id, dojo_id=source.dojo_id,
                module_index=source.module_index, phase=source.phase, title=(str(body.get("title") or f"{source.title} · 分支"))[:240],
                context={**(source.context or {}), "branch": {"sourceThreadId": source.id, "sourceMessageId": boundary, "requestedMessageId": requested}})
            db.session.add(fork)
            db.session.flush()
            for message in messages:
                if message.id <= boundary and (message.metadata_json or {}).get("pending") is not True:
                    db.session.add(TeachingAgentMessages(thread_id=fork.id, user_id=user.id, **branch_message_snapshot(message)))
            db.session.commit()
            return _ok({"thread": _thread_view(fork, include_messages=True), "deduplicated": False}, 201)
        except (ScopeError, ConversationConflict) as exc:
            db.session.rollback()
            return _error(exc, 404 if isinstance(exc, ScopeError) else 409, code="NOT_FOUND" if isinstance(exc, ScopeError) else "BRANCH_CONFLICT")


@teaching_namespace.route("/threads/<string:thread_id>")
class TeachingThread(Resource):
    @authed_only
    def get(self, thread_id):
        try:
            user = _current_user()
            thread = _thread_for_owner(thread_id, user)
            if session_history_replayable(thread.id):
                messages = replay_session_messages(thread.id)
                db.session.commit()
                view = _thread_view(thread, include_messages=True, message_rows=messages)
                return _ok({
                    "thread": _enrich_thread_view(
                        thread, view, message_rows=messages, user=user, include_dag=True,
                    )
                })
            view = _thread_view(thread, include_messages=True)
            return _ok({
                "thread": _enrich_thread_view(thread, view, user=user, include_dag=True)
            })
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        except Exception:
            db.session.rollback()
            logger.exception("Unable to replay teaching conversation history")
            return _error("会话历史暂时不可用，请稍后重试。", 503, code="EVENT_STREAM_UNAVAILABLE")

    @authed_only
    def patch(self, thread_id):
        user = _current_user()
        try:
            thread = _thread_for_owner(thread_id, user)
            body = _body()
            if "projectId" in body:
                raw_project = body.get("projectId")
                if raw_project in (None, ""):
                    thread.project_id = None
                else:
                    project = TeachingCourseProjects.query.filter_by(
                        id=str(raw_project).strip(), owner_id=user.id
                    ).first()
                    if project is None:
                        return _error("Project not found", 404, code="NOT_FOUND")
                    thread.project_id = project.id
                    if "dojoId" not in body and project.dojo_id is not None:
                        thread.dojo_id = project.dojo_id
            if "dojoId" in body or "moduleIndex" in body:
                scope = build_scope(
                    user,
                    role="teacher",
                    dojo_id=body.get("dojoId"),
                    module_index=body.get("moduleIndex"),
                )
                thread.dojo_id = scope.dojo_id
                thread.module_index = scope.module_index
            if "activeLeafMessageId" in body:
                raw_leaf = body.get("activeLeafMessageId")
                if raw_leaf in (None, ""):
                    thread.active_leaf_message_id = None
                else:
                    try:
                        leaf_id = int(raw_leaf)
                    except (TypeError, ValueError):
                        return _error("activeLeafMessageId must be an integer", 400, code="INVALID_REQUEST")
                    leaf_row = TeachingAgentMessages.query.filter_by(
                        id=leaf_id, thread_id=thread.id, user_id=user.id
                    ).first()
                    if leaf_row is None:
                        return _error("Leaf message not found", 404, code="NOT_FOUND")
                    thread.active_leaf_message_id = leaf_row.id
            if "activeArtifactId" in body:
                raw_artifact = body.get("activeArtifactId")
                if raw_artifact in (None, ""):
                    thread.active_artifact_id = None
                    thread.active_artifact_revision = None
                else:
                    art = TeachingArtifacts.query.filter_by(
                        id=str(raw_artifact).strip(), owner_id=user.id
                    ).first()
                    if art is None:
                        return _error("Artifact not found", 404, code="NOT_FOUND")
                    thread.active_artifact_id = art.id
                    if "activeArtifactRevision" not in body:
                        thread.active_artifact_revision = art.current_revision
            if "activeArtifactRevision" in body:
                raw_rev = body.get("activeArtifactRevision")
                if raw_rev in (None, ""):
                    thread.active_artifact_revision = None
                else:
                    try:
                        rev_num = int(raw_rev)
                    except (TypeError, ValueError):
                        return _error("activeArtifactRevision must be an integer", 400, code="INVALID_REQUEST")
                    if rev_num < 1:
                        return _error("activeArtifactRevision must be positive", 400, code="INVALID_REQUEST")
                    thread.active_artifact_revision = rev_num
            if isinstance(body.get("title"), str) and body["title"].strip():
                thread.title = body["title"].strip()[:240]
            if "pinned" in body:
                if not isinstance(body["pinned"], bool):
                    return _error("pinned must be a boolean")
                if body["pinned"] and thread.status == "ARCHIVED":
                    return _error("Restore a conversation before pinning it", 409)
                thread.pinned = body["pinned"]
            if "archived" in body:
                if not isinstance(body["archived"], bool):
                    return _error("archived must be a boolean")
                if body["archived"]:
                    thread.status = "ARCHIVED"
                    thread.archived_at = datetime.datetime.utcnow()
                    thread.pinned = False
                else:
                    thread.status = "ACTIVE"
                    thread.archived_at = None
            if isinstance(body.get("phase"), str):
                thread.phase = body["phase"].strip()[:32]
            if isinstance(body.get("context"), dict):
                merged_context = {
                    **(thread.context or {}),
                    **scrub_payload(body["context"]),
                }
                if _json_size(merged_context) > MAX_AGENT_CONTEXT_BYTES:
                    return _error("Thread context exceeds 64 KiB", 413)
                thread.context = merged_context
            thread.updated = datetime.datetime.utcnow()
            db.session.commit()
            return _ok({"thread": _enrich_thread_view(thread, _thread_view(thread))})
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")

    @authed_only
    def delete(self, thread_id):
        user = _current_user()
        try:
            _require_teacher(user)
            thread = _thread_for_owner(thread_id, user)
            if _body().get("confirmed") is not True:
                return _error(
                    "Conversation deletion requires explicit confirmation",
                    409,
                    code="CONFIRMATION_REQUIRED",
                )
            active_jobs = TeachingJobs.query.filter(
                TeachingJobs.thread_id == thread.id,
                TeachingJobs.status.in_(("QUEUED", "RUNNING", "CANCEL_REQUESTED")),
            ).all()
            for job in active_jobs:
                cancel_job(job, user.id)
            thread = _thread_for_owner(thread_id, user)
            db.session.delete(thread)
            db.session.commit()
            return _ok(
                {
                    "deletedThreadId": thread_id,
                    "canceledJobCount": len(active_jobs),
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")


def _public_session_event_payload(event_type, payload):
    hidden = set()
    if event_type in {'model.input', 'model.prepared'}:
        hidden = {'payload', 'modelRoute'}
    elif event_type in {
        'projection.checkpoint', 'runtime.dispatched', 'runtime.settled',
        'model.requested', 'model.step', 'model.settled', 'model.failed', 'model.cancelled',
        'tool.call', 'tool.result',
        'provider.request', 'provider.response', 'provider.chunk', 'provider.finished',
    }:
        hidden = {'messages', 'body', 'response', 'detail'}
    return scrub_payload({key: value for key, value in (payload or {}).items() if key not in hidden})


@teaching_namespace.route("/threads/<string:thread_id>/events")
class TeachingThreadEvents(Resource):
    @authed_only
    def get(self, thread_id):
        user = _current_user()
        try:
            _require_teacher(user)
            thread = _thread_for_owner(thread_id, user)
        except ScopeError as exc:
            return _error(exc, 404, code="NOT_FOUND")
        try:
            cursor = int(request.args.get("after", "0"))
            limit = int(request.args.get("limit", "100"))
            wait_ms = int(request.args.get("waitMs", "0"))
        except (TypeError, ValueError):
            return _error("事件游标或页数不正确。", 400, code="INVALID_CURSOR")
        if cursor < 0 or limit < 1 or limit > 200 or wait_ms < 0 or wait_ms > 15000:
            return _error("事件游标或页数超出范围。", 400, code="INVALID_CURSOR")
        try:
            owned_thread_id = thread.id
            owner_id = user.id
            deadline = time.monotonic() + wait_ms / 1000
            while True:
                # Long polling must not retain a PostgreSQL transaction or a
                # thread row lock while waiting for another writer to commit.
                if not TeachingAgentThreads.query.filter_by(
                    id=owned_thread_id, user_id=owner_id,
                ).first():
                    db.session.rollback()
                    return _error("Conversation not found", 404, code="NOT_FOUND")
                projection = project_session_events(owned_thread_id, limit=500)
                if projection is None:
                    db.session.rollback()
                    return _error("Conversation not found", 404, code="NOT_FOUND")
                db.session.commit()
                last_sequence = projection["lastSequence"]
                if cursor > last_sequence:
                    db.session.rollback()
                    return _error("事件游标已超过当前会话。", 400, code="INVALID_CURSOR")
                rows = (
                    TeachingAgentSessionEvents.query.filter_by(thread_id=owned_thread_id)
                    .filter(TeachingAgentSessionEvents.sequence > cursor)
                    .order_by(TeachingAgentSessionEvents.sequence)
                    .limit(limit + 1)
                    .all()
                )
                visible = rows[:limit]
                pending_outbox = (
                    db.session.query(TeachingAgentEventOutbox.id)
                    .filter_by(thread_id=owned_thread_id, projected_sequence=None)
                    .first() is not None
                )
                if visible or pending_outbox or wait_ms == 0 or time.monotonic() >= deadline:
                    history_origin = session_history_origin(owned_thread_id)
                    result = _ok({
                        "threadId": owned_thread_id,
                        "eventVersion": 1,
                        "completeHistory": history_origin == 'captured',
                        "historyOrigin": history_origin,
                        "events": [
                            {
                                "sequence": row.sequence,
                                "type": row.event_type,
                                "payload": _public_session_event_payload(row.event_type, row.payload),
                                "created": _timestamp(row.created),
                            }
                            for row in visible
                        ],
                        "nextCursor": visible[-1].sequence if visible else cursor,
                        "lastSequence": max(last_sequence, visible[-1].sequence if visible else 0),
                        "hasMore": len(rows) > limit or pending_outbox,
                    })
                    db.session.rollback()
                    return result
                db.session.rollback()
                time.sleep(min(0.75, max(0, deadline - time.monotonic())))
        except Exception:
            db.session.rollback()
            logger.exception("Unable to project teaching conversation events")
            return _error("会话事件暂时不可用，请稍后重试。", 503, code="EVENT_STREAM_UNAVAILABLE")


@teaching_namespace.route(
    "/threads/<string:thread_id>/messages/<int:message_id>/tool-proposals/"
    "<int:proposal_index>/decision"
)
class TeachingToolProposalDecision(Resource):
    """Persist the teacher's decision for an Agent-proposed high-impact tool."""

    @authed_only
    def post(self, thread_id, message_id, proposal_index):
        user = _current_user()
        body = _body()
        decision = str(body.get("decision") or "").upper()
        if body.get("confirmed") is not True or decision not in {
            "APPROVED",
            "REJECTED",
        }:
            return _error(
                "Explicit confirmed approval or rejection is required",
                code="CONFIRMATION_REQUIRED",
            )
        try:
            _require_teacher(user)
            thread = TeachingAgentThreads.query.filter_by(
                id=thread_id, user_id=user.id,
            ).with_for_update().populate_existing().first()
            if thread is None:
                raise ScopeError("Conversation not found")
            if thread.status != "ACTIVE":
                return _error(
                    "请先恢复这个对话，再处理批准请求。",
                    409,
                    code="THREAD_ARCHIVED",
                )
            source_message = (
                TeachingAgentMessages.query.filter_by(
                    id=message_id,
                    thread_id=thread.id,
                    user_id=user.id,
                    role="assistant",
                )
                .with_for_update()
                .populate_existing()
                .first()
            )
            if source_message is None:
                return _error("Approval request not found", 404, code="NOT_FOUND")

            from ....agent_runtime.tool_plan import message_metadata
            metadata = message_metadata(source_message)
            if metadata.get("pending") is not False:
                return _error(
                    "智能体尚未完成这项请求，请稍后再决定。",
                    409,
                    code="PROPOSAL_NOT_READY",
                )
            proposals = metadata.get("toolProposals")
            proposals = proposals if isinstance(proposals, list) else []
            if proposal_index < 0 or proposal_index >= len(proposals):
                return _error("Approval request not found", 404, code="NOT_FOUND")
            proposal = proposals[proposal_index]
            if not isinstance(proposal, dict) or proposal.get(
                "requiresConfirmation"
            ) is not True:
                return _error(
                    "This operation does not require teacher approval",
                    409,
                    code="APPROVAL_NOT_REQUIRED",
                )

            decisions = metadata.get("toolProposalDecisions")
            decisions = dict(decisions) if isinstance(decisions, dict) else {}
            decision_key = str(proposal_index)
            envelope = proposal_request(thread.id, source_message.id, proposal_index, proposal)
            existing = recorded_decision(thread.id, envelope['id']) or decisions.get(decision_key)
            if isinstance(existing, dict):
                if str(existing.get("decision") or "").upper() != decision:
                    raise ApprovalJournalError("这项请求已有决定。", "ALREADY_DECIDED")
                if existing.get('version') != 1:
                    return _ok({"thread": _thread_view(thread, include_messages=True),
                                "decision": existing, "deduplicated": True, "legacy": True})
            recorded, duplicate = decide_approval(
                envelope, body.get('approvalRequest'), decision, user.id,
            )
            decisions[decision_key] = recorded
            metadata["toolProposalDecisions"] = decisions
            classroom_execution = None
            action_id = None
            if (
                decision == "APPROVED"
                and str(proposal.get("tool") or "").strip() == "classroom.prepare"
            ):
                prior_exec = (metadata.get("toolExecutionResults") or {}).get(decision_key)
                if isinstance(prior_exec, dict) and prior_exec.get("status") == "SUCCEEDED" and prior_exec.get("sessionId"):
                    classroom_execution = prior_exec
                    action_id = prior_exec.get("actionId")
                else:
                    action, action_result = _execute_prepare_classroom_proposal(
                        user, thread, source_message, proposal_index, proposal, metadata, body
                    )
                    action_id = action.id
                    classroom_execution = action_result
                    try:
                        record_execution(envelope, action_result, user.id)
                    except Exception:
                        pass
            source_message.metadata_json = metadata
            thread.updated = datetime.datetime.utcnow()
            db.session.commit()
            publish_pending_outbox()
            response_payload = {
                "thread": _enrich_thread_view(
                    thread, _thread_view(thread, include_messages=True), user=user, include_dag=True,
                ),
                "decision": recorded,
                "deduplicated": duplicate,
            }
            if classroom_execution is not None:
                response_payload.update(
                    {
                        "actionId": action_id,
                        "sessionId": classroom_execution.get("sessionId"),
                        "artifactId": classroom_execution.get("artifactId"),
                        "artifactRevision": classroom_execution.get("artifactRevision"),
                        "executionResult": classroom_execution,
                    }
                )
            return _ok(response_payload)
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ApprovedActionError as exc:
            db.session.rollback()
            return _error(exc, exc.status, code=exc.code)
        except ApprovalJournalError as exc:
            return _error(exc, exc.status, code=exc.code)
        finally:
            db.session.rollback()


@teaching_namespace.route(
    "/threads/<string:thread_id>/messages/<int:message_id>/tool-proposals/"
    "<int:proposal_index>/prepare-classroom"
)
class TeachingToolProposalPrepareClassroom(Resource):
    @authed_only
    def post(self, thread_id, message_id, proposal_index):
        user = _current_user()
        body = _body()
        if body.get("confirmed") is not True:
            return _error(
                "Explicit confirmation is required to prepare classroom",
                code="CONFIRMATION_REQUIRED",
            )
        try:
            _require_teacher(user)
            thread = TeachingAgentThreads.query.filter_by(
                id=thread_id, user_id=user.id,
            ).with_for_update().populate_existing().first()
            if thread is None:
                raise ScopeError("Conversation not found")
            if thread.status != "ACTIVE":
                return _error("请先恢复这个对话，再准备课堂。", 409, code="THREAD_ARCHIVED")
            source_message = (
                TeachingAgentMessages.query.filter_by(
                    id=message_id,
                    thread_id=thread.id,
                    user_id=user.id,
                    role="assistant",
                )
                .with_for_update()
                .populate_existing()
                .first()
            )
            if source_message is None:
                return _error("Approval request not found", 404, code="NOT_FOUND")
            from ....agent_runtime.tool_plan import message_metadata

            metadata = message_metadata(source_message)
            proposals = metadata.get("toolProposals")
            proposals = proposals if isinstance(proposals, list) else []
            if proposal_index < 0 or proposal_index >= len(proposals):
                return _error("Approval request not found", 404, code="NOT_FOUND")
            proposal = proposals[proposal_index]
            if not isinstance(proposal, dict) or str(proposal.get("tool") or "").strip() != "classroom.prepare":
                return _error("Proposal is not a classroom preparation request", 409, code="UNSUPPORTED_ACTION")
            envelope = proposal_request(thread.id, source_message.id, proposal_index, proposal)
            recorded, duplicate = decide_approval(
                envelope, body.get("approvalRequest"), "APPROVED", user.id,
            )
            decisions = dict(metadata.get("toolProposalDecisions") or {})
            decisions[str(proposal_index)] = recorded
            metadata["toolProposalDecisions"] = decisions
            action, action_result = _execute_prepare_classroom_proposal(
                user, thread, source_message, proposal_index, proposal, metadata, body
            )
            try:
                record_execution(envelope, action_result, user.id)
            except Exception:
                pass
            source_message.metadata_json = metadata
            thread.updated = datetime.datetime.utcnow()
            db.session.commit()
            publish_pending_outbox()
            return _ok(
                {
                    "thread": _enrich_thread_view(
                        thread, _thread_view(thread, include_messages=True), user=user, include_dag=True,
                    ),
                    "decision": recorded,
                    "deduplicated": duplicate,
                    "actionId": action.id,
                    "sessionId": action_result.get("sessionId"),
                    "artifactId": action_result.get("artifactId"),
                    "artifactRevision": action_result.get("artifactRevision"),
                    "executionResult": action_result,
                }
            )
        except ScopeError as exc:
            db.session.rollback()
            return _error(exc, 404, code="NOT_FOUND")
        except ApprovedActionError as exc:
            db.session.rollback()
            return _error(exc, exc.status, code=exc.code)
        except ApprovalJournalError as exc:
            return _error(exc, exc.status, code=exc.code)
        finally:
            db.session.rollback()
