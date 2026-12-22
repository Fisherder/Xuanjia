"""Shared job constants, errors, Redis liveness, and validation helpers."""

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


logger = logging.getLogger(__name__)


# Keep latency-sensitive classroom work separate from native authoring.  A
# single native challenge can spend several minutes building, repairing and
# independently reviewing its package; putting it in the same Redis stream as
# material analysis made an unrelated teacher wait behind that work.
#
# ``STREAM`` intentionally retains the historical name so existing generic
# consumers and already-published messages remain compatible.  Dedicated
# native work is published to ``AUTHORING_STREAM`` and consumed by its own
# worker pool.
STREAM = "teaching:jobs"


CODING_STREAM = "teaching:coding-review"


AUTHORING_STREAM = "teaching:authoring"


MATERIAL_INDEX_STREAM = "teaching:material-index"


MATERIAL_STREAM = "teaching:materials"
GRADING_STREAM = "teaching:grading"
GRADING_BATCH_STREAM = "teaching:grading-batch"


SUPPORTED_STREAMS = (STREAM, CODING_STREAM, AUTHORING_STREAM, MATERIAL_INDEX_STREAM, MATERIAL_STREAM, GRADING_STREAM, GRADING_BATCH_STREAM)


JOB_DONE_KEY_PREFIX = "teaching:job:done:"


GROUP = "teaching-workers"


AUTHORING_JOB_KINDS = frozenset({"learning.authoring", "learning.solution", "agent.command.publish", "agent.command.image-pull", "agent.command.tool-authoring", "agent.command.cleanup"})


LEASE_SECONDS = max(300, int(os.getenv("TEACHING_JOB_LEASE_SECONDS") or "900"))


AUTHORING_LEASE_SECONDS = max(
    LEASE_SECONDS,
    int(os.getenv("TEACHING_AUTHORING_LEASE_SECONDS") or "3600"),
)


WORKER_LIVENESS_KEY_PREFIX = "teaching:workers:alive:"


WORKER_LIVENESS_INTERVAL_SECONDS = max(
    5,
    int(os.getenv("TEACHING_WORKER_LIVENESS_INTERVAL_SECONDS") or "15"),
)


WORKER_LIVENESS_TTL_SECONDS = max(
    60,
    WORKER_LIVENESS_INTERVAL_SECONDS * 3,
    int(os.getenv("TEACHING_WORKER_LIVENESS_TTL_SECONDS") or "90"),
)


# A compose replacement briefly removes the local Agent Runtime before its new
# container starts listening.  Retrying a refused TCP connection here is safe:
# no HTTP request reached the runtime, so it cannot duplicate a generation.
# Keep this bounded and local to one leased job rather than immediately
# republishing the job until its durable attempt budget is exhausted.
AGENT_RUNTIME_CONNECT_RETRY_DELAYS_SECONDS = (1, 2, 4, 8)


AGENT_TOOL_SCHEMAS = {
    "generation.start": ("R1", {"sourceMessageId", "optionId"}),
    "module.inquiry": ("R1", {"moduleIndex", "spec"}),
    "dojo.select": ("R0", {"referenceId", "moduleIndex"}),
    "course.list": ("R0", set()),
    "course.read": ("R0", set()),
    "course.open": ("R0", set()),
    "course.studio": ("R0", set()),
    "course.settings": ("R0", set()),
    "course.members": ("R0", set()),
    "course.create": (
        "R3",
        {
            "name",
            "slug",
            "description",
            "access",
            "initialModuleName",
            "initialModuleId",
        },
    ),
    "course.update": (
        "R3",
        {"name", "description", "access", "showScoreboard"},
    ),
    "course.sync": ("R3", set()),
    "course.promote": ("R3", set()),
    "course.delete": ("R3", set()),
    "course.member.add": ("R3", {"username", "role"}),
    "course.member.remove": ("R3", {"username"}),
    "module.open": ("R0", {"moduleIndex"}),
    "module.create": ("R3", {"id", "name", "description"}),
    "module.update": (
        "R3",
        {
            "moduleIndex",
            "id",
            "name",
            "description",
            "showChallenges",
            "showScoreboard",
        },
    ),
    "module.delete": ("R3", {"moduleIndex"}),
    "challenge.open": ("R0", {"moduleIndex", "challengeId"}),
    "challenge.generate": (
        "R1",
        {
            "moduleIndex",
            "brief",
            "challengeCount",
            "difficulty",
            "constraints",
        },
    ),
    "challenge.revise": ("R1", {"draftIds", "instruction"}),
    "challenge.publish": ("R3", {"draftId"}),
    "challenge.delete": (
        "R3",
        {"moduleIndex", "challengeId"},
    ),
    "assignment.list": ("R0", set()),
    "assignment.read": ("R0", {"assignmentId"}),
    "assignment.submissions": ("R0", {"assignmentId"}),
    "assignment.generate": (
        "R1",
        {
            "prompt",
            "title",
            "kind",
            "moduleIndex",
            "questionCount",
            "questionTypes",
            "difficulty",
            "availableFrom",
            "dueAt",
            "challengeIds",
            "allowLate",
            "allowResubmit",
            "passPercent",
        },
    ),
    "assignment.update": (
        "R3",
        {
            "assignmentId",
            "title",
            "kind",
            "description",
            "instructions",
            "moduleIndex",
            "availableFrom",
            "dueAt",
            "settings",
            "items",
        },
    ),
    "assignment.publish": ("R3", {"assignmentId"}),
    "assignment.close": ("R3", {"assignmentId"}),
    "assignment.delete": ("R3", {"assignmentId"}),
    "assignment.grade.override": (
        "R3",
        {"assignmentId", "submissionId", "score", "feedback"},
    ),
    "progress.read": ("R0", set()),
    "material.list": ("R0", set()),
    "material.add_to_module": (
        "R2",
        {"materialId", "referenceId", "moduleIndex", "name"},
    ),
    "material.apply_chapters": ("R3", {"materialId", "chapterIndexes"}),
    "candidate.generate": (
        "R1",
        {"prompt", "artifactType", "candidateCount", "sourceRefs"},
    ),
    "candidate.compare": ("R0", {"candidateSetId"}),
    "artifact.list": ("R0", set()),
    "artifact.open": ("R0", {"artifactId"}),
    "artifact.revise": (
        "R2",
        {"artifactId", "expectedRevision", "instruction"},
    ),
    "artifact.validate": ("R2", {"artifactId", "expectedRevision"}),
    "artifact.request_publish": ("R3", {"artifactId", "expectedRevision"}),
    "job.list": ("R0", set()),
    "job.retry": ("R1", {"jobId", "idempotencyKey"}),
    "approval.list": ("R0", set()),
    "approval.approve": ("R3", {"actionId"}),
    "approval.reject": ("R3", {"actionId"}),
    "skill.list": ("R0", set()),
    "skill.read": ("R0", {"name"}),
    "skill.create": (
        "R1",
        {"name", "description", "instructions", "references", "skillMarkdown", "modelInvocable", "userInvocable"},
    ),
    "skill.update": (
        "R1",
        {"name", "description", "instructions", "references", "enabled", "skillMarkdown", "modelInvocable", "userInvocable"},
    ),
    "skill.toggle": ("R1", {"name", "enabled"}),
    "skill.import": ("R1", {"name"}),
    "skill.delete": ("R2", {"name"}),
}


class JobCanceled(RuntimeError):
    pass


class JobLeaseLost(RuntimeError):
    """A superseded worker must leave the new execution untouched."""


class PermanentJobError(RuntimeError):
    pass


class RetryableJobError(RuntimeError):
    """A bounded transient failure that should return to the durable queue."""

    pass


UPSTREAM_APPROVED_TEACHING_TOOLS = {
    "course.create", "course.update", "module.create", "module.update", "material.add_to_module",
}


GENERATION_OPTION_TOOLS = {"candidate.generate", "challenge.generate"}


GENERATION_OPTION_ARTIFACT_TYPES = {
    "slide-deck",
    "attack-defense-scene",
    "simulation",
    "debate",
    "roleplay",
    "ctf-challenge",
}


def _stream_for_job_kind(kind):
    """Return the queue that can make progress without starving other work."""

    if kind == "coding.review":
        return CODING_STREAM
    if kind == "material.analyze":
        return MATERIAL_INDEX_STREAM
    if kind == "material.enrich":
        return MATERIAL_STREAM
    if str(kind or "").startswith("grading."):
        from ..grading.worker_handlers import stream_for_grading_job_kind
        return stream_for_grading_job_kind(str(kind)) or GRADING_STREAM
    return AUTHORING_STREAM if str(kind or "") in AUTHORING_JOB_KINDS else STREAM


def _stream_for_job(job):
    return _stream_for_job_kind(getattr(job, "kind", None))


def _native_authoring_retryable_error(legacy):
    """Read the durable retry marker emitted by the native authoring runner.

    The compatibility runner commits the legacy row in its own application
    context before returning control to the durable worker.  Therefore the
    worker cannot rely on the in-memory exception alone; it must inspect the
    persisted row after the runner has finished.  The prefix is intentionally
    owned by ``_run_authoring_job`` and the step detail provides a second,
    structured signal for older rows that already contain the marker.
    """

    if legacy is None:
        return None
    error = str(getattr(legacy, "error", "") or "").strip()
    if error.startswith("Transient authoring model failure:"):
        return error[:4000]
    for step in getattr(legacy, "steps", None) or []:
        if not isinstance(step, dict):
            continue
        if str(step.get("status") or "").upper() not in {"FAILED", "RUNNING"}:
            continue
        details = step.get("details")
        if not isinstance(details, dict) or not details.get("retryable"):
            continue
        return error[:4000] or "Transient authoring model failure"
    return None


def _native_solution_retryable_error(run):
    """Read the retry marker written by the isolated solution verifier."""

    if run is None:
        return None
    verification = getattr(run, "verification", None)
    error = str(getattr(run, "error", "") or "").strip()
    if isinstance(verification, dict) and verification.get("retryable"):
        return error[:4000] or "Transient solution model failure"
    if error.startswith("Transient solution model failure:"):
        return error[:4000]
    return None


def _safe_error(value, limit=8000):
    result = redact_text(value, limit=limit)
    for secret in (
        config.AGENT_RUNTIME_SERVICE_SECRET,
        config.AGENT_RUNTIME_TICKET_SECRET,
        config.DOJO_AI_API_KEY,
    ):
        if secret and len(secret) >= 8:
            result = result.replace(secret, "[REDACTED_SECRET]")
    return result[:limit]


def _agent_answer(result):
    answer = str(result.get("answer") or "").strip()
    return answer or ("我没有得到可核验的结果，因此不能声称任务已经完成。请稍后重试。")


def _job_failure_message(job):
    if str(job.status or "").upper() != "FAILED":
        return None
    error = str(job.error or "").lower()
    category = public_recovery(job).get("category")
    if category == "quality":
        reason = "内容经过多轮修复仍未通过检查，已保留草稿和具体检查记录。"
    elif category == "service":
        reason = "生成服务多次未能响应，已保留进度；可在服务恢复后继续。"
    elif any(token in error for token in ("timeout", "timed out", "lease expired")):
        reason = "处理超时，系统没有产生可用结果。"
    elif any(
        token in error for token in ("permission", "forbidden", "scope", "not found")
    ):
        reason = "目标不存在或当前账号没有操作权限。"
    elif any(token in error for token in ("validation", "invalid", "校验", "验证")):
        reason = "生成结果未通过可用性检查，因此没有保存为已完成。"
    elif any(token in error for token in ("model", "service", "http", "connection")):
        reason = "生成服务暂时不可用，系统没有产生可用结果。"
    else:
        reason = "处理过程中发生错误，系统没有产生可用结果。"
    return f"这项任务未完成：{reason}可以重新运行；若仍失败，请联系管理员。"


def _validated_tool_proposals(job, result):
    proposals = result.get("toolProposals")
    if not isinstance(proposals, list):
        return []
    upstream = (job.payload or {}).get("chatBackend") == "upstream"
    validated = []
    for proposal in proposals[:8]:
        if not isinstance(proposal, dict):
            continue
        tool = str(proposal.get("tool") or "")
        schema = AGENT_TOOL_SCHEMAS.get(tool)
        if schema is None or (upstream and tool not in UPSTREAM_APPROVED_TEACHING_TOOLS):
            continue
        risk, allowed_keys = schema
        raw_arguments = proposal.get("arguments")
        if not isinstance(raw_arguments, dict):
            raw_arguments = {}
        arguments = {
            key: scrub_payload(raw_arguments[key], key)
            for key in allowed_keys
            if key in raw_arguments
        }
        target_dojo = None
        if tool == "generation.start":
            from .workbench import generation_selection_authorized
            reference = f"option:{arguments.get('sourceMessageId')}:{arguments.get('optionId')}"
            sources = ((job.payload or {}).get("context") or {}).get("requestProvenance", {}).get("sources") or []
            if not generation_selection_authorized(result.get("intentDecision"), arguments) or not any(
                source.get("ref") == reference and source.get("kind") == "generation-option"
                for source in sources if isinstance(source, dict)
            ):
                continue
        elif tool == "dojo.select":
            owner = Users.query.filter_by(id=job.owner_id).first()
            target_reference = str(arguments.get("referenceId") or "").strip()
            target_dojo = (
                Dojos.from_id(target_reference).first() if target_reference else None
            )
            allowed = bool(
                owner
                and target_dojo
                and (
                    getattr(owner, "type", None) == "admin"
                    or DojoAdmins.query.filter_by(
                        dojo_id=target_dojo.dojo_id,
                        user_id=owner.id,
                    ).first()
                    is not None
                )
            )
            if not allowed:
                continue
            if arguments.get("moduleIndex") is not None:
                try:
                    module_index = int(arguments["moduleIndex"])
                except (TypeError, ValueError):
                    continue
                if not DojoModules.query.filter_by(
                    dojo_id=target_dojo.dojo_id,
                    module_index=module_index,
                ).first():
                    continue
                arguments["moduleIndex"] = module_index
            arguments["referenceId"] = target_dojo.reference_id
        elif tool == "material.add_to_module":
            owner = Users.query.filter_by(id=job.owner_id).first()
            reference_id = str(arguments.get("referenceId") or "").strip()
            if reference_id:
                target_dojo = Dojos.from_id(reference_id).first()
                allowed = bool(
                    owner
                    and target_dojo
                    and (
                        getattr(owner, "type", None) == "admin"
                        or DojoAdmins.query.filter_by(
                            dojo_id=target_dojo.dojo_id,
                            user_id=owner.id,
                        ).first()
                        is not None
                    )
                )
                if not allowed:
                    continue
            elif job.dojo_id is not None:
                target_dojo = Dojos.query.filter_by(dojo_id=job.dojo_id).first()
            if target_dojo is None:
                # Unscoped placement proposals must name their exact target course;
                # otherwise the UI would submit an operation that cannot succeed.
                continue
            try:
                module_index = int(arguments.get("moduleIndex"))
            except (TypeError, ValueError):
                continue
            if not DojoModules.query.filter_by(
                dojo_id=target_dojo.dojo_id,
                module_index=module_index,
            ).first():
                continue
            arguments["referenceId"] = target_dojo.reference_id
            arguments["moduleIndex"] = module_index
        artifact_id = arguments.get("artifactId")
        if (
            artifact_id
            and not TeachingArtifacts.query.filter_by(
                id=str(artifact_id),
                owner_id=job.owner_id,
                dojo_id=job.dojo_id,
            ).first()
        ):
            continue
        candidate_set_id = arguments.get("candidateSetId")
        if (
            candidate_set_id
            and not TeachingCandidateSets.query.filter_by(
                id=str(candidate_set_id),
                owner_id=job.owner_id,
                dojo_id=job.dojo_id,
            ).first()
        ):
            continue
        material_id = arguments.get("materialId")
        if material_id:
            material = TeachingMaterials.query.filter_by(
                id=str(material_id),
                owner_id=job.owner_id,
            ).first()
            if (
                material is None
                or material.status == "ARCHIVED"
                or material.dojo_id
                not in {
                    None,
                    target_dojo.dojo_id
                    if tool == "material.add_to_module" and target_dojo is not None
                    else job.dojo_id,
                }
            ):
                continue
        draft_id = arguments.get("draftId")
        if (
            draft_id
            and not LearningDrafts.query.filter_by(
                id=str(draft_id),
                author_id=job.owner_id,
                dojo_id=job.dojo_id,
            ).first()
        ):
            continue
        target_job_id = arguments.get("jobId")
        if (
            target_job_id
            and not TeachingJobs.query.filter_by(
                id=str(target_job_id),
                owner_id=job.owner_id,
                dojo_id=job.dojo_id,
            ).first()
        ):
            continue
        session_id = arguments.get("sessionId")
        if (
            session_id
            and not TeachingSessions.query.filter_by(
                id=str(session_id),
                dojo_id=job.dojo_id,
            ).first()
        ):
            continue
        assignment_id = arguments.get("assignmentId")
        if (
            assignment_id
            and not TeachingAssignments.query.filter_by(
                id=str(assignment_id),
                dojo_id=job.dojo_id,
            ).first()
        ):
            continue
        action_id = arguments.get("actionId")
        if action_id:
            target_action = TeachingAgentActions.query.filter_by(
                id=str(action_id),
                status="AWAITING_APPROVAL",
            ).first()
            if (
                target_action is None
                or (target_action.request_json or {}).get("dojoId") != job.dojo_id
                or (
                    target_action.actor_id != job.owner_id
                    and target_action.action_type != "review-self-artifact"
                )
            ):
                continue
            arguments["actionId"] = target_action.id
        validated.append(
            {
                "tool": tool,
                "riskLevel": risk,
                "arguments": arguments,
                "reason": str(proposal.get("reason") or "")[:1000],
                "boundScope": {
                    "dojoId": (
                        target_dojo.dojo_id
                        if tool in {"dojo.select", "material.add_to_module"}
                        and target_dojo is not None
                        else job.dojo_id
                    ),
                    "moduleIndex": (
                        arguments.get("moduleIndex")
                        if tool == "material.add_to_module"
                        else job.module_index
                    ),
                },
                "requiresConfirmation": upstream or risk == "R3",
            }
        )
    return validated


def _validated_generation_scope(job, source, artifact_type):
    if job.dojo_id is not None:
        return {
            "dojoId": job.dojo_id,
            "moduleIndex": job.module_index,
        }

    raw_scope = source.get("boundScope")
    project_scope = raw_scope is None or (
        isinstance(raw_scope, dict)
        and raw_scope.get("collection") == "projects"
        and raw_scope.get("dojoId") is None
        and raw_scope.get("moduleIndex") is None
        and not raw_scope.get("referenceId")
    )
    if project_scope and artifact_type != "ctf-challenge":
        return {"dojoId": None, "moduleIndex": None, "collection": "projects"}
    if not isinstance(raw_scope, dict):
        return None
    reference_id = str(raw_scope.get("referenceId") or "").strip()
    if not reference_id:
        return None
    owner = Users.query.filter_by(id=job.owner_id).first()
    dojo = Dojos.from_id(reference_id).first()
    if not (
        owner
        and dojo
        and (
            getattr(owner, "type", None) == "admin"
            or DojoAdmins.query.filter_by(
                dojo_id=dojo.dojo_id,
                user_id=owner.id,
            ).first()
            is not None
        )
    ):
        return None

    raw_module_index = raw_scope.get("moduleIndex")
    module_index = None
    if raw_module_index is not None:
        try:
            module_index = int(raw_module_index)
        except (TypeError, ValueError):
            return None
        if not DojoModules.query.filter_by(
            dojo_id=dojo.dojo_id,
            module_index=module_index,
        ).first():
            return None
    if artifact_type == "ctf-challenge" and module_index is None:
        return None
    return {
        "dojoId": dojo.dojo_id,
        "referenceId": dojo.reference_id,
        "moduleIndex": module_index,
    }


def validated_generation_options(job, result):
    """Validate the pre-generation choice bundle at the CTFd trust boundary."""

    source = result.get("generationOptions")
    if not isinstance(source, dict):
        return None
    target_tool = str(source.get("targetTool") or "").strip()
    artifact_type = str(source.get("artifactType") or "").strip().lower()
    if (
        target_tool not in GENERATION_OPTION_TOOLS
        or artifact_type not in GENERATION_OPTION_ARTIFACT_TYPES
        or (target_tool == "challenge.generate" and artifact_type != "ctf-challenge")
        or (target_tool == "candidate.generate" and artifact_type == "ctf-challenge")
    ):
        return None
    bound_scope = _validated_generation_scope(job, source, artifact_type)
    if bound_scope is None:
        return None
    raw_options = source.get("options")
    if not isinstance(raw_options, list) or len(raw_options) != 3:
        return None
    options = []
    fingerprints = set()
    for index, raw in enumerate(raw_options):
        if not isinstance(raw, dict):
            return None
        title = re.sub(r"\s+", " ", str(raw.get("title") or "")).strip()[:120]
        description = re.sub(r"\s+", " ", str(raw.get("description") or "")).strip()[
            :2000
        ]
        rewritten_prompt = (
            str(raw.get("rewrittenPrompt") or "").replace("\x00", "").strip()[:14000]
        )
        highlights = raw.get("highlights")
        highlights = (
            [
                re.sub(r"\s+", " ", str(item)).strip()[:300]
                for item in highlights[:6]
                if isinstance(item, str) and str(item).strip()
            ]
            if isinstance(highlights, list)
            else []
        )
        fingerprint = re.sub(r"\s+", " ", rewritten_prompt).strip().lower()
        if (
            len(title) < 2
            or len(re.sub(r"\s+", "", description)) < 24
            or len(re.sub(r"\s+", "", rewritten_prompt)) < 80
            or len(highlights) < 2
            or fingerprint in fingerprints
        ):
            return None
        fingerprints.add(fingerprint)
        options.append(
            {
                "id": f"option-{index + 1}",
                "title": title,
                "description": description,
                "highlights": highlights,
                "rewrittenPrompt": rewritten_prompt,
            }
        )

    raw_arguments = source.get("baseArguments")
    raw_arguments = raw_arguments if isinstance(raw_arguments, dict) else {}
    base_arguments = {}
    if target_tool == "challenge.generate":
        try:
            module_index = int(raw_arguments.get("moduleIndex"))
        except (TypeError, ValueError):
            module_index = None
        if module_index is not None and module_index >= 0:
            base_arguments["moduleIndex"] = module_index
        try:
            challenge_count = int(raw_arguments.get("challengeCount"))
        except (TypeError, ValueError):
            challenge_count = None
        if challenge_count is not None:
            base_arguments["challengeCount"] = max(1, min(5, challenge_count))
        difficulty = re.sub(
            r"\s+", " ", str(raw_arguments.get("difficulty") or "")
        ).strip()[:80]
        if difficulty:
            base_arguments["difficulty"] = difficulty
        constraints = raw_arguments.get("constraints")
        if isinstance(constraints, dict):
            cleaned_constraints = scrub_payload(constraints)
            if len(json.dumps(cleaned_constraints, ensure_ascii=False)) <= 16000:
                base_arguments["constraints"] = cleaned_constraints

    source_refs = []
    for ref in (job.payload or {}).get("sourceRefs") or []:
        if not isinstance(ref, dict) or ref.get("type") != "material":
            continue
        material_id = str(ref.get("id") or "")
        if material_id:
            pinned_ref = {"type": "material", "id": material_id}
            revision_id = str(ref.get("revisionId") or "")
            sha256 = str(ref.get("sha256") or "")
            if revision_id:
                pinned_ref["revisionId"] = revision_id
            if sha256:
                pinned_ref["sha256"] = sha256
            source_refs.append(pinned_ref)

    return {
        "targetTool": target_tool,
        "artifactType": artifact_type,
        "reason": re.sub(r"\s+", " ", str(source.get("reason") or "")).strip()[:1000],
        "baseArguments": base_arguments,
        "options": options,
        "sourceJobId": job.id,
        "sourceRefs": source_refs[:100],
        "boundScope": bound_scope,
    }


def _redis():
    return redis.from_url(
        current_app.config.get("REDIS_URL", "redis://cache:6379"),
        decode_responses=True,
    )


def _worker_liveness_key(worker_id):
    return f"{WORKER_LIVENESS_KEY_PREFIX}{quote(str(worker_id), safe='')}"


def _new_worker_id():
    """Return a process-lifetime worker identity that survives PID reuse safely."""

    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:16]}"


def _mark_worker_alive(client, worker_id):
    try:
        client.set(
            _worker_liveness_key(worker_id),
            "1",
            ex=WORKER_LIVENESS_TTL_SECONDS,
        )
        return True
    except (AttributeError, OSError, redis.RedisError):
        logger.warning("Could not refresh teaching worker liveness", exc_info=True)
        return False


def _clear_worker_liveness(client, worker_id):
    try:
        client.delete(_worker_liveness_key(worker_id))
    except (AttributeError, OSError, redis.RedisError):
        logger.debug("Could not clear teaching worker liveness", exc_info=True)


def _worker_liveness_state(client, worker_id):
    """Return whether a worker is alive, or None when Redis is unavailable."""

    if client is None or not worker_id:
        return None
    try:
        return bool(client.exists(_worker_liveness_key(worker_id)))
    except (AttributeError, OSError, redis.RedisError):
        logger.warning("Could not read teaching worker liveness", exc_info=True)
        return None


def _job_heartbeat_is_stale(job, *, now):
    heartbeat_at = getattr(job, "heartbeat", None)
    if heartbeat_at is None:
        return False
    stale_after = now - datetime.timedelta(seconds=WORKER_LIVENESS_TTL_SECONDS)
    return heartbeat_at < stale_after


def _running_job_recovery_reason(job, *, now, owner_alive):
    """Decide whether a RUNNING job can be safely recovered by another worker."""

    if owner_alive is True:
        # The owner may be inside a bounded long-running model or native
        # authoring call.  A second worker must not run the same idempotent
        # operation concurrently merely because its durable lease is old.
        return None
    lease_expires = getattr(job, "lease_expires", None)
    if lease_expires is not None and lease_expires < now:
        # Redis may be unavailable, or this job may predate worker liveness
        # heartbeats. Preserve the durable lease expiry recovery path.
        return "lease-expired"
    if owner_alive is False and _job_heartbeat_is_stale(job, now=now):
        return "worker-offline"
    return None


def _start_worker_liveness_heartbeat(client, worker_id):
    stop_event = threading.Event()

    def refresh():
        while not stop_event.wait(WORKER_LIVENESS_INTERVAL_SECONDS):
            _mark_worker_alive(client, worker_id)

    _mark_worker_alive(client, worker_id)
    thread = threading.Thread(
        target=refresh,
        name="teaching-worker-liveness",
        daemon=True,
    )
    thread.start()
    return stop_event, thread


def _next_sequence(job_id):
    return (
        db.session.query(func.max(TeachingJobEvents.sequence))
        .filter(TeachingJobEvents.job_id == job_id)
        .scalar()
        or 0
    ) + 1


def append_job_event(job, stage, status, message, details=None):
    db.session.query(TeachingJobs).filter_by(id=job.id).with_for_update().one()
    event = TeachingJobEvents(
        job_id=job.id,
        sequence=_next_sequence(job.id),
        stage=stage,
        status=status,
        message=str(message)[:8000],
        details=details or {},
    )
    db.session.add(event)
    payload = job.payload or {}
    root_id = payload.get("harnessRootJobId")
    is_harness_root = bool(payload.get("harnessVersion") and not payload.get("harnessInternal"))
    # Model chunks already belong to the running turn. Re-projecting the
    # turn/step lifecycle for every chunk creates redundant session events and
    # can make the conversation event cursor race ahead of the actual answer.
    if stage != "agent_run" and (root_id or is_harness_root):
        root = (
            job if str(root_id or job.id) == job.id else
            TeachingJobs.query.filter_by(
                id=root_id, owner_id=job.owner_id, thread_id=job.thread_id,
            ).with_for_update().populate_existing().first()
        )
        if root is not None:
            execution = execution_chain(db.session, root)
            root.payload = {**(root.payload or {}), "harnessStatus": execution.status}
            root.updated = datetime.datetime.utcnow()
            if (root.payload or {}).get("harnessVersion") and not (root.payload or {}).get("harnessInternal"):
                record_turn_lifecycle(
                    root, execution,
                    source_job_id=job.id,
                    job_event_sequence=event.sequence,
                )
                step = None
                step_execution = None
                if job.kind == "agent.chat":
                    step = job
                    driver_id = (job.payload or {}).get("harnessNextJobId")
                    if driver_id:
                        driver = TeachingJobs.query.filter_by(
                            id=driver_id, owner_id=job.owner_id,
                            thread_id=job.thread_id, kind="agent.advance",
                        ).populate_existing().first()
                        if driver is not None and (driver.payload or {}).get("harnessStepJobId") == job.id:
                            step_execution = driver
                    step_execution = step_execution or job
                elif job.kind == "agent.advance":
                    step_id = (job.payload or {}).get("harnessStepJobId")
                    if step_id:
                        step = TeachingJobs.query.filter_by(
                            id=step_id, owner_id=job.owner_id,
                            thread_id=job.thread_id, kind="agent.chat",
                        ).populate_existing().first()
                        if step is not None and step.status == "SUCCEEDED":
                            step_execution = job
                if step is not None and step_execution is not None:
                    record_step_lifecycle(
                        root, step, step_execution,
                        source_job_id=job.id,
                        job_event_sequence=event.sequence,
                    )
    return event


def _set_material_job_state(job, status):
    """Keep the latest material revision aligned with its terminal/retry job."""

    if job.kind != "material.analyze":
        return
    payload = job.payload or {}
    material = TeachingMaterials.query.filter_by(
        id=payload.get("materialId"),
        owner_id=job.owner_id,
    ).first()
    if material is None:
        return
    revision = TeachingMaterialRevisions.query.filter_by(
        id=payload.get("revisionId"),
        material_id=material.id,
    ).first()
    if revision is None:
        return
    revision.status = status
    latest_id = (
        db.session.query(TeachingMaterialRevisions.id)
        .filter_by(material_id=material.id)
        .order_by(TeachingMaterialRevisions.revision.desc())
        .limit(1)
        .scalar()
    )
    if latest_id == revision.id:
        material.status = "UPLOADED" if status == "PENDING" else status


def _cancel_native_authoring_compatibility_job(job):
    """Close the legacy progress record when its durable job is canceled."""

    if job.kind != "learning.authoring":
        return
    legacy_job_id = (job.payload or {}).get("legacyJobId")
    if not legacy_job_id:
        return
    legacy = LearningAuthoringJobs.query.filter_by(id=legacy_job_id).first()
    if legacy is None or legacy.status in {"COMPLETED", "CANCELED"}:
        return
    steps = [dict(item) for item in (legacy.steps or [])]
    canceled_step = None
    for step in steps:
        if step.get("id") == legacy.stage or step.get("status") == "RUNNING":
            canceled_step = step
            break
    if canceled_step is None:
        canceled_step = next(
            (step for step in steps if step.get("status") == "PENDING"),
            None,
        )
    if canceled_step is not None:
        canceled_step["status"] = "CANCELED"
        canceled_step["message"] = "任务已取消。"
        canceled_step["updated"] = datetime.datetime.utcnow().isoformat() + "Z"
    legacy.steps = steps
    legacy.status = "CANCELED"
    legacy.stage = "canceled"
    legacy.error = None
    legacy.completed = datetime.datetime.utcnow()
    if legacy.draft_id:
        draft = LearningDrafts.query.filter_by(id=legacy.draft_id).first()
        if draft and draft.status == "BUILDING":
            draft.status = "DRAFT"


def _reset_native_authoring_compatibility_job(legacy):
    if legacy is None or legacy.status not in {"FAILED", "RUNNING"}:
        return False
    steps = [dict(item) for item in (legacy.steps or [])]
    for step in steps:
        if step.get("status") in {"RUNNING", "FAILED"}:
            step["status"] = "PENDING"
            step["message"] = "等待自动重试。"
    legacy.steps = steps
    if legacy.draft_id and legacy.kind == "CREATE":
        legacy.kind = "VALIDATE"
    legacy.status = "QUEUED"
    legacy.stage = "queued"
    legacy.progress = 0
    legacy.error = None
    legacy.completed = None
    return True


def _reset_native_solution_compatibility_run(run):
    """Re-arm a failed/leased solution run for the next durable attempt."""

    if run is None or run.status not in {"FAILED", "RUNNING"}:
        return False
    run.status = "QUEUED"
    run.phase = "queued"
    run.progress = 0
    run.error = None
    run.completed = None
    verification = dict(run.verification or {})
    verification.pop("retryable", None)
    run.verification = verification
    return True


def _is_courseware_runtime_job(job, payload=None):
    source = payload if isinstance(payload, dict) else (job.payload or {})
    return job.kind in {"artifact.materialize", "artifact.revise"} and str(
        source.get("artifactType") or ""
    ).strip().lower() == "slide-deck"


def _is_simulation_runtime_job(job, payload=None):
    source = payload if isinstance(payload, dict) else (job.payload or {})
    return job.kind in {"artifact.materialize", "artifact.revise"} and str(
        source.get("artifactType") or ""
    ).strip().lower() in {"simulation", "attack-defense-scene"}


def _runtime_read_timeout(job, payload=None):
    configured = max(60, int(config.DOJO_AI_TIMEOUT_SECONDS) * 4)
    # Full-deck rendering and independent content repair are longer than a chat turn.
    if _is_courseware_runtime_job(job, payload):
        return max(configured, 2400)
    if _is_simulation_runtime_job(job, payload):
        return max(configured, 2100)
    return configured


def _runtime_job_lease_seconds(job):
    if _is_courseware_runtime_job(job) or _is_simulation_runtime_job(job):
        return max(LEASE_SECONDS, _runtime_read_timeout(job) + 120)
    return LEASE_SECONDS


def _owned_job_attempt(job_id, identity, *, required=True):
    job = TeachingJobs.query.filter_by(id=job_id).with_for_update().populate_existing().first()
    if job is None or (identity is not None and (
        (job.lease_owner, job.trace_id, job.attempt_count) != identity
        or job.status not in {"RUNNING", "CANCEL_REQUESTED"}
    )):
        if required:
            raise JobLeaseLost("Task is now owned by another execution")
        return None
    job._execution_identity = identity
    return job


def assert_job_lease(job):
    return _owned_job_attempt(job.id, getattr(job, "_execution_identity", None))


def _agent_message_for_job(job):
    if not job.thread_id:
        return None
    candidates = (
        TeachingAgentMessages.query.filter_by(
            thread_id=job.thread_id,
            role="assistant",
        )
        .order_by(TeachingAgentMessages.id.desc())
        .limit(20)
        .all()
    )
    return next(
        (row for row in candidates if (row.metadata_json or {}).get("jobId") == job.id),
        None,
    )


def _sync_agent_message_status(job):
    message = _agent_message_for_job(job)
    if message is None:
        return
    status = str(job.status or "QUEUED").upper()
    terminal = status in {"SUCCEEDED", "FAILED", "CANCELED"}
    presentation = (
        "answer"
        if status == "SUCCEEDED"
        else "error"
        if status == "FAILED"
        else "canceled"
        if status == "CANCELED"
        else "activity"
    )
    message.metadata_json = {
        **(message.metadata_json or {}),
        "pending": not terminal,
        "presentation": presentation,
        "jobId": job.id,
        "jobKind": job.kind,
        "jobStatus": status,
        "failed": status == "FAILED",
    }
    if status == "CANCELED":
        message.content = "任务已取消。"
    elif status == "SUCCEEDED" and job.kind == "learning.authoring":
        message.content = "CTF 实践题已通过完整验证并准备好。"
    elif status == "SUCCEEDED" and job.kind == "learning.solution":
        message.content = "独立解题验证已通过。"


def _bind_generation_scope(job, generation_options):
    if not generation_options or job.dojo_id is not None:
        return bool(generation_options)
    bound_scope = generation_options.get("boundScope") or {}
    target_dojo_id = bound_scope.get("dojoId")
    target_module_index = bound_scope.get("moduleIndex")
    if target_dojo_id is None and bound_scope.get("collection") == "projects":
        return bool(job.thread_id)
    if target_dojo_id is None or not job.thread_id:
        return False
    thread = (
        TeachingAgentThreads.query.filter_by(
            id=job.thread_id,
            user_id=job.owner_id,
        )
        .with_for_update()
        .first()
    )
    if thread is None:
        return False
    if thread.dojo_id is not None and (
        thread.dojo_id != target_dojo_id
        or thread.module_index != target_module_index
    ):
        return False
    thread.dojo_id = target_dojo_id
    thread.module_index = target_module_index
    thread.updated = datetime.datetime.utcnow()
    job.dojo_id = target_dojo_id
    job.module_index = target_module_index
    return True


def _persist_agent_failure_message(job):
    """Replace a pending Agent placeholder with an honest terminal outcome."""

    if not job.thread_id:
        return
    message = _agent_message_for_job(job)
    if message is None:
        return
    message.content = _job_failure_message(job) or (
        "这项任务未完成，系统没有产生可用结果。"
    )
    message.metadata_json = {
        **(message.metadata_json or {}),
        "pending": False,
        "presentation": "error",
        "jobKind": job.kind,
        "jobStatus": "FAILED",
        "failed": True,
        "requiresAction": False,
        "toolProposals": [],
    }


def _native_authoring_batch_outcome(statuses):
    normalized = [str(status or "").upper() for status in statuses]
    terminal = {"SUCCEEDED", "FAILED", "CANCELED"}
    if not normalized or not all(status in terminal for status in normalized):
        return "PENDING", "RUNNING"
    succeeded = sum(status == "SUCCEEDED" for status in normalized)
    failed = sum(status == "FAILED" for status in normalized)
    canceled = sum(status == "CANCELED" for status in normalized)
    if succeeded:
        return "SUCCEEDED", "PARTIAL" if failed or canceled else "SUCCEEDED"
    return "FAILED", "FAILED"


def _job_cancellation_requested(job):
    root_id = (getattr(job, "payload", None) or {}).get("harnessRootJobId")
    if root_id:
        root = TeachingJobs.query.filter_by(id=root_id, owner_id=job.owner_id, thread_id=job.thread_id).populate_existing().first()
        if root is not None and (root.payload or {}).get("harnessCanceled"):
            return True
    return bool(
        job is not None
        and (
            str(job.status or "").upper() in {"CANCEL_REQUESTED", "CANCELED"}
            or job.canceled is not None
        )
    )


def _native_outer_job_is_active(job):
    """Whether a native runner still has a durable outer task to serve.

    Native authoring can spend several minutes in a bounded model/validation
    phase. During that time a course or its disposable owner may be deleted.
    Continuing to generate for a now-cascaded outer task would hold the sole
    authoring consumer and starve later valid jobs. The progress callback is
    the safe checkpoint where the runner can observe that condition.
    """

    return bool(
        job is not None
        and str(getattr(job, "status", "") or "").upper() == "RUNNING"
        and getattr(job, "canceled", None) is None
    )


def _notify_job_done(job_id, *, client=None):
    try:
        conn = client or _redis()
        key = f"{JOB_DONE_KEY_PREFIX}{job_id}"
        conn.rpush(key, "1")
        conn.expire(key, 300)
    except Exception:
        logger.debug("Could not signal completion key for job %s", job_id, exc_info=True)
