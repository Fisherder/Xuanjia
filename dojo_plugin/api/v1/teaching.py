"""Teaching API namespace and route facade."""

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
from ... import config
from ...learning import course_catalog
from ...runtime_profiles import RUNTIME_PROFILES
from ...learning.legacy_runtime import catalog_icon, is_runtime_reference, runtime_reference_matches, runtime_url
from ...agent_runtime.conversation import (
    HARNESS_VERSION, ConversationConflict, prepare_turn_submission,
    submission_fingerprint, pending_turns, unreferenced_attachment_refs,
)
from ...agent_runtime.session_events import (
    project_session_events, replay_session_messages, session_history_origin,
    session_history_replayable,
)
from ...agent_runtime.approval_journal import (
    ApprovalJournalError, action_request, decide as decide_approval,
    message_approval_metadata, proposal_operation, proposal_request,
    record_execution, recorded_decision, request_reference, require_approved,
)
from ...models.global_agent import teaching_id
from ...agent_runtime.commands import action_execution, admit_action, admit_teacher_tool
from ...agent_runtime.approved_actions import ApprovedActionError, apply_action, prepare_action
from ...coursework_observation import assignment_agent_observation
from ...course_codes import (
    course_join_code,
    ensure_course_join_code,
    format_course_code,
)
from ...coursework import (
    assignment_view,
    close_assignment,
    create_assignment,
    delete_assignment,
    generate_assignment_payload,
    override_submission_grade,
    publish_assignment,
    update_assignment,
)
from ...models import (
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
from ...agent_runtime.ordinary_debate import OrdinaryDebateError, derived_prompt as debate_derived_prompt
from ...agent_runtime.ordinary_debate_candidate import REASON as ORDINARY_DEBATE_REASON
from ...agent_runtime.ordinary_lesson_plan import GENERATION_REASON as ORDINARY_PLAN_REASON, OrdinaryLessonPlanError
from ...agent_runtime import ordinary_slide_layout
from ...agent_runtime.artifacts import (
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
from ...agent_runtime.auth import (
    AgentRuntimeAuthError,
    bearer_session_token,
    exchange_launch_ticket,
    mint_launch_ticket,
    require_service_auth,
    verify_session_token,
)
from ...agent_runtime.files import agent_file_path, public_agent_file
from ...agent_runtime.file_preview import PreviewTooLarge, PreviewUnavailable, preview_html, preview_manifest, preview_page
from ...agent_runtime.skills import (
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
from ...agent_runtime.local_extract import locally_extractable
from ...agent_runtime.generation_refinement import (
    generation_refinement_prompt,
    generation_refinement_request,
)
from ...agent_runtime.jobs import (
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
from ...agent_runtime.materials import (
    build_course_material_context,
    compact_material_grounding,
    freeze_selected_material_refs,
    course_material_grounding_requested,
    singular_material_reference_requested,
)
from ...agent_runtime.model_journal import ModelJournalError, record_model_event
from ...agent_runtime.project_collection import project_collection_view
from ...agent_runtime.reliability import public_recovery
from ...agent_runtime.teacher_documents import requests_debate_candidates, requests_lesson_plan_candidates
from ...agent_runtime import course_policy, ordinary_courseware, ordinary_lesson_plan_revision, ordinary_material_turn, ordinary_slide_notes
from ...agent_runtime.upstream_turn import ordinary_teaching_course, ordinary_teaching_image_allowed, upstream_enabled
from ...agent_runtime.scope import (
    ScopeError,
    assert_capability,
    build_scope,
    dojo_for_user,
    owner_or_teacher,
)
from ...learning.evidence import append_evidence, redact_text, scrub_payload
from ...learning.analytics import (
    build_course_learning_analytics,
    learning_intervention_snapshot,
)
from ...learning.exercise_modes import exercise_mode, is_supported_exercise
from ...learning.grounding import build_student_course_grounding
from ...utils.request_logging import get_trace_id
from ...authoring_standards import planner_context as authoring_standards_context

from ..._facade import install_facade_proxy
from . import teaching_routes
from .teaching_routes import (
    _namespace,
    helpers_attachments,
    helpers_core,
    helpers_context,
    helpers_dashboard,
    dashboard,
    courses,
    skills_and_threads,
    thread_options,
    teacher_tools,
    thread_messages,
    candidates,
    artifacts,
    jobs_and_actions,
    materials,
    insights_and_self_learning,
    runtime_host,
    runtime_client,
)
from .teaching_routes._namespace import (
    teaching_namespace,
    logger,
    MAX_MESSAGE_CHARS,
    MAX_UPLOAD_BYTES,
    MAX_SESSION_EVENT_BYTES,
    MAX_LESSON_BYTES,
    MAX_LESSON_ARTIFACTS,
    MAX_AGENT_CONTEXT_BYTES,
    MAX_AGENT_LOOP_STEPS,
    MAX_CLASSROOM_BYTES,
    MAX_CLASSROOM_SCENES,
    QUESTION_ARTIFACT_TYPES,
    COMPLEX_ARTIFACT_TYPES,
    SELF_LEARNING_ARTIFACT_TYPES,
    GENERATION_OPTION_ARTIFACT_TYPES,
    COURSE_DEMO_ARTIFACT_TYPES,
    COURSEWARE_EXCLUDED_ARTIFACT_TYPES,
    CONTENT_STATE_ALIASES,
    ATTENTION_CONTENT_STATES,
    ALLOWED_MIME_PREFIXES,
    ALLOWED_MATERIAL_SUFFIXES,
    AGENT_RUNTIME_TARGETS,
    DEFAULT_THREAD_TITLES,
    COURSE_TOOL_NAMES,
    COURSE_NAVIGATION_TOOLS,
    SKILL_TOOL_NAMES,
    _ARTIFACT_ACTIVE_JOB_STATUSES,
    LessonPayloadTooLarge,
    GenerationOptionConflict,
    DemoOrderError,
    ArtifactBulkDeleteError,
    _body,
    _ok,
    _error,
    _handle_scope_error,
    _timestamp,
    _json_size,
    SelfLearningReviewStateConflict,
)
from .teaching_routes.helpers_attachments import (
    _thread_attachment_entries,
    _material_original_filename,
    _lock_material_digest,
    _lock_agent_tool_request,
    _agent_tool_request_fingerprint,
    _same_agent_tool_request,
    _material_attachment_view,
    _material_preview_mode,
    _artifact_list_views,
    _material_lineage_impact,
    _material_jobs,
    _thread_attachment_views,
    _remember_thread_attachment,
    _mark_thread_attachments_referenced,
    _mark_thread_attachment_placed,
    _mark_thread_attachments_consumed,
    _material_dependency_ids,
    _message_attachment_views,
    _agent_request_context,
    _content_state,
)
from .teaching_routes.helpers_core import (
    _current_user,
    _teacher_dojos,
    _dojo_shell_view,
    _require_teacher,
    _artifact_student_safe_for_user,
    _dojo_view,
    _content_count,
    _question_course_order,
    _course_question_people,
    _course_question_list_inputs,
    _course_question_published,
    _course_question_list_views,
    _course_content_snapshot,
    _dojo_summary_views,
    _management_audit,
    _active_resource_job,
    _managed_module,
    _module_slug,
    _automatic_course_slug,
    _unique_idempotency,
    _supplied_idempotency,
    _safe_material_filename,
    _valid_material_signature,
    _scan_material_security,
    _status_counts,
    _attempt_is_completed,
)
from .teaching_routes.helpers_context import (
    _thread_for_owner,
    _thread_title_from_message,
    _thread_card_views,
    _thread_view,
    _thread_list_views,
    _candidate_set_for_user,
    _candidate_generation_job,
    _job_for_user,
    _workspace_for_student,
    _workspace_usage,
    _workspace_view,
    _workspace_visibility_label,
    _personal_artifact_visibility_label,
    _queue_personal_artifact_review,
    _workspace_activity_view,
    _student_generation_grounding,
    _student_generation_payload,
    _self_learning_artifact_type,
    _require_workspace_capacity,
    _action_view,
    _generation_batch_for_user,
    _generation_batch_view,
    _action_for_teacher,
    _thread_for_artifact_action,
    _thread_for_dojo_action,
    _agent_progress_snapshot,
    _bounded_agent_fact,
    _material_analysis_view,
)
from .teaching_routes.helpers_dashboard import (
    _teacher_agent_context,
    _agent_tool_platform_observation,
    _generation_batch_dashboard_view,
    _generation_batch_task_view,
    _job_collection_result,
    _job_collection_target,
    _job_collection_view,
    _dashboard_learning_change,
    _dashboard_learning_candidates,
    _dashboard_learning_changes,
    _artifact_job_query,
    _job_activity_sources,
    _job_activity_view,
    _artifact_progress_view,
)
from .teaching_routes.dashboard import (
    TeachingDashboard,
    TeachingContext,
)
from .teaching_routes.courses import (
    ManagedCourseCollection,
    _course_content_page_args,
    ManagedCourseContentCollection,
    ManagedCourseWorkspace,
    ManagedCourseJoinCode,
    ManagedCourse,
    ManagedCourseModule,
)
from .teaching_routes.skills_and_threads import (
    TeachingSkills,
    TeachingAgentSkillsResolve,
    TeachingAgentSkillsIndex,
    TeachingAgentSkillsCatalog,
    TeachingAgentSkillsImport,
    TeachingAgentSkillsItem,
    TeachingThreads,
    TeachingThreadFork,
    TeachingThread,
    _public_session_event_payload,
    TeachingThreadEvents,
    TeachingToolProposalDecision,
)
from .teaching_routes.thread_options import (
    _serialize_teacher_agent_history,
    _teacher_agent_history_context,
    _generation_option_context,
    _generation_option_proposal,
    _confirmed_challenge_generation_plan,
    select_teacher_generation,
    TeachingGenerationOptionSelection,
    TeachingGenerationOptionsRefinement,
    _course_tool_module,
)
from .teaching_routes.teacher_tools import (
    _course_tool_arguments,
    _practice_challenge_constraints,
    _challenge_material_grounding_requested,
    _challenge_batch_item_brief,
    _course_tool_assignment,
    _course_tool_members,
    _course_tool_snapshot,
    _course_tool_message,
    _course_tool_destination_label,
    _record_failed_course_tool,
    GlobalAgentToolExecution,
    _skill_tool_argument_schema,
    _skill_tool_arguments,
    teacher_tool_receipt,
    TeacherToolCommand,
    execute_teacher_tool,
)
from .teaching_routes.thread_messages import (
    start_teacher_generation,
    _agent_continuation_context,
    TeachingThreadMessages,
    TeachingThreadMessageEdit,
    TeachingThreadReplyFeedback,
    submit_teacher_message,
)
from .teaching_routes.candidates import (
    CandidateSet,
    _derive_ordinary_debate,
    CandidateSetDerive,
    CandidateSelect,
    CandidateMaterialize,
    Artifacts,
    ArtifactCourseBinding,
    ArtifactBulkDelete,
    ArtifactOrder,
)
from .teaching_routes.artifacts import (
    ArtifactProgress,
    Artifact,
    ArtifactReviewRequest,
    ArtifactDuplicate,
    ArtifactStudentPreview,
    ArtifactRevisionDetail,
    ArtifactRevisionRestore,
    ArtifactRevise,
    revise_teacher_artifact,
    ArtifactPublishRequest,
)
from .teaching_routes.jobs_and_actions import (
    TeachingJobCollection,
    TeachingJob,
    TeachingPendingInput,
    TeachingJobActivity,
    TeachingGenerationBatchCollection,
    TeachingGenerationBatchDetail,
    TeachingGenerationBatchRetryFailed,
    TeachingGenerationBatchItemRetry,
    TeachingJobTaskList,
    TeachingJobFile,
    TeachingJobRetry,
    TeachingActions,
    TeachingActionDecision,
)
from .teaching_routes.materials import (
    _record_conversation_upload,
    Materials,
    _material_for_teacher,
    _material_source_path,
    _material_for_viewer,
    MaterialDownload,
    MaterialPreview,
    MaterialDetail,
    MaterialAnalysis,
    analyze_teacher_material,
    _material_chapter_title_key,
    _validate_material_chapter_candidate,
    MaterialChapterApplication,
)
from .teaching_routes.insights_and_self_learning import (
    _learning_analytics_filters,
    TeachingInsights,
    TeachingInsightsEvidence,
    TeachingInsightsCodingChecks,
    TeachingInsightsFollowups,
    TeachingInsightsFollowupReview,
    TeachingInsightsExport,
    TeachingProgress,
    _learning_export_cell,
    TeachingProgressExport,
    _intervention_student,
    TeachingProgressInterventions,
    TeachingProgressInterventionReview,
    SelfLearningWorkspaceCollection,
    SelfLearningGenerate,
    SelfLearningSubmit,
)
from .teaching_routes.runtime_host import (
    DshPluginsResource,
    AgentRuntimeLaunch,
    AgentRuntimeExchange,
    AgentRuntimeIntrospect,
    AgentRuntimeUsage,
    AgentRuntimeModelEvents,
    AgentRuntimeJobMaterial,
    _service_session,
    _service_lesson_session,
    _lesson_payload_size,
    _lesson_artifact,
    _lesson_summary,
    _lesson_payload,
    AgentRuntimeLessons,
    _studio_agent_policy,
    AgentRuntimeCoursewareStudio,
    AgentRuntimeLesson,
    AgentRuntimeEvents,
    _service_scoped_workspace,
    _service_scoped_candidate_set,
)
from .teaching_routes.runtime_client import (
    AgentRuntimeClientSelfWorkspace,
    AgentRuntimeClientSelfGenerate,
    AgentRuntimeClientJob,
    AgentRuntimeClientCandidateSet,
    AgentRuntimeClientCandidateDerive,
    AgentRuntimeClientCandidateSelect,
    AgentRuntimeClientCandidateMaterialize,
    AgentRuntimeClientArtifact,
    AgentRuntimeClientSelfSubmit,
    AuthoringStandards,
)

install_facade_proxy(
    __name__,
    (
        _namespace,
        helpers_attachments,
        helpers_core,
        helpers_context,
        helpers_dashboard,
        dashboard,
        courses,
        skills_and_threads,
        thread_options,
        teacher_tools,
        thread_messages,
        candidates,
        artifacts,
        jobs_and_actions,
        materials,
        insights_and_self_learning,
        runtime_host,
        runtime_client,
    ),
)
