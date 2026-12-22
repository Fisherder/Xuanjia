from __future__ import annotations

import datetime
import json
import threading
from typing import Any, Callable

GRADING_STREAM = "teaching:grading"
GRADING_BATCH_STREAM = "teaching:grading-batch"

GRADING_REALTIME_JOB_KINDS = frozenset({
    "grading.run.execute",
    "grading.dry_run.calibrate",
    "grading.judge.backfill",
})
GRADING_BATCH_JOB_KINDS = frozenset({
    "grading.cluster.rebuild",
    "grading.rubric.retro_regrade",
    "grading.cluster.bulk_confirm",
    "grading.batch.import",
    "grading.material.graph_index",
})
GRADING_ALL_JOB_KINDS = GRADING_REALTIME_JOB_KINDS | GRADING_BATCH_JOB_KINDS

STAGE_SPECS = (
    ("snapshot_forensics", 1, "正在冻结工作区只读快照并计算证据摘要", 22),
    ("deterministic_probe", 2, "正在宿主机隔离沙箱执行确定性探针与静态门禁", 52),
    ("structural_diff", 3, "正在构建二进制/源码结构 Diff 与过程证据轨迹", 75),
    ("pedagogical_ai", 4, "正在执行课程资料页码溯源与走廊约束 AI 诊断", 95),
)

_MEM_EVENTS_LOCK = threading.RLock()
_MEM_RUN_EVENTS: dict[str, list[dict[str, Any]]] = {}


def stream_for_grading_job_kind(kind: str) -> str | None:
    if kind in GRADING_REALTIME_JOB_KINDS:
        return GRADING_STREAM
    if kind in GRADING_BATCH_JOB_KINDS:
        return GRADING_BATCH_STREAM
    return None


def grading_sse_channel(run_id: str) -> str:
    return f"grading:run:{run_id}"


def publish_grading_stage_event(
    run_id: str,
    *,
    event: str = "grading.stage.updated",
    attempt_id: str | None = None,
    fsm_state: str = "QUEUED",
    stage_id: str = "snapshot_forensics",
    stage_index: int = 1,
    state: str = "running",
    label: str = "",
    progress: int = 0,
    snapshot_sha256: str = "",
    partial_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "event": event,
        "runId": str(run_id),
        "attemptId": attempt_id,
        "fsmState": fsm_state,
        "stageId": stage_id,
        "stageIndex": int(stage_index),
        "totalStages": 4,
        "state": state,
        "label": label,
        "progress": max(0, min(100, int(progress))),
        "snapshotSha256": snapshot_sha256,
        "partialMetrics": partial_metrics or {},
        "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
    }
    with _MEM_EVENTS_LOCK:
        bucket = _MEM_RUN_EVENTS.setdefault(str(run_id), [])
        bucket.append(payload)
        if len(bucket) > 64:
            del bucket[:-64]
    try:
        from ..agent_runtime.stream_bus import get_stream_backend
        backend = get_stream_backend()
        backend.xadd(grading_sse_channel(run_id), {"event": event, "data": json.dumps(payload, ensure_ascii=False)}, maxlen=128)
    except Exception:
        pass
    return payload


def read_grading_run_events(run_id: str) -> list[dict[str, Any]]:
    with _MEM_EVENTS_LOCK:
        cached = list(_MEM_RUN_EVENTS.get(str(run_id), ()))
    if cached:
        return cached
    try:
        from ..agent_runtime.stream_bus import get_stream_backend
        backend = get_stream_backend()
        rows = backend.xrange(grading_sse_channel(run_id), "-", "+")
        return [json.loads(fields["data"]) for _eid, fields in rows if "data" in fields]
    except Exception:
        return []


def format_grading_sse_frame(event_payload: dict[str, Any], event_id: int = 1) -> str:
    ev_type = str(event_payload.get("event") or "grading.stage.updated")
    body = json.dumps(event_payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: {ev_type}\ndata: {body}\n\n"


def execute_grading_run_pipeline(
    *,
    run_id: str,
    dsl: dict[str, Any],
    probe_results: dict[str, Any],
    artifacts_by_file: dict[str, str],
    attempt_id: str | None = None,
    reflection_text: str = "",
    snapshot_sha256: str = "",
    candidate_anchors: list[dict[str, Any]] | None = None,
    llm_transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from .llm_judge import judge_submission_neuro_symbolic

    fsm_by_stage = {
        "snapshot_forensics": "HARVESTING_L2_L3",
        "deterministic_probe": "SANDBOX_VERIFYING",
        "structural_diff": "CANONICALIZING",
        "pedagogical_ai": "LLM_JUDGING",
    }
    for stage_id, idx, label, prog in STAGE_SPECS:
        publish_grading_stage_event(
            run_id,
            attempt_id=attempt_id,
            fsm_state=fsm_by_stage[stage_id],
            stage_id=stage_id,
            stage_index=idx,
            state="running",
            label=label,
            progress=prog,
            snapshot_sha256=snapshot_sha256,
            partial_metrics={"collectedFiles": sorted(artifacts_by_file.keys())},
        )

    outcome = judge_submission_neuro_symbolic(
        dsl=dsl,
        probe_results=probe_results,
        artifacts_by_file=artifacts_by_file,
        reflection_text=reflection_text,
        candidate_anchors=candidate_anchors,
        llm_transport=llm_transport,
    )
    final_event = (
        "grading.run.quarantined" if outcome["triageStatus"] == "SECURITY_QUARANTINED"
        else ("grading.run.degraded" if outcome["degradedSymOnly"] else "grading.run.completed")
    )
    publish_grading_stage_event(
        run_id,
        event=final_event,
        attempt_id=attempt_id,
        fsm_state=outcome["fsmState"],
        stage_id="pedagogical_ai",
        stage_index=4,
        state="completed",
        label="批改已完成",
        progress=100,
        snapshot_sha256=snapshot_sha256,
        partial_metrics={"totalScore": outcome["totalScore"], "maxScore": outcome["maxScore"]},
    )
    return outcome


def dispatch_grading_job(job, *, heartbeat=None) -> dict[str, Any]:
    """Thin entry point invoked by jobs_worker.process_job for all grading.* jobs."""
    payload = job.payload or {}
    kind = str(getattr(job, "kind", "") or "")
    if heartbeat is not None:
        heartbeat(job, stage=kind, progress=20, message=f"正在执行自动批改任务 {kind}")

    if kind in {"grading.run.execute", "grading.judge.backfill"}:
        return execute_grading_run_pipeline(
            run_id=str(payload.get("runId") or job.id),
            attempt_id=payload.get("attemptId"),
            dsl=payload.get("dsl") or {},
            probe_results=payload.get("probeResults") or {},
            artifacts_by_file=payload.get("artifactsByFile") or {},
            reflection_text=str(payload.get("reflectionText") or ""),
            snapshot_sha256=str(payload.get("snapshotSha256") or ""),
            candidate_anchors=payload.get("candidateAnchors") or [],
        )
    if kind == "grading.dry_run.calibrate":
        from .llm_judge import run_three_persona_calibration
        return run_three_persona_calibration(
            payload.get("dsl") or {},
            gold_probes=payload.get("goldProbes") or {},
            partial_probes=payload.get("partialProbes") or {},
            adversarial_probes=payload.get("adversarialProbes") or {},
            candidate_anchors=payload.get("candidateAnchors") or [],
        )
    if kind == "grading.cluster.rebuild":
        from .clustering import build_collusion_edges, build_solution_clusters
        runs = payload.get("runs") or []
        return {
            "clusters": build_solution_clusters(runs),
            "collusionEdges": build_collusion_edges(runs),
        }
    if kind == "grading.rubric.retro_regrade":
        from .triage import preview_retroactive_regrade
        return preview_retroactive_regrade(
            payload.get("runs") or [],
            payload.get("weightOverrides") or {},
            pass_line=float(payload.get("passLine") or 60.0),
        )
    if kind == "grading.batch.import":
        from .batch_importer import fuse_and_grade_batch
        return fuse_and_grade_batch(
            assignment_key=str(payload.get("assignmentKey") or "lab1"),
            archive_source=payload.get("archivePath") or b"",
            dojo_id=int(payload.get("dojoId") or 3839952),
            challenge_id=payload.get("challengeId"),
        )
    if kind == "grading.material.graph_index":
        from .material_indexer import extract_concept_graph, parse_material_to_anchors
        anchors = parse_material_to_anchors(
            material_id=str(payload.get("materialId") or "0"),
            revision_id=str(payload.get("revisionId") or "rev_1"),
            filename=str(payload.get("filename") or "material.md"),
            raw_bytes=str(payload.get("contentText") or "").encode("utf-8"),
            dojo_id=payload.get("dojoId"),
        )
        nodes, edges = extract_concept_graph(int(payload.get("dojoId") or 0), anchors)
        return {"anchorCount": len(anchors), "nodeCount": len(nodes), "edgeCount": len(edges)}
    return {"handled": True, "kind": kind}
