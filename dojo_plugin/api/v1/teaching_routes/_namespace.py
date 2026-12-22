"""Teaching API namespace, constants, exceptions, and response helpers."""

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


teaching_namespace = Namespace(
    "teaching",
    description="玄甲 global-agent teaching and self-learning services",
)


logger = logging.getLogger(__name__)


MAX_MESSAGE_CHARS = 16000


MAX_UPLOAD_BYTES = 50 * 1024 * 1024


MAX_SESSION_EVENT_BYTES = 64 * 1024


MAX_LESSON_BYTES = 8 * 1024 * 1024


MAX_LESSON_ARTIFACTS = 200


MAX_AGENT_CONTEXT_BYTES = 64 * 1024


MAX_AGENT_LOOP_STEPS = 6


MAX_CLASSROOM_BYTES = 8 * 1024 * 1024


MAX_CLASSROOM_SCENES = 200


QUESTION_ARTIFACT_TYPES = {
    "assessment",
    "challenge",
    "knowledge-test",
    "question-set",
    "quiz",
}


COMPLEX_ARTIFACT_TYPES = {
    "attack-defense-scene",
    "debate",
    "roleplay",
    "simulation",
    "vulnerable-lab",
}


SELF_LEARNING_ARTIFACT_TYPES = {
    "learning-path",
    "slide-deck",
    "attack-defense-scene",
    "simulation",
    "quiz",
    "debate",
}


GENERATION_OPTION_ARTIFACT_TYPES = {
    "slide-deck",
    "attack-defense-scene",
    "simulation",
    "debate",
    "roleplay",
}


COURSE_DEMO_ARTIFACT_TYPES = {
    "learning-flow",
    "debate",
    "attack-defense-scene",
    "classroom-scenario",
    "simulation",
}


COURSEWARE_EXCLUDED_ARTIFACT_TYPES = (
    QUESTION_ARTIFACT_TYPES | COURSE_DEMO_ARTIFACT_TYPES | {"debate"}
)


CONTENT_STATE_ALIASES = {
    "PENDING": "draft",
    "PLANNED": "draft",
    "DRAFT": "draft",
    "BUILDING": "generating",
    "GENERATING": "generating",
    "QUEUED": "queued",
    "RUNNING": "generating",
    "VALIDATING": "validating",
    "VALIDATED": "needs_review",
    "READY": "needs_review",
    "NEEDS_REVIEW": "needs_review",
    "PUBLISHED": "published",
    "SUCCEEDED": "needs_review",
    "PARTIAL": "partial_success",
    "PARTIAL_SUCCESS": "partial_success",
    "FAILED": "failed",
    "VALIDATION_FAILED": "failed",
    "BLOCKED": "failed",
    "REJECTED": "failed",
    "CANCELED": "cancelled",
    "CANCELLED": "cancelled",
    "ARCHIVED": "archived",
    "DELETED": "deleted",
}


ATTENTION_CONTENT_STATES = frozenset(
    {"needs_review", "partial_success", "failed"}
)


ALLOWED_MIME_PREFIXES = (
    "application/pdf",
    "application/msword",
    "application/octet-stream",
    "application/vnd.openxmlformats-officedocument",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/json",
    "application/yaml",
    "application/x-yaml",
    "application/x-sh",
    "application/sql",
    "application/javascript",
    "application/x-javascript",
    "application/typescript",
    "text/",
    "image/",
)


ALLOWED_MATERIAL_SUFFIXES = {
    ".doc",
    ".docx",
    ".gif",
    ".bmp",
    ".jpeg",
    ".jpg",
    ".md",
    ".markdown",
    ".pdf",
    ".png",
    ".ppt",
    ".pptx",
    ".txt",
    ".webp",
    ".xls",
    ".xlsx",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".py",
    ".rs",
    ".go",
    ".js",
    ".ts",
    ".sh",
    ".sql",
    ".yaml",
    ".yml",
    ".json",
}


ALLOWED_MATERIAL_FILENAMES = frozenset(
    {"makefile", "dockerfile", "cmakelists.txt"}
)


SOURCE_CODE_MATERIAL_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".py",
        ".rs",
        ".go",
        ".js",
        ".ts",
        ".sh",
        ".sql",
        ".yaml",
        ".yml",
        ".json",
    }
)


AGENT_RUNTIME_TARGETS = {
    "teacher": re.compile(
        r"^/(?:prep/[A-Za-z0-9_-]+|internal/library-preview)?/?$"
    ),
    "student": re.compile(
        r"^/(?:security-learn|prep/[A-Za-z0-9_-]+)/?$"
    ),
}


DEFAULT_THREAD_TITLES = {"新教学对话", "新对话", "全局教学智能体"}


COURSE_TOOL_NAMES = {
    name
    for name in AGENT_TOOL_SCHEMAS
    if name.startswith(("course.", "module.", "challenge.", "assignment."))
} | {"material.add_to_module"}


COURSE_NAVIGATION_TOOLS = {
    "course.open",
    "course.studio",
    "course.settings",
    "module.open",
    "challenge.open",
}


SKILL_TOOL_NAMES = {
    "skill.list",
    "skill.read",
    "skill.create",
    "skill.update",
    "skill.toggle",
    "skill.import",
    "skill.delete",
}


_ARTIFACT_ACTIVE_JOB_STATUSES = ("QUEUED", "RUNNING", "CANCEL_REQUESTED")


class LessonPayloadTooLarge(ValueError):
    pass


class GenerationOptionConflict(ValueError):
    pass


class DemoOrderError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


class ArtifactBulkDeleteError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def _body():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


def _ok(data=None, status=200):
    return {"success": True, "data": data or {}}, status


def _error(message, status=400, *, code="INVALID_REQUEST"):
    return {
        "success": False,
        "errorCode": code,
        "errors": [str(message)],
    }, status


@teaching_namespace.errorhandler(ScopeError)
def _handle_scope_error(error):
    return {
        "success": False,
        "errorCode": "FORBIDDEN",
        "errors": [str(error)],
    }, 403


def _timestamp(value):
    return value.isoformat() + "Z" if value else None


def _json_size(value):
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )


class SelfLearningReviewStateConflict(ValueError):
    """A personal artifact cannot be submitted again in its current review state."""


_MOUNTED_EXTENSION_MODULES = set()


def mount_workbench_v4_routes(target_namespace=teaching_namespace):
    import importlib

    for rel_module, register_name in (
        (".projects_and_entities", "register_project_and_entity_routes"),
        (".stream", "register_stream_routes"),
    ):
        key = (id(target_namespace), rel_module)
        if key in _MOUNTED_EXTENSION_MODULES:
            continue
        try:
            module = importlib.import_module(rel_module, __package__)
        except ModuleNotFoundError as exc:
            missing = str(getattr(exc, "name", "") or "")
            if missing.endswith(rel_module.lstrip(".")):
                continue
            raise
        register_fn = getattr(module, register_name, None)
        if callable(register_fn):
            register_fn(target_namespace)
            _MOUNTED_EXTENSION_MODULES.add(key)
