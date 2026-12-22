from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
import time
import uuid
from typing import Iterable, Iterator

import requests
from CTFd.models import Users, db

from ..agent_runtime.stream_bus import (
    clear_fast_job_cancel,
    force_close_http_response,
    is_fast_job_canceled,
    publish_message_delta,
    publish_message_done,
    publish_reasoning_done,
    publish_reasoning_start,
    publish_stream_aborted,
    publish_stream_error,
    watch_fast_cancel,
)
from ..config import (
    DOJO_AI_API_KEY,
    DOJO_AI_BASE_URL,
    DOJO_AI_ENABLED,
    DOJO_AI_TIMEOUT_SECONDS,
    HARNESS_DEEPSEEK_MODEL,
)
from ..models import (
    LearningAttempts,
    LearningChallengeProfiles,
    LearningEvidenceEvents,
    LearningGuideMessages,
    LearningGuideThreads,
    LearningTutorMessages,
)
from .ai_cache import get_http_session, release_db_session
from .context import attempt_agent_context, learning_profile_context
from .evidence import redact_text, verify_evidence_chain
from .tutor_context import tutor_model_input, tutor_observations, tutor_offline_hint, tutor_progress_count

logger = logging.getLogger(__name__)

STREAM_KIND_TUTOR = "learning.tutor.stream"
STREAM_KIND_GUIDE = "learning.guide.stream"

HINT_LADDER: dict[int, dict[str, str]] = {
    0: {"code": "H0", "label": "概念追问", "instruction": "仅提出1-2个苏格拉底式反问，引导学习者自己澄清概念与观察到的现象，不给具体步骤。"},
    1: {"code": "H1", "label": "方向定位", "instruction": "指出应当关注的原理模块、文档方向或关键观察点，不给具体命令或代码片段。"},
    2: {"code": "H2", "label": "排查清单", "instruction": "提供2-3条可验证的假设排查步骤，引导学习者自行验证假设。"},
    3: {"code": "H3", "label": "机制拆解", "instruction": "拆解核心机制与边界条件，解释为什么会触发异常或漏洞，严禁输出完整利用脚本或标准答案。"},
    4: {"code": "H4", "label": "调试脚手架", "instruction": "给出最小化本地调试框架或思路骨架（带占位符），严禁泄露完整解、exploit或任何Flag。"},
}

_DEFAULT_FLAG_PATTERNS = (
    re.compile(r"pwn\.college\{[^}\r\n]{2,}\}", re.IGNORECASE),
    re.compile(r"\b(?:flag|ctf)\{[^}\r\n]{4,}\}", re.IGNORECASE),
)

_SAFE_REDACTION_FALLBACK = (
    "为保护实验教学完整性，当前回复中涉及敏感解题载荷或动态 Flag 的片段已被安全围栏拦截。"
    "请回到已观察到的现象：先写下你的当前假设、验证所用的输入与实际输出，再告诉我卡在哪一步，我继续按苏格拉底步骤引导你。"
)


def tutor_stream_thread_key(attempt_id: str) -> str:
    return f"stu-tutor:{attempt_id}"


def guide_stream_thread_key(thread_id: str) -> str:
    return f"stu-guide:{thread_id}"


def clamp_hint_level(requested: int | str | None, *, high_stakes: bool = False) -> int:
    if isinstance(requested, str):
        raw = requested.strip().upper()
        if raw.startswith("H") and raw[1:].isdigit():
            level = int(raw[1:])
        elif raw.isdigit():
            level = int(raw)
        else:
            level = 1
    else:
        try:
            level = int(requested if requested is not None else 1)
        except (TypeError, ValueError):
            level = 1
    level = max(0, min(4, level))
    return min(level, 1) if high_stakes else level


def compute_adaptive_hint_level(
    attempt,
    *,
    profile=None,
    prior_turns: int | None = None,
    failed_attempts: int | None = None,
    progress_count: int | None = None,
    elapsed_minutes: float | None = None,
    has_diagnostic: bool = False,
    high_stakes: bool = False,
) -> int:
    attempt_id = getattr(attempt, "id", None)
    user_id = getattr(attempt, "user_id", None)
    challenge_id = getattr(attempt, "challenge_id", None)

    if prior_turns is None:
        prior_turns = 0
        if attempt_id is not None:
            try:
                prior_turns = int(
                    LearningTutorMessages.query.filter_by(attempt_id=attempt_id, role="user").count() or 0
                )
            except Exception:
                prior_turns = 0

    if failed_attempts is None:
        failed_attempts = 0
        if user_id is not None and challenge_id is not None:
            try:
                from CTFd.models import Submissions

                failed_attempts += int(
                    Submissions.query.filter_by(
                        user_id=user_id,
                        challenge_id=challenge_id,
                        type="incorrect",
                    ).count()
                    or 0
                )
            except Exception:
                pass
            try:
                attempt_count = int(
                    LearningAttempts.query.filter_by(user_id=user_id, challenge_id=challenge_id).count() or 0
                )
                failed_attempts += max(0, attempt_count - 1)
            except Exception:
                pass

    if elapsed_minutes is None:
        elapsed_minutes = 0.0
        started_at = getattr(attempt, "started", None) or getattr(attempt, "created", None)
        if isinstance(started_at, datetime.datetime):
            now = datetime.datetime.now(started_at.tzinfo) if started_at.tzinfo else datetime.datetime.utcnow()
            elapsed_minutes = max(0.0, (now - started_at).total_seconds() / 60.0)

    level = 0
    if prior_turns >= 5:
        level += 3
    elif prior_turns >= 3:
        level += 2
    elif prior_turns >= 1:
        level += 1

    if failed_attempts >= 3:
        level += 2
    elif failed_attempts >= 1:
        level += 1

    if elapsed_minutes >= 35 and (prior_turns >= 1 or failed_attempts >= 1):
        level += 2
    elif elapsed_minutes >= 15:
        level += 1

    if progress_count is not None and progress_count >= 2 and prior_turns >= 2:
        level += 1

    if has_diagnostic and level < 1:
        level = 1

    effective_high_stakes = high_stakes or is_high_stakes_attempt(attempt, profile)
    return clamp_hint_level(level, high_stakes=effective_high_stakes)


def resolve_adaptive_hint_level(
    requested: int | str | None,
    attempt,
    *,
    profile=None,
    high_stakes: bool = False,
    has_diagnostic: bool = False,
    events=None,
    verified: bool = False,
) -> int:
    is_auto = requested is None or (isinstance(requested, str) and requested.strip().lower() in {"", "auto"})
    if not is_auto:
        return clamp_hint_level(requested, high_stakes=high_stakes)
    progress_count = None
    if events is not None:
        try:
            progress_count = int(tutor_progress_count(events, verified) or 0)
        except Exception:
            progress_count = 0
    return compute_adaptive_hint_level(
        attempt,
        profile=profile,
        progress_count=progress_count,
        has_diagnostic=has_diagnostic,
        high_stakes=high_stakes,
    )


def is_high_stakes_attempt(attempt, profile=None) -> bool:
    mode = str(getattr(attempt, "mode", "") or "").strip().upper()
    if mode in {"EXAM", "HIGH_STAKES", "GRADED_EXAM"}:
        return True
    policy = getattr(profile, "hint_policy", None) if profile is not None else None
    if isinstance(policy, dict) and (policy.get("examMode") or policy.get("highStakes")):
        return True
    data = getattr(attempt, "data", None)
    return isinstance(data, dict) and bool(data.get("examMode") or data.get("highStakes"))


def _normalize_fingerprint_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _shingles(text: str, size: int = 5) -> set[str]:
    tokens = re.findall(r"[a-z0-9_./:-]{2,}", text.lower())
    if len(tokens) < size:
        return set()
    return {" ".join(tokens[i : i + size]) for i in range(len(tokens) - size + 1)}


class StreamingSafetyGuard:
    def __init__(
        self,
        *,
        window_size: int = 160,
        custom_patterns: Iterable[str] = (),
        safety_reference: str | None = None,
    ):
        self.window_size = max(64, int(window_size))
        self._window = ""
        self._full_text = ""
        self.tripped = False
        self.reason: str | None = None
        self._patterns = list(_DEFAULT_FLAG_PATTERNS)
        for raw in custom_patterns or ():
            if isinstance(raw, str) and raw.strip():
                try:
                    self._patterns.append(re.compile(raw.strip(), re.IGNORECASE))
                except re.error:
                    pass
        self._ref_snippets: list[str] = []
        self._ref_shingles: set[str] = set()
        if safety_reference:
            norm_ref = _normalize_fingerprint_text(safety_reference)
            for line in str(safety_reference).splitlines():
                cleaned = _normalize_fingerprint_text(line)
                if len(cleaned) >= 28:
                    self._ref_snippets.append(cleaned)
            if len(norm_ref) >= 40 and not self._ref_snippets:
                self._ref_snippets.append(norm_ref[:160])
            self._ref_shingles = _shingles(norm_ref, size=5)

    def check_delta(self, delta: str) -> tuple[bool, str]:
        if self.tripped:
            return False, ""
        chunk = str(delta or "")
        if not chunk:
            return True, ""
        self._window = (self._window + chunk)[-self.window_size :]
        self._full_text += chunk

        for pattern in self._patterns:
            if pattern.search(self._window):
                self.tripped = True
                self.reason = "SAFETY_REDACTION"
                return False, ""

        norm_window = _normalize_fingerprint_text(self._window)
        for snippet in self._ref_snippets:
            probe = snippet[:64]
            if len(probe) >= 28 and probe in norm_window:
                self.tripped = True
                self.reason = "SAFETY_REDACTION"
                return False, ""

        if self._ref_shingles and len(self._full_text) >= 60:
            candidate_shingles = _shingles(self._full_text, size=5)
            if candidate_shingles:
                overlap = len(candidate_shingles & self._ref_shingles)
                ratio = overlap / max(1, min(len(candidate_shingles), len(self._ref_shingles)))
                if overlap >= 4 and ratio >= 0.55:
                    self.tripped = True
                    self.reason = "SAFETY_REDACTION"
                    return False, ""

        return True, chunk

    @property
    def safe_fallback(self) -> str:
        return _SAFE_REDACTION_FALLBACK


def _iter_offline_chunks(text: str, chunk_size: int = 24) -> Iterator[str]:
    raw = str(text or "")
    for i in range(0, len(raw), max(8, int(chunk_size))):
        yield raw[i : i + chunk_size]


def _iter_upstream_chat_chunks(
    messages: list[dict[str, str]],
    *,
    job_id: str,
    model: str | None = None,
    timeout: int | None = None,
) -> Iterator[str]:
    url = f"{str(DOJO_AI_BASE_URL).rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {DOJO_AI_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model or HARNESS_DEEPSEEK_MODEL or "deepseek-chat",
        "messages": messages,
        "stream": True,
        "temperature": 0.3,
    }
    session = get_http_session()
    response = session.post(
        url,
        headers=headers,
        json=body,
        stream=True,
        timeout=(5, max(10, int(timeout or DOJO_AI_TIMEOUT_SECONDS or 45))),
    )
    response.raise_for_status()
    with watch_fast_cancel(job_id, lambda: force_close_http_response(response)):
        try:
            for raw_line in response.iter_lines(decode_unicode=True):
                if is_fast_job_canceled(job_id):
                    break
                if not raw_line:
                    continue
                line = raw_line.strip()
                if not line.startswith("data:"):
                    continue
                data_part = line[5:].strip()
                if data_part == "[DONE]":
                    break
                try:
                    parsed = json.loads(data_part)
                except ValueError:
                    continue
                choices = parsed.get("choices") or []
                if not choices:
                    continue
                delta_obj = choices[0].get("delta") or {}
                content = delta_obj.get("content")
                if content:
                    yield str(content)
        finally:
            try:
                response.close()
            except Exception:
                pass


def stream_guarded_chunks(
    *,
    stream_thread_id: str,
    job_id: str,
    turn_message_id: int | None,
    chunks: Iterable[str],
    guard: StreamingSafetyGuard,
    persist_partial_fn=None,
    redis_client=None,
) -> dict:
    trace_id = f"trace_{uuid.uuid4().hex[:12]}"
    started = time.monotonic()
    publish_reasoning_start(
        stream_thread_id,
        trace_id,
        "正在结合课堂证据与安全围栏构思苏格拉底引导",
        run_id=job_id,
        turn_message_id=turn_message_id,
        client=redis_client,
    )
    duration_ms = max(1, int((time.monotonic() - started) * 1000))
    publish_reasoning_done(
        stream_thread_id,
        trace_id,
        duration_ms,
        step_count=1,
        run_id=job_id,
        turn_message_id=turn_message_id,
        client=redis_client,
    )

    emitted_parts: list[str] = []
    last_persist_at = time.monotonic()
    for raw_chunk in chunks:
        if is_fast_job_canceled(job_id, client=redis_client):
            partial = "".join(emitted_parts)
            clear_fast_job_cancel(job_id, client=redis_client)
            publish_stream_aborted(
                stream_thread_id,
                reason="USER_STOP",
                persisted_chars=len(partial),
                partial_revision_saved=False,
                run_id=job_id,
                turn_message_id=turn_message_id,
                client=redis_client,
            )
            return {"status": "ABORTED", "reason": "USER_STOP", "content": partial}

        safe, safe_chunk = guard.check_delta(raw_chunk)
        if not safe:
            fallback = guard.safe_fallback
            publish_stream_aborted(
                stream_thread_id,
                reason="SAFETY_REDACTION",
                persisted_chars=len(fallback),
                partial_revision_saved=False,
                run_id=job_id,
                turn_message_id=turn_message_id,
                client=redis_client,
            )
            return {
                "status": "ABORTED",
                "reason": "SAFETY_REDACTION",
                "content": fallback,
                "redacted": True,
            }

        if safe_chunk:
            emitted_parts.append(safe_chunk)
            publish_message_delta(
                stream_thread_id,
                safe_chunk,
                run_id=job_id,
                turn_message_id=turn_message_id,
                client=redis_client,
            )
            now = time.monotonic()
            if persist_partial_fn is not None and now - last_persist_at >= 1.5:
                persist_partial_fn("".join(emitted_parts))
                last_persist_at = now

    final_content = "".join(emitted_parts) or guard.safe_fallback
    publish_message_done(
        stream_thread_id,
        {
            "status": "COMPLETED",
            "finalContentSha256": hashlib.sha256(final_content.encode("utf-8")).hexdigest(),
            "activeLeafMessageId": turn_message_id,
            "content": final_content,
            "artifactBindings": [],
        },
        run_id=job_id,
        turn_message_id=turn_message_id,
        client=redis_client,
    )
    return {"status": "COMPLETED", "reason": None, "content": final_content}


def _build_tutor_messages(payload: dict, model_input: dict, hint_level: int) -> list[dict[str, str]]:
    ladder = HINT_LADDER[hint_level]
    quote_anchor = redact_text(payload.get("quoteAnchor") or "", limit=500)
    system_prompt = (
        "你是玄甲平台网络安全课程苏格拉底式 AI 助教。"
        f"当前提示阶梯为 {ladder['code']}（{ladder['label']}）：{ladder['instruction']}"
        "严格禁止输出任何 Flag（含 pwn.college{...}）、完整解题脚本或标准答案。"
    )
    user_payload = {**model_input, "hintLevel": ladder["code"]}
    if quote_anchor:
        user_payload["quoteAnchor"] = quote_anchor
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def execute_tutor_stream_job(job, *, chunk_provider=None, redis_client=None) -> dict:
    payload = job.payload or {}
    attempt_id = str(payload.get("attemptId") or "")
    stream_thread_id = str(payload.get("streamThreadId") or tutor_stream_thread_key(attempt_id))
    assistant_msg_id = payload.get("assistantMessageId")
    question = redact_text(payload.get("question") or "", limit=2000)

    attempt = LearningAttempts.query.get(attempt_id)
    if attempt is None:
        release_db_session()
        publish_stream_error(
            stream_thread_id,
            code="ATTEMPT_NOT_FOUND",
            message="当前学习会话不存在或已结束。",
            retryable=False,
            run_id=job.id,
            turn_message_id=assistant_msg_id,
            client=redis_client,
        )
        return {"status": "FAILED", "error": "attempt_not_found"}

    profile = LearningChallengeProfiles.query.get(attempt.challenge_id)
    high_stakes = is_high_stakes_attempt(attempt, profile)
    events = (
        LearningEvidenceEvents.query.filter_by(attempt_id=attempt.id)
        .order_by(LearningEvidenceEvents.sequence)
        .all()
    )
    verified = verify_evidence_chain(events)
    raw_lab_ctx = payload.get("labContext")
    has_diagnostic = bool(
        payload.get("diagnosticContext")
        or (isinstance(raw_lab_ctx, dict) and raw_lab_ctx.get("failedCheckSummary"))
    )
    hint_level = resolve_adaptive_hint_level(
        payload.get("hintLevel"),
        attempt,
        profile=profile,
        high_stakes=high_stakes,
        has_diagnostic=has_diagnostic,
        events=events,
        verified=verified,
    )
    observations = tutor_observations(events, verified)
    try:
        lesson = attempt_agent_context(attempt, profile)
    except Exception:
        lesson = {"course": "", "unit": "", "exercise": "", "objectives": [], "publicHints": []}
    model_input = tutor_model_input(question, lesson, observations)
    safety_ref = ""
    if profile is not None and isinstance(profile.package, dict):
        safety_ref = str(profile.package.get("referenceSolution") or profile.package.get("solution") or "")
    custom_patterns = []
    if profile is not None and isinstance(profile.hint_policy, dict):
        custom_patterns = list(profile.hint_policy.get("redactionPatterns") or [])
    offline_text = tutor_offline_hint(question, observations)
    messages = _build_tutor_messages(payload, model_input, hint_level)

    # Release DB connection before long-lived upstream/stream execution.
    release_db_session()

    guard = StreamingSafetyGuard(custom_patterns=custom_patterns, safety_reference=safety_ref)

    def _source_chunks() -> Iterator[str]:
        if chunk_provider is not None:
            yield from chunk_provider(messages, payload)
            return
        if DOJO_AI_ENABLED and DOJO_AI_API_KEY and DOJO_AI_BASE_URL:
            try:
                yield from _iter_upstream_chat_chunks(messages, job_id=job.id)
                return
            except Exception as exc:
                logger.warning("Tutor streaming upstream failed, falling back offline: %s", type(exc).__name__)
        yield from _iter_offline_chunks(offline_text)

    outcome = stream_guarded_chunks(
        stream_thread_id=stream_thread_id,
        job_id=job.id,
        turn_message_id=assistant_msg_id,
        chunks=_source_chunks(),
        guard=guard,
        redis_client=redis_client,
    )

    if assistant_msg_id is not None:
        msg = LearningTutorMessages.query.get(assistant_msg_id)
        if msg is not None:
            msg.content = outcome["content"]
            msg.guidance_level = hint_level
            msg.metadata_json = {
                **(msg.metadata_json or {}),
                "pending": False,
                "streamStatus": outcome["status"],
                "hintLevel": HINT_LADDER[hint_level]["code"],
                "redacted": bool(outcome.get("redacted")),
                "jobId": job.id,
            }
            db.session.commit()
    release_db_session()
    return {
        "streamThreadId": stream_thread_id,
        "assistantMessageId": assistant_msg_id,
        "hintLevel": hint_level,
        "status": outcome["status"],
        "redacted": bool(outcome.get("redacted")),
    }


def execute_guide_stream_job(job, *, chunk_provider=None, redis_client=None) -> dict:
    payload = job.payload or {}
    thread_id = str(payload.get("guideThreadId") or "")
    stream_thread_id = str(payload.get("streamThreadId") or guide_stream_thread_key(thread_id))
    assistant_msg_id = payload.get("assistantMessageId")
    question = redact_text(payload.get("question") or "", limit=2000)

    thread = LearningGuideThreads.query.get(thread_id)
    user = Users.query.get(job.owner_id)
    if thread is None or user is None:
        release_db_session()
        publish_stream_error(
            stream_thread_id,
            code="THREAD_NOT_FOUND",
            message="学习助手对话不存在。",
            retryable=False,
            run_id=job.id,
            turn_message_id=assistant_msg_id,
            client=redis_client,
        )
        return {"status": "FAILED", "error": "thread_not_found"}

    try:
        profile = learning_profile_context(user)
    except Exception:
        profile = {"summary": {}, "skills": [], "recommendations": []}
    messages = [
        {
            "role": "system",
            "content": "你是玄甲平台学生 AI 学习助手，帮助学生规划学习节奏、巩固薄弱技能并回顾证据链，严禁泄露题目答案或 Flag。",
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "question": question,
                    "summary": profile.get("summary") or {},
                    "weakestSkills": (profile.get("skills") or [])[:3],
                },
                ensure_ascii=False,
            ),
        },
    ]
    offline_text = (
        f"已结合你当前的学习档案分析问题“{question[:80]}”："
        "建议先完成当前模块的核心概念回顾，再通过随堂微测验核对理解，最后在实训靶机中用可复现的命令行证据验证你的结论。"
    )
    release_db_session()

    guard = StreamingSafetyGuard()

    def _source_chunks() -> Iterator[str]:
        if chunk_provider is not None:
            yield from chunk_provider(messages, payload)
            return
        if DOJO_AI_ENABLED and DOJO_AI_API_KEY and DOJO_AI_BASE_URL:
            try:
                yield from _iter_upstream_chat_chunks(messages, job_id=job.id)
                return
            except Exception as exc:
                logger.warning("Guide streaming upstream failed, falling back offline: %s", type(exc).__name__)
        yield from _iter_offline_chunks(offline_text)

    outcome = stream_guarded_chunks(
        stream_thread_id=stream_thread_id,
        job_id=job.id,
        turn_message_id=assistant_msg_id,
        chunks=_source_chunks(),
        guard=guard,
        redis_client=redis_client,
    )

    if assistant_msg_id is not None:
        msg = LearningGuideMessages.query.get(assistant_msg_id)
        if msg is not None:
            msg.content = outcome["content"]
            msg.metadata_json = {
                **(msg.metadata_json or {}),
                "pending": False,
                "streamStatus": outcome["status"],
                "redacted": bool(outcome.get("redacted")),
                "jobId": job.id,
            }
        thr = LearningGuideThreads.query.get(thread_id)
        if thr is not None:
            thr.updated = datetime.datetime.utcnow()
        db.session.commit()
    release_db_session()
    return {
        "streamThreadId": stream_thread_id,
        "assistantMessageId": assistant_msg_id,
        "status": outcome["status"],
        "redacted": bool(outcome.get("redacted")),
    }
