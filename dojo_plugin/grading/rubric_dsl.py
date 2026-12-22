from __future__ import annotations

import ast
import copy
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

from .corridor_expr import CorridorExpressionError, evaluate_corridor_expr


DISCLOSURE_MODES = frozenset({"IMMEDIATE_COACHING", "POST_DEADLINE_RELEASE", "EXAM_SILENT"})
DISCLOSURE_ALIASES = {
    "PRACTICE_IMMEDIATE": "IMMEDIATE_COACHING",
    "HOMEWORK_DEFERRED": "POST_DEADLINE_RELEASE",
    "EXAM_SILENT_REDACTED": "EXAM_SILENT",
}
QUESTION_TYPES = frozenset({"coding", "binary_re", "exploit", "web_sec", "practice", "simulation", "quiz"})
GRADING_MODES = frozenset({"DETERMINISTIC_ONLY", "HYBRID_CORRIDOR", "AI_ANCHORED_WITH_HARD_GATE"})
SCORING_MODES = frozenset({"SINGLE_TRACK", "DUAL_TRACK"})
RUBRIC_STATUSES = frozenset({"DRAFT", "CALIBRATED", "PUBLISHED", "SUPERSEDED"})
BASE_INVALID_FLAGS = frozenset({"ABSENT", "ASSIGNMENT_MISMATCH", "RAW_TEMPLATE_ONLY"})


class RubricValidationError(ValueError):
    pass


def normalize_disclosure_mode(raw: str | None) -> str:
    key = DISCLOSURE_ALIASES.get(str(raw or "IMMEDIATE_COACHING").strip().upper(), str(raw or "IMMEDIATE_COACHING").strip().upper())
    if key not in DISCLOSURE_MODES:
        raise RubricValidationError(f"Unsupported disclosure policy mode: {raw}")
    return key


def _load_authoring_standards_module():
    path = Path(__file__).resolve().parents[1] / "authoring_standards" / "__init__.py"
    spec = importlib.util.spec_from_file_location("_aisecedu_authoring_standards", path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def validate_authoring_standards_binding(
    course_id: int | str | None,
    question_type: str = "practice",
    assignment_id: str | None = None,
    dsl: dict[str, Any] | None = None,
) -> dict[str, Any]:
    mapped_type = question_type if question_type in {"general", "quiz", "practice", "coding", "simulation"} else "practice"
    mod = _load_authoring_standards_module()
    if mod is None:
        digest = hashlib.sha256(f"{course_id}:{mapped_type}:{assignment_id}".encode("utf-8")).hexdigest()
        return {"resolved_layer_ids": ["global.default"], "locked_requirements": {}, "standards_digest_sha256": digest, "violations": []}
    bundle = mod.resolve(course_id=course_id, question_type=mapped_type, assignment_id=assignment_id)
    locked_reqs = {k: bundle["requirements"].get(k) for k in bundle.get("locked", []) if k in bundle.get("requirements", {})}
    violations: list[str] = []
    if isinstance(dsl, dict):
        scoring_mode = str(dsl.get("scoringMode") or dsl.get("scoring_mode") or "SINGLE_TRACK").upper()
        if locked_reqs.get("separateTeacherAnswers") is True and dsl.get("allow_secret_disclosure") is True:
            violations.append("Locked standard separateTeacherAnswers=true prohibits disclosing secret references")
        if locked_reqs.get("graderOutsideWorkspace") is True and dsl.get("trust_student_result_txt") is True:
            violations.append("Locked standard graderOutsideWorkspace=true prohibits trusting student self-reported files")
        if locked_reqs.get("reportRequired") is False and scoring_mode == "SINGLE_TRACK" and dsl.get("require_word_report") is True:
            violations.append("Locked standard reportRequired=false prohibits mandatory Word reports in native mode")
    return {
        "resolved_layer_ids": [layer["id"] for layer in bundle.get("layers", [])],
        "locked_requirements": locked_reqs,
        "standards_digest_sha256": bundle["digest"],
        "violations": violations,
    }


def validate_rubric_dsl(raw_dsl: dict[str, Any]) -> tuple[dict[str, Any], str, list[str]]:
    if not isinstance(raw_dsl, dict):
        raise RubricValidationError("Rubric DSL must be a JSON object")
    dsl = copy.deepcopy(raw_dsl)
    errors: list[str] = []

    if dsl.get("schema_version") != "hybrid-rubric-v1":
        errors.append("schema_version must be 'hybrid-rubric-v1'")
    if not str(dsl.get("rubric_id") or "").startswith("rub_"):
        errors.append("rubric_id must start with 'rub_'")
    if dsl.get("question_type") not in QUESTION_TYPES:
        errors.append(f"Invalid question_type: {dsl.get('question_type')}")
    max_score = dsl.get("max_score", 100)
    if not isinstance(max_score, (int, float)) or not (1 <= float(max_score) <= 1000):
        errors.append("max_score must be in [1, 1000]")

    scoring_mode = str(dsl.get("scoringMode") or dsl.get("scoring_mode") or "SINGLE_TRACK").upper()
    if scoring_mode not in SCORING_MODES:
        errors.append(f"Invalid scoringMode: {scoring_mode}")
    dsl["scoringMode"] = scoring_mode

    dp = dsl.get("disclosure_policy") or {}
    if isinstance(dp, str):
        dp = {"mode": dp}
    try:
        dp["mode"] = normalize_disclosure_mode(dp.get("mode"))
    except RubricValidationError as exc:
        errors.append(str(exc))
    dp.setdefault("show_secret_test_names", False)
    dp.setdefault("show_material_anchors", dp.get("mode") != "EXAM_SILENT")
    dp.setdefault("show_line_citations", dp.get("mode") != "EXAM_SILENT")
    dp.setdefault("reveal_after_utc", None)
    dsl["disclosure_policy"] = dp

    criteria = dsl.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        errors.append("criteria must be a non-empty list")
    else:
        for idx, crit in enumerate(criteria):
            if not isinstance(crit, dict):
                errors.append(f"criteria[{idx}] must be an object")
                continue
            if crit.get("grading_mode") not in GRADING_MODES:
                errors.append(f"criteria[{idx}].grading_mode invalid")
            corridor = crit.get("score_corridor") or {}
            for key in ("hard_gate_expr", "base_sym_expr", "floor_expr", "ceiling_expr"):
                expr = corridor.get(key)
                if not isinstance(expr, str) or not expr.strip():
                    errors.append(f"criteria[{idx}].score_corridor.{key} missing")
                else:
                    try:
                        ast.parse(expr, mode="eval")
                    except SyntaxError:
                        errors.append(f"criteria[{idx}].score_corridor.{key} invalid syntax")

    triage = dsl.get("triage_policy") or {}
    triage.setdefault("auto_publish_min_confidence", 0.85)
    triage.setdefault("divergence_circuit_breaker_threshold", 0.20)
    triage.setdefault("dual_judge_above_weight", 15.0)
    triage.setdefault("always_require_human_confirm_in_exam", True)
    dsl["triage_policy"] = triage

    canonical = json.dumps(dsl, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return dsl, hashlib.sha256(canonical.encode("utf-8")).hexdigest(), errors


def evaluate_criteria_corridors(dsl: dict[str, Any], probe_results: dict[str, Any]) -> list[dict[str, Any]]:
    evaluated: list[dict[str, Any]] = []
    for crit in dsl.get("criteria", []):
        max_pts = float(crit.get("max_score", 0.0))
        corridor = crit.get("score_corridor") or {}
        on_fail = corridor.get("on_hard_gate_fail") or {"floor": 0.0, "ceiling": 0.0, "quarantine": False}
        gate_passed = bool(evaluate_corridor_expr(corridor["hard_gate_expr"], probe_results))
        if not gate_passed:
            floor = max(0.0, min(max_pts, float(on_fail.get("floor", 0.0))))
            ceiling = max(floor, min(max_pts, float(on_fail.get("ceiling", 0.0))))
            sym, quarantine, reason_code = floor, bool(on_fail.get("quarantine", False)), str(on_fail.get("reason_code") or "HARD_GATE_FAILED")
        else:
            floor = max(0.0, min(max_pts, float(evaluate_corridor_expr(corridor["floor_expr"], probe_results))))
            ceiling = max(floor, min(max_pts, float(evaluate_corridor_expr(corridor["ceiling_expr"], probe_results))))
            sym = max(floor, min(ceiling, float(evaluate_corridor_expr(corridor["base_sym_expr"], probe_results))))
            quarantine, reason_code = False, ""
        evaluated.append({
            "criterionId": str(crit["criterion_id"]),
            "title": str(crit.get("title") or crit["criterion_id"]),
            "stage": str(crit.get("stage") or "basic"),
            "gradingMode": str(crit.get("grading_mode") or "HYBRID_CORRIDOR"),
            "maxPoints": max_pts,
            "gatePassed": gate_passed,
            "floor": round(floor, 2),
            "sym": round(sym, 2),
            "ceiling": round(ceiling, 2),
            "quarantine": quarantine,
            "reasonCode": reason_code,
            "deterministicOnly": floor == ceiling,
        })
    return evaluated


def score_dual_track(
    *,
    assignment_key: str,
    preflight_flag: str = "OK",
    base_submitted: bool = True,
    base_metrics: dict[str, Any] | None = None,
    base_ai_delta: float | None = None,
    thinking_submitted: bool = False,
    platform_solved: bool = False,
    platform_partial_score: float = 0.0,
    thinking_advanced_done: bool = False,
    thinking_ai_score: float | None = None,
    claimed_platform_pass: bool = False,
    flag_verified: bool = False,
    base_weight: float = 0.6,
    thinking_weight: float = 0.4,
) -> dict[str, Any]:
    """Dual-Track scorer: base_score in [70, 100] when validly submitted; thinking_score in [0, 100] (0 if unattempted)."""
    metrics = base_metrics or {}
    flags: list[str] = []
    needs_review = False

    if not base_submitted or preflight_flag in BASE_INVALID_FLAGS:
        base_status = preflight_flag if preflight_flag in BASE_INVALID_FLAGS else "ABSENT"
        base_score, base_tier, needs_review = 0.0, "N/A", True
        flags.append(f"BASE_{base_status}")
    elif preflight_flag == "EXEMPT_ALTERNATIVE_PROJECT":
        base_status, base_score, base_tier, needs_review = "EXEMPT_REVIEW", 90.0, "EXEMPT", True
        flags.append("EXEMPT_ALTERNATIVE_PROJECT")
    else:
        words, images = int(metrics.get("wordCount") or 0), int(metrics.get("imageCount") or 0)
        raw_base = 74.0
        raw_base += 12.0 if (words >= 4500 or (words >= 2500 and images >= 12)) else (7.0 if (words >= 2000 or images >= 6) else (3.0 if (words >= 1000 or images >= 3) else 0.0))
        if metrics.get("hasDiagrams") or images >= 15:
            raw_base += 4.0
        if metrics.get("hasCode"):
            raw_base += 4.0
        if metrics.get("hasDebugNotes"):
            raw_base += 4.0
        if base_ai_delta is not None:
            raw_base += max(-8.0, min(8.0, float(base_ai_delta)))
        base_score = round(max(70.0, min(100.0, raw_base)), 2)
        base_tier = "A" if base_score >= 93 else ("B" if base_score >= 85 else ("C" if base_score >= 78 else "D"))
        base_status = "GRADED"

    if claimed_platform_pass and not platform_solved and not flag_verified:
        flags.append("PLATFORM_CLAIM_MISMATCH")
        needs_review = True

    if not thinking_submitted and not platform_solved and not flag_verified:
        thinking_score, thinking_status, thinking_corridor = 0.0, "NOT_ATTEMPTED", (0.0, 0.0)
    elif platform_solved or flag_verified:
        floor, ceiling = ((85.0, 100.0) if thinking_advanced_done else (65.0, 78.0)) if assignment_key == "lab3" else (65.0, 100.0)
        candidate = min(ceiling, floor + (18.0 if thinking_submitted else 8.0)) if thinking_ai_score is None else float(thinking_ai_score)
        thinking_score, thinking_status, thinking_corridor = round(max(floor, min(ceiling, candidate)), 2), "GRADED", (floor, ceiling)
    else:
        floor, ceiling = 0.0, 55.0
        candidate = max(20.0, min(55.0, float(platform_partial_score or 35.0))) if thinking_ai_score is None else float(thinking_ai_score)
        thinking_score, thinking_status, thinking_corridor = round(max(floor, min(ceiling, candidate)), 2), "PARTIAL_UNVERIFIED", (floor, ceiling)

    return {
        "scoringMode": "DUAL_TRACK",
        "base": {"score": base_score, "tier": base_tier, "status": base_status, "corridor": [70.0, 100.0] if base_status == "GRADED" else [0.0, 0.0]},
        "thinking": {"score": thinking_score, "status": thinking_status, "platformVerified": bool(platform_solved or flag_verified), "corridor": list(thinking_corridor)},
        "weightedTotal": round(base_weight * base_score + thinking_weight * thinking_score, 2),
        "flags": flags,
        "needsTeacherReview": needs_review,
    }


def project_report_for_disclosure(
    report: dict[str, Any],
    disclosure_mode: str,
    *,
    now_utc: datetime.datetime | None = None,
    reveal_after_utc: str | datetime.datetime | None = None,
    is_teacher: bool = False,
) -> dict[str, Any]:
    mode = normalize_disclosure_mode(disclosure_mode)
    if is_teacher:
        return {**report, "disclosurePolicy": mode, "isDisclosed": True}

    receipt = {
        "runId": report.get("runId"),
        "attemptNumber": report.get("attemptNumber", 1),
        "snapshotSha256": report.get("snapshotSha256", ""),
        "submittedAt": report.get("submittedAt", ""),
        "disclosurePolicy": mode,
        "isDisclosed": False,
        "collectedArtifacts": report.get("collectedArtifacts", []),
    }
    if mode == "EXAM_SILENT":
        return receipt
    if mode == "POST_DEADLINE_RELEASE":
        now = now_utc or datetime.datetime.now(datetime.timezone.utc)
        now = now.replace(tzinfo=datetime.timezone.utc) if now.tzinfo is None else now
        released = False
        if reveal_after_utc:
            target = datetime.datetime.fromisoformat(reveal_after_utc.replace("Z", "+00:00")) if isinstance(reveal_after_utc, str) else reveal_after_utc
            target = target.replace(tzinfo=datetime.timezone.utc) if target.tzinfo is None else target
            released = now >= target
        if not released:
            receipt["revealAfterUtc"] = reveal_after_utc if isinstance(reveal_after_utc, str) else (reveal_after_utc.isoformat() if reveal_after_utc else None)
            return receipt

    sanitized = copy.deepcopy(report)
    sanitized["disclosurePolicy"] = mode
    sanitized["isDisclosed"] = True
    for crit in sanitized.get("criteria") or []:
        crit["materialProvenance"] = [anc for anc in (crit.get("materialProvenance") or []) if anc.get("studentDisclosable", True) is True]
    return sanitized


__all__ = [
    "BASE_INVALID_FLAGS",
    "CorridorExpressionError",
    "DISCLOSURE_ALIASES",
    "DISCLOSURE_MODES",
    "GRADING_MODES",
    "QUESTION_TYPES",
    "RUBRIC_STATUSES",
    "RubricValidationError",
    "SCORING_MODES",
    "evaluate_corridor_expr",
    "evaluate_criteria_corridors",
    "normalize_disclosure_mode",
    "project_report_for_disclosure",
    "score_dual_track",
    "validate_authoring_standards_binding",
    "validate_rubric_dsl",
]
