from __future__ import annotations

import datetime
from typing import Any


BUCKET_TO_TRIAGE = {
    "high_confidence": "TRIAGED_AUTO_FINAL",
    "needs_manual_review": "NEEDS_TEACHER_REVIEW",
    "security_anomaly": "SECURITY_QUARANTINED",
    "student_regrade": "APPEAL_OPEN",
}


def compute_five_factor_confidence(
    *,
    sym_coverage_ratio: float,
    citation_valid_ratio: float,
    mean_divergence: float,
    cluster_similarity: float = 0.9,
    dual_judge_agreement: float = 0.95,
    has_security_alert: bool = False,
) -> float:
    if has_security_alert:
        return 0.0
    raw = (
        0.35 * max(0.0, min(1.0, sym_coverage_ratio))
        + 0.20 * max(0.0, min(1.0, citation_valid_ratio))
        + 0.20 * max(0.0, min(1.0, 1.0 - mean_divergence))
        + 0.15 * max(0.0, min(1.0, cluster_similarity))
        + 0.10 * max(0.0, min(1.0, dual_judge_agreement))
    )
    return round(raw, 4)


def partition_triage_buckets(
    runs: list[dict[str, Any]],
    *,
    open_appeal_run_ids: set[str] | None = None,
) -> dict[str, Any]:
    appeals = open_appeal_run_ids or set()
    buckets: dict[str, list[dict[str, Any]]] = {
        "high_confidence": [],
        "needs_manual_review": [],
        "security_anomaly": [],
        "student_regrade": [],
    }
    for run in runs:
        rid = str(run.get("runId") or run.get("id") or "")
        status = str(run.get("triageStatus") or run.get("triage_status") or "NEEDS_TEACHER_REVIEW")
        if rid in appeals or status == "APPEAL_OPEN":
            buckets["student_regrade"].append(run)
        elif status == "SECURITY_QUARANTINED" or bool(run.get("securityFlags")):
            buckets["security_anomaly"].append(run)
        elif status == "TRIAGED_AUTO_FINAL":
            buckets["high_confidence"].append(run)
        else:
            buckets["needs_manual_review"].append(run)
    return {
        "counts": {k: len(v) for k, v in buckets.items()},
        "buckets": buckets,
    }


def filter_safe_batch_confirm(
    runs: list[dict[str, Any]],
    requested_run_ids: list[str],
    *,
    min_confidence: float = 0.85,
    open_appeal_run_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Server-side second guard: only approves high-confidence, zero-alert, zero-appeal runs."""
    wanted = set(str(r) for r in requested_run_ids)
    appeals = open_appeal_run_ids or set()
    approved: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for run in runs:
        rid = str(run.get("runId") or run.get("id") or "")
        if rid not in wanted:
            continue
        status = str(run.get("triageStatus") or run.get("triage_status") or "")
        conf = float(run.get("confidenceScore") or run.get("confidence_score") or 0.0)
        sec_flags = run.get("securityFlags") or run.get("security_flags") or []
        if rid in appeals or status == "SECURITY_QUARANTINED" or sec_flags or conf < min_confidence:
            rejected.append({"runId": rid, "reason": "ELIGIBILITY_BLOCKED", "triageStatus": status, "confidence": conf})
            continue
        approved.append(run)
    return approved, rejected


def preview_retroactive_regrade(
    runs: list[dict[str, Any]],
    weight_overrides: dict[str, float],
    *,
    pass_line: float = 60.0,
) -> dict[str, Any]:
    """Zero-LLM, zero-sandbox DB/in-memory retroactive regrade diff preview (P95 << 2s)."""
    diffs: list[dict[str, Any]] = []
    before_scores: list[float] = []
    after_scores: list[float] = []

    for run in runs:
        before = float(run.get("totalScore") or 0.0)
        before_scores.append(before)
        criteria = run.get("criteria") or []
        after = 0.0
        for crit in criteria:
            cid = str(crit.get("criterionId") or "")
            awarded = float(crit.get("awarded") or 0.0)
            old_max = float(crit.get("maxPoints") or 0.0)
            if cid in weight_overrides and old_max > 0:
                new_max = max(0.0, float(weight_overrides[cid]))
                scaled = awarded * (new_max / old_max)
                after += round(min(new_max, max(0.0, scaled)), 2)
            else:
                after += awarded
        after = round(after, 2) if criteria else before
        after_scores.append(after)
        if before < pass_line <= after:
            crossed = "pass_gained"
        elif before >= pass_line > after:
            crossed = "pass_lost"
        else:
            crossed = "none"
        diffs.append({
            "runId": str(run.get("runId") or run.get("id") or ""),
            "studentName": str(run.get("studentName") or ""),
            "clusterId": run.get("clusterId"),
            "beforeScore": round(before, 2),
            "afterScore": after,
            "delta": round(after - before, 2),
            "crossedPassLine": crossed,
        })

    affected = sum(1 for d in diffs if abs(d["delta"]) > 1e-6)
    avg_before = round(sum(before_scores) / len(before_scores), 2) if before_scores else 0.0
    avg_after = round(sum(after_scores) / len(after_scores), 2) if after_scores else 0.0
    return {
        "totalRuns": len(runs),
        "affectedCount": affected,
        "avgBefore": avg_before,
        "avgAfter": avg_after,
        "avgDelta": round(avg_after - avg_before, 2),
        "passGainedCount": sum(1 for d in diffs if d["crossedPassLine"] == "pass_gained"),
        "passLostCount": sum(1 for d in diffs if d["crossedPassLine"] == "pass_lost"),
        "items": diffs,
    }


def build_misconception_heatmap(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate Rubric criterion x Course Material anchor failure heatmap for cohort debriefing."""
    matrix: dict[tuple[str, str], dict[str, Any]] = {}
    for run in runs:
        for crit in run.get("criteria") or []:
            cid = str(crit.get("criterionId") or "")
            ctitle = str(crit.get("title") or cid)
            awarded = float(crit.get("awarded") or 0.0)
            max_pts = float(crit.get("maxPoints") or 1.0)
            lost = max(0.0, max_pts - awarded)
            anchors = crit.get("materialProvenance") or [{"anchorId": "unlinked", "locatorKey": "unlinked", "materialTitle": "未绑定讲义", "pageNumber": 0}]
            for anc in anchors:
                aid = str(anc.get("anchorId") or "unlinked")
                key = (cid, aid)
                cell = matrix.setdefault(key, {
                    "criterionId": cid,
                    "criterionTitle": ctitle,
                    "anchorId": aid,
                    "locatorKey": str(anc.get("locatorKey") or ""),
                    "materialTitle": str(anc.get("materialTitle") or ""),
                    "pageNumber": int(anc.get("pageNumber") or 0),
                    "affectedCount": 0,
                    "totalRuns": 0,
                    "sumLossRatio": 0.0,
                })
                cell["totalRuns"] += 1
                if lost > 0.05 * max_pts:
                    cell["affectedCount"] += 1
                    cell["sumLossRatio"] += lost / max(1.0, max_pts)

    cells = []
    for cell in matrix.values():
        avg_loss = round(cell["sumLossRatio"] / max(1, cell["totalRuns"]), 3)
        cells.append({
            "criterionId": cell["criterionId"],
            "criterionTitle": cell["criterionTitle"],
            "anchorId": cell["anchorId"],
            "locatorKey": cell["locatorKey"],
            "materialTitle": cell["materialTitle"],
            "pageNumber": cell["pageNumber"],
            "affectedCount": cell["affectedCount"],
            "totalRuns": cell["totalRuns"],
            "avgLossRatio": avg_loss,
        })
    cells.sort(key=lambda c: (c["affectedCount"], c["avgLossRatio"]), reverse=True)
    return {"cells": cells, "totalRuns": len(runs)}


def build_appeal_record(
    *,
    run_id: str,
    snapshot_sha256: str,
    criterion_id: str,
    user_id: int,
    category: str,
    reason: str,
    abc_id: str | None = None,
    attach_diff: bool = True,
) -> dict[str, Any]:
    return {
        "runId": str(run_id),
        "snapshotSha256": str(snapshot_sha256 or ""),
        "criterionId": str(criterion_id),
        "abcId": abc_id,
        "userId": int(user_id),
        "category": str(category or "rubric_question"),
        "reason": str(reason or "").strip()[:4000],
        "attachDiff": bool(attach_diff),
        "status": "OPEN",
        "createdAt": datetime.datetime.utcnow().isoformat() + "Z",
    }
