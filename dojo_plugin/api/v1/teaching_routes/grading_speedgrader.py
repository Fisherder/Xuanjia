from __future__ import annotations

import datetime
import hashlib

from flask import request
from flask_restx import Resource
from CTFd.models import db
from CTFd.utils.decorators import authed_only

from ....grading.clustering import build_collusion_edges, build_solution_clusters
from ....grading.models import GradingRuns, GradingSolutionClusters
from ....grading.triage import build_misconception_heatmap, filter_safe_batch_confirm, partition_triage_buckets
from ....models import DojoChallenges
from ._namespace import teaching_namespace
from .grading import require_grading_teacher, run_summary


@teaching_namespace.route("/grading/challenges/<int:challenge_id>/triage")
class TeachingGradingTriage(Resource):
    @authed_only
    def get(self, challenge_id):
        dc = DojoChallenges.query.filter_by(challenge_id=challenge_id).first()
        _user, err = require_grading_teacher(dc.dojo_id if dc else None)
        if err:
            return err
        rows = GradingRuns.query.filter_by(challenge_id=challenge_id).order_by(GradingRuns.confidence_score.asc()).all()
        partitioned = partition_triage_buckets([run_summary(r) for r in rows])
        bucket = request.args.get("bucket")
        if bucket and bucket in partitioned["buckets"]:
            return {"success": True, "bucket": bucket, "counts": partitioned["counts"], "items": partitioned["buckets"][bucket]}
        return {"success": True, **partitioned}


@teaching_namespace.route("/grading/runs/batch-confirm")
class TeachingGradingBatchConfirm(Resource):
    @authed_only
    def post(self):
        _user, err = require_grading_teacher()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        run_ids = list(body.get("runIds") or [])
        min_conf = float(body.get("minConfidence") or 0.85)
        rows = GradingRuns.query.filter(GradingRuns.id.in_(run_ids)).all() if run_ids else []
        approved, rejected = filter_safe_batch_confirm([run_summary(r) for r in rows], run_ids, min_confidence=min_conf)
        approved_ids = {r["runId"] for r in approved}
        now = datetime.datetime.utcnow()
        for row in rows:
            if row.id in approved_ids:
                row.triage_status = row.fsm_state = "FINAL_PUBLISHED"
                row.published_at = now
        db.session.commit()
        return {"success": True, "approvedCount": len(approved_ids), "approvedRunIds": sorted(approved_ids), "rejected": rejected}


@teaching_namespace.route("/grading/challenges/<int:challenge_id>/clusters")
class TeachingGradingClusters(Resource):
    @authed_only
    def get(self, challenge_id):
        dc = DojoChallenges.query.filter_by(challenge_id=challenge_id).first()
        _user, err = require_grading_teacher(dc.dojo_id if dc else None)
        if err:
            return err
        rows = GradingRuns.query.filter_by(challenge_id=challenge_id).all()
        run_dicts = [{**run_summary(r), "symEvidence": r.sym_evidence_bundle or {}, "sourceText": ""} for r in rows]
        return {"success": True, "clusters": build_solution_clusters(run_dicts), "collusionEdges": build_collusion_edges(run_dicts)}


@teaching_namespace.route("/grading/clusters/<string:cluster_id>/confirm")
class TeachingGradingClusterConfirm(Resource):
    @authed_only
    def post(self, cluster_id):
        user, err = require_grading_teacher()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        run_ids = list(body.get("runIds") or [])
        cluster = GradingSolutionClusters.query.filter_by(id=cluster_id).first()
        if cluster is not None:
            cluster.teacher_verified = True
            cluster.verified_override_json = body
        now = datetime.datetime.utcnow()
        updated = 0
        for row in (GradingRuns.query.filter(GradingRuns.id.in_(run_ids)).all() if run_ids else []):
            row.triage_status = row.fsm_state = "FINAL_PUBLISHED"
            row.published_at = now
            row.teacher_override_json = {**(row.teacher_override_json or {}), "clusterId": cluster_id, "comment": body.get("teacherComment", ""), "confirmedBy": user.id}
            updated += 1
        db.session.commit()
        return {"success": True, "clusterId": cluster_id, "teacherVerified": True, "updatedRuns": updated}


@teaching_namespace.route("/grading/runs/<string:run_id>/timeline")
class TeachingGradingRunTimeline(Resource):
    @authed_only
    def get(self, run_id):
        run = GradingRuns.query.filter_by(id=run_id).first()
        _user, err = require_grading_teacher(run.dojo_id if run else None)
        if err:
            return err
        if run is None:
            return {"success": False, "error": "Grading run not found"}, 404
        return {"success": True, "runId": run.id, "timeline": run.process_timeline or {"events": []}}


@teaching_namespace.route("/grading/runs/<string:run_id>/readonly-mount")
class TeachingGradingReadonlyMount(Resource):
    @authed_only
    def post(self, run_id):
        run = GradingRuns.query.filter_by(id=run_id).first()
        user, err = require_grading_teacher(run.dojo_id if run else None)
        if err:
            return err
        if run is None:
            return {"success": False, "error": "Grading run not found"}, 404
        token = hashlib.sha256(f"ro:{run.id}:{user.id}:{run.snapshot_bundle_sha256}".encode("utf-8")).hexdigest()[:24]
        return {
            "success": True,
            "runId": run.id,
            "mode": "READONLY_OBSERVER",
            "snapshotSha256": run.snapshot_bundle_sha256 or "",
            "mountUrl": f"/workspace?readonly=1&gradingRun={run.id}&observerToken={token}",
            "allowSnapshotCreate": False,
        }


@teaching_namespace.route("/grading/challenges/<int:challenge_id>/heatmap")
class TeachingGradingHeatmap(Resource):
    @authed_only
    def get(self, challenge_id):
        dc = DojoChallenges.query.filter_by(challenge_id=challenge_id).first()
        _user, err = require_grading_teacher(dc.dojo_id if dc else None)
        if err:
            return err
        rows = GradingRuns.query.filter_by(challenge_id=challenge_id).all()
        return {"success": True, "challengeId": challenge_id, "heatmap": build_misconception_heatmap([run_summary(r) for r in rows])}
