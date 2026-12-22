import hashlib
import json
import re

from .. import config


UPSTREAM_DEBATE_CANDIDATE_ROUTE = "upstream-ordinary-debate-candidate"
UPSTREAM_DEBATE_ROUTE = "ordinary-debate-harness"
UPSTREAM_ORDINARY_TEACHING_ROUTE = "upstream-ordinary-teaching"
UPSTREAM_TEACHER_ROUTE = "upstream-teacher-turn"
UPSTREAM_LESSON_PLAN_ROUTE = "upstream-lesson-plan-materialize"
UPSTREAM_LESSON_CANDIDATE_ROUTE = "upstream-lesson-plan-candidate"
UPSTREAM_SLIDE_LAYOUT_ROUTE = "upstream-ordinary-slide-layout"
UPSTREAM_DECK_REVISION_ROUTE = "upstream-ordinary-deck-revision"
UPSTREAM_LESSON_PLAN_REVISION_ROUTE = "upstream-ordinary-lesson-plan-revise"
UPSTREAM_SLIDE_NOTES_ROUTE = "upstream-ordinary-slide-notes"


COMPLEX_KINDS = {
    "attack-defense-scene",
    "classroom-scenario",
    "cyber-range",
    "debate",
    "roleplay",
    "simulation",
    "topology",
    "vulnerable-lab",
}

COMPLEX_HINTS = re.compile(
    r"攻防|靶场|复杂场景|多智能体|辩论|角色扮演|拓扑|联动|处置推演|"
    r"attack.?defen[cs]e|cyber.?range|multi.?agent|role.?play|topology",
    re.IGNORECASE,
)


def is_complex_scene(kind, prompt="", payload=None):
    kind = str(kind or "").strip().lower()
    if kind == "agent.chat":
        return True
    payload = payload if isinstance(payload, dict) else {}
    artifact_kind = str(
        payload.get("artifactType")
        or payload.get("artifactKind")
        or payload.get("kind")
        or ""
    ).strip().lower()
    if (
        kind in COMPLEX_KINDS
        or kind.startswith("complex-")
        or artifact_kind in COMPLEX_KINDS
        or artifact_kind.startswith("complex-")
    ):
        return True
    # Revisions preserve the durable artifact type.  Their payload contains the
    # whole existing render tree, which can legitimately include many steps,
    # scenes, and historical "attack-defense" labels even for a normal slide
    # deck.  Do not let that inherited content upgrade a lightweight deck edit
    # to the complex model; truly complex revision types have already returned
    # above from their trusted artifact type.
    if kind == "artifact.revise" and artifact_kind:
        return False
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    # Only the current request may semantically promote a job to the complex
    # model.  The payload also contains trusted course context and conversation
    # history; scanning all of it made an unrelated course/module name such as
    # ``Web攻防基础`` route a simple slide deck through deepseek-v4-flash.
    semantic_payload = {
        key: payload.get(key)
        for key in (
            "artifactType",
            "artifactKind",
            "kind",
            "prompt",
            "instruction",
            "brief",
            "scenarioType",
            "taskType",
        )
        if payload.get(key) is not None
    }
    semantic_serialized = json.dumps(
        semantic_payload,
        ensure_ascii=False,
        sort_keys=True,
    )
    if COMPLEX_HINTS.search(f"{prompt}\n{semantic_serialized}"):
        return True
    if len(prompt) + len(serialized) >= 120_000:
        return True

    source_materials = payload.get("sourceMaterials")
    if (
        isinstance(source_materials, list)
        and len(source_materials) >= 2
        and len(serialized) >= 32_000
    ):
        return True

    def largest_named_list(value, names, depth=0):
        if depth >= 6:
            return 0
        if isinstance(value, dict):
            size = max(
                (
                    len(item)
                    for key, item in value.items()
                    if str(key).lower() in names and isinstance(item, list)
                ),
                default=0,
            )
            return max(
                size,
                max(
                    (largest_named_list(item, names, depth + 1) for item in value.values()),
                    default=0,
                ),
            )
        if isinstance(value, list):
            return max(
                (largest_named_list(item, names, depth + 1) for item in value[:200]),
                default=0,
            )
        return 0

    if largest_named_list(payload, {"agents", "roles"}) >= 3:
        return True
    if largest_named_list(payload, {"nodes", "scenes", "stages", "steps"}) >= 6:
        return True
    if largest_named_list(payload, {"rounds", "turns"}) >= 3:
        return True
    try:
        failure_count = int(
            payload.get("validationFailures") or payload.get("repairAttempts") or 0
        )
    except (TypeError, ValueError):
        failure_count = 0
    if failure_count >= 2:
        return True
    return bool(payload.get("crossArtifactConsistency") or payload.get("scenarioBundle"))


def _strict_pinned_routes():
    return {
        UPSTREAM_TEACHER_ROUTE,
        UPSTREAM_LESSON_PLAN_ROUTE,
        UPSTREAM_LESSON_CANDIDATE_ROUTE,
        UPSTREAM_SLIDE_LAYOUT_ROUTE,
        UPSTREAM_DECK_REVISION_ROUTE,
        UPSTREAM_SLIDE_NOTES_ROUTE,
        UPSTREAM_DEBATE_ROUTE,
        UPSTREAM_DEBATE_CANDIDATE_ROUTE,
        UPSTREAM_LESSON_PLAN_REVISION_ROUTE,
    }


def _pinned_harness_routes():
    return (
        (
            lambda kind, payload: kind == "agent.chat" and payload.get("chatBackend") == "upstream",
            lambda _payload: (UPSTREAM_TEACHER_ROUTE, config.HARNESS_DEEPSEEK_MODEL),
        ),
        (
            lambda kind, payload: kind in {"artifact.materialize", "artifact.revise"} and "ordinaryDebate" in payload,
            lambda payload: (UPSTREAM_DEBATE_ROUTE, (payload.get("ordinaryDebate") or {}).get("model")),
        ),
        (
            lambda kind, payload: kind == "candidate.generate" and "ordinaryCandidateModel" in payload,
            lambda payload: (
                UPSTREAM_DEBATE_CANDIDATE_ROUTE
                if payload.get("generationReason") == "teacher_requested_ordinary_debate"
                else UPSTREAM_LESSON_CANDIDATE_ROUTE,
                payload["ordinaryCandidateModel"],
            ),
        ),
        (
            lambda kind, payload: kind in {"candidate.generate", "material.enrich"} and "ordinaryTeachingPin" in payload,
            lambda payload: (UPSTREAM_ORDINARY_TEACHING_ROUTE, payload["ordinaryTeachingPin"]["model"]),
        ),
        (
            lambda kind, payload: kind == "artifact.materialize" and "ordinaryLessonPlan" in payload,
            lambda payload: (UPSTREAM_LESSON_PLAN_ROUTE, (payload.get("ordinaryLessonPlan") or {}).get("model")),
        ),
        (
            lambda kind, payload: kind == "artifact.revise" and "ordinaryLessonPlanRevisionModel" in payload,
            lambda payload: (UPSTREAM_LESSON_PLAN_REVISION_ROUTE, payload["ordinaryLessonPlanRevisionModel"]),
        ),
        (
            lambda kind, payload: kind == "artifact.revise" and (
                "ordinarySlideNotes" in payload or payload.get("revisionBackend") == "ordinary-slide-notes"
            ),
            lambda payload: (
                UPSTREAM_SLIDE_NOTES_ROUTE,
                payload["ordinarySlideNotes"].get("model") if isinstance(payload.get("ordinarySlideNotes"), dict) else None,
            ),
        ),
        (
            lambda kind, payload: kind == "artifact.revise" and "ordinaryDeckRevision" in payload,
            lambda payload: (UPSTREAM_DECK_REVISION_ROUTE, (payload.get("ordinaryDeckRevision") or {}).get("model")),
        ),
        (
            lambda kind, payload: kind == "artifact.revise" and "ordinarySlideLayout" in payload,
            lambda payload: (UPSTREAM_SLIDE_LAYOUT_ROUTE, (payload.get("ordinarySlideLayout") or {}).get("model")),
        ),
    )


def _match_pinned_route(kind, payload):
    if not isinstance(payload, dict):
        return None
    for predicate, resolve in _pinned_harness_routes():
        if predicate(kind, payload):
            return resolve(payload)
    return None


def route_model(kind, *, prompt="", payload=None, allow_degraded=False):
    pinned = _match_pinned_route(kind, payload)
    if pinned is not None:
        route_name, required_model = pinned
        actual_model = required_model
        allow_degraded = False
    else:
        complex_scene = is_complex_scene(kind, prompt=prompt, payload=payload)
        route_name = "deepseek-v4-flash" if complex_scene else "teaching-default"
        actual_model = (
            config.DOJO_AI_COMPLEX_SCENE_MODEL if complex_scene else config.DOJO_AI_AUTHORING_PLAN_MODEL
        )
        required_model = config.DOJO_AI_COMPLEX_SCENE_MODEL if complex_scene else None
    return {
        "route": route_name,
        "provider": "deepseek",
        "actual_model": actual_model,
        "required_model": required_model,
        "allow_degraded": bool(allow_degraded),
        "degraded": False,
        "request_hash": hashlib.sha256(
            json.dumps(
                {"kind": kind, "prompt": prompt, "payload": payload or {}},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
    }


def validate_actual_model(route, actual_model):
    required = route.get("required_model")
    if route.get("route") in _strict_pinned_routes():
        if not required or actual_model != required:
            raise ValueError("The teaching job did not use the configured Harness model")
        return route
    if required and actual_model != required:
        if not route.get("allow_degraded"):
            raise ValueError(
                f"Complex scene requires {required}; silent fallback to {actual_model} is forbidden"
            )
        route = {**route, "degraded": True}
    return route
