"""Stateful simulation run execution, reachability, and replay."""

import copy
import datetime
import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time

from CTFd.models import db

from ..config import DOJO_AI_SIMULATION_MODEL
from ..models import (
    DojoChallenges,
    LearningChallengeProfiles,
    LearningEvidenceEvents,
    LearningSimulationEvents,
    LearningSimulationRuns,
    LearningSimulationSnapshots,
)
from .evidence import append_evidence, canonical_json, redact_text, scrub_payload

from .simulation_core import (
    logger,
    ENGINE_VERSION,
    SCENARIO_VERSION,
    EXERCISE_MODES,
    COMPLETION_POLICIES,
    RUN_VISIBLE_STATUSES,
    RUN_FINAL_STATUSES,
    ACTION_PARAMETER_TYPES,
    CONDITION_OPERATORS,
    EFFECT_OPERATIONS,
    VIEW_TYPES,
    ID_PATTERN,
    TEMPLATE_PATTERN,
    MAX_SCENARIO_BYTES,
    MAX_STATE_BYTES,
    MAX_ACTIONS,
    MAX_RULES,
    MAX_OBJECTIVES,
    MAX_VIEWS,
    MAX_EFFECTS,
    MAX_CONDITIONS,
    requests_simulation_exercise,
    SimulationError,
    utcnow,
    normalize_exercise_mode,
    _json_copy,
    _pointer_segments,
    _valid_state_pointer,
    _valid_write_pointer,
    _value_references_private_state,
    _path_get,
    _path_parent,
    _path_set,
    _path_remove,
    _condition_value,
    _compare,
    _conditions_match,
    _deterministic_number,
    _resolve_value,
    _render_template,
    _apply_effect,
    _diff_paths,
    _condition_diagnostic,
    _effect_diagnostics,
    scenario_diagnostics,
    prepare_scenario,
    scenario_digest,
    challenge_exercise_package,
    challenge_exercise_mode,
    challenge_scenario,
    DOMAIN_LAB_BLUEPRINTS,
    DOMAIN_SCENARIO_PRESETS,
)
from .simulation_engine import (
    _objective_states,
    _engine_metadata,
    simulation_state_hash,
    simulation_snapshot_hash,
    _action_availability,
    _validate_parameters,
    _protected_private_literals,
    _semantic_transition,
    _transition,
)

def _append_simulation_event(
    run,
    event_type,
    *,
    actor,
    action_id=None,
    request_json=None,
    transition=None,
    observation=None,
):
    last = (
        LearningSimulationEvents.query.filter_by(run_id=run.id)
        .order_by(LearningSimulationEvents.sequence.desc())
        .with_for_update()
        .first()
    )
    sequence = (last.sequence + 1) if last else 1
    previous_hash = last.event_hash if last else "0" * 64
    request_json = scrub_payload(request_json or {})
    transition = scrub_payload(transition or {})
    observation = scrub_payload(observation or {})
    material = canonical_json(
        {
            "runId": run.id,
            "sequence": sequence,
            "eventType": event_type,
            "actionId": action_id,
            "actor": actor,
            "request": request_json,
            "transition": transition,
            "observation": observation,
            "previousHash": previous_hash,
        }
    )
    event = LearningSimulationEvents(
        run_id=run.id,
        sequence=sequence,
        event_type=event_type[:64],
        action_id=(action_id or None),
        actor=actor[:32],
        request_json=request_json,
        transition=transition,
        observation=observation,
        previous_hash=previous_hash,
        event_hash=hashlib.sha256(material.encode()).hexdigest(),
    )
    db.session.add(event)
    return event


def verify_simulation_event_chain(run_id):
    events = (
        LearningSimulationEvents.query.filter_by(run_id=run_id)
        .order_by(LearningSimulationEvents.sequence)
        .all()
    )
    previous_hash = "0" * 64
    for expected_sequence, event in enumerate(events, 1):
        material = canonical_json(
            {
                "runId": event.run_id,
                "sequence": event.sequence,
                "eventType": event.event_type,
                "actionId": event.action_id,
                "actor": event.actor,
                "request": event.request_json,
                "transition": event.transition,
                "observation": event.observation,
                "previousHash": event.previous_hash,
            }
        )
        calculated = hashlib.sha256(material.encode()).hexdigest()
        if (
            event.sequence != expected_sequence
            or event.previous_hash != previous_hash
            or event.event_hash != calculated
        ):
            return {
                "valid": False,
                "events": len(events),
                "failedSequence": event.sequence,
                "head": previous_hash,
            }
        previous_hash = event.event_hash
    return {
        "valid": True,
        "events": len(events),
        "failedSequence": None,
        "head": previous_hash,
    }


def _snapshot(run, sequence):
    state_hash = simulation_snapshot_hash(
        run.public_state,
        run.private_state,
        run.objective_state,
    )
    snapshot = LearningSimulationSnapshots(
        run_id=run.id,
        sequence=sequence,
        public_state=copy.deepcopy(run.public_state),
        private_state=copy.deepcopy(run.private_state),
        objective_state=copy.deepcopy(run.objective_state),
        state_hash=state_hash,
    )
    db.session.add(snapshot)
    return snapshot


def active_simulation_run(user_id, dojo_challenge=None, *, include_visible_final=False):
    statuses = (
        RUN_VISIBLE_STATUSES
        if include_visible_final
        else {"ACTIVE", "OBJECTIVES_COMPLETE"}
    )
    query = LearningSimulationRuns.query.filter(
        LearningSimulationRuns.user_id == user_id,
        LearningSimulationRuns.status.in_(statuses),
    )
    if dojo_challenge is not None:
        query = query.filter_by(
            dojo_id=dojo_challenge.dojo_id,
            module_index=dojo_challenge.module_index,
            challenge_index=dojo_challenge.challenge_index,
        )
    return query.order_by(
        LearningSimulationRuns.updated.desc(),
        LearningSimulationRuns.created.desc(),
    ).first()


def current_simulation_run(user_id, dojo_challenge=None):
    query = LearningSimulationRuns.query.filter_by(user_id=user_id)
    if dojo_challenge is not None:
        query = query.filter_by(
            dojo_id=dojo_challenge.dojo_id,
            module_index=dojo_challenge.module_index,
            challenge_index=dojo_challenge.challenge_index,
        )
    latest = query.order_by(
        LearningSimulationRuns.updated.desc(),
        LearningSimulationRuns.created.desc(),
    ).first()
    return latest if latest and latest.status in RUN_VISIBLE_STATUSES else None


def simulation_run_challenge(run):
    return DojoChallenges.query.filter_by(
        dojo_id=run.dojo_id,
        module_index=run.module_index,
        challenge_index=run.challenge_index,
    ).first()


def interrupt_simulation_runs(user_id, reason="workspace-replaced"):
    now = utcnow()
    for run in LearningSimulationRuns.query.filter(
        LearningSimulationRuns.user_id == user_id,
        LearningSimulationRuns.status.in_({"ACTIVE", "OBJECTIVES_COMPLETE"}),
    ).all():
        run.status = "INTERRUPTED"
        run.completed = now
        event = _append_simulation_event(
            run,
            "run.interrupted",
            actor="PLATFORM",
            transition={"status": "INTERRUPTED", "reason": reason},
            observation={"message": "模拟运行已由新的题目会话替换。"},
        )
        if run.attempt and run.attempt.status == "ACTIVE":
            append_evidence(
                run.attempt,
                "simulation.interrupted",
                {"runId": run.id, "reason": reason, "eventSequence": event.sequence},
                source="SIMULATION",
                trust_level=3,
            )


def start_simulation_run(user, dojo_challenge, attempt):
    scenario = challenge_scenario(
        dojo_challenge,
        version=((attempt.data or {}).get("runtime") or {}).get("challengeVersion"),
    )
    interrupt_simulation_runs(user.id)
    digest = scenario_digest(scenario)
    seed_material = (
        f"{user.id}:{dojo_challenge.challenge_id}:{attempt.epoch}:{digest}"
    ).encode()
    seed = int.from_bytes(hashlib.sha256(seed_material).digest()[:8], "big") & (
        (1 << 63) - 1
    )
    public_state = copy.deepcopy(scenario["initialState"]["public"])
    private_state = copy.deepcopy(scenario["initialState"].get("private") or {})
    objective_state = _objective_states(
        scenario,
        {"public": public_state, "private": private_state},
        turn=0,
    )
    run = LearningSimulationRuns(
        attempt_id=attempt.id,
        user_id=user.id,
        dojo_id=dojo_challenge.dojo_id,
        module_index=dojo_challenge.module_index,
        challenge_index=dojo_challenge.challenge_index,
        challenge_id=dojo_challenge.challenge_id,
        scenario_version=scenario["version"],
        scenario_digest=digest,
        seed=seed,
        status="ACTIVE",
        turn=0,
        public_state=public_state,
        private_state=private_state,
        objective_state=objective_state,
        metadata_json=_engine_metadata(),
    )
    db.session.add(run)
    db.session.flush()
    runtime = dict((attempt.data or {}).get("runtime") or {})
    runtime.update(
        {
            "exerciseMode": challenge_exercise_mode(dojo_challenge),
            "simulationRunId": run.id,
            "scenarioDigest": digest,
            "scenarioVersion": scenario["version"],
            "engineVersion": ENGINE_VERSION,
        }
    )
    attempt.data = {**(attempt.data or {}), "runtime": runtime}
    event = _append_simulation_event(
        run,
        "run.started",
        actor="PLATFORM",
        transition={
            "status": "ACTIVE",
            "turn": 0,
            "stateHash": simulation_state_hash(
                public_state,
                private_state,
                objective_state,
                0,
                run.metadata_json,
            ),
        },
        observation={
            "message": str(
                (scenario.get("initialEvents") or [{}])[0].get("message")
                if scenario.get("initialEvents")
                else "模拟环境已就绪。"
            )[:2000]
        },
    )
    _snapshot(run, 0)
    append_evidence(
        attempt,
        "simulation.started",
        {
            "runId": run.id,
            "scenarioVersion": scenario["version"],
            "scenarioDigest": digest,
            "seedCommitment": hashlib.sha256(str(seed).encode()).hexdigest(),
            "eventSequence": event.sequence,
        },
        source="SIMULATION",
        trust_level=3,
    )
    return run


def _objective_summary(scenario, objective_state):
    state_by_id = {item["id"]: item for item in objective_state or []}
    completed_weight = 0
    total_weight = 0
    required_complete = True
    required_failed = False
    for objective in scenario["objectives"]:
        status = (state_by_id.get(objective["id"]) or {}).get("status", "ACTIVE")
        total_weight += objective["weight"]
        if status == "COMPLETED":
            completed_weight += objective["weight"]
        if objective.get("required", True) and status != "COMPLETED":
            required_complete = False
        if objective.get("required", True) and status == "FAILED":
            required_failed = True
    progress = round(completed_weight / total_weight * 100, 1) if total_weight else 0
    return {
        "completedWeight": completed_weight,
        "totalWeight": total_weight,
        "progress": progress,
        "requiredComplete": required_complete,
        "requiredFailed": required_failed,
    }


def verify_scenario_reachability(scenario, *, max_states=4000):
    scenario = prepare_scenario(scenario)
    initial_public = copy.deepcopy(scenario["initialState"]["public"])
    initial_private = copy.deepcopy(scenario["initialState"].get("private") or {})
    initial_objectives = _objective_states(
        scenario,
        {"public": initial_public, "private": initial_private},
        turn=0,
    )
    queue = [
        (
            initial_public,
            initial_private,
            initial_objectives,
            _engine_metadata(),
            0,
            [],
        )
    ]
    visited = set()
    explored = 0

    def parameter_sets(action):
        combinations = [{}]
        for parameter in action.get("parameters") or []:
            if parameter.get("type") in {"choice", "entity"}:
                candidates = [
                    option.get("value") if isinstance(option, dict) else option
                    for option in parameter.get("options") or []
                ][:8]
            elif parameter.get("type") == "boolean":
                candidates = [True, False]
            elif parameter.get("type") == "number":
                candidates = [
                    parameter.get(
                        "default",
                        parameter.get("min", 0),
                    )
                ]
            else:
                candidates = [parameter.get("default", "sample")]
            if not parameter.get("required"):
                candidates = [None, *candidates]
            combinations = [
                {
                    **combination,
                    **({} if candidate is None else {parameter["id"]: candidate}),
                }
                for combination in combinations
                for candidate in candidates
            ][:32]
        return combinations or [{}]

    while queue and explored < max(1, min(20000, int(max_states))):
        (
            public_state,
            private_state,
            objective_state,
            metadata,
            turn,
            path,
        ) = queue.pop(0)
        summary = _objective_summary(scenario, objective_state)
        if summary["requiredComplete"]:
            return {
                "reachable": True,
                "shortestTurns": turn,
                "exploredStates": explored,
                "path": path,
            }
        if turn >= scenario["maxTurns"]:
            continue
        state_key = canonical_json(
            {
                "public": public_state,
                "private": private_state,
                "objectives": objective_state,
                "metadata": metadata,
                "turn": turn,
            }
        )
        if state_key in visited:
            continue
        visited.add(state_key)
        explored += 1
        for action in scenario["actions"]:
            for parameters in parameter_sets(action):
                try:
                    transition = _transition(
                        scenario,
                        public_state,
                        private_state,
                        objective_state,
                        metadata,
                        action_id=action["id"],
                        supplied_parameters=parameters,
                        seed=1,
                        turn=turn,
                        semantic_result=None,
                    )
                except SimulationError:
                    continue
                if not transition["accepted"]:
                    continue
                queue.append(
                    (
                        transition["publicState"],
                        transition["privateState"],
                        transition["objectiveState"],
                        transition["metadata"],
                        transition["turn"],
                        [
                            *path,
                            {
                                "actionId": action["id"],
                                "parameters": parameters,
                            },
                        ],
                    )
                )
    return {
        "reachable": False,
        "shortestTurns": None,
        "exploredStates": explored,
        "path": [],
        "truncated": bool(queue),
    }


def perform_simulation_action(
    run,
    *,
    action_id,
    parameters,
    expected_turn=None,
):
    run = (
        db.session.query(LearningSimulationRuns)
        .filter_by(id=run.id)
        .with_for_update()
        .populate_existing()
        .one()
    )
    if run.status not in {"ACTIVE", "OBJECTIVES_COMPLETE"}:
        raise SimulationError(
            "该模拟运行已经结束。",
            code="RUN_NOT_ACTIVE",
            status=409,
        )
    if expected_turn is not None:
        try:
            normalized_expected_turn = int(expected_turn)
        except (TypeError, ValueError) as error:
            raise SimulationError(
                "expectedTurn 必须是整数。",
                code="INVALID_EXPECTED_TURN",
            ) from error
        if normalized_expected_turn != run.turn:
            raise SimulationError(
                "场景状态已更新，请刷新后再执行操作。",
                code="STALE_TURN",
                status=409,
                details={
                    "expectedTurn": normalized_expected_turn,
                    "currentTurn": run.turn,
                },
            )
    dojo_challenge = simulation_run_challenge(run)
    if dojo_challenge is None:
        raise SimulationError("题目已不存在。", code="CHALLENGE_NOT_FOUND", status=404)
    scenario = challenge_scenario(
        dojo_challenge,
        version=run.scenario_version,
        digest=run.scenario_digest,
    )
    action = next(
        (item for item in scenario["actions"] if item["id"] == action_id),
        None,
    )
    if action is None:
        raise SimulationError("未找到该场景操作。", code="ACTION_NOT_FOUND", status=404)
    semantic_result = None
    state = {"public": run.public_state, "private": run.private_state}
    available, _ = _action_availability(action, state, run.metadata_json, run.turn)
    if available:
        validated_parameters = _validate_parameters(action, parameters, state)
        semantic_result = _semantic_transition(
            action,
            state,
            validated_parameters,
            run.turn + 1,
        )
    transition = _transition(
        scenario,
        run.public_state,
        run.private_state,
        run.objective_state,
        run.metadata_json,
        action_id=action_id,
        supplied_parameters=parameters,
        seed=run.seed,
        turn=run.turn,
        semantic_result=semantic_result,
    )
    if not transition["accepted"]:
        event = _append_simulation_event(
            run,
            "action.rejected",
            actor="LEARNER",
            action_id=action_id,
            request_json={"parameters": parameters, "expectedTurn": expected_turn},
            transition={"accepted": False, "turn": run.turn},
            observation=transition["observation"],
        )
        append_evidence(
            run.attempt,
            "simulation.action.rejected",
            {
                "runId": run.id,
                "actionId": action_id,
                "turn": run.turn,
                "reason": transition["reason"],
                "eventSequence": event.sequence,
            },
            source="SIMULATION",
            trust_level=2,
        )
        return transition, event
    run.public_state = transition["publicState"]
    run.private_state = transition["privateState"]
    run.objective_state = transition["objectiveState"]
    run.metadata_json = transition["metadata"]
    run.turn = transition["turn"]
    summary = _objective_summary(scenario, run.objective_state)
    completion_policy = scenario["completionPolicy"]
    if summary["requiredComplete"]:
        if completion_policy in {"OBJECTIVES", "EITHER"}:
            run.status = "COMPLETED"
            run.completed = utcnow()
        else:
            run.status = "OBJECTIVES_COMPLETE"
    elif (
        summary["requiredFailed"]
        and str(scenario.get("failurePolicy") or "").upper() == "STOP"
    ) or run.turn >= scenario["maxTurns"]:
        run.status = "FAILED"
        run.completed = utcnow()
    state_hash = simulation_state_hash(
        run.public_state,
        run.private_state,
        run.objective_state,
        run.turn,
        run.metadata_json,
    )
    public_changed_paths = [
        path
        for path in transition["changedPaths"]
        if path == "/public" or path.startswith("/public/")
    ]
    event = _append_simulation_event(
        run,
        "action.executed",
        actor="LEARNER",
        action_id=action_id,
        request_json={
            "parameters": transition["parameters"],
            "expectedTurn": expected_turn,
        },
        transition={
            "accepted": True,
            "turn": run.turn,
            "changedPaths": public_changed_paths,
            "objectiveChanges": transition["objectiveChanges"],
            "rulesFired": transition["rulesFired"],
            "semanticResult": transition["semanticResult"],
            "stateHash": state_hash,
            "runStatus": run.status,
        },
        observation=transition["observation"],
    )
    _snapshot(run, event.sequence)
    append_evidence(
        run.attempt,
        "simulation.action.completed",
        {
            "runId": run.id,
            "actionId": action_id,
            "turn": run.turn,
            "parameters": transition["parameters"],
            "changedPaths": public_changed_paths,
            "eventSequence": event.sequence,
            "semanticProvider": (
                (transition.get("semanticResult") or {}).get("provider")
            ),
        },
        source="SIMULATION",
        trust_level=3,
    )
    for objective_change in transition["objectiveChanges"]:
        append_evidence(
            run.attempt,
            "simulation.objective.evaluated",
            {
                "runId": run.id,
                "objectiveId": objective_change["id"],
                "status": objective_change["status"],
                "turn": run.turn,
                "eventSequence": event.sequence,
            },
            source="ORACLE",
            trust_level=4,
        )
    if run.status == "FAILED":
        append_evidence(
            run.attempt,
            "simulation.failed",
            {
                "runId": run.id,
                "turn": run.turn,
                "maxTurns": scenario["maxTurns"],
            },
            source="ORACLE",
            trust_level=4,
        )
        if run.attempt.status == "ACTIVE":
            run.attempt.status = "FAILED"
            run.attempt.completed = run.completed
    return transition, event


def stop_simulation_run(run, *, reason="user-requested"):
    run = (
        db.session.query(LearningSimulationRuns)
        .filter_by(id=run.id)
        .with_for_update()
        .populate_existing()
        .one()
    )
    if run.status in RUN_FINAL_STATUSES:
        return run
    run.status = "STOPPED"
    run.completed = utcnow()
    event = _append_simulation_event(
        run,
        "run.stopped",
        actor="LEARNER",
        transition={"status": "STOPPED", "turn": run.turn, "reason": reason},
        observation={"message": "模拟运行已停止。"},
    )
    if run.attempt.status == "ACTIVE":
        run.attempt.status = "STOPPED"
        run.attempt.completed = run.completed
    append_evidence(
        run.attempt,
        "simulation.stopped",
        {
            "runId": run.id,
            "reason": reason,
            "eventSequence": event.sequence,
        },
        source="SIMULATION",
        trust_level=3,
    )
    return run


def simulation_accepts_flag(run):
    dojo_challenge = simulation_run_challenge(run)
    if dojo_challenge is None:
        return False
    scenario = challenge_scenario(
        dojo_challenge,
        version=run.scenario_version,
        digest=run.scenario_digest,
    )
    policy = scenario["completionPolicy"]
    if policy not in {"FLAG", "EITHER", "BOTH"}:
        return False
    if policy == "BOTH":
        return _objective_summary(
            scenario,
            run.objective_state,
        )["requiredComplete"]
    return True


def complete_simulation_from_flag(run):
    run = (
        db.session.query(LearningSimulationRuns)
        .filter_by(id=run.id)
        .with_for_update()
        .populate_existing()
        .one()
    )
    if run.status in RUN_FINAL_STATUSES:
        return run.status == "COMPLETED"
    if not simulation_accepts_flag(run):
        return False
    run.status = "COMPLETED"
    run.completed = utcnow()
    event = _append_simulation_event(
        run,
        "flag.completed",
        actor="ORACLE",
        transition={"status": "COMPLETED", "turn": run.turn},
        observation={"message": "Flag 与模拟完成策略已经通过验证。"},
    )
    append_evidence(
        run.attempt,
        "simulation.flag.completed",
        {
            "runId": run.id,
            "turn": run.turn,
            "eventSequence": event.sequence,
        },
        source="ORACLE",
        trust_level=4,
    )
    return True


def mark_simulation_solved(run):
    run = (
        db.session.query(LearningSimulationRuns)
        .filter_by(id=run.id)
        .with_for_update()
        .populate_existing()
        .one()
    )
    if run.status != "COMPLETED":
        run.status = "COMPLETED"
        run.completed = utcnow()
        _append_simulation_event(
            run,
            "run.completed",
            actor="ORACLE",
            transition={"status": "COMPLETED", "turn": run.turn},
            observation={"message": "全部确定性目标已经通过验证。"},
        )
    attempt = run.attempt
    existing = any(
        (event.payload or {}).get("objective") == "simulation-solved"
        for event in LearningEvidenceEvents.query.filter_by(
            attempt_id=attempt.id,
            event_type="oracle.observed",
        ).all()
    )
    if not existing:
        append_evidence(
            attempt,
            "oracle.observed",
            {
                "objective": "simulation-solved",
                "satisfied": True,
                "runId": run.id,
                "turn": run.turn,
                "scenarioDigest": run.scenario_digest,
            },
            source="ORACLE",
            trust_level=4,
        )
    attempt.status = "SOLVED"
    attempt.submitted = attempt.submitted or utcnow()
    attempt.completed = utcnow()
    return attempt


def _public_objectives(scenario, objective_state):
    states = {item["id"]: item for item in objective_state or []}
    result = []
    for objective in scenario["objectives"]:
        state = states.get(objective["id"]) or {"status": "ACTIVE"}
        hidden = bool(objective.get("hidden")) and state["status"] == "ACTIVE"
        result.append(
            {
                "id": objective["id"],
                "label": "隐藏目标" if hidden else objective["label"],
                "description": "" if hidden else objective.get("description", ""),
                "required": bool(objective.get("required", True)),
                "hidden": hidden,
                "weight": objective["weight"],
                "status": state["status"],
                "completedTurn": state.get("completedTurn"),
                "failedTurn": state.get("failedTurn"),
            }
        )
    return result


def _public_actions(scenario, run):
    state = {"public": run.public_state, "private": run.private_state}
    result = []
    for action in scenario["actions"]:
        if run.status in {"ACTIVE", "OBJECTIVES_COMPLETE"}:
            available, reason = _action_availability(
                action,
                state,
                run.metadata_json,
                run.turn,
            )
        else:
            available, reason = False, "本轮模拟已经结束。"
        parameters = []
        for parameter in action.get("parameters") or []:
            public_parameter = {
                key: copy.deepcopy(parameter.get(key))
                for key in (
                    "id",
                    "label",
                    "type",
                    "required",
                    "default",
                    "min",
                    "max",
                    "step",
                    "placeholder",
                    "maxLength",
                    "options",
                )
                if key in parameter
            }
            parameters.append(public_parameter)
        result.append(
            {
                "id": action["id"],
                "label": action["label"],
                "description": action.get("description", ""),
                "group": action.get("group", "操作"),
                "parameters": parameters,
                "available": available and run.status == "ACTIVE",
                "unavailableReason": (
                    "场景目标已完成。" if run.status != "ACTIVE" else reason
                ),
                "uses": int(
                    (run.metadata_json.get("actionCounts") or {}).get(action["id"], 0)
                ),
                "maxUses": action.get("maxUses") or None,
                "semantic": bool(action.get("semantic")),
                "tool": str(action.get("tool") or "")[:120],
                "riskLabel": str(action.get("riskLabel") or "")[:120],
                "riskTone": str(action.get("riskTone") or "safe")[:24],
                "turnCost": action.get("turnCost") or 1,
                "expectedResult": str(action.get("expectedResult") or "")[:500],
                "learningGoal": str(action.get("learningGoal") or "")[:500],
            }
        )
    return result


def _event_view(event):
    transition = event.transition or {}
    semantic_result = transition.get("semanticResult") or {}
    public_transition = {
        key: copy.deepcopy(transition.get(key))
        for key in (
            "accepted",
            "turn",
            "stateHash",
            "runStatus",
            "status",
            "reason",
        )
        if key in transition
    }
    if "changedPaths" in transition:
        public_transition["changedPaths"] = [
            path
            for path in transition.get("changedPaths") or []
            if path == "/public" or str(path).startswith("/public/")
        ]
    if semantic_result:
        public_transition["semanticResult"] = {
            key: copy.deepcopy(semantic_result.get(key))
            for key in ("provider", "model", "message", "patches")
            if key in semantic_result
        }
    return {
        "sequence": event.sequence,
        "type": event.event_type,
        "actionId": event.action_id,
        "actor": event.actor,
        "request": event.request_json,
        "transition": public_transition,
        "observation": event.observation,
        "hash": event.event_hash,
        "created": event.created.isoformat() + "Z",
    }


def simulation_run_view(run, *, include_events=True):
    dojo_challenge = simulation_run_challenge(run)
    scenario = challenge_scenario(
        dojo_challenge,
        version=run.scenario_version,
        digest=run.scenario_digest,
    )
    events = []
    if include_events:
        events = (
            LearningSimulationEvents.query.filter_by(run_id=run.id)
            .order_by(LearningSimulationEvents.sequence.desc())
            .limit(80)
            .all()
        )
        events.reverse()
    objective_summary = _objective_summary(scenario, run.objective_state)
    return {
        "id": run.id,
        "attemptId": run.attempt_id,
        "exerciseMode": challenge_exercise_mode(
            dojo_challenge,
            version=run.scenario_version,
        ),
        "status": run.status,
        "turn": run.turn,
        "maxTurns": scenario["maxTurns"],
        "scenario": {
            "schemaVersion": scenario["schemaVersion"],
            "engineVersion": ENGINE_VERSION,
            "version": scenario["version"],
            "digest": run.scenario_digest,
            "title": scenario["title"],
            "description": scenario["description"],
            "domain": str(scenario.get("domain") or "GENERAL")[:64],
            "completionPolicy": scenario["completionPolicy"],
            "brief": copy.deepcopy(scenario.get("brief") or {}),
            "phaseModel": copy.deepcopy(scenario.get("phaseModel") or []),
            "views": copy.deepcopy(scenario["views"]),
        },
        "challenge": {
            "id": dojo_challenge.id,
            "databaseId": dojo_challenge.challenge_id,
            "name": dojo_challenge.name,
            "dojoId": dojo_challenge.dojo.reference_id,
            "moduleId": dojo_challenge.module.id,
            "scoreUrl": f"/learning/attempts/{run.attempt_id}/score",
        },
        "publicState": copy.deepcopy(run.public_state),
        "objectives": _public_objectives(scenario, run.objective_state),
        "objectiveSummary": objective_summary,
        "actions": _public_actions(scenario, run),
        "events": [_event_view(event) for event in events],
        "integrity": {
            "eventChain": verify_simulation_event_chain(run.id),
            "stateHash": simulation_state_hash(
                run.public_state,
                run.private_state,
                run.objective_state,
                run.turn,
                run.metadata_json,
            ),
        },
        "created": run.created.isoformat() + "Z",
        "updated": run.updated.isoformat() + "Z",
        "completed": run.completed.isoformat() + "Z" if run.completed else None,
    }


def replay_simulation_run(run):
    dojo_challenge = simulation_run_challenge(run)
    scenario = challenge_scenario(
        dojo_challenge,
        version=run.scenario_version,
        digest=run.scenario_digest,
    )
    public_state = copy.deepcopy(scenario["initialState"]["public"])
    private_state = copy.deepcopy(scenario["initialState"].get("private") or {})
    objective_state = _objective_states(
        scenario,
        {"public": public_state, "private": private_state},
        turn=0,
    )
    metadata = _engine_metadata()
    turn = 0
    mismatches = []
    events = (
        LearningSimulationEvents.query.filter_by(run_id=run.id)
        .order_by(LearningSimulationEvents.sequence)
        .all()
    )
    for event in events:
        if event.event_type != "action.executed":
            continue
        transition = _transition(
            scenario,
            public_state,
            private_state,
            objective_state,
            metadata,
            action_id=event.action_id,
            supplied_parameters=(event.request_json or {}).get("parameters") or {},
            seed=run.seed,
            turn=turn,
            semantic_result=(event.transition or {}).get("semanticResult"),
        )
        if not transition["accepted"]:
            mismatches.append(
                {
                    "sequence": event.sequence,
                    "reason": "recorded action is no longer accepted",
                }
            )
            continue
        public_state = transition["publicState"]
        private_state = transition["privateState"]
        objective_state = transition["objectiveState"]
        metadata = transition["metadata"]
        turn = transition["turn"]
        calculated = simulation_state_hash(
            public_state,
            private_state,
            objective_state,
            turn,
            metadata,
        )
        if calculated != (event.transition or {}).get("stateHash"):
            mismatches.append(
                {
                    "sequence": event.sequence,
                    "reason": "state hash mismatch",
                    "expected": (event.transition or {}).get("stateHash"),
                    "actual": calculated,
                }
            )
    final_hash = simulation_state_hash(
        public_state,
        private_state,
        objective_state,
        turn,
        metadata,
    )
    stored_hash = simulation_state_hash(
        run.public_state,
        run.private_state,
        run.objective_state,
        run.turn,
        run.metadata_json,
    )
    if final_hash != stored_hash:
        mismatches.append(
            {
                "sequence": None,
                "reason": "final state mismatch",
                "expected": stored_hash,
                "actual": final_hash,
            }
        )
    snapshots = (
        LearningSimulationSnapshots.query.filter_by(run_id=run.id)
        .order_by(LearningSimulationSnapshots.sequence)
        .all()
    )
    snapshot_mismatches = []
    for snapshot in snapshots:
        calculated = simulation_snapshot_hash(
            snapshot.public_state,
            snapshot.private_state,
            snapshot.objective_state,
        )
        if calculated != snapshot.state_hash:
            snapshot_mismatches.append(snapshot.sequence)
    chain = verify_simulation_event_chain(run.id)
    return {
        "valid": chain["valid"] and not mismatches and not snapshot_mismatches,
        "eventChain": chain,
        "actionsReplayed": sum(
            event.event_type == "action.executed" for event in events
        ),
        "finalTurn": turn,
        "finalStateHash": final_hash,
        "storedStateHash": stored_hash,
        "mismatches": mismatches[:20],
        "snapshots": len(snapshots),
        "snapshotWarnings": snapshot_mismatches[:20],
        "scenarioDigest": run.scenario_digest,
        "engineVersion": ENGINE_VERSION,
    }


_HOST_EVIDENCE_NONCE_LOCK = threading.Lock()
_HOST_EVIDENCE_SEEN_NONCES = {}
HOST_EVIDENCE_MAX_SKEW_SECONDS = 120


def reset_host_evidence_nonces():
    with _HOST_EVIDENCE_NONCE_LOCK:
        _HOST_EVIDENCE_SEEN_NONCES.clear()


def _resolve_host_evidence_secret(secret=None):
    if secret:
        return str(secret)
    env_secret = os.getenv("DOJO_HOST_EVIDENCE_SECRET") or os.getenv("DOJO_CONTROL_PLANE_EVIDENCE_SECRET") or ""
    if not env_secret.strip():
        raise SimulationError("宿主控制面证据签名密钥未配置。", code="HOST_EVIDENCE_FORBIDDEN", status=403)
    return env_secret.strip()


def sign_host_evidence_payload(*, run_id, evidence_type, payload, timestamp, nonce, secret=None):
    key = _resolve_host_evidence_secret(secret).encode("utf-8")
    material = canonical_json({
        "runId": str(run_id),
        "evidenceType": str(evidence_type),
        "payload": payload if isinstance(payload, dict) else {},
        "timestamp": int(timestamp),
        "nonce": str(nonce),
    })
    return hmac.new(key, material.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_host_evidence_signature(
    *, run_id, evidence_type, payload, timestamp, nonce, signature, secret=None, max_skew_seconds=HOST_EVIDENCE_MAX_SKEW_SECONDS, now=None
):
    if not signature or not isinstance(signature, str):
        raise SimulationError("缺少宿主控制面可信签名。", code="HOST_EVIDENCE_FORBIDDEN", status=403)
    nonce_str = str(nonce or "").strip()
    if not (8 <= len(nonce_str) <= 128):
        raise SimulationError("缺少有效的防重放 Nonce。", code="HOST_EVIDENCE_FORBIDDEN", status=403)
    try:
        ts = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise SimulationError("无效的签名时间戳。", code="HOST_EVIDENCE_FORBIDDEN", status=403) from exc
    current_ts = int(time.time() if now is None else float(now))
    if abs(current_ts - ts) > int(max_skew_seconds):
        raise SimulationError("宿主证据签名已过期。", code="HOST_EVIDENCE_FORBIDDEN", status=403)
    expected = sign_host_evidence_payload(
        run_id=run_id, evidence_type=evidence_type, payload=payload, timestamp=ts, nonce=nonce_str, secret=secret
    )
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise SimulationError("宿主控制面 HMAC 签名校验失败。", code="HOST_EVIDENCE_FORBIDDEN", status=403)
    with _HOST_EVIDENCE_NONCE_LOCK:
        cutoff = current_ts - int(max_skew_seconds) * 2
        for k in [k for k, v in _HOST_EVIDENCE_SEEN_NONCES.items() if v < cutoff]:
            _HOST_EVIDENCE_SEEN_NONCES.pop(k, None)
        nonce_key = f"{run_id}:{nonce_str}"
        if nonce_key in _HOST_EVIDENCE_SEEN_NONCES:
            raise SimulationError("检测到重放的宿主证据 Nonce。", code="HOST_EVIDENCE_REPLAYED", status=403)
        _HOST_EVIDENCE_SEEN_NONCES[nonce_key] = current_ts
    return True


def submit_container_evidence_action(
    run, *, evidence_type, payload, signature, timestamp, nonce, action_id=None, secret=None, now=None
):
    clean_type = str(evidence_type or "").strip()[:64]
    if not clean_type:
        raise SimulationError("缺少 evidenceType。", code="EVIDENCE_TYPE_REQUIRED", status=400)
    clean_payload = payload if isinstance(payload, dict) else {}
    verify_host_evidence_signature(
        run_id=run.id, evidence_type=clean_type, payload=clean_payload,
        timestamp=timestamp, nonce=nonce, signature=signature, secret=secret, now=now,
    )
    run = db.session.query(LearningSimulationRuns).filter_by(id=run.id).with_for_update().populate_existing().one()
    if run.status not in {"ACTIVE", "OBJECTIVES_COMPLETE"}:
        raise SimulationError("该模拟运行已经结束。", code="RUN_NOT_ACTIVE", status=409)
    dojo_challenge = simulation_run_challenge(run)
    if dojo_challenge is None:
        raise SimulationError("题目已不存在。", code="CHALLENGE_NOT_FOUND", status=404)
    scenario = challenge_scenario(dojo_challenge, version=run.scenario_version, digest=run.scenario_digest)

    changed_paths = []
    if action_id:
        transition = _transition(
            scenario, run.public_state, run.private_state, run.objective_state, run.metadata_json,
            action_id=action_id, supplied_parameters=clean_payload.get("parameters") or {},
            seed=run.seed, turn=run.turn, semantic_result=None,
        )
        if not transition["accepted"]:
            raise SimulationError(transition.get("reason") or "宿主证据触发动作未满足条件。", code="EVIDENCE_ACTION_REJECTED", status=409)
        run.public_state = transition["publicState"]
        run.private_state = transition["privateState"]
        run.objective_state = transition["objectiveState"]
        run.metadata_json = transition["metadata"]
        run.turn = transition["turn"]
        changed_paths = [p for p in transition["changedPaths"] if p == "/public" or p.startswith("/public/")]
    else:
        public_state = copy.deepcopy(run.public_state or {})
        ev_bucket = dict(public_state.get("containerEvidence") or {})
        ev_bucket[clean_type] = scrub_payload(clean_payload)
        public_state["containerEvidence"] = ev_bucket
        changed_paths.append(f"/public/containerEvidence/{clean_type}")
        state_doc = {"public": public_state}
        for ptr, val in (clean_payload.get("publicPatches") or {}).items():
            if isinstance(ptr, str) and ptr.startswith("/public/") and _valid_state_pointer(ptr, public_only=True):
                _path_set(state_doc, ptr, copy.deepcopy(val))
                changed_paths.append(ptr)
        run.public_state = public_state
        run.objective_state = _objective_states(scenario, {"public": run.public_state, "private": run.private_state}, turn=run.turn)

    summary = _objective_summary(scenario, run.objective_state)
    completion_policy = scenario["completionPolicy"]
    flag_verified = bool(clean_payload.get("flagVerified"))
    if summary["requiredComplete"]:
        if completion_policy in {"OBJECTIVES", "EITHER"} or (completion_policy == "BOTH" and flag_verified):
            run.status, run.completed = "COMPLETED", utcnow()
        else:
            run.status = "OBJECTIVES_COMPLETE"
    elif flag_verified and completion_policy in {"FLAG", "EITHER"}:
        run.status, run.completed = "COMPLETED", utcnow()

    state_hash = simulation_state_hash(run.public_state, run.private_state, run.objective_state, run.turn, run.metadata_json)
    event = _append_simulation_event(
        run, "container.evidence", actor="HOST_GRADER", action_id=action_id,
        request_json={"evidenceType": clean_type, "nonce": str(nonce)},
        transition={"accepted": True, "turn": run.turn, "trustLevel": 3, "changedPaths": changed_paths, "stateHash": state_hash, "runStatus": run.status},
        observation={"message": f"宿主机权威核验已同步证据：{clean_type}"},
    )
    _snapshot(run, event.sequence)
    if run.attempt is not None:
        append_evidence(
            run.attempt, "simulation.container.evidence",
            {"runId": run.id, "evidenceType": clean_type, "actionId": action_id, "turn": run.turn, "eventSequence": event.sequence},
            source="HOST_GRADER", trust_level=3,
        )
    return {
        "accepted": True, "trustLevel": 3, "evidenceType": clean_type,
        "turn": run.turn, "runStatus": run.status, "changedPaths": changed_paths, "stateHash": state_hash,
    }, event


def _find_snapshot_for_turn(run, turn: int):
    target_turn = int(turn)
    if target_turn < 0:
        raise SimulationError("回合号不能为负数。", code="INVALID_TURN", status=400)
    if target_turn == 0:
        snap = LearningSimulationSnapshots.query.filter_by(run_id=run.id, sequence=0).first()
        if snap is not None:
            return snap
    events = LearningSimulationEvents.query.filter_by(run_id=run.id).order_by(LearningSimulationEvents.sequence.desc()).all()
    for event in events:
        if (event.transition or {}).get("turn") == target_turn:
            snap = LearningSimulationSnapshots.query.filter_by(run_id=run.id, sequence=event.sequence).first()
            if snap is not None:
                return snap
    snapshots = LearningSimulationSnapshots.query.filter_by(run_id=run.id).order_by(LearningSimulationSnapshots.sequence).all()
    if 0 <= target_turn < len(snapshots):
        return snapshots[target_turn]
    raise SimulationError("未找到指定回合的快照。", code="SNAPSHOT_NOT_FOUND", status=404)


def _rollback_blocked_by_exam_policy(run, scenario, exam_mode=None) -> bool:
    if exam_mode is True or scenario.get("allowRollback") is False:
        return True
    attempt = getattr(run, "attempt", None)
    if attempt is not None:
        if str(getattr(attempt, "mode", "") or "").strip().upper() in {"EXAM", "HIGH_STAKES", "GRADED_EXAM"}:
            return True
        data = getattr(attempt, "data", None) or {}
        if data.get("examMode") or data.get("highStakes") or data.get("disableRollback"):
            return True
    profile = LearningChallengeProfiles.query.get(run.challenge_id)
    hint_policy = (getattr(profile, "hint_policy", None) or {}) if profile is not None else {}
    return bool(hint_policy.get("examMode") or hint_policy.get("highStakes") or hint_policy.get("disableRollback"))


def get_simulation_snapshot_at_turn(run, turn: int):
    dojo_challenge = simulation_run_challenge(run)
    if dojo_challenge is None:
        raise SimulationError("题目已不存在。", code="CHALLENGE_NOT_FOUND", status=404)
    scenario = challenge_scenario(dojo_challenge, version=run.scenario_version, digest=run.scenario_digest)
    snapshot = _find_snapshot_for_turn(run, turn)
    calculated = simulation_snapshot_hash(snapshot.public_state, snapshot.private_state, snapshot.objective_state)
    return {
        "runId": run.id, "turn": int(turn), "sequence": snapshot.sequence,
        "publicState": copy.deepcopy(snapshot.public_state),
        "objectives": _public_objectives(scenario, snapshot.objective_state),
        "stateHash": snapshot.state_hash, "integrityValid": calculated == snapshot.state_hash,
        "rollbackAllowed": not _rollback_blocked_by_exam_policy(run, scenario),
        "created": snapshot.created.isoformat() + "Z" if getattr(snapshot, "created", None) else None,
    }


def rollback_simulation_to_turn(run, turn: int, *, actor="LEARNER", reason="user-rollback", exam_mode=None):
    run = db.session.query(LearningSimulationRuns).filter_by(id=run.id).with_for_update().populate_existing().one()
    dojo_challenge = simulation_run_challenge(run)
    if dojo_challenge is None:
        raise SimulationError("题目已不存在。", code="CHALLENGE_NOT_FOUND", status=404)
    scenario = challenge_scenario(dojo_challenge, version=run.scenario_version, digest=run.scenario_digest)
    if _rollback_blocked_by_exam_policy(run, scenario, exam_mode=exam_mode):
        raise SimulationError("考场模式下已禁用模拟沙盘回滚。", code="ROLLBACK_DISABLED_IN_EXAM", status=403)
    target_turn = int(turn)
    if target_turn < 0 or target_turn > run.turn:
        raise SimulationError("目标回合超出当前可回滚范围。", code="INVALID_ROLLBACK_TURN", status=400)
    snapshot = _find_snapshot_for_turn(run, target_turn)
    if simulation_snapshot_hash(snapshot.public_state, snapshot.private_state, snapshot.objective_state) != snapshot.state_hash:
        raise SimulationError("历史快照完整性校验失败。", code="SNAPSHOT_CORRUPTED", status=409)
    previous_turn = run.turn
    run.public_state = copy.deepcopy(snapshot.public_state)
    run.private_state = copy.deepcopy(snapshot.private_state)
    run.objective_state = copy.deepcopy(snapshot.objective_state)
    run.turn, run.status, run.completed = target_turn, "ACTIVE", None
    new_hash = simulation_state_hash(run.public_state, run.private_state, run.objective_state, run.turn, run.metadata_json)
    event = _append_simulation_event(
        run, "run.rollback", actor=actor,
        request_json={"targetTurn": target_turn, "reason": str(reason or "")[:120]},
        transition={"status": "ACTIVE", "fromTurn": previous_turn, "turn": target_turn, "snapshotSequence": snapshot.sequence, "stateHash": new_hash},
        observation={"message": f"模拟状态已回滚至第 {target_turn} 回合。"},
    )
    _snapshot(run, event.sequence)
    if run.attempt is not None:
        append_evidence(
            run.attempt, "simulation.rollback",
            {"runId": run.id, "fromTurn": previous_turn, "toTurn": target_turn, "eventSequence": event.sequence},
            source="SIMULATION", trust_level=3,
        )
    return {"rolledBack": True, "fromTurn": previous_turn, "turn": target_turn, "eventSequence": event.sequence, "stateHash": new_hash}, event
