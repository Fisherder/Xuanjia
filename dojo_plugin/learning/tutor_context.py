import re

from .evidence import redact_text


RESTRICTED_TUTOR_REQUEST = re.compile(r"(?!)")
SAFE_OBSERVATIONS = {
    "attempt.reflection.saved": ("PLATFORM", "已保存学习反思"),
    "attempt.submitted": ("PLATFORM", "已提交本次学习尝试"),
    "assessment.created": ("ASSESSMENT", "已有形成性评估"),
    "simulation.objective.evaluated": ("ORACLE", "已记录互动学习目标的核验"),
}


def tutor_progress_count(events, verified):
    """Count authenticated progress receipts for the HTTP status only."""
    if not verified:
        return 0
    sources = {kind: source for kind, (source, _) in SAFE_OBSERVATIONS.items()}
    sources["simulation.action.completed"] = "SIMULATION"
    return sum(
        event.trust_level >= 2 and sources.get(event.event_type) == event.source
        for event in events if event.event_type in sources
    )


def tutor_offline_hint(question, observations):
    if re.search(r"\b(?:trustworth(?:y|iness)|reliab(?:le|ility)|credib(?:le|ility))\b", question, re.I):
        return (
            "What makes a record trustworthy? Check who created it and when, then look for a second "
            "independent source that confirms the same fact. Which check can you do first?"
        )
    observed = f"当前记录显示：{observations[0]}。 " if observations else ""
    return (
        f"{observed}先用一句话写出本题要验证的学习目标，再区分你已观察到的事实和自己的推测。"
        "试着指出还缺哪一条证据，并对照题目中的公开提示。需要确认具体解法时，可以向任课教师提问。"
    )


def tutor_observations(events, verified):
    if not verified:
        return []
    observations = []
    for event in reversed(events):
        expected = SAFE_OBSERVATIONS.get(event.event_type)
        if expected and event.source == expected[0] and event.trust_level >= 2 and expected[1] not in observations:
            observations.append(expected[1])
    return observations


def tutor_model_input(question, lesson, observations):
    def excerpts(value):
        return [
            redact_text(item, limit=300) for item in value[:12]
            if isinstance(item, str) and not RESTRICTED_TUTOR_REQUEST.search(item)
        ] if isinstance(value, list) else []

    return {
        "question": question,
        "course": redact_text(lesson.get("course") or "", limit=200),
        "unit": redact_text(lesson.get("unit") or "", limit=200),
        "exercise": redact_text(lesson.get("exercise") or "", limit=200),
        "objectives": excerpts(lesson.get("objectives")),
        "publicHints": excerpts(lesson.get("publicHints")),
        "verifiedObservations": observations,
    }
