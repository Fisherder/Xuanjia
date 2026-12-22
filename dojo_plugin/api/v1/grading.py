from __future__ import annotations

import hashlib
import json

from flask import Response, request, stream_with_context
from flask_restx import Namespace, Resource
from CTFd.models import db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...agent_runtime.jobs import enqueue_job, publish_pending_outbox
from ...grading.evidence_harvester import preflight_workspace_artifacts, sign_evidence_bundle
from ...grading.ledger import fetch_student_published_grades
from ...grading.models import GradingMaterialAnchors, GradingRubricVersions, GradingRuns, grading_id
from ...grading.rubric_dsl import normalize_disclosure_mode, project_report_for_disclosure
from ...grading.triage import build_appeal_record
from ...grading.worker_handlers import (
    execute_grading_run_pipeline,
    format_grading_sse_frame,
    publish_grading_stage_event,
    read_grading_run_events,
)
from ...models import DojoAdmins, DojoChallenges, Dojos, LearningAppeals, LearningAttempts, LearningAuditEvents
from ...product.preview_guard import is_preview_student_active


grading_namespace = Namespace("grading", description="AI neuro-symbolic autograding endpoints")


def _is_teacher_for_dojo(user, dojo_id: int) -> bool:
    if is_preview_student_active() or str(request.args.get("preview") or "").lower() == "student":
        return False
    if getattr(user, "type", None) == "admin":
        return True
    return DojoAdmins.query.filter_by(dojo_id=dojo_id, user_id=user.id).first() is not None


def _active_rubric_for_challenge(challenge_id: int):
    return (
        GradingRubricVersions.query.filter_by(challenge_id=challenge_id, status="PUBLISHED").order_by(GradingRubricVersions.version.desc()).first()
        or GradingRubricVersions.query.filter_by(challenge_id=challenge_id).order_by(GradingRubricVersions.version.desc()).first()
    )


def _student_root_for_challenge(dc) -> str:
    data = (dc.data or {}) if dc else {}
    layout = data.get("workspace_layout") if isinstance(data.get("workspace_layout"), dict) else {}
    return str(layout.get("studentRoot") or layout.get("student_root") or "/challenge")


def _resolve_challenge_submission_mode(dc, dsl: dict, harvest_spec: dict) -> tuple[str, bool]:
    dc_data = (dc.data or {}) if dc is not None and isinstance(getattr(dc, "data", None), dict) else {}
    layout = dc_data.get("workspace_layout") if isinstance(dc_data.get("workspace_layout"), dict) else {}
    editable_paths = [
        p for p in (layout.get("editablePaths") or layout.get("editable_paths") or []) if str(p or "").strip()
    ]
    collect_paths = [
        p
        for p in (harvest_spec.get("collect_paths") or [])
        if isinstance(p, dict) and str(p.get("relative_path") or "").strip()
    ]
    runtime = str(harvest_spec.get("runtime") or dc_data.get("runtime_environment") or "").strip().lower()
    is_windows_vm = "win" in runtime
    explicit_mode = str(
        dc_data.get("submission_mode") or harvest_spec.get("submission_mode") or dsl.get("submission_mode") or ""
    ).strip().lower()
    if explicit_mode == "flag":
        return "flag", False
    if explicit_mode in {"workspace_coding", "coding", "workspace"}:
        return "workspace_coding", True
    if collect_paths:
        return "workspace_coding", True

    rubric_kind = str(dsl.get("rubric_kind") or dsl.get("kind") or "").strip().lower()
    criteria = dsl.get("criteria") if isinstance(dsl.get("criteria"), list) else []
    has_coding_probe = any(
        isinstance(c, dict)
        and str(c.get("probe_type") or c.get("kind") or "").strip().lower()
        in {"compile", "unit_test", "code_check", "workspace_diff", "static_analysis"}
        for c in criteria
    )
    mod_id = str(getattr(getattr(dc, "module", None), "id", None) or "").strip().lower()
    if not is_windows_vm and (
        editable_paths
        or rubric_kind in {"coding", "workspace_coding"}
        or has_coding_probe
        or mod_id == "secure-coding"
    ):
        return "workspace_coding", True
    return "flag", False


def _preflight_payload(_user, challenge_id: int | None):
    dc = DojoChallenges.query.filter_by(challenge_id=challenge_id).first() if challenge_id else None
    rubric = _active_rubric_for_challenge(challenge_id) if challenge_id else None
    dsl = rubric.dsl_json if rubric and isinstance(rubric.dsl_json, dict) else {}
    harvest_spec = dict(dsl.get("harvest_spec") or {})
    student_root = str(harvest_spec.get("student_root") or _student_root_for_challenge(dc))
    harvest_spec.setdefault("student_root", student_root)
    dc_data = (dc.data or {}) if dc is not None and isinstance(getattr(dc, "data", None), dict) else {}
    default_runtime = "windows_vm" if "win" in str(dc_data.get("runtime_environment") or "").lower() else "linux_container"
    harvest_spec.setdefault("runtime", default_runtime)
    harvest_spec.setdefault("collect_paths", [])
    preflight = preflight_workspace_artifacts(None, harvest_spec)
    dp = dsl.get("disclosure_policy") or {}
    mode = normalize_disclosure_mode(dp.get("mode") if isinstance(dp, dict) else (rubric.disclosure_mode if rubric else "IMMEDIATE_COACHING"))
    submission_mode, supports_workspace = _resolve_challenge_submission_mode(dc, dsl, harvest_spec)
    return {
        "success": True,
        "challengeId": challenge_id,
        "rubricVersionId": rubric.id if rubric else None,
        "scoringMode": rubric.scoring_mode if rubric else "SINGLE_TRACK",
        "studentRoot": student_root,
        "disclosurePolicy": mode,
        "challengeSubmissionMode": submission_mode,
        "supportsFlagFastTrack": True,
        "supportsWorkspaceHarvest": supports_workspace,
        "reflectionPrompts": harvest_spec.get("reflection_prompts") or [],
        **preflight,
    }


def _run_to_student_report(run: GradingRuns, *, is_teacher: bool = False) -> dict:
    ai_out = run.ai_judge_output if isinstance(run.ai_judge_output, dict) else {}
    corridor = run.corridor_summary if isinstance(run.corridor_summary, dict) else {}
    base_report = {
        "runId": run.id,
        "attemptNumber": 1,
        "snapshotSha256": run.snapshot_bundle_sha256 or "",
        "submittedAt": (run.created_at.isoformat() + "Z") if run.created_at else "",
        "fsmState": run.fsm_state,
        "triageStatus": run.triage_status,
        "degradedSymOnly": bool(run.degraded_sym_only),
        "scoringMode": run.scoring_mode or "SINGLE_TRACK",
        "trackScores": run.track_scores,
        "totalScore": float(run.total_score or 0.0),
        "maxScore": float(run.max_score or 100.0),
        "confidenceScore": float(run.confidence_score or 0.0),
        "criteria": ai_out.get("criteria") or corridor.get("criteria") or [],
        "collectedArtifacts": corridor.get("collectedArtifacts") or [],
    }
    return project_report_for_disclosure(base_report, run.disclosure_mode or "IMMEDIATE_COACHING", is_teacher=is_teacher)


def _create_and_dispatch_run(user, *, challenge_id: int, attempt_id: str | None, body: dict) -> tuple[dict, int]:
    dc = DojoChallenges.query.filter_by(challenge_id=challenge_id).first()
    dojo_id = int(dc.dojo_id) if dc else int(body.get("dojoId") or 0)
    idem = str(body.get("idempotencyKey") or "").strip()[:128] or None
    if idem:
        existing = GradingRuns.query.filter_by(user_id=user.id, challenge_id=challenge_id, idempotency_key=idem).first()
        if existing is not None:
            return {"success": True, "runId": existing.id, "jobId": existing.job_id, "sseUrl": f"/pwncollege_api/v1/grading/runs/{existing.id}/stream", "disclosurePolicy": existing.disclosure_mode, "deduplicated": True}, 200

    rubric = _active_rubric_for_challenge(challenge_id)
    dsl = rubric.dsl_json if rubric and isinstance(rubric.dsl_json, dict) else None
    mode = normalize_disclosure_mode(rubric.disclosure_mode if rubric else body.get("disclosurePolicy"))
    artifacts = body.get("artifactsByFile") if isinstance(body.get("artifactsByFile"), dict) else {}
    reflection = str(body.get("reflectionText") or json.dumps(body.get("reflectionAnswers") or {}, ensure_ascii=False))
    snap_sha = hashlib.sha256(json.dumps({"artifacts": artifacts, "reflection": reflection}, sort_keys=True).encode("utf-8")).hexdigest()

    run = GradingRuns(
        id=grading_id("grun"), dojo_id=dojo_id, challenge_id=challenge_id, user_id=user.id,
        attempt_id=attempt_id, rubric_version_id=rubric.id if rubric else None,
        trigger_kind=str(body.get("triggerKind") or "workspace_snapshot"), idempotency_key=idem,
        fsm_state="QUEUED", disclosure_mode=mode, scoring_mode=str(rubric.scoring_mode if rubric else body.get("scoringMode") or "SINGLE_TRACK"),
        snapshot_bundle_sha256=snap_sha,
    )
    db.session.add(run)
    db.session.flush()

    if dsl and bool(body.get("syncEvaluate")):
        probe_results = body.get("probeResults") if isinstance(body.get("probeResults"), dict) else {}
        anchors = [
            {"anchorId": a.id, "locatorKey": a.locator_key, "materialId": a.material_id, "pageNumber": a.page_number or 1, "blockType": a.block_type, "studentDisclosable": True, "content": a.content}
            for a in GradingMaterialAnchors.query.filter_by(dojo_id=dojo_id, student_disclosable=True).limit(60).all()
        ]
        outcome = execute_grading_run_pipeline(
            run_id=run.id, attempt_id=attempt_id, dsl=dsl, probe_results=probe_results,
            artifacts_by_file=artifacts, reflection_text=reflection, snapshot_sha256=snap_sha, candidate_anchors=anchors,
        )
        deb = {"probeResults": probe_results, "snapshotSha256": snap_sha}
        run.sym_evidence_bundle, run.sym_bundle_hmac = deb, sign_evidence_bundle(deb)
        run.ai_judge_output, run.fsm_state, run.triage_status = outcome, outcome["fsmState"], outcome["triageStatus"]
        run.total_score, run.max_score = outcome["totalScore"], outcome["maxScore"]
        run.confidence_score, run.max_divergence = outcome["confidenceScore"], outcome["maxDivergence"]
        run.security_flags, run.degraded_sym_only = outcome["securityFlags"], outcome["degradedSymOnly"]
        db.session.commit()
    else:
        job = enqueue_job(
            user.id, "grading.run.execute",
            {"runId": run.id, "attemptId": attempt_id, "challengeId": challenge_id, "dojoId": dojo_id, "dsl": dsl or {}, "probeResults": body.get("probeResults") or {}, "artifactsByFile": artifacts, "reflectionText": reflection, "snapshotSha256": snap_sha},
            dojo_id=dojo_id or None, idempotency_key=f"grun:{challenge_id}:{attempt_id or user.id}:{snap_sha[:16]}:{run.rubric_version_id or 'none'}",
        )
        run.job_id = job.id
        publish_grading_stage_event(run.id, attempt_id=attempt_id, fsm_state="QUEUED", stage_id="snapshot_forensics", stage_index=1, state="queued", label="已入队等待宿主机隔离沙箱取证", progress=5, snapshot_sha256=snap_sha)
        db.session.commit()
        try:
            publish_pending_outbox()
        except Exception:
            pass

    return {"success": True, "runId": run.id, "jobId": run.job_id, "sseUrl": f"/pwncollege_api/v1/grading/runs/{run.id}/stream", "disclosurePolicy": run.disclosure_mode, "snapshotSha256": run.snapshot_bundle_sha256}, 200


@grading_namespace.route("/challenges/<int:challenge_id>/preflight")
class GradingChallengePreflight(Resource):
    @authed_only
    def get(self, challenge_id):
        return _preflight_payload(get_current_user(), challenge_id)


@grading_namespace.route("/workspace/preflight")
class GradingWorkspacePreflight(Resource):
    @authed_only
    def get(self):
        cid = request.args.get("challengeId", type=int) or request.args.get("challenge_id", type=int)
        return _preflight_payload(get_current_user(), cid)

    @authed_only
    def post(self):
        body = request.get_json(silent=True) or {}
        cid = body.get("challengeId") or body.get("challenge_id")
        return _preflight_payload(get_current_user(), int(cid) if cid else None)


@grading_namespace.route("/attempts/<string:attempt_id>/submit")
class GradingAttemptSubmit(Resource):
    @authed_only
    def post(self, attempt_id):
        user, body = get_current_user(), request.get_json(silent=True) or {}
        attempt = LearningAttempts.query.filter_by(id=attempt_id, user_id=user.id).first()
        cid = int(attempt.challenge_id) if attempt else int(body.get("challengeId") or 0)
        if not cid:
            return {"success": False, "error": "challengeId is required"}, 400
        return _create_and_dispatch_run(user, challenge_id=cid, attempt_id=attempt_id, body=body)


@grading_namespace.route("/submit")
class GradingDirectSubmit(Resource):
    @authed_only
    def post(self):
        user, body = get_current_user(), request.get_json(silent=True) or {}
        cid = int(body.get("challengeId") or body.get("challenge_id") or 0)
        if not cid:
            return {"success": False, "error": "challengeId is required"}, 400
        return _create_and_dispatch_run(user, challenge_id=cid, attempt_id=body.get("attemptId"), body=body)


@grading_namespace.route("/runs/<string:run_id>")
class GradingRunDetail(Resource):
    @authed_only
    def get(self, run_id):
        user, run = get_current_user(), GradingRuns.query.filter_by(id=run_id).first()
        if run is None:
            return {"success": False, "error": "Grading run not found"}, 404
        is_teacher = _is_teacher_for_dojo(user, run.dojo_id)
        if run.user_id != user.id and not is_teacher:
            return {"success": False, "error": "Forbidden"}, 403
        return {"success": True, "report": _run_to_student_report(run, is_teacher=is_teacher)}


@grading_namespace.route("/runs/<string:run_id>/stream")
class GradingRunStream(Resource):
    @authed_only
    def get(self, run_id):
        user, run = get_current_user(), GradingRuns.query.filter_by(id=run_id).first()
        if run is None:
            return {"success": False, "error": "Grading run not found"}, 404
        is_teacher = _is_teacher_for_dojo(user, run.dojo_id)
        if run.user_id != user.id and not is_teacher:
            return {"success": False, "error": "Forbidden"}, 403
        events = read_grading_run_events(run_id) or [{
            "event": "grading.run.completed" if run.fsm_state in {"TRIAGED_AUTO_FINAL", "NEEDS_TEACHER_REVIEW", "FINAL_PUBLISHED"} else "grading.stage.updated",
            "runId": run.id, "fsmState": run.fsm_state, "stageId": "pedagogical_ai", "stageIndex": 4, "totalStages": 4,
            "state": "completed" if run.fsm_state != "QUEUED" else "queued", "progress": 100 if run.fsm_state != "QUEUED" else 5, "snapshotSha256": run.snapshot_bundle_sha256 or "",
        }]

        def _gen():
            for idx, ev in enumerate(events, 1):
                safe_ev = dict(ev)
                if not is_teacher and run.disclosure_mode == "EXAM_SILENT":
                    safe_ev["partialMetrics"] = {}
                yield format_grading_sse_frame(safe_ev, event_id=idx)

        return Response(stream_with_context(_gen()), mimetype="text/event-stream", headers={"Cache-Control": "no-cache"})


@grading_namespace.route("/runs/<string:run_id>/evidence")
class GradingRunEvidence(Resource):
    @authed_only
    def get(self, run_id):
        user, run = get_current_user(), GradingRuns.query.filter_by(id=run_id).first()
        if run is None:
            return {"success": False, "error": "Grading run not found"}, 404
        is_teacher = _is_teacher_for_dojo(user, run.dojo_id)
        if run.user_id != user.id and not is_teacher:
            return {"success": False, "error": "Forbidden"}, 403
        if not is_teacher and run.disclosure_mode == "EXAM_SILENT":
            return {"success": True, "isDisclosed": False, "snapshotSha256": run.snapshot_bundle_sha256}
        return {"success": True, "isDisclosed": True, "snapshotSha256": run.snapshot_bundle_sha256, "symBundleHmac": run.sym_bundle_hmac, "processTimeline": run.process_timeline or {}}


@grading_namespace.route("/runs/<string:run_id>/appeals")
class GradingRunAppeals(Resource):
    @authed_only
    def post(self, run_id):
        user, run = get_current_user(), GradingRuns.query.filter_by(id=run_id, user_id=get_current_user().id).first()
        if run is None:
            return {"success": False, "error": "Grading run not found"}, 404
        if run.disclosure_mode == "EXAM_SILENT":
            return {"success": False, "error": "Appeals are closed during EXAM_SILENT"}, 403
        body = request.get_json(silent=True) or {}
        criterion_id, reason = str(body.get("criterionId") or "").strip(), str(body.get("reason") or "").strip()
        if not criterion_id or not reason:
            return {"success": False, "error": "criterionId and reason are required"}, 400
        record = build_appeal_record(
            run_id=run.id, snapshot_sha256=run.snapshot_bundle_sha256 or "", criterion_id=criterion_id,
            abc_id=body.get("abcId"), user_id=user.id, category=str(body.get("category") or "rubric_question"),
            reason=reason, attach_diff=bool(body.get("attachDiff", True)),
        )
        run.triage_status = run.fsm_state = "APPEAL_OPEN"
        if run.assessment_id:
            db.session.add(LearningAppeals(assessment_id=run.assessment_id, user_id=user.id, reason=json.dumps(record, ensure_ascii=False), status="OPEN"))
        db.session.add(LearningAuditEvents(actor_id=user.id, action="grading.appeal.opened", resource_type="grading_run", resource_id=run.id, outcome="OK", details=record))
        db.session.commit()
        return {"success": True, "appeal": record}


@grading_namespace.route("/material-anchor/<string:anchor_id>")
class GradingMaterialAnchorDetail(Resource):
    @authed_only
    def get(self, anchor_id):
        user, anchor = get_current_user(), GradingMaterialAnchors.query.filter_by(id=anchor_id).first()
        if anchor is None:
            return {"success": False, "error": "Anchor not found"}, 404
        if not anchor.student_disclosable and not _is_teacher_for_dojo(user, anchor.dojo_id or 0):
            return {"success": False, "error": "Anchor not disclosable"}, 403
        return {
            "success": True,
            "anchor": {
                "anchorId": anchor.id, "locatorKey": anchor.locator_key, "materialId": anchor.material_id,
                "pageNumber": anchor.page_number or 1, "sectionHeading": " / ".join(anchor.section_path or []),
                "blockType": anchor.block_type, "studentDisclosable": bool(anchor.student_disclosable), "excerptMarkdown": anchor.content[:1200],
            },
        }


def _resolve_dojo_by_ref(dojo_ref: str):
    ref = str(dojo_ref or "").strip()
    if not ref:
        return None
    if ref.lstrip("-").isdigit():
        dojo = Dojos.query.filter_by(dojo_id=int(ref)).first()
        if dojo is not None:
            return dojo
    if "~" in ref:
        try:
            dojo = Dojos.from_id(ref).first()
            if dojo is not None:
                return dojo
        except (ValueError, TypeError):
            pass
    return Dojos.query.filter_by(id=ref).first()


@grading_namespace.route("/courses/<string:dojo_ref>/my-grades")
class GradingStudentMyGrades(Resource):
    @authed_only
    def get(self, dojo_ref):
        user = get_current_user()
        if user is None:
            return {"success": False, "error": "Authentication required"}, 401
        dojo = _resolve_dojo_by_ref(dojo_ref)
        if dojo is None:
            return {"success": False, "error": "Course not found"}, 404
        payload = fetch_student_published_grades(
            db.session,
            dojo.dojo_id,
            user_id=user.id,
            username=getattr(user, "name", "") or "",
            email=getattr(user, "email", "") or "",
        )
        return {
            "success": True,
            "dojoId": int(dojo.dojo_id),
            "dojoRef": dojo.reference_id,
            "dojoName": dojo.name or dojo.id,
            **payload,
        }


def register_workspace_environment_check_route(workspace_namespace) -> None:
    """Fix P0-1 404: handle POST /pwncollege_api/v1/workspace/environment/check by bridging to grading preflight."""

    @workspace_namespace.route("/environment/check")
    class WorkspaceEnvironmentCheckBridge(Resource):
        @authed_only
        def post(self):
            user, body = get_current_user(), request.get_json(silent=True) or {}
            cid = body.get("challengeId") or body.get("challenge_id")
            if cid is None:
                from ...lab_environments import lab_context
                _container, _manifest, challenge = lab_context(user)
                cid = challenge.challenge_id if challenge else None
            payload = _preflight_payload(user, int(cid) if cid else None)
            payload["deprecatedRoute"] = True
            payload["replacementRoute"] = "/pwncollege_api/v1/grading/workspace/preflight"
            return payload
