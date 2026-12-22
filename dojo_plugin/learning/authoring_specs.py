"""Authoring constants, candidate search, and shared state helpers."""

import ast
import copy
import datetime
import hashlib
import json
import logging
import math
import os
import pathlib
import re
import shutil
import sys
from sqlalchemy import or_
from sqlalchemy.exc import OperationalError
from CTFd.models import Challenges, Flags, db
from ..config import (
    DOJO_AI_AUTHORING_BUILD_MODEL,
    DOJO_AI_AUTHORING_PLAN_MODEL,
    DOJO_AI_AUTHORING_VALIDATE_MODEL,
    DOJOS_DIR,
)
from ..models import (
    DojoChallenges,
    LearningAttempts,
    LearningAuthoringJobs,
    LearningAuditEvents,
    LearningChallengeProfiles,
    LearningDrafts,
    LearningRecommendations,
    LearningSolutionRuns,
)
from .challenge_corpus import search_corpus
from .intelligence import model_json as _model_json
from ..runtime_profiles import authoring_runtime_constraints, runtime_profile, normalize_runtime_environment, valid_windows_course_paths
from .runtime_package import install_runtime_package
from .legacy_runtime import linked_runtime_challenge, reject_runtime_authoring, runtime_spec
from .simulation import (
    DOMAIN_SCENARIO_PRESETS,
    SimulationError,
    challenge_scenario,
    default_domain_scenario,
    default_security_scenario,
    default_wireless_scenario,
    normalize_exercise_mode,
    prepare_scenario,
    scenario_diagnostics,
    scenario_digest,
    verify_scenario_reachability,
)
from .standards import DEFAULT_HINT_POLICY, DEFAULT_RUBRIC
from ..authoring_standards.runtime import draft_checks, lock_coding_publication
from ..authoring_standards import bind_constraints, model_guidance, provenance, validate_spec


ID_PATTERN = re.compile(r"^[a-z0-9-]{1,32}$")


IMAGE_PATTERN = re.compile(r"^[^\s]{1,256}$")


SAFE_FILE_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-/]{0,180}$")


ORACLE_FIELD_PATTERN = re.compile(
    r"^[A-Za-z][A-Za-z0-9_-]{0,63}(?:\.[A-Za-z][A-Za-z0-9_-]{0,63}){0,7}$"
)


ORACLE_JSON_SELECTOR_PATTERN = re.compile(
    r"^\$(?:(?:\.[A-Za-z][A-Za-z0-9_-]{0,63})|(?:\[(?:0|[1-9][0-9]{0,2})\])){1,8}$"
)


ORACLE_OPERATORS = {"contains", "equals", "exists", "not_equals", "one_of"}


ORACLE_LIVE_CAPTURES = {"body_sha256", "json_field", "status"}


ORACLE_SERVICE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


PUBLIC_SQL_PAYLOAD_PATTERN = re.compile(
    r"(?i)(?:'|%27)\s*(?:or|and)\s*(?:"
    r"'[^'\r\n]{0,32}'\s*=\s*'[A-Za-z0-9_.-]{1,32}'?|"
    r"\d+\s*=\s*\d+)"
    r"(?:\s*(?:--|#|%23)[^\r\n`]*)?"
)


ORACLE_HEADER_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")


ORACLE_HTTP_PATH_PATTERN = re.compile(r"^/(?!/)[^\x00-\x20\x7f]{0,511}$")


ORACLE_FORBIDDEN_HEADERS = {
    "authorization",
    "connection",
    "content-length",
    "cookie",
    "host",
    "proxy-authorization",
    "transfer-encoding",
}


RUNTIME_INTERPRETERS = {"bash", "node", "python3", "powershell", "cmd"}


HTTP_SERVER_PUBLIC_ATTRIBUTES = {
    "BaseHTTPRequestHandler",
    "CGIHTTPRequestHandler",
    "HTTPServer",
    "SimpleHTTPRequestHandler",
    "ThreadingHTTPServer",
}


RESERVED_STARTER_PATHS = {
    ".init",
    "check",
    "check-server.py",
    "runtime-launcher.py",
    "runtime-public.json",
    "runtime-services.json",
}


logger = logging.getLogger(__name__)


class DraftPublishBusy(ValueError):
    """Raised when another request already holds a draft's publish lock."""


PUBLIC_CONSTRAINT_KEYS = {
    "workspaceLayout",
    "authoringStandards",
    "questionType",
    "coding_workspace",
    "codingGrading",
    "allowPrivileged",
    "batchContract",
    "batchCount",
    "batchDifficulties",
    "batchIndex",
    "batchTopic",
    "difficultyByItem",
    "category",
    "description",
    "difficulty",
    "id",
    "image",
    "runtimeEnvironment",
    "interfaces",
    "independentChallenge",
    "exerciseMode",
    "objectives",
    "privileged",
    "tags",
    "title",
}


PLAN_FIELDS = {
    "workspaceLayout",
    "coding_workspace",
    "codingGrading",
    "id",
    "name",
    "description",
    "category",
    "difficulty",
    "objectives",
    "tags",
    "image",
    "privileged",
    "allowPrivileged",
    "interfaces",
}


BUILD_FIELDS = PLAN_FIELDS | {"starterFiles"}


PROTECTED_SPEC_FIELDS = {
    "runtimeEnvironment",
    "allowPrivileged",
    "hintPolicy",
    "mode",
    "privileged",
    "rubric",
    "sourceChallengeId",
    "sourceReferenceId",
    "verificationAnswer",
    "exerciseMode",
    "simulation",
}


AUTHORING_STRATEGIES = {"L1", "L2", "L3"}


AUTHORING_STRATEGY_MODES = {
    "L1": "USE_EXISTING",
    "L2": "ADAPT_EXISTING",
    "L3": "GENERATE_CUSTOM",
}


AUTHORING_STRATEGY_PUBLIC_LABELS = {
    "L1": "复用现有题目",
    "L2": "改编现有题目",
    "L3": "新建题目",
}


REUSE_MIN_RELEVANCE_SCORE = 6


SOURCE_RUNTIME_ENTRY_LIMIT = 32


SOURCE_RUNTIME_FILE_BYTES = 256000


BATCH_TOPIC_REUSE_MARKERS = {
    "输入验证": (
        "输入验证",
        "输入校验",
        "参数验证",
        "参数校验",
        "input validation",
        "injection",
        "注入",
    ),
    "会话权限": (
        "会话",
        "session",
        "认证",
        "授权",
        "越权",
        "access control",
        "authentication",
        "authorization",
    ),
    "日志取证": (
        "日志",
        "取证",
        "log analysis",
        "forensic",
        "pcap",
    ),
    "配置错误": (
        "配置错误",
        "错误配置",
        "配置缺陷",
        "配置泄露",
        "misconfiguration",
    ),
    "安全编码": (
        "安全编码",
        "代码审计",
        "源码审计",
        "代码修复",
        "secure coding",
        "command injection",
        "参数化",
    ),
}


AUTONOMOUS_VALIDATION_MAX_ROUNDS = max(
    1,
    min(
        8,
        int(os.getenv("DOJO_AI_AUTHORING_VALIDATION_MAX_ROUNDS") or "5"),
    ),
)


def _runtime_is_windows(value):
    return runtime_profile(value).is_windows


def _runtime_check_command(value):
    return runtime_profile(value).check_command


def _runtime_workspace_note(value):
    profile = runtime_profile(value)
    if not profile.is_windows:
        return "工作目录由平台固定为 /challenge，运行身份为非特权 hacker。"
    return (
        f"程序在原生 {profile.label} 中运行，题目目录为 {profile.directory}，"
        f"可变数据目录为 {profile.writable_directory}。"
    )


def model_json(system, payload, **kwargs):
    context = payload if isinstance(payload, dict) else {}
    environment = context.get("runtimeEnvironment")
    for key in ("constraints", "frozenPublicSpec", "plannedSpec", "currentSpec", "spec", "baselineSpec", "draftSpec", "deterministicBaseline", "publicSpec", "teachingSpec"):
        item = context.get(key)
        if isinstance(item, dict) and item.get("runtimeEnvironment"):
            environment = item["runtimeEnvironment"]
            break
    profile = runtime_profile(environment)
    system += (
        "\n运行平台的已实现契约（生成、审查和修复阶段均适用）："
        f"mode=GENERATE_CUSTOM 的题包由平台自动提供 {profile.check_command} 检查入口，也提供 /challenge/check。"
        "FLAG_GATE_V1 使用无答案参数的检查入口，平台根据 oracleContract 读取声明服务的实时状态并签发动态 Flag。"
        "新建自定义题的这些入口不属于 starterFiles；不得生成 check、check.cmd 或占位提示脚本替代平台检查器。"
        "不能因 starterFiles 未列出平台检查器而判定检查入口缺失。"
        "复用或改编已有题时保留其原生检查器与完成协议，不强加自定义题的检查入口。"
        "runtimeContract 声明的服务由平台启动，入口可以是只读 starterFile；平台核对源文件完整性和原始服务进程身份。"
        "只读起始文件可执行、可被解释器读取；不能仅因服务源码可见或只读就认定服务不可启动或源码可被修改。"
        "服务的可变状态必须写入运行环境的可写目录，不能写入只读题目目录。"
    )
    if profile.is_windows:
        interpreters = "、".join(profile.interpreters)
        if profile.command_bridge:
            service_contract = (
                f"runtimeContract.services.interpreter 只能为 {interpreters}，"
                "entrypoint 仍使用 starterFiles 的相对路径；平台在 Windows 中自动启动服务。"
            )
            bridge = f"需要从 Terminal 执行 Windows 命令时使用 {profile.command_bridge} '<命令>'。"
        else:
            service_contract = (
                "本客户机系统没有 PowerShell 服务代理，平台不能代为启动 Windows 服务；"
                "题目应通过桌面在客户机内自行完成，私有检查器只能观察客户机内已有的进程与文件。"
            )
            bridge = "本客户机系统没有宿主机命令桥，Terminal 不能远程执行 Windows 命令。"
        system += (
            f"\n本题明确选择 runtimeEnvironment={profile.id}（{profile.label}），必须保留该字段和平台指定镜像。"
            "这是原生 Windows 桌面题：前文 Linux 解释器和路径的默认约束在此替换为 "
            f"{interpreters}、{profile.directory}（题目文件）和 {profile.writable_directory}（可变数据）。"
            "已有 Windows 题的原生文件和判题规则仍须保持。对于新建题，"
            + service_contract
            + f"可用原生 {profile.c_compiler}。{profile.description}"
            "HTTP 服务使用绑定 127.0.0.1 的 .NET TcpListener，避免需要管理员 URLACL 的 HttpListener。"
            "Windows 不连接外网；不得生成 Linux/Python/Node 服务来代替 Windows 程序。"
            "oracleContract 仍采用 FLAG_GATE_V1 和只读 GET liveBindings；平台经串口"
            "读取 Windows 服务的真实响应并核对进程身份，签发动态 Flag 的程序在宿主侧。"
            f"学生在 Windows 运行 {profile.check_command} 获取 Flag；Terminal 中的 /challenge/check 也可用。"
            + bridge
            + "题面、私有解法、修复方案、文件和验证必须全部遵守上述 Windows 运行约定。"
        )
    return _model_json(system + model_guidance(payload), payload, **kwargs)


def _model_constraints(constraints):
    constraints = constraints if isinstance(constraints, dict) else {}
    visible = {
        key: copy.deepcopy(value)
        for key, value in constraints.items()
        if key in PUBLIC_CONSTRAINT_KEYS
    }
    grounding = constraints.get("sourceMaterialGrounding")
    if isinstance(grounding, dict):
        visible["sourceMaterialGrounding"] = copy.deepcopy(grounding)
    return visible


def _is_source_native_spec(spec):
    """Return whether publication snapshots an existing challenge runtime.

    L1/L2 authoring adapts the public teaching metadata, but the source
    challenge's files, startup hook and native checker remain authoritative.
    Custom FLAG_GATE_V1 scaffolding is only valid for L3 packages built by
    this service.
    """

    return bool(
        isinstance(spec, dict)
        and spec.get("mode") in {"USE_EXISTING", "ADAPT_EXISTING"}
        and (spec.get("sourceChallengeId") or spec.get("libraryNativePackage"))
    )


def _source_for_spec(spec):
    if spec.get("libraryNativePackage"):
        from ..library_packages import resolve_native_snapshot
        return resolve_native_snapshot(spec)
    if spec.get("sourceChallengeId"):
        return DojoChallenges.query.filter_by(challenge_id=spec["sourceChallengeId"]).first()
    return None


def _draft_hint_policy(spec, constraints):
    policy = copy.deepcopy(DEFAULT_HINT_POLICY)
    if not (constraints.get("librarySource") or spec.get("libraryNativePackage")):
        return policy
    saved = spec.get("hintPolicy")
    if not isinstance(saved, dict):
        return policy
    policy.update(copy.deepcopy(saved))
    extra = saved.get("forbiddenDisclosures")
    extra = [value for value in extra if isinstance(value, str)] if isinstance(extra, (list, tuple)) else []
    policy["forbiddenDisclosures"] = list(dict.fromkeys([*DEFAULT_HINT_POLICY["forbiddenDisclosures"], *extra]))
    policy["mode"] = DEFAULT_HINT_POLICY["mode"]
    policy["currentEpochOnly"] = True
    policy["version"] = DEFAULT_HINT_POLICY["version"]
    return policy


def _teacher_strategy_progress(level, decision, *, revised=False):
    """Return teacher-facing strategy progress without internal control codes."""

    approach = AUTHORING_STRATEGY_PUBLIC_LABELS.get(level, "自动生成题目")
    reason = str((decision or {}).get("reason") or "").strip()
    reason = re.sub(r"(?i)\bL[123]\b", approach, reason)
    for internal_mode, public_label in (
        ("USE_EXISTING", "复用现有题目"),
        ("ADAPT_EXISTING", "改编现有题目"),
        ("GENERATE_CUSTOM", "新建题目"),
    ):
        reason = reason.replace(internal_mode, public_label)
    candidate_count = max(0, int((decision or {}).get("candidateCount") or 0))
    external_count = max(
        0,
        int((decision or {}).get("externalEvidenceCount") or 0),
    )
    action = "修订后选择" if revised else "已自动选择"
    message = (
        f"已比较 {candidate_count} 个题库候选"
        f"（含 {external_count} 个外部分类素材），{action}：{approach}。"
    )
    if reason:
        message += reason
    return message, {
        "approach": approach,
        "candidateCount": candidate_count,
        "externalEvidenceCount": external_count,
        "reason": reason,
    }


def _source_runtime_context(spec, *, content_budget=24000):
    """Return a bounded, redacted view of the selected native package."""

    if not _is_source_native_spec(spec):
        return {}
    source = _source_for_spec(spec)
    if source is None or not source.importable or not source.path.is_dir():
        return {"available": False}
    # Local import keeps the authoring module's startup dependency surface
    # small while reusing the same redaction and file-budget rules as Tutor.
    from .context import scan_reference_tree

    tree = scan_reference_tree(source.path, content_budget=content_budget)
    tree["files"] = (tree.get("files") or [])[:120]
    return {
        "available": True,
        "referenceId": source.reference_id,
        "name": source.name,
        "description": str(source.description or "")[:12000],
        "image": source.image,
        "privileged": source.privileged,
        "allowPrivileged": source.allow_privileged,
        "interfaces": source.interfaces,
        "referenceFiles": tree,
    }


def _invents_source_report_protocol(value):
    """Detect an affirmative custom-report requirement in source metadata."""

    text = str(value or "")
    if re.search(r"(?i)REPORT_JSON_V1|dojo-learning-oracle", text):
        return True
    for match in re.finditer(r"(?i)solution\.json", text):
        before = text[max(0, match.start() - 100) : match.start()]
        after = text[match.end() : match.end() + 80]
        if re.search(
            (
                r"(?is)(?:do(?:es)?\s+not|must\s+not|without|never|"
                r"instead\s+of|rather\s+than|不使用|不需要|无需|不要|不得|"
                r"禁止|而不是).{0,60}$"
            ),
            before,
        ):
            continue
        context = before[-80:] + " solution.json " + after[:40]
        if re.search(
            (
                r"(?is)(?:must|required|require|write|save|create|store|submit|"
                r"provide|generate|必须|需要|写入|保存|创建|存储|提交|生成)"
                r".{0,80}solution\.json|solution\.json.{0,50}"
                r"(?:must|required|需要|必须|包含|提交)"
            ),
            context,
        ):
            return True
        if "/home/hacker/" in before[-40:]:
            return True
    return False


def _canonical_package_path(value):
    path = str(value or "").strip().replace("\\", "/")
    if path.startswith("/challenge/"):
        path = path.removeprefix("/challenge/")
    while path.startswith("./"):
        path = path[2:]
    if (
        not SAFE_FILE_PATTERN.fullmatch(path)
        or pathlib.PurePosixPath(path).is_absolute()
        or ".." in pathlib.PurePosixPath(path).parts
        or path in RESERVED_STARTER_PATHS
    ):
        return None
    return path


def _tokens(value):
    return set(re.findall(r"[a-z0-9_\-]+|[\u4e00-\u9fff]{1,4}", (value or "").lower()))


def _slug(value):
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    if not slug:
        slug = "ai-lab-" + hashlib.sha256((value or "lab").encode()).hexdigest()[:8]
    return slug[:32].rstrip("-")


def _infer_category(brief):
    lowered = brief.lower()
    categories = {
        "WEB": ("web", "http", "sql", "xss", "csrf", "浏览器", "网站", "注入"),
        "PWN": ("pwn", "binary", "overflow", "heap", "栈", "堆", "溢出"),
        "REV": ("reverse", "reversing", "反编译", "逆向", "汇编"),
        "CRYPTO": ("crypto", "cipher", "rsa", "aes", "密码", "加密"),
        "FORENSICS": ("forensic", "pcap", "memory", "日志", "取证", "流量"),
    }
    scores = {
        category: sum(1 for keyword in keywords if keyword in lowered)
        for category, keywords in categories.items()
    }
    category, score = max(scores.items(), key=lambda item: item[1])
    return category if score else "GENERAL"


def _infer_difficulty(brief, constraints):
    explicit = constraints.get("difficulty")
    batch_index = constraints.get("batchIndex")
    batch_topic = str(constraints.get("batchTopic") or "").strip()

    def level_value(value):
        normalized = str(value or "").strip().lower()
        aliases = (
            (1, ("基础", "简单", "入门", "beginner", "easy")),
            (2, ("中等", "中级", "intermediate", "medium")),
            (3, ("提高", "进阶", "advanced")),
            (4, ("困难", "高难度", "hard")),
            (5, ("专家", "expert")),
        )
        for difficulty, names in aliases:
            if normalized in names:
                return difficulty
        try:
            return max(1, min(5, int(normalized)))
        except (TypeError, ValueError):
            return None

    # The global agent may provide an explicit per-item plan. Prefer it over
    # any prose inference so ordered batches preserve the teacher's allocation.
    batch_difficulties = constraints.get("batchDifficulties")
    if not isinstance(batch_difficulties, list):
        batch_difficulties = constraints.get("difficultyByItem")
    if isinstance(batch_difficulties, list):
        try:
            selected = batch_difficulties[int(batch_index) - 1]
        except (IndexError, TypeError, ValueError):
            selected = None
        selected_value = level_value(selected)
        if selected_value is not None:
            return selected_value

    if explicit is not None:
        direct_value = level_value(explicit)
        if direct_value is not None:
            return direct_value

    allocation_text = f"{explicit or ''}\n{brief or ''}"
    if batch_topic:
        level_header = re.compile(
            r"(基础|简单|入门|中等|中级|提高|进阶|高级|高难度|困难|专家)"
            r"(?:难度)?题?\s*(?:为|包括|包含|[:：])"
        )
        headers = list(level_header.finditer(allocation_text))
        for index, header in enumerate(headers):
            next_header = (
                headers[index + 1].start()
                if index + 1 < len(headers)
                else len(allocation_text)
            )
            clause_end = next_header
            punctuation = re.search(
                r"[。；\n]", allocation_text[header.end() : next_header]
            )
            if punctuation:
                clause_end = header.end() + punctuation.start()
            if batch_topic in allocation_text[header.end() : clause_end]:
                selected_value = level_value(header.group(1))
                if selected_value is not None:
                    return selected_value
        topic_first = re.search(
            re.escape(batch_topic)
            + r"(?:题|挑战|实践题)?\s*(?:为|是|[:：])\s*"
            r"(基础|简单|入门|中等|中级|提高|进阶|高级|高难度|困难|专家)",
            allocation_text,
        )
        if topic_first:
            selected_value = level_value(topic_first.group(1))
            if selected_value is not None:
                return selected_value

    if batch_index is not None:
        count_words = {
            "一": 1,
            "二": 2,
            "三": 3,
            "四": 4,
            "五": 5,
        }
        ordered = []
        for match in re.finditer(
            r"([1-5一二三四五])\s*道?\s*"
            r"(基础|简单|入门|中等|中级|提高|进阶|高级|高难度|困难|专家)",
            allocation_text,
        ):
            count = count_words.get(
                match.group(1),
                int(match.group(1)) if match.group(1).isdigit() else 0,
            )
            value = level_value(match.group(2))
            if value is not None:
                ordered.extend([value] * count)
        try:
            return ordered[int(batch_index) - 1]
        except (IndexError, TypeError, ValueError):
            pass
    lowered = brief.lower()
    if any(word in lowered for word in ("advanced", "expert", "高阶", "困难")):
        return 4
    if any(word in lowered for word in ("beginner", "intro", "入门", "基础")):
        return 1
    return 2


def _profile_for(challenge):
    challenge_id = getattr(challenge, "challenge_id", None)
    if challenge_id is None:
        return None
    return LearningChallengeProfiles.query.get(challenge_id)


def _profile_uses_legacy_report_protocol(profile):
    package = (
        profile.package
        if profile is not None and isinstance(profile.package, dict)
        else {}
    )
    oracle_contract = package.get("oracleContract") or {}
    return bool(
        package.get("runtimePolicy") == "GENERATED_REPORT_JSON_V1"
        or (
            isinstance(oracle_contract, dict)
            and oracle_contract.get("type") == "REPORT_JSON_V1"
        )
    )


def _catalog_search_text(values):
    """Flatten legacy string and structured objective/tag values for search."""

    terms = []
    for value in values or []:
        if isinstance(value, str):
            terms.append(value)
        elif isinstance(value, dict):
            terms.extend(
                str(value.get(key) or "")
                for key in (
                    "id",
                    "name",
                    "title",
                    "label",
                    "objective",
                    "description",
                    "knowledgePointId",
                )
            )
        elif value is not None:
            terms.append(str(value))
    return " ".join(term for term in terms if term)


def search_candidates(brief, category, *, target_dojo=None, limit=16):
    query_tokens = _tokens(brief)
    canonical = {}
    challenges = DojoChallenges.query.order_by(
        DojoChallenges.dojo_id,
        DojoChallenges.module_index,
        DojoChallenges.challenge_index,
    ).all()
    profiles = {
        profile.challenge_id: profile
        for profile in LearningChallengeProfiles.query.all()
    }
    for challenge in challenges:
        if challenge.challenge_id in canonical:
            continue
        if not challenge.importable:
            continue
        if normalize_exercise_mode(challenge.exercise_mode) != "CONTAINER":
            continue
        if not challenge.dojo.is_public_or_official and challenge.dojo != target_dojo:
            continue
        profile = profiles.get(challenge.challenge_id)
        if _profile_uses_legacy_report_protocol(
            profile
        ) or _invents_source_report_protocol(challenge.description):
            continue
        document = " ".join(
            [
                challenge.name or "",
                challenge.description or "",
                _catalog_search_text(profile.objectives if profile else []),
                _catalog_search_text(profile.tags if profile else []),
            ]
        )
        document_tokens = _tokens(document)
        overlap = len(query_tokens & document_tokens)
        profile_category = profile.category if profile else _infer_category(document)
        category_bonus = 3 if profile_category == category else 0
        score = overlap * 2 + category_bonus
        canonical[challenge.challenge_id] = {
            "challengeId": challenge.challenge_id,
            "referenceId": challenge.reference_id,
            "name": challenge.name,
            "description": (challenge.description or "")[:500],
            "category": profile_category,
            "difficulty": profile.difficulty
            if profile
            else min(5, challenge.challenge_index + 1),
            "objectives": (profile.objectives if profile else []) or [],
            "tags": (profile.tags if profile else []) or [],
            "image": challenge.image,
            "runtimeEnvironment": challenge.runtime_environment,
            "exerciseMode": normalize_exercise_mode(challenge.exercise_mode),
            "score": score,
            "origin": "PLATFORM_CATALOG",
            "reusable": True,
            "importable": True,
        }
    local_candidates = sorted(
        canonical.values(),
        key=lambda item: (-item["score"], item["difficulty"], item["referenceId"]),
    )
    local_limit = min(len(local_candidates), max(2, min(4, limit // 3)))
    local_candidates = local_candidates[:local_limit]
    external_candidates = search_corpus(
        brief,
        category,
        limit=max(6, limit - local_limit),
    )
    combined = []
    for index in range(max(len(local_candidates), len(external_candidates))):
        if index < len(local_candidates):
            combined.append(local_candidates[index])
        if index < len(external_candidates):
            combined.append(external_candidates[index])
    return combined[:limit]


def _reusable_candidates(candidates):
    return [
        candidate
        for candidate in candidates or []
        if candidate.get("reusable", True)
        and candidate.get("origin") != "EXTERNAL_CORPUS"
        and normalize_exercise_mode(candidate.get("exerciseMode")) == "CONTAINER"
    ]


def _candidate_supports_batch_topic(candidate, batch_topic):
    topic = str(batch_topic or "").strip()
    if not topic:
        return True
    document = " ".join(
        [
            str(candidate.get("name") or ""),
            str(candidate.get("description") or ""),
            _catalog_search_text(candidate.get("objectives") or []),
            _catalog_search_text(candidate.get("tags") or []),
        ]
    ).lower()
    markers = BATCH_TOPIC_REUSE_MARKERS.get(topic, (topic,))
    return any(str(marker).lower() in document for marker in markers)


def _infer_exercise_mode(brief, constraints, selected=None):
    explicit = constraints.get("exerciseMode") or constraints.get("exercise_mode")
    if explicit:
        normalized = str(explicit).strip().upper()
        if normalized in {"CONTAINER", "SIMULATION", "HYBRID"}:
            return normalized
    if isinstance(constraints.get("simulation"), dict):
        return "SIMULATION"
    if selected:
        selected_mode = normalize_exercise_mode(
            selected.get("exerciseMode") or selected.get("exercise_mode")
        )
        if selected_mode != "CONTAINER":
            return selected_mode
    return "CONTAINER"


def _public_spec(spec):
    return {
        key: copy.deepcopy(value)
        for key, value in (spec or {}).items()
        if key
        not in {
            "authoringPipeline",
            "authoringProvider",
            "authoringPlan",
            "authoringStrategy",
            "implementation",
            "initialPreflightReview",
            "oracleContract",
            "preflightReview",
            "privateSolution",
            "publicSanitization",
            "rebuildSummary",
            "repairSummary",
            "runtimeContract",
            "verificationAnswer",
        }
    }


def _bounded_mapping(value, *, limit=32000):
    if not isinstance(value, dict):
        return {}
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return {}
    return copy.deepcopy(value) if len(encoded) <= limit else {}


def _stage_metadata(provider, model, error=None):
    result = {"provider": provider, "model": model}
    if error:
        result["error"] = str(error)[:500]
    return result


def _simulation_private_solution(scenario):
    return {
        "overview": (
            "通过结构化动作逐步建立基线、收集证据、验证假设并完成所有"
            "确定性目标；具体隐藏状态和目标条件只保存在服务端。"
        ),
        "steps": [
            {
                "title": str(action.get("label") or action["id"])[:160],
                "guidance": str(
                    action.get("description")
                    or "在满足前置条件后执行该动作并观察状态变化。"
                )[:500],
            }
            for action in (scenario.get("actions") or [])[:24]
        ],
        "successIndicators": [
            str(objective.get("label") or objective["id"])[:300]
            for objective in (scenario.get("objectives") or [])[:24]
        ],
        "protectedFacts": {
            "scenarioDigest": scenario_digest(scenario),
        },
    }


def _emit_progress(
    callback,
    stage,
    status,
    message,
    progress,
    *,
    label=None,
    details=None,
):
    if callback:
        callback(
            stage=stage,
            status=status,
            message=message,
            progress=max(0, min(100, int(progress))),
            label=label,
            details=copy.deepcopy(details or {}),
        )


def _audit(actor_id, action, resource_type, resource_id, outcome, details=None):
    db.session.add(
        LearningAuditEvents(
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            outcome=outcome,
            details=details or {},
        )
    )


def _starter_files(spec):
    files = spec.get("starterFiles") or []
    return files if isinstance(files, list) else []
