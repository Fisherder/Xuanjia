from __future__ import annotations

import datetime
import pathlib

from flask import request
from flask_restx import Resource
from CTFd.models import Users, db
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ....agent_runtime.jobs import enqueue_job, publish_pending_outbox
from ....grading.llm_judge import run_three_persona_calibration
from ....grading.material_indexer import extract_concept_graph, parse_material_to_anchors
from ....grading.models import (
    GradingConceptEdges,
    GradingConceptNodes,
    GradingMaterialAnchors,
    GradingRubricVersions,
    GradingRuns,
    grading_id,
)
from ....grading.rubric_dsl import normalize_disclosure_mode, validate_authoring_standards_binding, validate_rubric_dsl
from ....grading.triage import preview_retroactive_regrade
from ....models import (
    DojoAdmins,
    DojoChallenges,
    Dojos,
    LearningAuditEvents,
    TeachingMaterialChunks,
    TeachingMaterialRevisions,
    TeachingMaterials,
)
from ....product.preview_guard import is_preview_student_active
from ._namespace import teaching_namespace


def require_grading_teacher(dojo_id: int | None = None):
    user = get_current_user()
    if user is None:
        return None, ({"success": False, "error": "Authentication required"}, 401)
    if is_preview_student_active() or str(request.args.get("preview") or "").lower() == "student":
        return None, ({"success": False, "error": "Forbidden in student preview mode"}, 403)
    if getattr(user, "type", None) == "admin":
        return user, None
    query = DojoAdmins.query.filter_by(user_id=user.id)
    if dojo_id is not None:
        query = query.filter_by(dojo_id=int(dojo_id))
    if query.first() is None:
        return None, ({"success": False, "error": "Teacher privileges required"}, 403)
    return user, None


def run_summary(run: GradingRuns) -> dict:
    ai_out = run.ai_judge_output if isinstance(run.ai_judge_output, dict) else {}
    tracks = run.track_scores if isinstance(run.track_scores, dict) else {}
    sname = ai_out.get("studentName")
    if not sname and run.user_id:
        u = Users.query.filter_by(id=run.user_id).first()
        sname = u.name if u else f"Student #{run.user_id}"
    return {
        "runId": run.id, "userId": run.user_id, "challengeId": run.challenge_id,
        "studentId": ai_out.get("studentId") or run.user_id, "studentName": sname or f"Student #{run.user_id}",
        "fsmState": run.fsm_state, "triageStatus": run.triage_status,
        "scoringMode": run.scoring_mode, "trackScores": tracks,
        "baseTrackScore": tracks.get("base"), "thinkingTrackScore": tracks.get("thinking"),
        "totalScore": float(run.total_score or 0.0), "maxScore": float(run.max_score or 100.0),
        "confidenceScore": float(run.confidence_score or 0.0), "maxDivergence": float(run.max_divergence or 0.0),
        "securityFlags": run.security_flags or [], "criteria": ai_out.get("criteria") or [],
        "snapshotSha256": run.snapshot_bundle_sha256 or "",
        "createdAt": (run.created_at.isoformat() + "Z") if run.created_at else "",
    }


def _index_single_material(mat: TeachingMaterials, target_dojo_id: int | None, is_secret: bool = False) -> tuple[str, int, int]:
    rev = TeachingMaterialRevisions.query.filter_by(material_id=mat.id).order_by(TeachingMaterialRevisions.revision.desc()).first()
    rev_id = rev.id if rev else "rev_1"
    chunks = TeachingMaterialChunks.query.filter_by(revision_id=rev.id).order_by(TeachingMaterialChunks.ordinal.asc()).all() if rev else []
    raw_bytes = b""
    fname = mat.filename or mat.title or f"{mat.id}.md"
    if chunks:
        parts = []
        for idx, c in enumerate(chunks, 1):
            loc = c.source_locator if isinstance(c.source_locator, dict) else {}
            pg = int(loc.get("page") or loc.get("slide") or (int(c.ordinal or 0) + 1) or idx)
            parts.append(f"第 {pg} 页\n{(c.content or '').strip()}")
        raw_bytes = "\n\n".join(parts).encode("utf-8")
        fname = f"{mat.id}.txt"
    elif mat.storage_key:
        for base in (pathlib.Path("/var/uploads"), pathlib.Path("/var/uploads/teaching_materials")):
            cand = base / mat.storage_key.lstrip("/")
            if cand.is_file():
                raw_bytes = cand.read_bytes()
                break
    eff_dojo = int(target_dojo_id) if target_dojo_id is not None else int(mat.dojo_id or 0)
    anchors = parse_material_to_anchors(
        material_id=mat.id, revision_id=rev_id, filename=fname, raw_bytes=raw_bytes,
        material_title=mat.title or mat.filename, dojo_id=eff_dojo, is_teacher_secret=is_secret,
    )
    for anc in anchors:
        if GradingMaterialAnchors.query.filter_by(id=anc["anchorId"]).first() is None:
            db.session.add(GradingMaterialAnchors(
                id=anc["anchorId"], material_id=mat.id, revision_id=rev_id, dojo_id=eff_dojo,
                locator_key=anc["locatorKey"], block_type=anc["blockType"], page_number=anc["pageNumber"],
                section_path=anc["sectionPath"], source_locator=anc["sourceLocator"], content=anc["content"],
                content_sha256=anc["contentSha256"], student_disclosable=anc["studentDisclosable"], embedding_fp16=anc["embeddingFp16"],
            ))
    nodes, edges = extract_concept_graph(eff_dojo, anchors)
    for node in nodes:
        if GradingConceptNodes.query.filter_by(id=node["id"]).first() is None:
            db.session.add(GradingConceptNodes(id=node["id"], dojo_id=node["dojoId"], node_type=node["nodeType"], code=node["code"], title=node["title"], description=node["description"]))
    for edge in edges:
        db.session.add(GradingConceptEdges(dojo_id=edge["dojoId"], source_node_id=edge["sourceNodeId"], target_anchor_id=edge.get("targetAnchorId"), target_probe_id=edge.get("targetProbeId"), edge_type=edge["edgeType"], weight=edge["weight"]))
    return rev_id, len(anchors), len(nodes)


@teaching_namespace.route("/grading/materials/<string:material_id>/parse-graph")
class TeachingGradingMaterialParseGraph(Resource):
    @authed_only
    def post(self, material_id):
        body = request.get_json(silent=True) or {}
        if material_id in {"course-materials", "all", "default"}:
            target_dojo = int(body.get("dojoId") or 3839952)
            user, err = require_grading_teacher(target_dojo)
            if err:
                return err
            mats = TeachingMaterials.query.order_by(TeachingMaterials.created.asc()).all()
            total_anc = total_nodes = 0
            for m in mats:
                _rid, ac, nc = _index_single_material(m, target_dojo, bool(body.get("isTeacherSecret", False)))
                total_anc += ac
                total_nodes += nc
            db.session.commit()
            return {"success": True, "materialId": material_id, "materialsIndexed": len(mats), "anchorCount": total_anc, "conceptCount": total_nodes}
        mat = TeachingMaterials.query.filter_by(id=material_id).first()
        user, err = require_grading_teacher(mat.dojo_id if mat else None)
        if err:
            return err
        if mat is None:
            return {"success": False, "error": "Material not found"}, 404
        target_dojo = int(body["dojoId"]) if body.get("dojoId") is not None else mat.dojo_id
        rev_id, ac, nc = _index_single_material(mat, target_dojo, bool(body.get("isTeacherSecret", False)))
        job = enqueue_job(user.id, "grading.material.graph_index", {"materialId": mat.id, "revisionId": rev_id, "dojoId": target_dojo}, dojo_id=target_dojo, idempotency_key=f"gmat:{mat.id}:{rev_id}:v1")
        db.session.commit()
        try:
            publish_pending_outbox()
        except Exception:
            pass
        return {"success": True, "jobId": job.id, "materialId": mat.id, "revisionId": rev_id, "anchorCount": ac, "conceptCount": nc}


@teaching_namespace.route("/grading/materials/<string:material_id>/anchors")
class TeachingGradingMaterialAnchors(Resource):
    @authed_only
    def get(self, material_id):
        if material_id in {"course-materials", "all", "default"}:
            _user, err = require_grading_teacher()
            if err:
                return err
            dojo_ref = request.args.get("dojo") or request.args.get("dojoRef")
            dojo_id = int(dojo_ref) if (dojo_ref and str(dojo_ref).lstrip("-").isdigit()) else None
            if dojo_ref and dojo_id is None:
                dj = Dojos.query.filter_by(id=str(dojo_ref)).first()
                dojo_id = int(dj.dojo_id) if dj else None
            q = GradingMaterialAnchors.query
            if dojo_id is not None:
                q = q.filter_by(dojo_id=dojo_id)
            rows = q.order_by(GradingMaterialAnchors.material_id.asc(), GradingMaterialAnchors.page_number.asc()).limit(250).all()
            titles = {m.id: (m.title or m.filename) for m in TeachingMaterials.query.all()}
        else:
            mat = TeachingMaterials.query.filter_by(id=material_id).first()
            _user, err = require_grading_teacher(mat.dojo_id if mat else None)
            if err:
                return err
            rows = GradingMaterialAnchors.query.filter_by(material_id=material_id).order_by(GradingMaterialAnchors.page_number.asc()).all()
            titles = {material_id: (mat.title if mat else material_id)}
        return {
            "success": True,
            "materialId": material_id,
            "anchors": [
                {
                    "anchorId": r.id, "locatorKey": r.locator_key, "materialId": r.material_id,
                    "materialTitle": titles.get(r.material_id, r.material_id), "pageNumber": r.page_number or 1,
                    "sectionHeading": " / ".join(r.section_path or []), "blockType": r.block_type,
                    "studentDisclosable": bool(r.student_disclosable), "excerptMarkdown": r.content[:600], "referencedByChallengesCount": 0,
                }
                for r in rows
            ],
        }


@teaching_namespace.route("/grading/materials/<string:material_id>/anchors/<string:anchor_id>")
class TeachingGradingMaterialAnchorUpdate(Resource):
    @authed_only
    def patch(self, material_id, anchor_id):
        anchor = (
            GradingMaterialAnchors.query.filter_by(id=anchor_id).first()
            if material_id in {"course-materials", "all", "default"}
            else GradingMaterialAnchors.query.filter_by(id=anchor_id, material_id=material_id).first()
        )
        _user, err = require_grading_teacher(anchor.dojo_id if anchor else None)
        if err:
            return err
        if anchor is None:
            return {"success": False, "error": "Anchor not found"}, 404
        body = request.get_json(silent=True) or {}
        if "studentDisclosable" in body or "student_disclosable" in body:
            anchor.student_disclosable = bool(body.get("studentDisclosable", body.get("student_disclosable")))
        db.session.commit()
        return {"success": True, "anchorId": anchor.id, "studentDisclosable": bool(anchor.student_disclosable)}


@teaching_namespace.route("/grading/challenges/<int:challenge_id>/rubric/compile")
class TeachingGradingRubricCompile(Resource):
    @authed_only
    def post(self, challenge_id):
        dc = DojoChallenges.query.filter_by(challenge_id=challenge_id).first()
        dojo_id = int(dc.dojo_id) if dc else None
        user, err = require_grading_teacher(dojo_id)
        if err:
            return err
        body = request.get_json(silent=True) or {}
        qtype = str(body.get("questionType") or "practice")
        mode = normalize_disclosure_mode(body.get("disclosurePolicy") or "IMMEDIATE_COACHING")
        std = validate_authoring_standards_binding(dojo_id, qtype)
        dsl = body.get("dsl") or {
            "schema_version": "hybrid-rubric-v1", "rubric_id": f"rub_cid_{challenge_id}", "challenge_id": challenge_id,
            "question_type": qtype, "max_score": 100, "scoringMode": str(body.get("scoringMode") or "SINGLE_TRACK").upper(),
            "standards_binding": {"resolved_layer_ids": std["resolved_layer_ids"], "locked_requirements": std["locked_requirements"], "standards_digest_sha256": std["standards_digest_sha256"]},
            "disclosure_policy": {"mode": mode, "show_secret_test_names": False, "show_material_anchors": mode != "EXAM_SILENT", "show_line_citations": mode != "EXAM_SILENT", "reveal_after_utc": body.get("revealAfterUtc")},
            "harvest_spec": {"runtime": "linux_container", "student_root": "/challenge", "collect_paths": [], "max_total_bytes": 67108864},
            "probes": [],
            "criteria": [{
                "criterion_id": "crit_core", "title": "核心实训验证与原理剖析", "stage": "basic", "max_score": 100, "grading_mode": "HYBRID_CORRIDOR",
                "deterministic_probe_ref": [], "atomic_binary_criteria": [], "course_material_anchor_ids": list(body.get("materialAnchorIds") or []), "common_misconception_tags": [],
                "score_corridor": {"hard_gate_expr": "True", "base_sym_expr": "70 if probes.get('passed') else 0", "floor_expr": "70 if probes.get('passed') else 0", "ceiling_expr": "100 if probes.get('passed') else 50", "on_hard_gate_fail": {"floor": 0, "ceiling": 0, "quarantine": False}},
            }],
            "triage_policy": {"auto_publish_min_confidence": 0.85, "divergence_circuit_breaker_threshold": 0.20, "dual_judge_above_weight": 15.0},
        }
        normalized, dsl_sha, errors = validate_rubric_dsl(dsl)
        if errors or std["violations"]:
            return {"success": False, "errors": errors + std["violations"]}, 400
        prev = GradingRubricVersions.query.filter_by(challenge_id=challenge_id).order_by(GradingRubricVersions.version.desc()).first()
        rec = GradingRubricVersions(
            id=grading_id("rubv"), rubric_id=normalized["rubric_id"], dojo_id=int(dojo_id or body.get("dojoId") or 0),
            challenge_id=challenge_id, version=(prev.version + 1) if prev else 1, status="DRAFT",
            scoring_mode=normalized["scoringMode"], disclosure_mode=normalized["disclosure_policy"]["mode"],
            dsl_json=normalized, dsl_sha256=dsl_sha, standards_digest=std["standards_digest_sha256"], created_by=user.id,
        )
        db.session.add(rec)
        db.session.commit()
        return {"success": True, "rubricVersionId": rec.id, "version": rec.version, "status": rec.status, "dsl": normalized, "standardsDigestSha256": rec.standards_digest}


@teaching_namespace.route("/grading/rubrics/<string:rubv_id>")
class TeachingGradingRubricSave(Resource):
    @authed_only
    def put(self, rubv_id):
        rec = GradingRubricVersions.query.filter_by(id=rubv_id).first()
        _user, err = require_grading_teacher(rec.dojo_id if rec else None)
        if err:
            return err
        if rec is None:
            return {"success": False, "error": "Rubric version not found"}, 404
        body = request.get_json(silent=True) or {}
        normalized, dsl_sha, errors = validate_rubric_dsl(body.get("dsl") or body)
        std = validate_authoring_standards_binding(rec.dojo_id, normalized.get("question_type", "practice"), dsl=normalized)
        if errors or std["violations"]:
            return {"success": False, "errors": errors + std["violations"]}, 400
        rec.dsl_json, rec.dsl_sha256 = normalized, dsl_sha
        rec.scoring_mode, rec.disclosure_mode = normalized["scoringMode"], normalized["disclosure_policy"]["mode"]
        rec.standards_digest, rec.status, rec.calibration_passed = std["standards_digest_sha256"], "DRAFT", False
        db.session.commit()
        return {"success": True, "rubricVersionId": rec.id, "status": rec.status, "dslSha256": dsl_sha}


@teaching_namespace.route("/grading/rubrics/<string:rubv_id>/dry-run")
class TeachingGradingRubricDryRun(Resource):
    @authed_only
    def post(self, rubv_id):
        rec = GradingRubricVersions.query.filter_by(id=rubv_id).first()
        _user, err = require_grading_teacher(rec.dojo_id if rec else None)
        if err:
            return err
        if rec is None:
            return {"success": False, "error": "Rubric version not found"}, 404
        body = request.get_json(silent=True) or {}
        bound_ids = {aid for c in (rec.dsl_json or {}).get("criteria", []) for aid in (c.get("course_material_anchor_ids") or [])}
        anc_rows = GradingMaterialAnchors.query.filter_by(dojo_id=rec.dojo_id, student_disclosable=True).limit(30).all()
        if bound_ids:
            anc_rows = list({a.id: a for a in anc_rows + GradingMaterialAnchors.query.filter(GradingMaterialAnchors.id.in_(list(bound_ids)), GradingMaterialAnchors.student_disclosable.is_(True)).all()}.values())
        anchors = [{"anchorId": a.id, "locatorKey": a.locator_key, "materialId": a.material_id, "pageNumber": a.page_number or 1, "studentDisclosable": True, "content": a.content} for a in anc_rows]
        report = run_three_persona_calibration(rec.dsl_json, gold_probes=body.get("goldProbes") or {"passed": True}, partial_probes=body.get("partialProbes") or {"passed": True}, adversarial_probes=body.get("adversarialProbes") or {"passed": False}, candidate_anchors=anchors)
        rec.calibration_report, rec.calibration_passed = report, bool(report["passed"])
        if rec.calibration_passed:
            rec.status = "CALIBRATED"
        db.session.commit()
        return {"success": True, "rubricVersionId": rec.id, "status": rec.status, "calibration": report}


@teaching_namespace.route("/grading/rubrics/<string:rubv_id>/publish")
class TeachingGradingRubricPublish(Resource):
    @authed_only
    def post(self, rubv_id):
        rec = GradingRubricVersions.query.filter_by(id=rubv_id).first()
        _user, err = require_grading_teacher(rec.dojo_id if rec else None)
        if err:
            return err
        if rec is None:
            return {"success": False, "error": "Rubric version not found"}, 404
        if not rec.calibration_passed:
            return {"success": False, "error": "Rubric must pass 3-Persona dry-run calibration before publishing"}, 409
        for prev in GradingRubricVersions.query.filter_by(challenge_id=rec.challenge_id, status="PUBLISHED").all():
            if prev.id != rec.id:
                prev.status = "SUPERSEDED"
        rec.status, rec.published_at = "PUBLISHED", datetime.datetime.utcnow()
        db.session.commit()
        return {"success": True, "rubricVersionId": rec.id, "status": rec.status, "standardsDigestSha256": rec.standards_digest}


@teaching_namespace.route("/grading/rubrics/<string:rubv_id>/retro-regrade/preview")
class TeachingGradingRetroPreview(Resource):
    @authed_only
    def post(self, rubv_id):
        rec = GradingRubricVersions.query.filter_by(id=rubv_id).first()
        _user, err = require_grading_teacher(rec.dojo_id if rec else None)
        if err:
            return err
        if rec is None:
            return {"success": False, "error": "Rubric version not found"}, 404
        body = request.get_json(silent=True) or {}
        runs = [run_summary(r) for r in GradingRuns.query.filter_by(challenge_id=rec.challenge_id).all()]
        return {"success": True, "preview": preview_retroactive_regrade(runs, body.get("weightOverrides") or {}, pass_line=float(body.get("passLine") or 60.0))}


@teaching_namespace.route("/grading/rubrics/<string:rubv_id>/retro-regrade/apply")
class TeachingGradingRetroApply(Resource):
    @authed_only
    def post(self, rubv_id):
        rec = GradingRubricVersions.query.filter_by(id=rubv_id).first()
        user, err = require_grading_teacher(rec.dojo_id if rec else None)
        if err:
            return err
        if rec is None:
            return {"success": False, "error": "Rubric version not found"}, 404
        body = request.get_json(silent=True) or {}
        rows = GradingRuns.query.filter_by(challenge_id=rec.challenge_id).all()
        preview = preview_retroactive_regrade([run_summary(r) for r in rows], body.get("weightOverrides") or {}, pass_line=float(body.get("passLine") or 60.0))
        by_id = {item["runId"]: item for item in preview["items"]}
        for row in rows:
            diff = by_id.get(row.id)
            if diff and abs(diff["delta"]) > 1e-6:
                row.total_score = diff["afterScore"]
                row.teacher_override_json = {**(row.teacher_override_json or {}), "retroRegrade": diff, "appliedBy": user.id}
        db.session.add(LearningAuditEvents(actor_id=user.id, action="grading.retro_regrade.applied", resource_type="rubric", resource_id=rec.id, outcome="OK", details={"affected": preview["affectedCount"]}))
        db.session.commit()
        return {"success": True, "applied": preview}
