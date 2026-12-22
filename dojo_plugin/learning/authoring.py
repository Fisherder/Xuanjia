"""Autonomous course-scoped authoring, validation, and publication facade."""

import ast
import copy
import datetime
import hashlib
import json
import logging
import math
import os
import pathlib
import re
import shutil
import sys
from sqlalchemy import or_
from sqlalchemy.exc import OperationalError
from CTFd.models import Challenges, Flags, db
from ..config import (
    DOJO_AI_AUTHORING_BUILD_MODEL,
    DOJO_AI_AUTHORING_PLAN_MODEL,
    DOJO_AI_AUTHORING_VALIDATE_MODEL,
    DOJOS_DIR,
)
from ..models import (
    DojoChallenges,
    LearningAttempts,
    LearningAuthoringJobs,
    LearningAuditEvents,
    LearningChallengeProfiles,
    LearningDrafts,
    LearningRecommendations,
    LearningSolutionRuns,
)
from .challenge_corpus import search_corpus
from .intelligence import model_json as _model_json
from ..runtime_profiles import authoring_runtime_constraints, runtime_profile, normalize_runtime_environment, valid_windows_course_paths
from .runtime_package import install_runtime_package
from .legacy_runtime import linked_runtime_challenge, reject_runtime_authoring, runtime_spec
from .simulation import (
    DOMAIN_SCENARIO_PRESETS,
    SimulationError,
    challenge_scenario,
    default_domain_scenario,
    default_security_scenario,
    default_wireless_scenario,
    normalize_exercise_mode,
    prepare_scenario,
    scenario_diagnostics,
    scenario_digest,
    verify_scenario_reachability,
)
from .standards import DEFAULT_HINT_POLICY, DEFAULT_RUBRIC
from ..authoring_standards.runtime import draft_checks, lock_coding_publication
from ..authoring_standards import bind_constraints, model_guidance, provenance, validate_spec

from .._facade import install_facade_proxy
from . import (
    authoring_specs,
    authoring_contracts,
    authoring_static_checks,
    authoring_diagnostics,
    authoring_build,
    authoring_closures,
    authoring_repair,
    authoring_drafts,
    authoring_validation,
    authoring_publish,
)
from .authoring_specs import (
    ID_PATTERN,
    IMAGE_PATTERN,
    SAFE_FILE_PATTERN,
    ORACLE_FIELD_PATTERN,
    ORACLE_JSON_SELECTOR_PATTERN,
    ORACLE_OPERATORS,
    ORACLE_LIVE_CAPTURES,
    ORACLE_SERVICE_PATTERN,
    PUBLIC_SQL_PAYLOAD_PATTERN,
    ORACLE_HEADER_PATTERN,
    ORACLE_HTTP_PATH_PATTERN,
    ORACLE_FORBIDDEN_HEADERS,
    RUNTIME_INTERPRETERS,
    HTTP_SERVER_PUBLIC_ATTRIBUTES,
    RESERVED_STARTER_PATHS,
    logger,
    DraftPublishBusy,
    PUBLIC_CONSTRAINT_KEYS,
    PLAN_FIELDS,
    BUILD_FIELDS,
    PROTECTED_SPEC_FIELDS,
    AUTHORING_STRATEGIES,
    AUTHORING_STRATEGY_MODES,
    AUTHORING_STRATEGY_PUBLIC_LABELS,
    REUSE_MIN_RELEVANCE_SCORE,
    SOURCE_RUNTIME_ENTRY_LIMIT,
    SOURCE_RUNTIME_FILE_BYTES,
    BATCH_TOPIC_REUSE_MARKERS,
    AUTONOMOUS_VALIDATION_MAX_ROUNDS,
    _runtime_is_windows,
    _runtime_check_command,
    _runtime_workspace_note,
    model_json,
    _model_constraints,
    _is_source_native_spec,
    _source_for_spec,
    _draft_hint_policy,
    _teacher_strategy_progress,
    _source_runtime_context,
    _invents_source_report_protocol,
    _canonical_package_path,
    _tokens,
    _slug,
    _infer_category,
    _infer_difficulty,
    _profile_for,
    _profile_uses_legacy_report_protocol,
    _catalog_search_text,
    search_candidates,
    _reusable_candidates,
    _candidate_supports_batch_topic,
    _infer_exercise_mode,
    _public_spec,
    _bounded_mapping,
    _stage_metadata,
    _simulation_private_solution,
    _emit_progress,
    _audit,
    _starter_files,
)
from .authoring_contracts import (
    _GENERATED_CHECK_ARGUMENT_RE,
    PRIVATE_FLAG_PATH_PATTERN,
    PYTHON_MUTATING_PATH_METHODS,
    _base_spec,
    _normalize_oracle_contract,
    _normalize_runtime_contract,
    _replace_platform_started_runtime_instruction,
    _synchronize_platform_started_runtime_instructions,
    _normalize_generated_flag_delivery_language,
    _public_uses_nonplatform_flag_delivery,
    _normalize_private_solution_runtime_contract,
    _synchronize_generated_metadata,
    _synchronize_requested_metadata,
    _strip_legacy_submission_instructions,
    _append_oracle_instructions,
    _append_manual_flag_instructions,
    _safe_public_state_action,
    _normalize_generated_check_contract,
    _normalize_model_spec,
    _enforce_explicit_public_constraints,
    draft_view,
    draft_student_preview_view,
    catalog_item_view,
)
from .authoring_static_checks import (
    _source_runtime_static_diagnostics,
    _candidate_source_runtime_static_diagnostics,
    _python_static_string,
    _python_module_string_constants,
    _python_path_constructor_value,
    _python_mutated_starter_paths,
    _text_runtime_mutated_starter_paths,
    _runtime_references_private_flag,
    _runtime_contract_diagnostics,
    _public_private_flag_path_claims,
    _private_solution_runtime_diagnostics,
    _public_protected_disclosures,
    _oracle_assertion_accepts_literal,
    _python_static_request_paths,
    _python_assignment_gate_fields,
    _unguarded_python_gate_assignments,
    _static_route_completion_shortcuts,
    _student_file_protocol_findings,
    _spec_searchable_text,
    _requests_native_pwn_mechanic,
    _native_pwn_artifact_diagnostics,
    _deterministic_preflight_findings,
)
from .authoring_diagnostics import (
    _explicit_strategy_from_brief,
    _strategy_fallback,
    _select_authoring_strategy,
    _is_derivative_review_wrapper,
    _merge_deterministic_review,
    _validation_review_response_complete,
    _review_requires_repair,
    _review_can_attest,
    _refresh_stale_preflight_from_fresh_review,
    _normalize_validation_review,
    _refresh_deterministic_preflight_review,
)
from .authoring_build import (
    _extract_artifact_bundle,
    _artifact_bundle_response_complete,
    _contract_bundle_response_complete,
    _model_plan,
    _hybrid_task_support_scenario,
    _generic_security_scenario_mismatches_brief,
    _design_simulation_scenario,
    _model_build,
    _model_simulation_preflight_review,
    _model_preflight_review,
)
from .authoring_closures import (
    _apply_model_file_edits,
    _needs_artifact_closure_repair,
    _needs_coherence_rebuild,
    _needs_contract_closure_repair,
    _model_artifact_closure_repair,
    _model_contract_closure_repair,
    _model_coherence_rebuild,
)
from .authoring_repair import (
    _model_repair,
    _repair_simulation_until_clear,
    _repair_until_clear,
)
from .authoring_drafts import (
    _authoring_pipeline,
    create_draft,
    create_manual_draft,
    _revision_baseline,
    revise_draft,
    _generated_package_path,
    _generated_package_cleanup_root,
    remove_generated_package_assets,
    _delete_linked_published_drafts,
    delete_published_challenge,
    delete_draft,
)
from .authoring_validation import (
    _package_digest,
    _publish_validation_is_current,
    _valid_interfaces,
    _model_validate,
    validate_draft,
    _validation_repair_review,
    _autonomous_round_summary,
    _prime_clean_preflight_attestation,
    autonomously_validate_draft,
)
from .authoring_publish import (
    _prepare_package_path,
    _write_custom_package,
    _write_simulation_package,
    _snapshot_source_package,
    publish_draft,
)

install_facade_proxy(
    __name__,
    (
        authoring_specs,
        authoring_contracts,
        authoring_static_checks,
        authoring_diagnostics,
        authoring_build,
        authoring_closures,
        authoring_repair,
        authoring_drafts,
        authoring_validation,
        authoring_publish,
    ),
)
