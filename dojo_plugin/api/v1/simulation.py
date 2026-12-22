import logging

from flask import abort, request
from flask_restx import Namespace, Resource

from CTFd.models import Solves, db
from CTFd.utils.decorators import authed_only, ratelimit
from CTFd.utils.user import get_current_user, get_ip

from ...learning.assessment import assess_attempt
from ...learning.simulation import (
    SimulationError,
    current_simulation_run,
    mark_simulation_solved,
    perform_simulation_action,
    replay_simulation_run,
    simulation_run_challenge,
    simulation_run_view,
)
from ...learning.simulation_runtime import (
    get_simulation_snapshot_at_turn,
    rollback_simulation_to_turn,
    submit_container_evidence_action,
)
from ...models import LearningSimulationRuns


logger = logging.getLogger(__name__)
simulation_namespace = Namespace(
    "simulations",
    description="玄甲可复核的题目情境运行器",
)


def _run_or_404(run_id):
    run = LearningSimulationRuns.query.get_or_404(run_id)
    challenge = simulation_run_challenge(run)
    user = get_current_user()
    if challenge is None:
        abort(404)
    if run.user_id != user.id and not challenge.dojo.is_admin(user):
        abort(403)
    return run


def _simulation_error(error):
    return {
        "success": False,
        "error": str(error),
        "code": error.code,
        **error.details,
    }, error.status


def _complete_if_ready(run):
    if run.status != "COMPLETED":
        return False
    challenge = simulation_run_challenge(run)
    if challenge is None:
        return False
    learner = run.attempt.user
    solve = Solves.query.filter_by(
        user_id=learner.id,
        challenge_id=challenge.challenge_id,
    ).first()
    if solve:
        attempt = mark_simulation_solved(run)
        assess_attempt(attempt, run_model=False)
        return True
    # A native simulation has no Flag submission. Calling BaseChallenge.solve
    # would both require a fabricated ``submission`` field and commit midway
    # through this state transition. Persist the ordinary CTFd completion row
    # in the current transaction, then let the simulation evidence path mark
    # and assess the linked learning attempt without recording fake Flag
    # evidence.
    db.session.add(
        Solves(
            user_id=learner.id,
            team_id=None,
            challenge_id=challenge.challenge_id,
            ip=get_ip(req=request),
            provided=f"simulation:{run.id}",
        )
    )
    attempt = mark_simulation_solved(run)
    assess_attempt(attempt, run_model=False)
    return True


@simulation_namespace.route("/current")
class CurrentSimulation(Resource):
    @authed_only
    def get(self):
        run = current_simulation_run(get_current_user().id)
        if run is None:
            return {"success": True, "run": None}
        try:
            return {"success": True, "run": simulation_run_view(run)}
        except SimulationError as error:
            return _simulation_error(error)


@simulation_namespace.route("/<run_id>")
class SimulationDetail(Resource):
    @authed_only
    def get(self, run_id):
        run = _run_or_404(run_id)
        try:
            return {"success": True, "run": simulation_run_view(run)}
        except SimulationError as error:
            return _simulation_error(error)


@simulation_namespace.route("/<run_id>/actions")
class SimulationActions(Resource):
    @authed_only
    @ratelimit(method="POST", limit=90, interval=60)
    def post(self, run_id):
        run = _run_or_404(run_id)
        user = get_current_user()
        if run.user_id != user.id:
            abort(403)
        data = request.get_json(silent=True) or {}
        action_id = str(data.get("actionId") or "").strip()
        if not action_id:
            return {
                "success": False,
                "error": "缺少 actionId。",
                "code": "ACTION_REQUIRED",
            }, 400
        try:
            transition, event = perform_simulation_action(
                run,
                action_id=action_id,
                parameters=data.get("parameters") or {},
                expected_turn=data.get("expectedTurn"),
            )
            completed = _complete_if_ready(run)
            db.session.commit()
            return {
                "success": True,
                "accepted": transition["accepted"],
                "completed": completed,
                "eventSequence": event.sequence,
                "observation": transition["observation"],
                "run": simulation_run_view(run),
            }
        except SimulationError as error:
            db.session.rollback()
            return _simulation_error(error)
        except Exception:
            db.session.rollback()
            logger.exception("Simulation action failed for run %s", run_id)
            return {
                "success": False,
                "error": "模拟状态迁移失败，本回合未提交。",
                "code": "SIMULATION_TRANSITION_FAILED",
            }, 500


@simulation_namespace.route("/<run_id>/replay")
class SimulationReplay(Resource):
    @authed_only
    def get(self, run_id):
        run = _run_or_404(run_id)
        try:
            return {
                "success": True,
                "runId": run.id,
                "replay": replay_simulation_run(run),
            }
        except SimulationError as error:
            return _simulation_error(error)


@simulation_namespace.route("/<run_id>/evidence")
@simulation_namespace.route("/runs/<run_id>/evidence")
class SimulationContainerEvidence(Resource):
    def post(self, run_id):
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return {"success": False, "error": "无效的证据请求体。", "code": "INVALID_PAYLOAD"}, 400
        signature = str(
            request.headers.get("X-Host-Evidence-Signature")
            or data.get("signature")
            or ""
        ).strip()
        timestamp = (
            request.headers.get("X-Host-Evidence-Timestamp")
            or data.get("timestamp")
        )
        nonce = str(
            request.headers.get("X-Host-Evidence-Nonce")
            or data.get("nonce")
            or ""
        ).strip()
        if not signature or not nonce or timestamp is None:
            return {
                "success": False,
                "error": "缺少有效的宿主可信签名凭证。",
                "code": "HOST_EVIDENCE_SIGNATURE_REQUIRED",
            }, 403
        run = LearningSimulationRuns.query.get_or_404(run_id)
        evidence_type = str(data.get("evidenceType") or "").strip()
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        action_id = str(data.get("actionId") or "").strip() or None
        try:
            result, event = submit_container_evidence_action(
                run,
                evidence_type=evidence_type,
                payload=payload,
                signature=signature,
                timestamp=timestamp,
                nonce=nonce,
                action_id=action_id,
            )
            completed = _complete_if_ready(run)
            db.session.commit()
            return {
                "success": True,
                "completed": completed,
                "eventSequence": event.sequence,
                **result,
                "run": simulation_run_view(run),
            }
        except SimulationError as error:
            db.session.rollback()
            return _simulation_error(error)
        except Exception:
            db.session.rollback()
            logger.exception("Container evidence bridge failed for run %s", run_id)
            return {
                "success": False,
                "error": "宿主证据桥接提交失败。",
                "code": "HOST_EVIDENCE_FAILED",
            }, 500


@simulation_namespace.route("/<run_id>/snapshots/<int:turn>")
@simulation_namespace.route("/runs/<run_id>/snapshots/<int:turn>")
class SimulationTurnSnapshot(Resource):
    @authed_only
    def get(self, run_id, turn):
        run = _run_or_404(run_id)
        try:
            return {
                "success": True,
                "snapshot": get_simulation_snapshot_at_turn(run, turn),
            }
        except SimulationError as error:
            return _simulation_error(error)

    @authed_only
    def post(self, run_id, turn):
        return _handle_snapshot_rollback(run_id, turn)


@simulation_namespace.route("/<run_id>/snapshots/<int:turn>/rollback")
@simulation_namespace.route("/runs/<run_id>/snapshots/<int:turn>/rollback")
class SimulationTurnSnapshotRollback(Resource):
    @authed_only
    def post(self, run_id, turn):
        return _handle_snapshot_rollback(run_id, turn)


def _handle_snapshot_rollback(run_id, turn):
    run = _run_or_404(run_id)
    user = get_current_user()
    if run.user_id != user.id:
        abort(403)
    data = request.get_json(silent=True) or {}
    reason = str((data if isinstance(data, dict) else {}).get("reason") or "user-rollback")[:120]
    try:
        result, _ = rollback_simulation_to_turn(run, turn, actor="LEARNER", reason=reason)
        db.session.commit()
        return {
            "success": True,
            **result,
            "run": simulation_run_view(run),
        }
    except SimulationError as error:
        db.session.rollback()
        return _simulation_error(error)
    except Exception:
        db.session.rollback()
        logger.exception("Simulation rollback failed for run %s turn %s", run_id, turn)
        return {
            "success": False,
            "error": "模拟回合回滚失败。",
            "code": "SIMULATION_ROLLBACK_FAILED",
        }, 500
