"""Result persistence and local/workshop/courseware execution."""

import datetime
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import socket
import threading
import time
import uuid
from urllib.parse import quote, urlencode

import redis
import requests
from flask import current_app
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from CTFd.models import Users, db

from .. import config
from ..models import (
    ConversationCards,
    DojoAdmins,
    DojoModules,
    Dojos,
    LearningAuthoringJobs,
    LearningDrafts,
    LearningSolutionRuns,
    ModelInvocations,
    TeachingAgentActions,
    TeachingAgentEventOutbox,
    TeachingAgentMessages,
    TeachingAgentThreads,
    TeachingAssignments,
    TeachingArtifactCandidates,
    TeachingArtifactRevisions,
    TeachingArtifacts,
    TeachingCandidateSets,
    TeachingGenerationBatchItems,
    TeachingGenerationBatches,
    TeachingJobEvents,
    TeachingJobOutbox,
    TeachingJobs,
    TeachingMaterialChunks,
    TeachingMaterialRevisions,
    TeachingMaterials,
    TeachingSessions,
)
from ..learning.evidence import redact_text, scrub_payload, SENSITIVE_KEYS
from ..utils.request_logging import (
    clear_background_trace_context,
    get_trace_id,
    set_background_trace_context,
)
from .artifacts import (
    add_card,
    candidate_request_prompt,
    content_hash,
    create_revision,
    materialize_candidate,
    replace_generated_candidates,
)
from . import course_policy, ordinary_courseware, teacher_dsh_chat, teaching_workshop
from .files import persist_agent_deliverables, public_agent_file
from .model_router import (
    UPSTREAM_DEBATE_CANDIDATE_ROUTE, UPSTREAM_DEBATE_ROUTE, UPSTREAM_DECK_REVISION_ROUTE,
    UPSTREAM_LESSON_CANDIDATE_ROUTE, UPSTREAM_LESSON_PLAN_ROUTE, UPSTREAM_LESSON_PLAN_REVISION_ROUTE,
    UPSTREAM_ORDINARY_TEACHING_ROUTE, UPSTREAM_SLIDE_LAYOUT_ROUTE, UPSTREAM_SLIDE_NOTES_ROUTE, UPSTREAM_TEACHER_ROUTE,
    route_model, validate_actual_model,
)
from . import (
    ordinary_debate, ordinary_debate_candidate, ordinary_lesson_plan, ordinary_lesson_plan_revision,
    ordinary_material_turn, ordinary_slide_layout, ordinary_slide_notes,
)
from .model_journal import close_canceled_model_calls
from .model_inputs import ModelInputError, accepted_input, freeze_input, freeze_prepared, prepared_input, request_payload, restore_input_cache
from .conversation import turn_wait_state, execution_chain
from .session_events import record_step_lifecycle, record_turn_lifecycle
from .harness import TurnDeferred, advance_turn
from .teacher_model_context import teacher_model_payload, teacher_platform_facts
from .teacher_documents import DOCUMENT_INSTRUCTION, document_deliverables, requested_document_formats
from .upstream_turn import (
    UpstreamTurnError, invoke_teaching_material_turn, invoke_turn, ordinary_slide_wording_request,
    ordinary_teaching_course, request_body, result_object, upstream_enabled, valid_material_reads,
)
from .commands import COMMAND_JOB_KINDS, execute_command, finish_command_job, reopen_command_job, recover_command_job
from .local_extract import index_verified_local_source, locally_extractable
from .reliability import RuntimeJobError, recovery_decision, recovery_due, public_recovery
from .materials import (
    MATERIAL_ANALYSIS_VERSION,
    MATERIAL_INDEX_VERSION,
    MaterialContextError,
    build_course_material_context,
    compact_material_grounding,
    course_material_grounding_requested,
    singular_material_reference_requested,
)

from .jobs_common import (
    AUTHORING_LEASE_SECONDS,
    GENERATION_OPTION_TOOLS,
    JobCanceled,
    PermanentJobError,
    RetryableJobError,
    _agent_answer,
    _agent_message_for_job,
    _bind_generation_scope,
    _job_cancellation_requested,
    _native_authoring_retryable_error,
    _native_outer_job_is_active,
    _native_solution_retryable_error,
    _reset_native_authoring_compatibility_job,
    _reset_native_solution_compatibility_run,
    _safe_error,
    _validated_tool_proposals,
    append_job_event,
    assert_job_lease,
    validated_generation_options,
)
from .jobs_views import (
    _should_append_native_progress_event,
)
from .jobs_payloads import (
    _record_invocation,
    _require_teacher_document_sources,
    _require_upstream_teacher_scope,
)
from .jobs_queue import (
    enqueue_job,
)

def _workshop_result(job):
    payload = request_payload(job)
    _require_upstream_teacher_scope(job, payload)
    result, usage = teaching_workshop.invoke(job, payload)
    job = assert_job_lease(job)
    if _job_cancellation_requested(job):
        raise JobCanceled("教学创作已取消。")
    _require_upstream_teacher_scope(job, payload)
    design = result.pop("workshopArtifact", None)
    model = config.HARNESS_DEEPSEEK_MODEL
    invocation = _record_invocation(
        job, {"route": "dsh-teaching-workshop", "provider": "deepseek", "actual_model": model,
              "required_model": model, "request_hash": content_hash(payload[teaching_workshop.PIN]), "degraded": False},
        {"actualModel": model, "modelVersion": f"deepseek:{model}", "usage": usage,
         "parameters": {"phase": "authoring" if design else "clarification"}},
        status="SUCCEEDED",
    )
    compact_result = _persist_result(job, result)
    if design is None:
        return compact_result
    artifact_id = "artifact_" + job.id.removeprefix("job_")
    artifact = TeachingArtifacts(id=artifact_id, owner_id=job.owner_id, dojo_id=job.dojo_id,
                                 module_index=job.module_index, artifact_type=design["type"],
                                 title=design["title"], status="READY", current_revision=1)
    now = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)
    content = {"schema": "aisecedu.global-agent.artifact.v1", "artifactType": design["type"],
               teaching_workshop.PIN: teaching_workshop.CONTRACT, "renderer": "agent-runtime-stage",
               "teachingWorkshopKind": design["kind"],
               **({ordinary_courseware.PIN: ordinary_courseware.CONTRACT} if design["type"] == "slide-deck" else {}),
               "coursewareDesign": design["design"],
               "lesson": {"id": artifact.id, "title": artifact.title, "description": design["objective"],
                          "createdAt": now, "updatedAt": now, "artifacts": design["artifacts"]}}
    db.session.add(artifact)
    db.session.flush()
    revision = TeachingArtifactRevisions(
        artifact_id=artifact.id, revision=1, created_by=job.owner_id, instruction=payload["prompt"],
        content=content, content_hash=content_hash(content), source_refs=[],
        validation={"status": "GENERATED", "modelRoute": invocation.route, "actualModel": model,
                    "artifactCount": len(design["artifacts"]), "degraded": False,
                    **({"renderEvidence": design["renderEvidence"]} if design["renderEvidence"] else {})},
    )
    db.session.add(revision)
    db.session.flush()
    invocation.artifact_revision_id = revision.id
    message = _agent_message_for_job(job)
    add_card(message, card_type="artifact", object_type="artifact", object_id=artifact.id,
             revision_id=revision.id, state={"status": "READY", "artifactType": artifact.artifact_type,
                                            "title": artifact.title, "revision": 1},
             actions=["open", "revise", "request-publish"])
    return {**compact_result, "artifactId": artifact.id, "revision": 1, "title": artifact.title}


def _workshop_simulation_revision(job):
    from .scope import build_scope

    def target(lock=False):
        rows = TeachingArtifacts.query.filter_by(
            id=job.payload["artifactId"], owner_id=job.owner_id, dojo_id=job.dojo_id,
            artifact_type="simulation", self_workspace_id=None,
        ).populate_existing()
        artifact = (rows.with_for_update() if lock else rows).first()
        actor = Users.query.filter_by(id=job.owner_id, banned=False).populate_existing().first()
        if (actor is None or artifact is None or artifact.status in {"ARCHIVED", "DELETED"}
                or artifact.current_revision != job.payload["expectedRevision"]):
            raise PermanentJobError("当前模拟版本或创作权限已变化，请刷新后再修改。")
        build_scope(actor, role="teacher", dojo_id=artifact.dojo_id, module_index=artifact.module_index)
        revision = TeachingArtifactRevisions.query.filter_by(
            artifact_id=artifact.id, revision=artifact.current_revision,
        ).first()
        if revision is None or not teaching_workshop.is_simulation(revision.content):
            raise PermanentJobError("当前版本缺少可修改的教学模拟。")
        return actor, artifact, revision

    _, _, revision = target()
    source_hash = revision.content_hash
    content, usage, evidence = teaching_workshop.revise_simulation(job, revision)
    job = assert_job_lease(job)
    if _job_cancellation_requested(job):
        raise JobCanceled("教学模拟修改已取消。")
    actor, artifact, current = target(lock=True)
    if current.content_hash != source_hash:
        raise PermanentJobError("当前版本已变化，请刷新后再修改。")
    saved = create_revision(artifact, actor, expected_revision=current.revision,
                            instruction=job.payload["instruction"], content=content, commit=False)
    artifact.title = content["lesson"]["title"]
    model = config.HARNESS_DEEPSEEK_MODEL
    invocation = _record_invocation(
        job, {"route": "dsh-teaching-workshop-revision", "provider": "deepseek", "actual_model": model,
              "required_model": model, "request_hash": content_hash({"source": source_hash, "instruction": job.payload["instruction"]}),
              "degraded": False},
        {"actualModel": model, "modelVersion": f"deepseek:{model}", "usage": usage},
        status="SUCCEEDED",
    )
    invocation.artifact_revision_id = saved.id
    saved.validation = {"status": "GENERATED", "modelRoute": invocation.route, "actualModel": model, "degraded": False,
                        **({"renderEvidence": evidence} if evidence else {})}
    return {"artifactId": artifact.id, "revisionId": saved.id, "revision": saved.revision, "title": artifact.title}


def _persist_result(job, result, *, prepared=None):
    if job.kind == "agent.chat":

        restore_input_cache(job, bootstrap=True)
        from .workbench import execution_mode, project_mode_result
        result = project_mode_result(job.payload or {}, result)
        material_reads = {}
        if "ordinaryMaterialQuestion" in (job.payload or {}):
            reads = result.get("materialReads")
            if not valid_material_reads(reads, len(job.payload.get("sourceRefs") or [])):
                raise PermanentJobError("普通资料问答缺少可核验的资料读取记录。")
            material_reads = {"materialReads": reads}
        mode = execution_mode(result) if execution_mode(job.payload or {}) == "auto" else execution_mode(job.payload or {})
        context = (job.payload or {}).get("context")
        context = context if isinstance(context, dict) else {}
        agent_loop = context.get("agentLoop")
        agent_loop = agent_loop if isinstance(agent_loop, dict) else {}
        raw_generation_options = isinstance(result.get("generationOptions"), dict)
        generation_options = validated_generation_options(job, result)
        if generation_options and not _bind_generation_scope(job, generation_options):
            generation_options = None
        tool_proposals = _validated_tool_proposals(job, result)
        refinement = (job.payload or {}).get("generationRefinement")
        if refinement:
            if not generation_options:
                raise PermanentJobError("本轮未返回三个完整方案，未启动正式生成；请重试方案任务。")
            tool_proposals = []
        if generation_options:
            tool_proposals = [
                proposal
                for proposal in tool_proposals
                if proposal.get("tool") not in GENERATION_OPTION_TOOLS
            ]
        is_upstream_document = (job.payload or {}).get("chatBackend") == "upstream" and bool(result.get("deliverables"))
        if is_upstream_document:
            accepted = prepared_input(job)
            document_payload = accepted["payload"] if accepted else job.payload
            if not requested_document_formats(document_payload):
                raise PermanentJobError("本轮教学文档没有可核验的教师交付要求。")
            _require_upstream_teacher_scope(job, document_payload)
            _require_teacher_document_sources(job, document_payload)
        stored_files = persist_agent_deliverables(job, [] if refinement else result.get("deliverables"))
        public_files = [
            public
            for item in stored_files
            if (public := public_agent_file(item)) is not None
        ]
        answer = _agent_answer(result)
        if is_upstream_document and public_files:
            answer = "教学文档草稿已生成，可打开预览或下载。"
        if (job.payload or {}).get("chatBackend") == "upstream" and result.get("toolProposals"):
            if tool_proposals:
                answer = "请核对下方操作和参数，审批通过后才会提交。\n\n" + answer
            else:
                answer = "建议操作未通过课程范围或参数校验，本轮没有提交变更。\n\n" + answer
        if refinement:
            answer = (
                f"已结合原始要求和 {len(refinement['feedback'])} 次修改，准备第 {refinement['round']} 轮的三个新方案。"
                "可以查看每个方案的详细提示词，选择后正式生成；也可以继续补充修改要求，再由你决定。"
            )
        if raw_generation_options and generation_options is None and job.dojo_id is None:
            answer = (
                "我还不能安全地开始生成，因为目标课程或章节没有通过权限与存在性校验。"
                "请用自然语言明确目标课程和章节；如果面向整门课程，请直接说明“整个课程”。"
                "当前附件会继续保留在这次对话中。"
            )
        coverage = result.get("materialModelCoverage")
        if coverage and coverage["missingMaterialCount"]:
            answer = (
                f"本轮模型收到了 {coverage['includedMaterialCount']} 份资料，共需查阅 "
                f"{coverage['expectedMaterialCount']} 份，尚有 {coverage['missingMaterialCount']} 份未纳入。"
                "如需覆盖全部资料，请分批引用后重试。\n\n" + answer
            )
        message = None
        if job.thread_id:
            harness_managed = bool((job.payload or {}).get("harnessVersion"))
            message = _agent_message_for_job(job)
            if message is None:
                message = TeachingAgentMessages(
                    thread_id=job.thread_id,
                    user_id=job.owner_id,
                    role="assistant",
                    content=answer,
                    metadata_json={},
                )
                db.session.add(message)
                db.session.flush()
            message.content = answer
            message.metadata_json = {
                "pending": False,
                "presentation": "answer",
                "jobId": job.id,
                "jobKind": job.kind,
                "jobStatus": "SUCCEEDED",
                "executionMode": mode,
                "intentDecision": result.get("intentDecision"),
                "suggestions": result.get("suggestions") or [],
                "selectedSkills": result.get("selectedSkills") or [],
                "plan": result.get("plan") or [],
                "interaction": result.get("interaction") or {},
                "questions": result.get("questions") or [],
                "promptManifest": result.get("promptManifest") or [],
                "files": public_files,
                **({"materialModelCoverage": coverage} if coverage is not None else {}),
                **material_reads,
                "requiresAction": bool(
                    result.get("requiresAction") or tool_proposals or generation_options
                ),
                "toolProposals": tool_proposals,
                "generationOptions": generation_options,
                "generationRound": int(refinement["round"]) if refinement else 1,
                "refinementSourceMessageId": refinement["sourceMessageId"] if refinement else None,
                "agentLoopDepth": int(agent_loop.get("depth") or 0),
                "agentLoopTrace": agent_loop.get("trace") or [],
                "agentRootJobId": str(agent_loop.get("rootJobId") or job.id),
                "harnessManaged": harness_managed,
                "taskListHidden": bool((job.payload or {}).get("harnessInternal")),
            }
            if harness_managed and tool_proposals and not generation_options and not result.get("questions"):
                driver, _ = enqueue_job(
                    owner_id=job.owner_id, thread_id=job.thread_id, dojo_id=job.dojo_id,
                    module_index=job.module_index, kind="agent.advance",
                    idempotency_key=f"agent-advance:{job.id}",
                    payload={"sourceMessageId": message.id, "harnessInternal": True, "taskListHidden": True,
                             "harnessRootJobId": str(agent_loop.get("rootJobId") or job.id),
                             "harnessStepJobId": job.id,
                             "waitForJobIds": [job.id]},
                    priority=70, commit=False, publish=False,
                )
                job.payload = {**(job.payload or {}), "harnessNextJobId": driver.id}
                message.metadata_json = {**message.metadata_json, "harnessExecution": {"state": "queued", "jobId": driver.id}}
                from .tool_plan import freeze_plan
                freeze_plan(message, source_job=job, driver=driver)
            elif generation_options:
                from .tool_plan import freeze_plan
                freeze_plan(message, source_job=job)
        for card in ConversationCards.query.filter_by(
            object_type="job", object_id=job.id
        ).all():
            db.session.delete(card)
        return {
            "answer": answer,
            **({"materialModelCoverage": coverage} if coverage is not None else {}),
            **material_reads,
            "executionMode": mode,
            "intentDecision": result.get("intentDecision"),
            "suggestions": result.get("suggestions") or [],
            "requiresAction": bool(
                result.get("requiresAction") or tool_proposals or generation_options
            ),
            "toolProposals": tool_proposals,
            "generationOptions": generation_options,
            "selectedSkills": result.get("selectedSkills") or [],
            "plan": result.get("plan") or [],
            "files": stored_files,
            "agentLoop": agent_loop,
            "interaction": result.get("interaction") or {},
            "questions": result.get("questions") or [],
            "promptManifest": result.get("promptManifest") or [],
        }

    if job.kind in {"candidate.generate", "self.candidate.generate"}:
        debate_request = ordinary_debate_candidate.prepare(job, lock=True) if job.kind == "candidate.generate" else None
        if debate_request is not None:
            if debate_request != prepared:
                raise PermanentJobError("普通辩论候选的资料版本已变化，请重新发起。")
            ordinary_debate_candidate.validate_result(debate_request, result)
        candidate_set = TeachingCandidateSets.query.filter_by(
            id=job.payload.get("candidateSetId"),
            owner_id=job.owner_id,
        ).first()
        if candidate_set is None:
            raise PermanentJobError("Candidate set no longer exists")
        generation_report = result.get("generationReport")
        if isinstance(generation_report, dict):
            candidate_set.request_json = {
                **(candidate_set.request_json or {}),
                "generationReport": scrub_payload(generation_report),
            }
        invocation = (
            ModelInvocations.query.filter_by(job_id=job.id, status="SUCCEEDED")
            .order_by(ModelInvocations.created.desc())
            .first()
        )
        if debate_request is not None:
            ordinary_debate_candidate.require_invocation(job, debate_request, invocation)
        rows = replace_generated_candidates(candidate_set, result.get("candidates"))
        cards = ConversationCards.query.filter_by(
            object_type="candidate_set", object_id=candidate_set.id
        ).all()
        generation_mode = str(
            (candidate_set.request_json or {}).get("generationMode")
            or ("single" if len(rows) == 1 else "multiple")
        )
        for card in cards:
            card.card_type = "candidate_set"
            card.state = {
                "status": "READY",
                "kind": candidate_set.kind,
                "candidateCount": len(rows),
                "generationMode": generation_mode,
                "generationReason": (candidate_set.request_json or {}).get(
                    "generationReason"
                ),
                "jobId": job.id,
                "sourceCoverage": len(candidate_set.source_refs or []),
                "qualityCheck": "DISTINCT_CANDIDATES_PASS",
                "modelRoute": invocation.route if invocation else None,
                "actualModel": invocation.actual_model if invocation else None,
                "degraded": bool(invocation.degraded) if invocation else False,
                "generationReport": scrub_payload(generation_report)
                if isinstance(generation_report, dict)
                else None,
                "updated": datetime.datetime.utcnow().isoformat() + "Z",
            }
            card.actions = ["compare", "select", "regenerate"]
        materialized_result = {}
        if (
            generation_mode == "single"
            and len(rows) == 1
            and candidate_set.self_workspace_id is None
        ):
            user = Users.query.filter_by(id=job.owner_id).first()
            if user is None:
                raise PermanentJobError("Artifact owner no longer exists")
            artifact, revision = materialize_candidate(rows[0].id, user, commit=False)
            materialization_job, _ = enqueue_job(
                owner_id=job.owner_id,
                kind="artifact.materialize",
                idempotency_key=(f"candidate-materialize:{job.owner_id}:{rows[0].id}"),
                payload={
                    "artifactId": artifact.id,
                    "candidateSetId": candidate_set.id,
                    "parentGenerationJobId": job.id,
                    "expectedRevision": revision.revision,
                    "artifactType": artifact.artifact_type,
                    "title": artifact.title,
                    "plan": revision.content,
                    "requestPrompt": candidate_request_prompt(candidate_set),
                    "sourceRefs": list(candidate_set.source_refs or []),
                    "allowDegraded": bool((job.payload or {}).get("allowDegraded")),
                },
                dojo_id=artifact.dojo_id,
                module_index=artifact.module_index,
                thread_id=candidate_set.thread_id,
                priority=25,
            )
            artifact = TeachingArtifacts.query.filter_by(id=artifact.id).first()
            if materialization_job.status in {
                "QUEUED",
                "RUNNING",
                "CANCEL_REQUESTED",
            }:
                artifact.status = "GENERATING"
            for card in cards:
                card.state = {
                    **(card.state or {}),
                    "status": "GENERATING",
                    "artifactId": artifact.id,
                    "materializationJobId": materialization_job.id,
                }
                card.actions = ["open"]
            materialized_result = {
                "artifactId": artifact.id,
                "materializationJobId": materialization_job.id,
            }
            db.session.commit()
        if job.action_id:
            action = TeachingAgentActions.query.filter_by(id=job.action_id).first()
            if action:
                action.result = {
                    "jobId": job.id,
                    "candidateSetId": candidate_set.id,
                    **materialized_result,
                }
                if materialized_result:
                    action.status = "PENDING"
                    action.completed = None
                else:
                    action.status = "SUCCEEDED"
                    action.completed = datetime.datetime.utcnow()
        return {
            "candidateSetId": candidate_set.id,
            "candidateCount": len(result["candidates"]),
            "generationMode": generation_mode,
            **(
                {"generationReport": scrub_payload(generation_report)}
                if isinstance(generation_report, dict)
                else {}
            ),
            **materialized_result,
        }

    if job.kind == "artifact.revise":
        artifact = TeachingArtifacts.query.filter_by(
            id=job.payload.get("artifactId"),
            owner_id=job.owner_id,
        ).first()
        user = Users.query.filter_by(id=job.owner_id).first()
        if artifact is None or user is None:
            raise PermanentJobError("Artifact or owner no longer exists")
        expected_revision = int(job.payload.get("expectedRevision"))
        revision_content = result.get("content")
        pinned_layout = ordinary_slide_layout.pinned(job.payload or {})
        pinned_notes = ("ordinarySlideNotes" in (job.payload or {})
                        or (job.payload or {}).get("revisionBackend") == "ordinary-slide-notes")
        pinned_debate = "ordinaryDebate" in (job.payload or {})
        pinned_lesson_revision = "ordinaryLessonPlanRevisionModel" in (job.payload or {})
        if pinned_lesson_revision:
            revision_content = ordinary_lesson_plan_revision.content_for_save(job, result)
            revision = None
        elif pinned_debate:
            revision_content = ordinary_debate.content_for_save(job, result)
            revision = None
        elif pinned_notes:
            source, slide, page, _, original, operation = ordinary_slide_notes.prepare(job, job.payload, lock=True)
            revision_content = ordinary_slide_notes.revised_content(
                source, slide, page, result.get("speakerNotes"), original, operation,
            )
            revision = None
        elif pinned_layout:
            ordinary_slide_layout.prepare(job, job.payload, lock=True)
            revision = None
        else:
            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                parent_revision=expected_revision,
                content_hash=content_hash(revision_content),
                created_by=user.id,
            ).first()
        if revision is None:
            revision = create_revision(
                artifact,
                user,
                expected_revision=expected_revision,
                instruction=str(job.payload.get("instruction") or ""),
                content=revision_content,
                **({"commit": False} if pinned_layout or pinned_notes or pinned_debate or pinned_lesson_revision else {}),
            )
        invocation = (
            ModelInvocations.query.filter_by(job_id=job.id, status="SUCCEEDED")
            .order_by(ModelInvocations.created.desc())
            .first()
        )
        if pinned_debate:
            ordinary_debate.require_invocation(job, invocation)
        if pinned_layout or pinned_notes or pinned_lesson_revision:
            if pinned_lesson_revision:
                expected_route = UPSTREAM_LESSON_PLAN_REVISION_ROUTE
                expected_model = job.payload["ordinaryLessonPlanRevisionModel"]
            elif pinned_notes:
                expected_route = UPSTREAM_SLIDE_NOTES_ROUTE
                expected_model = ordinary_slide_notes.model(job.payload)
            else:
                expected_route = (UPSTREAM_DECK_REVISION_ROUTE if ordinary_slide_layout.deck_pinned(job.payload)
                                  else UPSTREAM_SLIDE_LAYOUT_ROUTE)
                expected_model = ordinary_slide_layout.model(job.payload)
            if (invocation is None or invocation.route != expected_route
                    or invocation.actual_model != expected_model or invocation.degraded):
                raise PermanentJobError("教学成品修订缺少可核验的模型用量回执。")
        if invocation:
            invocation.artifact_revision_id = revision.id
            revision.validation = {
                "status": "GENERATED",
                "modelRoute": invocation.route,
                "actualModel": invocation.actual_model,
                "degraded": invocation.degraded,
            }
        return {
            "artifactId": artifact.id,
            "revisionId": revision.id,
            "revision": revision.revision,
        }

    if job.kind == "artifact.materialize":
        artifact = TeachingArtifacts.query.filter_by(
            id=job.payload.get("artifactId"),
            owner_id=job.owner_id,
        ).first()
        user = Users.query.filter_by(id=job.owner_id).first()
        if artifact is None or user is None:
            raise PermanentJobError("Artifact or owner no longer exists")
        instruction = f"global agent materialization job {job.id}"
        existing = TeachingArtifactRevisions.query.filter_by(
            artifact_id=artifact.id,
            instruction=instruction,
        ).first()
        pinned_debate = "ordinaryDebate" in (job.payload or {})
        native_courseware = course_policy.classify(job.kind, job.payload or {}) == "slide-deck"
        content = ordinary_debate.content_for_save(job, result) if pinned_debate else result.get("content")
        if existing:
            return {
                "artifactId": artifact.id,
                "revisionId": existing.id,
                "revision": existing.revision,
            }
        scoped = ordinary_lesson_plan.pinned(job.payload or {})
        if scoped:
            ordinary_lesson_plan.prepare(job, job.payload)
        revision = create_revision(
            artifact,
            user,
            expected_revision=int(job.payload.get("expectedRevision")),
            instruction=instruction,
            content=content,
            commit=not (scoped or pinned_debate or native_courseware),
        )
        artifact = TeachingArtifacts.query.filter_by(id=artifact.id).first()
        artifact.status = "READY"
        invocation = (
            ModelInvocations.query.filter_by(job_id=job.id, status="SUCCEEDED")
            .order_by(ModelInvocations.created.desc())
            .first()
        )
        if pinned_debate:
            ordinary_debate.require_invocation(job, invocation)
        if invocation:
            invocation.artifact_revision_id = revision.id
        revision.validation = {
            **(result.get("validation") or {"status": "GENERATED"}),
            **(
                {
                    "modelRoute": invocation.route,
                    "actualModel": invocation.actual_model,
                    "degraded": invocation.degraded,
                }
                if invocation
                else {}
            ),
        }
        candidate = TeachingArtifactCandidates.query.filter_by(
            id=artifact.candidate_id
        ).first()
        candidate_set = (
            TeachingCandidateSets.query.filter_by(id=candidate.candidate_set_id).first()
            if candidate
            else None
        )
        if candidate_set and candidate_set.thread_id:
            next_action = (
                "打开成品卡片，在课件工作室分步演示、编辑和保存。"
                if native_courseware
                else "可以打开详情预览、继续用自然语言修改，或提交发布。"
            )
            message = TeachingAgentMessages(
                thread_id=candidate_set.thread_id,
                user_id=job.owner_id,
                role="assistant",
                content=f"“{artifact.title}”已生成完成。{next_action}",
                metadata_json={"jobId": job.id, "artifactId": artifact.id},
            )
            db.session.add(message)
            db.session.flush()
            db.session.add(
                ConversationCards(
                    message_id=message.id,
                    card_type="artifact",
                    object_type="artifact",
                    object_id=artifact.id,
                    revision_id=revision.id,
                    state={
                        "status": "READY",
                        "artifactType": artifact.artifact_type,
                        **({"title": artifact.title} if native_courseware else {}),
                        "revision": revision.revision,
                        "sourceCoverage": len(revision.source_refs or []),
                        "qualityCheck": (revision.validation or {}).get("status"),
                        "modelRoute": invocation.route if invocation else None,
                        "actualModel": invocation.actual_model if invocation else None,
                        "degraded": bool(invocation.degraded) if invocation else False,
                        "updated": datetime.datetime.utcnow().isoformat() + "Z",
                    },
                    actions=["open"] if native_courseware else ["open", "revise", "validate", "request-publish"],
                )
            )
        db.session.commit()
        return {
            "artifactId": artifact.id,
            "revisionId": revision.id,
            "revision": revision.revision,
        }

    if job.kind == "material.analyze":
        material = TeachingMaterials.query.filter_by(
            id=job.payload.get("materialId"), owner_id=job.owner_id
        ).first()
        revision = TeachingMaterialRevisions.query.filter_by(
            id=job.payload.get("revisionId"),
            material_id=material.id if material else None,
        ).first()
        if not material or not revision:
            raise PermanentJobError("Material revision no longer exists")
        chunks = result.get("chunks") or []
        analysis = result.get("analysis") or {}
        coverage = analysis.get("coverage") if isinstance(analysis, dict) else None
        total_characters = (
            sum(len(str(chunk.get("content") or "")) for chunk in chunks)
            if isinstance(chunks, list)
            else 0
        )
        if (
            not isinstance(chunks, list)
            or not chunks
            or not isinstance(coverage, dict)
            or coverage.get("complete") is not True
            or coverage.get("analysisVersion") not in {
                MATERIAL_INDEX_VERSION, MATERIAL_ANALYSIS_VERSION
            }
            or int(coverage.get("indexedCharacters") if coverage.get("analysisVersion") == MATERIAL_INDEX_VERSION else coverage.get("analyzedCharacters") or 0) < total_characters
            or int(coverage.get("extractedCharacters") or 0) > int(
                coverage.get("indexedCharacters") if coverage.get("analysisVersion") == MATERIAL_INDEX_VERSION else coverage.get("analyzedCharacters") or 0
            )
        ):
            raise PermanentJobError(
                "Global agent runtime returned an incomplete material analysis"
            )
        TeachingMaterialChunks.query.filter_by(revision_id=revision.id).delete()
        for ordinal, chunk in enumerate(chunks):
            db.session.add(
                TeachingMaterialChunks(
                    revision_id=revision.id,
                    ordinal=ordinal,
                    source_type=str(chunk.get("sourceType") or "document")[:32],
                    source_locator=chunk.get("sourceLocator") or {},
                    content=str(chunk.get("content") or ""),
                    metadata_json=chunk.get("metadata") or {},
                )
            )
        revision.status = "READY"
        revision.metadata_json = {
            **(revision.metadata_json or {}),
            "analysis": analysis,
        }
        latest_revision_id = (
            db.session.query(TeachingMaterialRevisions.id)
            .filter_by(material_id=material.id)
            .order_by(TeachingMaterialRevisions.revision.desc())
            .limit(1)
            .scalar()
        )
        if latest_revision_id == revision.id:
            material.status = "READY"
        if coverage.get("analysisVersion") == MATERIAL_INDEX_VERSION and not course_policy.configured():
            enqueue_job(
                owner_id=job.owner_id,
                kind="material.enrich",
                idempotency_key=(
                    f"material-enrich:{job.owner_id}:{material.id}:{revision.id}"
                ),
                payload={**(job.payload or {}), "taskListHidden": True},
                dojo_id=job.dojo_id,
                priority=150,
                max_attempts=2,
                publish=False,
                commit=False,
            )
        return {
            "materialId": material.id,
            "revisionId": revision.id,
            "chunkCount": len(chunks),
            "analysis": result.get("analysis") or {},
        }

    if job.kind == "material.enrich":
        material = TeachingMaterials.query.filter_by(
            id=job.payload.get("materialId"), owner_id=job.owner_id
        ).first()
        revision = TeachingMaterialRevisions.query.filter_by(
            id=job.payload.get("revisionId"),
            material_id=material.id if material else None,
        ).first()
        if material is None or revision is None:
            raise PermanentJobError("Material revision no longer exists")
        analysis = result.get("analysis") or {}
        coverage = analysis.get("coverage") if isinstance(analysis, dict) else None
        if not isinstance(coverage, dict) or coverage.get("complete") is not True or coverage.get("analysisVersion") != MATERIAL_ANALYSIS_VERSION:
            raise PermanentJobError("Background material enrichment is incomplete")
        if revision.status == "READY":
            revision.metadata_json = {
                **(revision.metadata_json or {}), "analysis": analysis
            }
        return {"materialId": material.id, "revisionId": revision.id,
                "enriched": revision.status == "READY"}

    # Session/scenario pre-generation results are durable in the job until an
    # explicit teacher action materializes or publishes them.
    return result


def _execute_local_job(job):
    """Execute native 玄甲 work through the same recoverable queue.

    The compatibility authoring record remains the detailed source of stage
    progress while ``TeachingJobs`` supplies durable dispatch, ownership,
    retry/cancellation and a unified operations view.
    """
    if job.kind == "learning.solution":
        run_id = job.payload.get("solutionRunId")
        attempt_count = int(job.attempt_count or 0)
        max_attempts = max(1, int(job.max_attempts or 1))
        if not run_id:
            raise PermanentJobError("Missing solution validation run id")
        from ..learning.solution_agent import _run_solution_agent
        from ..models import LearningSolutionRuns

        run = LearningSolutionRuns.query.filter_by(id=run_id).first()
        if run is None:
            raise PermanentJobError("Solution validation run no longer exists")
        if attempt_count > 1 and _reset_native_solution_compatibility_run(run):
            db.session.commit()
        _run_solution_agent(current_app._get_current_object(), run_id)
        run = LearningSolutionRuns.query.filter_by(id=run_id).first()
        if run is None:
            raise PermanentJobError("Solution validation run no longer exists")
        if run.status != "VERIFIED":
            retryable_error = _native_solution_retryable_error(run)
            if retryable_error and attempt_count < max_attempts:
                _reset_native_solution_compatibility_run(run)
                db.session.commit()
                raise RetryableJobError(retryable_error)
            failure = run.error or "Native solution validation failed"
            if retryable_error:
                failure = (
                    f"{retryable_error} 自动重试次数已用尽，"
                    "请检查模型服务后手动重试。"
                )
            raise PermanentJobError(failure)
        return {
            "solutionRunId": run.id,
            "status": run.status,
            "challengeId": run.challenge_id,
        }

    if job.kind != "learning.authoring":
        raise PermanentJobError(f"Unsupported local job kind: {job.kind}")

    # The compatibility authoring runner commits/rolls back its own session
    # several times. Snapshot all durable job fields before calling it so a
    # failed legacy run cannot leave this outer worker holding a detached ORM
    # instance and obscure the original error.
    job_payload = dict(job.payload or {})
    outer_job_id = job.id
    job_owner_id = job.owner_id
    job_action_id = job.action_id
    attempt_count = int(job.attempt_count or 0)
    max_attempts = max(1, int(job.max_attempts or 1))
    legacy_job_id = job_payload.get("legacyJobId")
    if not legacy_job_id:
        raise PermanentJobError("Missing legacy authoring job id")

    # Import lazily to avoid a module cycle while Flask registers namespaces.
    from ..api.v1.learning import AuthoringJobCanceled, _run_authoring_job
    from ..models import LearningAuthoringJobs

    def renew_outer_lease(**progress):
        outer = TeachingJobs.query.filter_by(id=outer_job_id).first()
        if not _native_outer_job_is_active(outer):
            if outer is None:
                raise AuthoringJobCanceled("Task was removed during native authoring")
            raise AuthoringJobCanceled("Task cancellation requested")
        now = datetime.datetime.utcnow()
        legacy_progress = max(0, min(100, int(progress.get("progress") or 0)))
        outer.progress = max(
            int(outer.progress or 0),
            min(84, 20 + legacy_progress * 64 // 100),
        )
        outer.stage = f"native-{str(progress.get('stage') or 'authoring')[:57]}"
        native_status = str(progress.get("status") or "RUNNING")[:24].upper()
        native_message = str(
            progress.get("message")
            or progress.get("label")
            or progress.get("stage")
            or "题目生成阶段已更新"
        )[:8000]
        outer.updated = now
        outer.heartbeat = now
        # A native authoring stage can contain several bounded Pro repair and
        # re-review calls before the compatibility runner emits its next
        # progress event.  Give this specific nested job a longer lease so a
        # second worker cannot reclaim it while the first one is still inside
        # that bounded stage.
        outer.lease_expires = now + datetime.timedelta(seconds=AUTHORING_LEASE_SECONDS)
        latest_event = (
            TeachingJobEvents.query.filter_by(job_id=outer.id)
            .order_by(TeachingJobEvents.sequence.desc())
            .first()
        )
        if _should_append_native_progress_event(
            latest_event,
            outer.stage,
            native_status,
            native_message,
        ):
            details = (
                dict(progress.get("details"))
                if isinstance(progress.get("details"), dict)
                else {}
            )
            append_job_event(
                outer,
                outer.stage,
                native_status,
                native_message,
                {
                    **details,
                    "label": str(progress.get("label") or "")[:240],
                    "progress": int(outer.progress or 0),
                    "nativeProgress": legacy_progress,
                    "nativeStage": str(progress.get("stage") or "authoring")[:80],
                },
            )
        db.session.commit()

    legacy = LearningAuthoringJobs.query.filter_by(id=legacy_job_id).first()
    if legacy is None:
        raise PermanentJobError("Authoring job no longer exists")
    if legacy.status == "CANCELED":
        raise JobCanceled("Native authoring task was canceled")
    if attempt_count > 1 and _reset_native_authoring_compatibility_job(legacy):
        db.session.commit()

    try:
        _run_authoring_job(
            current_app._get_current_object(),
            legacy_job_id,
            progress_observer=renew_outer_lease,
        )
    except AuthoringJobCanceled as exc:
        raise JobCanceled(str(exc)) from exc
    legacy = LearningAuthoringJobs.query.filter_by(id=legacy_job_id).first()
    if legacy is None:
        raise PermanentJobError("Authoring job no longer exists")
    if legacy.status == "CANCELED":
        raise JobCanceled("Native authoring task was canceled")
    if legacy.status != "COMPLETED":
        retryable_error = _native_authoring_retryable_error(legacy)
        if retryable_error and attempt_count < max_attempts:
            # Keep the artifact/action in their in-flight state.  The outer
            # worker will persist QUEUED and re-publish this same idempotent
            # job; marking either object failed here would make a transient
            # model outage look terminal to the teacher.
            _reset_native_authoring_compatibility_job(legacy)
            db.session.commit()
            raise RetryableJobError(retryable_error)

        failure = legacy.error or "Native authoring validation failed"
        if retryable_error:
            failure = (
                f"{retryable_error} 自动重试次数已用尽，"
                "请检查模型服务后手动重试。"
            )
        artifact_id = job_payload.get("artifactId")
        action_id = job_payload.get("actionId") or job_action_id
        if artifact_id:
            artifact = TeachingArtifacts.query.filter_by(
                id=artifact_id,
                owner_id=job_owner_id,
            ).first()
            if artifact:
                artifact.status = "VALIDATION_FAILED"
        if action_id:
            action = TeachingAgentActions.query.filter_by(id=action_id).first()
            if action:
                action.status = "FAILED"
                action.error = _safe_error(failure)
                action.completed = datetime.datetime.utcnow()
        db.session.commit()
        raise PermanentJobError(failure)
    if not legacy.draft_id:
        raise PermanentJobError(
            "题目验证流程已结束，但草稿结果没有成功保存；任务不会被标记为完成。"
        )

    artifact_id = job_payload.get("artifactId")
    action_id = job_payload.get("actionId") or job_action_id
    draft = LearningDrafts.query.filter_by(id=legacy.draft_id).first()
    draft_spec = draft.spec if draft and isinstance(draft.spec, dict) else {}
    draft_title = str(
        draft_spec.get("name")
        or job_payload.get("title")
        or legacy.title
        or "CTF 实践题"
    )[:240]
    draft_summary = str(
        draft_spec.get("description")
        or (draft.brief if draft else "")
        or "题目草稿已生成并通过可用性检查。"
    )[:500]
    if artifact_id:
        artifact = TeachingArtifacts.query.filter_by(
            id=artifact_id,
            owner_id=job_owner_id,
        ).first()
        if artifact:
            revision = TeachingArtifactRevisions.query.filter_by(
                artifact_id=artifact.id,
                revision=artifact.current_revision,
            ).first()
            validation = {
                "status": "PASS",
                "nativeDraftId": legacy.draft_id,
                "legacyJobId": legacy.id,
                "validatedAt": datetime.datetime.utcnow().isoformat() + "Z",
            }
            if revision:
                revision.validation = validation
            artifact.status = "READY_TO_PUBLISH"
        if action_id:
            action = TeachingAgentActions.query.filter_by(id=action_id).first()
            if action:
                action.status = "AWAITING_APPROVAL"
                action.result = {
                    **(action.result or {}),
                    "draftId": legacy.draft_id,
                    "legacyJobId": legacy.id,
                    "validation": "PASS",
                }
    elif action_id:
        action = TeachingAgentActions.query.filter_by(id=action_id).first()
        if action:
            action.status = "SUCCEEDED"
            action.result = {
                **(action.result or {}),
                "draftId": legacy.draft_id,
                "legacyJobId": legacy.id,
                "validation": "PASS",
                "title": draft_title,
            }
            action.error = None
            action.completed = datetime.datetime.utcnow()
    return {
        "legacyJobId": legacy.id,
        "draftId": legacy.draft_id,
        "status": legacy.status,
        "title": draft_title,
        "summary": draft_summary,
        "validation": "PASS",
    }


def _execute_courseware_quiz_job(job):
    """Execute a delegated courseware quiz generation job on a teaching worker."""
    from ..courseware_quiz import CoursewareQuizError
    from ..coursework import generate_assignment_payload
    from .scope import ScopeError, dojo_for_user

    if course_policy.configured() and not course_policy.enabled(job.dojo_id):
        return {"scopeError": "Courseware generation is not available for this course"}
    owner = Users.query.filter_by(id=job.owner_id, banned=False).first()
    dojo = Dojos.query.filter_by(dojo_id=job.dojo_id).first()
    if owner is None or dojo is None:
        return {"scopeError": "Courseware generation is not available for this course"}
    req = (job.payload or {}).get("coursewareQuizRequest")
    if not isinstance(req, dict):
        return {"valueError": "Invalid courseware quiz request"}
    try:
        dojo_for_user(owner, dojo.dojo_id, teacher=True)
        generated = generate_assignment_payload(req, dojo, user=owner)
        return {"payload": generated}
    except CoursewareQuizError as exc:
        report = {
            key: exc.report[key]
            for key in ("requestedCount", "acceptedCount", "rounds")
            if key in (exc.report or {})
        }
        return {
            "coursewareError": {
                "code": exc.code,
                "message": str(exc),
                "report": report,
            }
        }
    except ScopeError as exc:
        return {"scopeError": str(exc)}
    except ValueError as exc:
        return {"valueError": str(exc)}
