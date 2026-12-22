"""Learning API namespace, shared constants, and exceptions."""

import copy
import datetime
import json
import logging
import re
import time
import uuid
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from flask import abort, current_app, request
from flask_restx import Namespace, Resource
from sqlalchemy import func
from sqlalchemy.orm import selectinload
from CTFd.cache import clear_challenges, clear_standings
from CTFd.models import Solves, Submissions, Users, db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user
from ....agent_runtime.scope import ScopeError
from ....learning.assessment import (
    assess_attempt,
    assessment_view,
    build_recommendations,
    rebuild_skill_states,
    skill_states,
)
from ....learning.authoring import (
    DraftPublishBusy,
    autonomously_validate_draft,
    catalog_item_view,
    create_draft,
    create_manual_draft,
    delete_draft,
    delete_published_challenge,
    draft_student_preview_view,
    draft_view,
    publish_draft,
    remove_generated_package_assets,
    revise_draft,
)
from ....learning.legacy_runtime import linked_runtime_challenge, runtime_url
from ....learning.evidence import (
    ALLOWED_WORKSPACE_EVENTS,
    active_attempt,
    append_evidence,
    event_view,
    save_reflection,
    verify_evidence_chain,
)
from ....learning.container_progress import (
    cached_live_progress,
    sync_live_progress,
)
from ....learning.exercise_modes import (
    exercise_mode,
    is_retired_exercise,
    is_supported_exercise,
)
from ....learning.context import guide_reference_options, learning_profile_context
from ....learning.tutor_illustrations import available_tutor_illustrations, resolve_tutor_illustration
from ....learning.standards import ABILITY_LABELS
from ....learning.student_experience import (
    activity_state,
    assessment_state,
    evidence_state,
    error_contract,
    mastery_state,
    progress_contract,
    sanitize_telemetry,
    student_ux_rollout,
)
from ....learning.intelligence import (
    GuideReferenceSelectionError,
    guide_reply,
    guide_thread_view,
    new_guide_thread,
    tutor_reply,
)
from ....agent_runtime.upstream_turn import UpstreamTurnError, upstream_enabled
from ....learning.student_agent import (
    create_personal_study_package,
    personal_study_package_requested,
    execute_student_tools,
    forget_memory,
    memory_view,
    resolve_tool_calls,
    student_agent_snapshot,
    student_resource_url_key,
)
from ....learning.solution_agent import (
    enqueue_solution_run,
    latest_solution_run,
    solution_run_view,
)
from ....models import (
    DojoAdmins,
    DojoChallengeVisibilities,
    DojoChallenges,
    DojoModules,
    DojoUsers,
    Dojos,
    LearningAppeals,
    LearningAssessments,
    LearningAttempts,
    LearningAuthoringJobs,
    LearningAuditEvents,
    LearningChallengeProfiles,
    LearningDrafts,
    LearningEvidenceEvents,
    LearningGuideThreads,
    LearningGuideMessages,
    LearningRecommendations,
    LearningSimulationRuns,
    LearningSkillStates,
    LearningSolutionRuns,
    LearningTutorMessages,
    SelfLearningWorkspaces,
    TeachingArtifacts,
    TeachingAssignments,
    TeachingAssignmentSubmissions,
)
from ....coursework import assignment_view
from ....utils import get_all_containers, get_current_container
from ....utils.dojo import dojo_admins_only, dojo_route, get_current_dojo_challenge
from ....utils.image_pulls import publish_image_pull
from ..user import authed_only_cli
from ..docker import docker_locked as _draft_docker_locked


learning_namespace = Namespace("learning", description="玄甲 course learning services")


UNIT_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")


logger = logging.getLogger(__name__)


AUTHORING_JOB_STEPS = (
    ("catalog", "检索可复用题目"),
    ("strategy", "Agent 自动选择出题策略"),
    ("plan", "Flash 生成教学方案"),
    ("build", "Pro 构建题目与私有解法"),
    ("review", "Pro 独立红队审查"),
    ("preflight-repair", "预审修复与独立复验"),
    ("draft", "建立可验证草稿"),
    ("validate-1", "第 1 轮独立验证"),
    ("ready", "保存已通过草稿"),
)


class AuthoringJobCanceled(Exception):
    """Stop a native authoring pipeline at its next durable checkpoint."""


class CatalogOrderError(ValueError):
    """Reject an unsafe or stale course-question ordering request."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code
