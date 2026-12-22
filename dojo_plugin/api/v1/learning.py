"""Learning API namespace and route facade."""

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
from ...agent_runtime.scope import ScopeError
from ...learning.assessment import (
    assess_attempt,
    assessment_view,
    build_recommendations,
    rebuild_skill_states,
    skill_states,
)
from ...learning.authoring import (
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
from ...learning.legacy_runtime import linked_runtime_challenge, runtime_url
from ...learning.evidence import (
    ALLOWED_WORKSPACE_EVENTS,
    active_attempt,
    append_evidence,
    event_view,
    save_reflection,
    verify_evidence_chain,
)
from ...learning.container_progress import (
    cached_live_progress,
    sync_live_progress,
)
from ...learning.exercise_modes import (
    exercise_mode,
    is_retired_exercise,
    is_supported_exercise,
)
from ...learning.context import guide_reference_options, learning_profile_context
from ...learning.tutor_illustrations import available_tutor_illustrations, resolve_tutor_illustration
from ...learning.standards import ABILITY_LABELS
from ...learning.student_experience import (
    activity_state,
    assessment_state,
    evidence_state,
    error_contract,
    mastery_state,
    progress_contract,
    sanitize_telemetry,
    student_ux_rollout,
)
from ...learning.intelligence import (
    GuideReferenceSelectionError,
    guide_reply,
    guide_thread_view,
    new_guide_thread,
    tutor_reply,
)
from ...agent_runtime.upstream_turn import UpstreamTurnError, upstream_enabled
from ...learning.student_agent import (
    create_personal_study_package,
    personal_study_package_requested,
    execute_student_tools,
    forget_memory,
    memory_view,
    resolve_tool_calls,
    student_agent_snapshot,
    student_resource_url_key,
)
from ...learning.solution_agent import (
    enqueue_solution_run,
    latest_solution_run,
    solution_run_view,
)
from ...models import (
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
from ...coursework import assignment_view
from ...utils import get_all_containers, get_current_container
from ...utils.dojo import dojo_admins_only, dojo_route, get_current_dojo_challenge
from ...utils.image_pulls import publish_image_pull
from .user import authed_only_cli
from .docker import docker_locked as _draft_docker_locked

from ..._facade import install_facade_proxy
from . import learning_routes
from .learning_routes import _namespace, authoring, catalog, common, student_and_tutor
from .learning_routes._namespace import (
    learning_namespace,
    UNIT_ID_PATTERN,
    logger,
    AUTHORING_JOB_STEPS,
    AuthoringJobCanceled,
    CatalogOrderError,
)
from .learning_routes.common import (
    _dojo_challenge_for_attempt,
    _can_access_attempt,
    _course_challenge,
    _attempt_or_404,
    _attempt_view,
    _course_progress,
    _course_view,
    _student_assignments,
    _learning_profile_summary,
    _student_next_action,
    _student_course_access,
    _student_course_manage,
    _resource_reference_parts,
    _student_historical_resource,
    _legacy_resource_reference_from_url,
    _student_resource_recovery,
    _appeal_view,
)
from .learning_routes.catalog import (
    _generated_unit_id,
    _stop_deleted_challenge_workspaces,
    _catalog_order_plan,
    _catalog_order_busy_reason,
    _relocate_catalog_child,
    _apply_catalog_order,
    LearningResourceResolver,
    LearningDashboard,
    LearningCatalog,
    LearningCatalogOrder,
    LearningCatalogItem,
    LearningVerifiedSolution,
    LearningUnits,
    LearningAnalytics,
)
from .learning_routes.authoring import (
    _draft_or_404,
    _runtime_draft_conflict,
    _authoring_job_or_404,
    _supported_authoring_job,
    _container_authoring_constraints,
    _authoring_batch_view,
    _authoring_job_view,
    _authoring_retryable_model_error,
    _update_authoring_job,
    _run_authoring_job,
    _queue_authoring_job,
    LearningManualDrafts,
    LearningAuthoring,
    LearningAuthoringJobCollection,
    LearningAuthoringJobDetail,
    LearningDraftRevisionJob,
    LearningPackageImport,
    LearningDraftDetail,
    LearningDraftStudentPreview,
    LearningDraftValidation,
    LearningDraftPublish,
    LearningDraftRuntime,
    LearningDraftSourceMaterial,
)
from .learning_routes.student_and_tutor import (
    LearningOverview,
    LearningExperienceTelemetry,
    CurrentLearningAttempt,
    LearningAttemptDetail,
    LearningAttemptAssessment,
    _current_tutor_attempt,
    LearningTutorContext,
    LearningTutor,
    _guide_thread_or_404,
    LearningGuide,
    LearningGuideThreadCollection,
    LearningGuideThreadDetail,
    LearningGuideMemoryDetail,
    LearningEvidenceIngest,
    LearningAssessmentAppeal,
    LearningDojoAppeals,
    LearningAppealDetail,
)

install_facade_proxy(
    __name__,
    (_namespace, common, catalog, authoring, student_and_tutor),
)
