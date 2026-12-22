"""Non-destructive normalization helpers for historical 28080/8080 DB records."""

from copy import deepcopy

LEGACY_READONLY_ARTIFACT_TYPES = frozenset({"attack-defense-scene", "interactive-lesson"})


def _as_dict(value):
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value):
    return list(value) if isinstance(value, list) else []


def _ensure_stage_lesson(normalized):
    lesson = normalized.get("lesson")
    if isinstance(lesson, dict) and not isinstance(lesson.get("artifacts"), list):
        lesson = dict(lesson)
        lesson["artifacts"] = []
        normalized["lesson"] = lesson
    return normalized


def _normalize_simulation(normalized):
    if isinstance(normalized.get("lesson"), dict):
        return _ensure_stage_lesson(normalized)
    if isinstance(normalized.get("item"), dict):
        return normalized
    if any(k in normalized for k in ("experience", "outline", "activities")):
        normalized["experience"] = _as_dict(normalized.get("experience"))
        normalized["outline"] = _as_list(normalized.get("outline"))
        normalized["activities"] = _as_list(normalized.get("activities"))
    return normalized


def _normalize_slide_deck(normalized):
    if isinstance(normalized.get("lesson"), dict):
        return _ensure_stage_lesson(normalized)
    if "slides" in normalized and not isinstance(normalized.get("slides"), list):
        normalized["slides"] = _as_list(normalized.get("slides"))
    return normalized


def _normalize_debate(normalized):
    normalized = _ensure_stage_lesson(normalized)
    lesson = normalized.get("lesson")
    if not isinstance(lesson, dict):
        return normalized
    artifacts = lesson.get("artifacts") or []
    updated = []
    for entry in artifacts:
        if not isinstance(entry, dict):
            updated.append(entry)
            continue
        inner = entry.get("content")
        if isinstance(inner, dict) and isinstance(inner.get("debate"), dict):
            debate = dict(inner["debate"])
            debate.setdefault("schema", "debate-v1")
            debate.setdefault("rounds", _as_list(debate.get("rounds")))
            if debate.get("schema") == "debate-v2" and not isinstance(debate.get("rules"), dict):
                debate["rules"] = {"maxExchanges": max(len(debate["rounds"]), 1)}
            entry = {**entry, "content": {**inner, "debate": debate}}
        updated.append(entry)
    normalized["lesson"] = {**lesson, "artifacts": updated}
    return normalized


def _normalize_interactive_lesson(normalized):
    normalized["artifacts"] = _as_list(normalized.get("artifacts"))
    normalized["title"] = str(normalized.get("title") or "")
    normalized["description"] = str(normalized.get("description") or "")
    return normalized


def _normalize_attack_defense_scene(normalized):
    normalized.setdefault("type", "attack-defense-scene")
    normalized["experience"] = _as_dict(normalized.get("experience"))
    normalized["outline"] = _as_list(normalized.get("outline"))
    normalized["objectives"] = _as_list(normalized.get("objectives"))
    normalized["activities"] = _as_list(normalized.get("activities"))
    return normalized


_ARTIFACT_NORMALIZERS = {
    "simulation": _normalize_simulation,
    "slide-deck": _normalize_slide_deck,
    "debate": _normalize_debate,
    "interactive-lesson": _normalize_interactive_lesson,
    "attack-defense-scene": _normalize_attack_defense_scene,
}


def normalize_artifact_content(artifact_type, content):
    """Return a backward-compatible shallow/safe copy without losing source keys."""
    if not isinstance(content, dict):
        return {}
    copied = deepcopy(content)
    kind = str(artifact_type or "").strip().lower()
    normalizer = _ARTIFACT_NORMALIZERS.get(kind)
    return normalizer(copied) if normalizer else copied


def normalize_thread_context(context):
    """Normalize historical thread context JSON dicts safely."""
    ctx = _as_dict(context)
    if "learningPattern" in ctx and not isinstance(ctx["learningPattern"], (str, dict)):
        ctx["learningPattern"] = None
    return ctx


def normalize_message_metadata(metadata):
    """Ensure legacy message metadata preserves display fields safely."""
    meta = _as_dict(metadata)
    if "presentation" in meta and not isinstance(meta["presentation"], dict):
        meta["presentation"] = {}
    return meta


def normalize_job_record(kind, payload, result=None):
    """Normalize historical teaching_jobs payloads/results for inspection APIs."""
    norm_payload = _as_dict(payload)
    norm_result = _as_dict(result)
    if kind == "agent.chat" and "executionMode" not in norm_payload:
        norm_payload["executionMode"] = norm_result.get("executionMode") or "ask"
    return norm_payload, norm_result


def normalize_debate_attempt(spec, turns, pending=None):
    """Normalize debate-v1 / debate-v2 attempt structures from historical rows."""
    norm_spec = _as_dict(spec)
    norm_spec.setdefault("schema", "debate-v1")
    norm_spec.setdefault("rounds", _as_list(norm_spec.get("rounds")))
    if norm_spec.get("schema") == "debate-v1" and not isinstance(norm_spec.get("rules"), dict):
        norm_spec["rules"] = {"maxExchanges": max(len(norm_spec["rounds"]), 1)}
    return {
        "spec": norm_spec,
        "turns": _as_list(turns),
        "pending": _as_dict(pending) if pending else None,
    }


def normalize_rainier_session(record):
    """Normalize historical rainier_sessions rows for safe inspection."""
    row = _as_dict(record)
    row["closed"] = bool(row.get("closed", False))
    row["host"] = str(row.get("host") or "")
    row["external_code"] = str(row.get("external_code") or "")
    return row
