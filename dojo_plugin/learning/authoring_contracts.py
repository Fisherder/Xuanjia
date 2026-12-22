"""Challenge spec normalization, oracle/runtime contracts, and views."""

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

from .authoring_specs import (
    ORACLE_FIELD_PATTERN,
    ORACLE_FORBIDDEN_HEADERS,
    ORACLE_HEADER_PATTERN,
    ORACLE_HTTP_PATH_PATTERN,
    ORACLE_JSON_SELECTOR_PATTERN,
    ORACLE_LIVE_CAPTURES,
    ORACLE_OPERATORS,
    ORACLE_SERVICE_PATTERN,
    PROTECTED_SPEC_FIELDS,
    PUBLIC_SQL_PAYLOAD_PATTERN,
    RUNTIME_INTERPRETERS,
    _bounded_mapping,
    _canonical_package_path,
    _infer_category,
    _infer_difficulty,
    _infer_exercise_mode,
    _is_source_native_spec,
    _profile_for,
    _reusable_candidates,
    _runtime_check_command,
    _runtime_workspace_note,
    _simulation_private_solution,
    _slug,
)

_GENERATED_CHECK_ARGUMENT_RE = re.compile(
    r"/challenge/check\s+(?:<[^>\n]{1,80}>|[A-Za-z0-9_.:-]{4,})",
    flags=re.IGNORECASE,
)


PRIVATE_FLAG_PATH_PATTERN = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])/(?:challenge/)?flag(?:\.txt)?(?![A-Za-z0-9_.-])"
)


PYTHON_MUTATING_PATH_METHODS = {
    "touch",
    "unlink",
    "rename",
    "replace",
    "write_bytes",
    "write_text",
}


def _base_spec(brief, constraints, level, candidates):
    brief = str(brief or "").strip()
    constraints = authoring_runtime_constraints(brief, constraints)
    environment = runtime_profile(constraints["runtimeEnvironment"])
    candidates = [item for item in candidates if item.get("origin") == "EXTERNAL_CORPUS" or item.get("runtimeEnvironment", "linux") == environment.id]
    category = str(constraints.get("category") or _infer_category(brief)).upper()
    difficulty = _infer_difficulty(brief, constraints)
    first_line = next(
        (line.strip() for line in brief.splitlines() if line.strip()),
        "",
    )
    title = str(constraints.get("title") or first_line or "AI Security Lab")[:128]
    challenge_id = _slug(str(constraints.get("id") or title))
    selected = (
        _reusable_candidates(candidates)[0]
        if level in {"L1", "L2"} and _reusable_candidates(candidates)
        else None
    )
    exercise_mode = _infer_exercise_mode(
        brief,
        constraints,
        selected if level in {"L1", "L2"} else None,
    )
    if level == "L1" and selected:
        mode = "USE_EXISTING"
    elif level == "L2" and selected:
        mode = "ADAPT_EXISTING"
    else:
        mode = "GENERATE_CUSTOM"
    source = (
        DojoChallenges.query.filter_by(challenge_id=selected["challengeId"]).first()
        if selected and mode != "GENERATE_CUSTOM"
        else None
    )
    source_description = ""
    if mode == "USE_EXISTING" and selected:
        source_description = str(
            (source.description if source else selected.get("description")) or ""
        ).strip()
    description = str(
        constraints.get("description")
        or source_description
        or brief
        or "创建一个可复现、可验证且使用动态 Flag 完成验收的 AI 安全实践题。"
    ).strip()
    if exercise_mode in {"SIMULATION", "HYBRID"} and len(description) < 40:
        description = (
            f"{description}\n\n"
            "在结构化安全场景中观察状态、执行受约束操作、收集证据并完成"
            "确定性目标；系统会保留完整事件链用于回放和评分。"
        ).strip()
    if (
        mode == "GENERATE_CUSTOM"
        and exercise_mode != "SIMULATION"
        and "/challenge/check" not in description
    ):
        description = _append_oracle_instructions(description, {})
    objectives = constraints.get("objectives")
    if not isinstance(objectives, list) or not objectives:
        objectives = [
            "建立可复现的环境基线",
            "提出并验证安全假设",
            "保存证据并解释结论",
        ]
    tags = constraints.get("tags")
    if not isinstance(tags, list):
        tags = []
    custom = mode == "GENERATE_CUSTOM"
    simulation = None
    if exercise_mode in {"SIMULATION", "HYBRID"}:
        supplied_simulation = constraints.get("simulation")
        if isinstance(supplied_simulation, dict):
            simulation = prepare_scenario(
                supplied_simulation,
                title=title,
                description=description,
            )
        elif source is not None and normalize_exercise_mode(source.exercise_mode) in {
            "SIMULATION",
            "HYBRID",
        }:
            simulation = challenge_scenario(source)
        elif re.search(r"无线|射频|频谱|wifi|wi-fi|802\.11", str(brief), re.I):
            simulation = default_wireless_scenario(title, description)
        else:
            simulation = default_security_scenario(
                title,
                description,
                domain=category,
            )
    answer = (
        str(constraints.get("verificationAnswer"))[:512]
        if custom and constraints.get("verificationAnswer") is not None
        else None
    )
    return {
        "id": challenge_id,
        "name": title,
        "description": description[:24000],
        "mode": mode,
        "exerciseMode": exercise_mode,
        "simulation": simulation,
        "sourceChallengeId": selected["challengeId"]
        if selected and mode != "GENERATE_CUSTOM"
        else None,
        "sourceReferenceId": selected["referenceId"]
        if selected and mode != "GENERATE_CUSTOM"
        else None,
        "runtimeEnvironment": environment.id,
        "image": str(
            constraints.get("image")
            or (selected or {}).get("image")
            or environment.image
        ),
        "category": category,
        "difficulty": difficulty,
        "objectives": [str(item)[:300] for item in objectives[:12]],
        "tags": list(
            dict.fromkeys([category.lower(), *[str(item)[:64] for item in tags[:20]]])
        ),
        # L1/L2 publication snapshots the selected challenge's native runtime.
        # Keep the public metadata aligned with that immutable runtime unless
        # the teacher explicitly supplied a value.  Previously this defaulted
        # to false/true even when the selected source required privilege,
        # making the review Agent request a change that the protected-field
        # policy correctly refused to apply.
        "privileged": (
            bool(constraints.get("privileged"))
            if "privileged" in constraints
            else bool(source.privileged)
            if source is not None
            else False
        ),
        "allowPrivileged": (
            bool(constraints.get("allowPrivileged"))
            if "allowPrivileged" in constraints
            else bool(source.allow_privileged)
            if source is not None
            else True
        ),
        "interfaces": constraints.get("interfaces")
        or (
            [{"name": "Simulation"}]
            if exercise_mode == "SIMULATION"
            else environment.interfaces
        ),
        "rubric": copy.deepcopy(DEFAULT_RUBRIC),
        "hintPolicy": copy.deepcopy(DEFAULT_HINT_POLICY),
        "workspaceLayout": copy.deepcopy(constraints.get("workspaceLayout")),
        "starterFiles": (constraints.get("starterFiles") or [] if custom else []),
        "verificationAnswer": (None if exercise_mode == "SIMULATION" else answer),
        "oracleContract": (
            _normalize_oracle_contract(
                constraints.get("oracleContract"),
                {
                    "type": "FLAG_GATE_V1",
                    "requiredFields": ["goal"],
                    "assertions": [
                        {
                            "field": "goal",
                            "operator": "equals",
                            "value": True,
                        },
                    ],
                },
            )
            if custom and exercise_mode != "SIMULATION"
            else {}
        ),
        "runtimeContract": (
            _normalize_runtime_contract(constraints.get("runtimeContract"))
            if custom and exercise_mode != "SIMULATION"
            else {}
        ),
    }


def _normalize_oracle_contract(value, fallback=None):
    """Normalize a private, declarative Flag-release gate.

    ``REPORT_JSON_V1`` is accepted only as an input migration format for
    unpublished historical drafts.  Every normalized contract is emitted as
    ``FLAG_GATE_V1`` and is evaluated against live service state; students do
    not create or submit a report file.
    """

    fallback = fallback if isinstance(fallback, dict) else {}
    supported_types = {"FLAG_GATE_V1", "REPORT_JSON_V1"}
    if not isinstance(value, dict) or value.get("type") not in supported_types:
        value = fallback
    required_fields = []
    for field in value.get("requiredFields") or []:
        field = str(field)[:512]
        if ORACLE_FIELD_PATTERN.fullmatch(field) and field not in required_fields:
            required_fields.append(field)
    assertions = []
    for item in value.get("assertions") or []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "")[:512]
        operator = str(item.get("operator") or "").lower()
        expected = item.get("value")

        def valid_scalar(candidate):
            return (
                candidate is None
                or isinstance(candidate, (bool, int))
                or (isinstance(candidate, float) and math.isfinite(candidate))
                or (
                    isinstance(candidate, str)
                    and len(candidate) <= 512
                    and "\x00" not in candidate
                )
            )

        expected_valid = valid_scalar(expected) or (
            isinstance(expected, list)
            and 1 <= len(expected) <= 24
            and all(valid_scalar(entry) for entry in expected)
        )
        if (
            ORACLE_FIELD_PATTERN.fullmatch(field)
            and operator in ORACLE_OPERATORS
            and expected_valid
        ):
            assertion = {"field": field, "operator": operator}
            if operator != "exists":
                assertion["value"] = copy.deepcopy(expected)
            assertions.append(assertion)
        if len(assertions) >= 32:
            break
    for assertion in assertions:
        if assertion["field"] not in required_fields:
            required_fields.append(assertion["field"])
    live_bindings = []
    for item in value.get("liveBindings") or []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "")[:512]
        service = str(item.get("service") or "")[:64]
        method = str(item.get("method") or "GET").upper()
        path = str(item.get("path") or "")[:512]
        capture = str(item.get("capture") or "").lower()
        selector = str(
            item.get("selector") or item.get("jsonPath") or item.get("json_path") or ""
        )[:512]
        raw_headers = item.get("headers") or {}
        if (
            not ORACLE_FIELD_PATTERN.fullmatch(field)
            or not ORACLE_SERVICE_PATTERN.fullmatch(service)
            or method != "GET"
            or not ORACLE_HTTP_PATH_PATTERN.fullmatch(path)
            or capture not in ORACLE_LIVE_CAPTURES
            or (
                capture == "json_field"
                and not (
                    ORACLE_FIELD_PATTERN.fullmatch(selector)
                    or ORACLE_JSON_SELECTOR_PATTERN.fullmatch(selector)
                )
            )
            or not isinstance(raw_headers, dict)
            or len(raw_headers) > 8
        ):
            continue
        headers = {}
        valid_headers = True
        for raw_name, raw_value in raw_headers.items():
            name = str(raw_name)
            header_value = str(raw_value)
            if (
                not ORACLE_HEADER_PATTERN.fullmatch(name)
                or name.lower() in ORACLE_FORBIDDEN_HEADERS
                or len(header_value) > 256
                or any(character in header_value for character in ("\x00", "\r", "\n"))
            ):
                valid_headers = False
                break
            headers[name] = header_value
        if not valid_headers:
            continue
        binding = {
            "field": field,
            "service": service,
            "method": "GET",
            "path": path,
            "headers": headers,
            "capture": capture,
        }
        if capture == "json_field":
            binding["selector"] = selector
        live_bindings.append(binding)
        if field not in required_fields:
            required_fields.append(field)
        if len(live_bindings) >= 16:
            break
    integrity_files = []
    for raw_path in value.get("integrityFiles") or []:
        path = _canonical_package_path(str(raw_path)[:181])
        if path is not None and path not in integrity_files:
            integrity_files.append(path)
        if len(integrity_files) >= 32:
            break
    if not required_fields or not assertions:
        fallback_required = fallback.get("requiredFields") or ["goal"]
        fallback_assertions = fallback.get("assertions") or [
            {"field": "goal", "operator": "equals", "value": True},
        ]
        return _normalize_oracle_contract(
            {
                "type": "FLAG_GATE_V1",
                "requiredFields": fallback_required,
                "assertions": fallback_assertions,
                "liveBindings": fallback.get("liveBindings") or [],
                "integrityFiles": fallback.get("integrityFiles") or [],
            },
            {
                "type": "FLAG_GATE_V1",
                "requiredFields": ["goal"],
                "assertions": [
                    {"field": "goal", "operator": "equals", "value": True},
                ],
            },
        )
    return {
        "schemaVersion": "dojo-learning-flag-gate/1.0",
        "type": "FLAG_GATE_V1",
        "requiredFields": required_fields[:32],
        "assertions": assertions,
        "liveBindings": live_bindings,
        "integrityFiles": integrity_files,
    }


def _normalize_runtime_contract(value):
    services = []
    value = value if isinstance(value, dict) else {}
    for index, item in enumerate(value.get("services") or []):
        if not isinstance(item, dict):
            continue
        entrypoint = _canonical_package_path(str(item.get("entrypoint") or "")[:181])
        interpreter = str(item.get("interpreter") or "").lower()
        arguments = item.get("arguments") or []
        if (
            entrypoint is None
            or interpreter not in RUNTIME_INTERPRETERS
            or not isinstance(arguments, list)
        ):
            continue
        raw_name = str(item.get("name") or f"service-{index + 1}")[:64]
        service = {
            "name": (
                raw_name
                if ORACLE_SERVICE_PATTERN.fullmatch(raw_name)
                else f"service-{index + 1}"
            ),
            "interpreter": interpreter,
            "entrypoint": entrypoint,
            "workingDirectory": "C:\\Course" if interpreter in {"powershell", "cmd"} else "/challenge",
            "arguments": [
                str(argument)[:200]
                for argument in arguments[:16]
                if "\x00" not in str(argument)
            ],
        }
        port = item.get("port")
        if (
            isinstance(port, int)
            and not isinstance(port, bool)
            and 1024 <= port <= 65535
        ):
            service["port"] = port
        services.append(service)
        if len(services) >= 4:
            break
    return {
        "schemaVersion": "dojo-learning-runtime/1.0",
        "services": services,
    }


def _replace_platform_started_runtime_instruction(value, services):
    """Rewrite only explicit duplicate service-start instructions.

    The platform owns every ``runtimeContract`` service process.  Generated
    public copy may still tell a learner to start that same process, which is
    both misleading and guaranteed to collide on the declared port.  Keep the
    learning action intact while changing the infrastructure step to an
    availability check.  The patterns are deliberately narrow: arbitrary
    learner programs and exploit commands are not rewritten.
    """

    text = str(value or "")

    def replace_instruction(match):
        prefix = re.split(r"[，。；;\n!?！？]", match.string[:match.start()])[-1]
        if re.search(
            r"不要|请勿|切勿|不可|不能|禁止|不需要|无需|不得|没有|不必|绝不|避免"
            r"|\b(?:do\s+not|don't|never|avoid|must\s+not|should\s+not)\b",
            prefix,
            re.IGNORECASE,
        ) or re.search(r"(?:已|已经|自动|由平台)\s*$", prefix):
            return match.group(0)
        if match.lastindex:
            return f"确认平台已启动的{match.group(1)}可访问"
        return "确认平台已启动的题目服务可访问"

    text = re.sub(
        r"(?:在[^，。；\n]{0,32}(?:中|内))?启动"
        r"([^，。；\n]{1,80}?(?:模拟器|服务|服务器|入口程序))"
        r"(?:并)?确认环境可用",
        replace_instruction,
        text,
    )
    for service in services:
        entrypoint = str(service.get("entrypoint") or "").strip()
        if entrypoint:
            text = re.sub(
                r"(?i)(?:请|需要|首先|先)?(?:手动)?(?:运行|启动|执行)\s*"
                r"(?:(?:python3?|node|bash)\s+)?[`'\"]?"
                + re.escape(entrypoint)
                + r"[`'\"]?",
                replace_instruction,
                text,
            )
            text = re.sub(
                r"(?i)(?<![\w./-])(?:python3?|node|bash)\s+[`'\"]?"
                + re.escape(entrypoint)
                + r"[`'\"]?",
                replace_instruction,
                text,
            )
        service_name = str(service.get("name") or "").strip()
        if service_name:
            text = re.sub(
                r"(?i)(?:手动)?(?:运行|启动)\s*[`'\"]?"
                + re.escape(service_name)
                + r"[`'\"]?(?:\s*(?:服务|server))?",
                replace_instruction,
                text,
            )
    return text


def _synchronize_platform_started_runtime_instructions(spec, services):
    if not services:
        return
    spec["description"] = _replace_platform_started_runtime_instruction(
        spec.get("description"), services
    )
    objectives = spec.get("objectives")
    if isinstance(objectives, list):
        spec["objectives"] = [
            _replace_platform_started_runtime_instruction(item, services)[:300]
            for item in objectives[:12]
            if str(item or "").strip()
        ]
    private_solution = spec.get("privateSolution")
    if not isinstance(private_solution, dict):
        return
    private_solution = copy.deepcopy(private_solution)
    steps = private_solution.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            for key in (
                "title",
                "goal",
                "action",
                "guidance",
                "expectedEvidence",
            ):
                if key in step:
                    step[key] = _replace_platform_started_runtime_instruction(
                        step.get(key), services
                    )
    spec["privateSolution"] = private_solution


def _normalize_generated_flag_delivery_language(value):
    """Keep public copy honest about the platform-owned dynamic Flag gate."""

    text = str(value or "")
    return re.sub(
        r"访问(?:该|此|上述|目标)?路径(?:即可|后|以)?(?:直接)?"
        r"(?:获取|获得|返回|拿到)\s*(?:本次环境的)?动态\s*Flag",
        "访问该路径触发题目完成状态",
        text,
        flags=re.IGNORECASE,
    )


def _public_uses_nonplatform_flag_delivery(spec):
    """Return whether public copy makes a learner artifact deliver the Flag.

    A generated service may expose observable completion state, but the
    platform-owned ``/challenge/check`` gate is the only component that may
    mint or return the session Flag.  When the public task says a file,
    backup, response, endpoint, or service itself contains or returns the
    Flag, repairing only the implementation would freeze a contradictory
    learner contract.  Such drafts need a full public-and-private patch.
    """

    public_copy = "\n".join(
        [
            str(spec.get("name") or ""),
            str(spec.get("description") or ""),
            *[
                str(objective or "")
                for objective in (spec.get("objectives") or [])
                if isinstance(objective, str)
            ],
        ]
    )
    public_copy = re.sub(
        r"(?is)(?:(?:运行|执行|调用|run|execute|invoke)\s*)?"
        r"[`'\"]?/challenge/check[`'\"]?[^。；;\n]{0,140}"
        r"(?:动态\s*)?flag",
        "平台检查器返回结果",
        public_copy,
    )
    artifact = (
        r"(?:文件|备份(?:文件)?|响应|接口|端点|路径|服务|页面|源码|"
        r"file|backup|response|endpoint|path|service|page|source)"
    )
    flag = r"(?:动态\s*)?flag"
    patterns = (
        rf"(?:从|读取|访问|下载|打开|请求|利用)[^。；;\n]{{0,100}}{artifact}"
        rf"[^。；;\n]{{0,100}}(?:提取|读取|获取|获得|拿到|提交)[^。；;\n]{{0,48}}{flag}",
        rf"{artifact}[^。；;\n]{{0,100}}(?:包含|写入|保存|存储|返回|泄露|生成|给出|显示)"
        rf"[^。；;\n]{{0,48}}{flag}",
        rf"(?:extract|read|get|obtain|retrieve|submit)[^.\n]{{0,100}}\bflag\b"
        rf"[^.\n]{{0,100}}(?:from|in|inside)\s+(?:the\s+)?{artifact}",
        rf"(?:download|open|request|read)[^.\n]{{0,100}}{artifact}"
        rf"[^.\n]{{0,100}}(?:extract|read|get|obtain|retrieve|submit)"
        rf"[^.\n]{{0,48}}\bflag\b",
        rf"{artifact}[^.\n]{{0,100}}(?:contains?|stores?|writes?|returns?|"
        rf"exposes?|leaks?|generates?|serves?)[^.\n]{{0,48}}\bflag\b",
    )
    return any(re.search(pattern, public_copy, re.IGNORECASE) for pattern in patterns)


def _normalize_private_solution_runtime_contract(spec, services):
    """Remove duplicate starts of platform-owned services from private solves.

    A model may correctly say that a service is platform managed while still
    quoting the forbidden start command in a warning.  The deterministic
    validator intentionally treats that literal command as unsafe because it
    is executable when copied.  Replace the whole affected step with a real
    availability probe, then scrub any remaining command mention in auxiliary
    guidance.  This keeps validation fast and makes the private solve directly
    runnable without racing the platform launcher for the same port.
    """

    private_solution = spec.get("privateSolution")
    if not isinstance(private_solution, dict) or not services:
        return False

    repaired = copy.deepcopy(private_solution)
    changed = False
    steps = repaired.get("steps")
    steps = steps if isinstance(steps, list) else []

    for service in services:
        interpreter = str(service.get("interpreter") or "").strip()
        entrypoint = str(service.get("entrypoint") or "").strip()
        if not interpreter or not entrypoint:
            continue
        command_pattern = re.compile(
            rf"(?i)(?:^|[\s`'\"]){re.escape(interpreter)}"
            rf"(?:\s+-\S+)*\s+(?:/challenge/|\./)?"
            rf"{re.escape(entrypoint)}(?:[\s`'\"&;]|$)"
        )
        binding_paths = [
            str(binding.get("path") or "").strip()
            for binding in (spec.get("oracleContract") or {}).get("liveBindings") or []
            if isinstance(binding, dict)
            and binding.get("service") == service.get("name")
            and str(binding.get("method") or "GET").upper() == "GET"
            and str(binding.get("path") or "").startswith("/")
        ]
        probe_path = next(
            (
                path
                for path in binding_paths
                if any(
                    marker in path.lower() for marker in ("status", "health", "ready")
                )
            ),
            binding_paths[0] if binding_paths else "/",
        )
        port = service.get("port")
        probe_action = (
            "执行 `curl -sS --max-time 2 "
            f"http://127.0.0.1:{port}{probe_path}`；若暂时连接失败，"
            "等待 1 秒后重试。"
            if port
            else "确认题目服务的公开接口可访问，然后直接复用该实例。"
        )
        for step in steps:
            if not isinstance(step, dict):
                continue
            step_text = json.dumps(step, ensure_ascii=False, sort_keys=True)
            if not command_pattern.search(step_text):
                continue
            step["goal"] = "确认题目服务可访问"
            step["action"] = probe_action
            step["expectedEvidence"] = "收到题目服务响应；后续步骤继续与同一实例交互。"
            step["files"] = []
            if "title" in step:
                step["title"] = "确认题目服务可访问"
            step.pop("guidance", None)
            changed = True

        def scrub(value):
            nonlocal changed
            if isinstance(value, dict):
                return {key: scrub(item) for key, item in value.items()}
            if isinstance(value, list):
                return [scrub(item) for item in value]
            if isinstance(value, str) and command_pattern.search(value):
                changed = True
                return command_pattern.sub(" 题目服务 ", value)
            return value

        repaired = scrub(repaired)

    if changed:
        repaired["steps"] = steps
        spec["privateSolution"] = repaired
        spec["repairSummary"] = (
            "已移除私有解法中重复启动平台托管服务的命令，并改为可执行的可用性探测。"
        )
    return changed


def _synchronize_generated_metadata(spec):
    if spec.get("mode") == "GENERATE_CUSTOM":
        if not bool(spec.get("privileged")):
            # A generated task that cannot request a privileged container must
            # not advertise privileged execution as learner-selectable.
            spec["allowPrivileged"] = False
        description = str(spec.get("description") or "")
        description, redaction_count = PUBLIC_SQL_PAYLOAD_PATTERN.subn(
            "［需由学生自行构造并验证的注入输入］",
            description,
        )
        if redaction_count:
            spec["description"] = description
            sanitization = _bounded_mapping(spec.get("publicSanitization"))
            sanitization["sqlPayloadRedactions"] = (
                int(sanitization.get("sqlPayloadRedactions") or 0) + redaction_count
            )
            spec["publicSanitization"] = sanitization
    if spec.get("exerciseMode") == "SIMULATION":
        # A pure simulation is scored by the declarative state machine and
        # objective engine. It must not inherit the container Flag gate used
        # by generated lab challenges during validation or revision.
        spec["starterFiles"] = []
        spec["verificationAnswer"] = None
        spec["oracleContract"] = {}
        spec["runtimeContract"] = {}
        return spec

    if _is_source_native_spec(spec):
        # The copied source package owns its files, startup and checker. Never
        # overlay a model-invented FLAG_GATE_V1 contract on a native task.
        spec["starterFiles"] = []
        spec["verificationAnswer"] = None
        spec["oracleContract"] = {}
        spec["runtimeContract"] = {}
        implementation = _bounded_mapping(spec.get("implementation"))
        implementation["sourceSnapshot"] = True
        implementation["runtimePolicy"] = "PRESERVE_NATIVE"
        spec["implementation"] = implementation
        return spec

    starter_files = [
        item
        for item in (spec.get("starterFiles") or [])
        if isinstance(item, dict) and item.get("path")
    ]
    starter_paths = [str(item["path"]) for item in starter_files]
    manual_answer_gate = bool(
        spec.get("manualAuthoring") and spec.get("verificationAnswer")
    )
    oracle_contract = (
        {}
        if manual_answer_gate
        else _normalize_oracle_contract(
            spec.get("oracleContract"), spec.get("oracleContract")
        )
    )
    if oracle_contract.get("liveBindings"):
        oracle_contract["integrityFiles"] = list(dict.fromkeys(starter_paths))[:32]
    spec["oracleContract"] = oracle_contract
    if not manual_answer_gate:
        spec["description"] = _append_oracle_instructions(
            spec.get("description"), oracle_contract
        )
    runtime_contract = _normalize_runtime_contract(spec.get("runtimeContract"))
    spec["runtimeContract"] = runtime_contract
    if not (starter_paths or spec.get("implementation") or spec.get("authoringPlan")):
        return spec
    services = runtime_contract.get("services") or []
    _normalize_private_solution_runtime_contract(spec, services)
    _synchronize_platform_started_runtime_instructions(spec, services)
    _normalize_private_solution_runtime_contract(spec, services)
    spec["description"] = _normalize_generated_flag_delivery_language(
        spec.get("description")
    )
    objectives = spec.get("objectives")
    if isinstance(objectives, list):
        spec["objectives"] = [
            _normalize_generated_flag_delivery_language(item)[:300]
            for item in objectives[:12]
            if str(item or "").strip()
        ]
    normalized_check_spec, check_contract_changed = _normalize_generated_check_contract(
        spec
    )
    if check_contract_changed:
        spec.clear()
        spec.update(normalized_check_spec)
    live_fields = [
        binding["field"] for binding in oracle_contract.get("liveBindings") or []
    ]
    spec["implementation"] = {
        "summary": (
            f"当前产物由 {len(starter_paths)} 个学生可见文件、"
            f"{len(services)} 个受限运行服务和"
            f" {len(live_fields)} 个平台实时取证字段组成。"
        ),
        "artifacts": [
            f"{path}：学生可见且纳入当前发布包的实际产物" for path in starter_paths
        ],
        "runtimeAssumptions": [
            _runtime_workspace_note(spec.get("runtimeEnvironment")),
            "运行合约不注入题目自定义环境变量，产物必须离线自包含。",
            *[
                (
                    f"{service['name']} 使用 {service['interpreter']} 启动"
                    f" {service['entrypoint']}"
                    + (f"，监听 {service['port']} 端口" if service.get("port") else "")
                    + "。"
                )
                for service in services
            ],
        ],
        "selfChecks": [
            *[
                f"确认运行入口 {service['entrypoint']} 存在并可由受限启动器执行。"
                for service in services
            ],
            *[
                f"确认 Flag 条件字段 {field} 来自题目服务的实时响应。"
                for field in live_fields
            ],
            "确认 privateSolution、实时状态与 Flag 获取条件描述同一个完成状态。",
        ],
    }
    return spec


def _synchronize_requested_metadata(spec, brief, constraints):
    """Keep request-owned metadata authoritative across model repair rounds.

    Models are allowed to redesign the challenge implementation, but explicit
    identity, teaching and runtime fields are not repairable creative choices.
    Reapply them before every review so a model cannot silently rename a task,
    change its exercise mode, or reintroduce stale public metadata while using
    the autonomous validation budget.
    """

    spec = copy.deepcopy(spec or {})
    constraints = constraints if isinstance(constraints, dict) else {}
    environment = runtime_profile(constraints.get("runtimeEnvironment") or spec.get("runtimeEnvironment"))
    spec["runtimeEnvironment"] = environment.id
    if spec.get("mode") == "GENERATE_CUSTOM":
        spec["image"] = str(constraints.get("image") or environment.image)
    if constraints.get("id"):
        spec["id"] = _slug(str(constraints["id"]))
    if constraints.get("title"):
        spec["name"] = str(constraints["title"]).strip()[:128]
    if constraints.get("description"):
        spec["description"] = str(constraints["description"]).strip()[:24000]
    if constraints.get("category"):
        spec["category"] = str(constraints["category"]).strip().upper()[:64]
    if constraints.get("difficulty") is not None or constraints.get("batchTopic"):
        spec["difficulty"] = _infer_difficulty(str(brief or ""), constraints)
    if constraints.get("exerciseMode") is not None:
        requested_mode = normalize_exercise_mode(constraints["exerciseMode"])
        spec["exerciseMode"] = requested_mode
        if requested_mode == "CONTAINER":
            spec["simulation"] = None
        elif isinstance(constraints.get("simulation"), dict):
            requested_scenario = prepare_scenario(
                constraints["simulation"],
                title=spec.get("name"),
                description=spec.get("description"),
            )
            spec["simulation"] = requested_scenario
            spec["privateSolution"] = _simulation_private_solution(
                requested_scenario
            )
    if isinstance(constraints.get("objectives"), list) and constraints["objectives"]:
        spec["objectives"] = [
            str(item).strip()[:300]
            for item in constraints["objectives"][:12]
            if str(item).strip()
        ]
    if isinstance(constraints.get("tags"), list):
        spec["tags"] = list(
            dict.fromkeys(
                str(item).strip()[:64]
                for item in constraints["tags"][:20]
                if str(item).strip()
            )
        )
    return _synchronize_generated_metadata(spec)


def _strip_legacy_submission_instructions(description):
    description = str(description or "")
    description = description.split("\n\n### 提交与验证\n", 1)[0].rstrip()
    description = re.sub(
        r"(?:提交要求\s*[：:]\s*)?"
        r"完成(?:题目目标|本题|挑战|实验|任务)后[，,]?\s*"
        r"平台(?:将|会)?自动(?:检测|判定)(?:到)?(?:任务)?完成(?:状态)?"
        r"(?:并|后)?(?:自动)?签发(?:本次|当前)?环境的动态\s*Flag[，,]?\s*"
        r"请将(?:该|此)?\s*Flag\s*提交(?:到)?平台"
        r"(?:[，,]?\s*(?:平台)?仅接受\s*Flag\s*提交)?[。.]?",
        "",
        description,
        flags=re.IGNORECASE,
    )
    legacy_instruction = (
        "完成实验后，按题面要求把观察与结论写入 "
        "`/home/hacker/solution.json`，再运行 `/challenge/check`。"
    )
    description = description.replace(f"\n\n{legacy_instruction}", "")
    description = description.replace(legacy_instruction, "").rstrip()
    legacy_path_position = description.find("/home/hacker/solution.json")
    if legacy_path_position >= 0:
        instruction_start = description.rfind("完成实验后", 0, legacy_path_position)
        if instruction_start >= 0 and legacy_path_position - instruction_start <= 160:
            description = description[:instruction_start].rstrip()
    return re.sub(r"\n{3,}", "\n\n", description).strip()


def _append_oracle_instructions(description, contract):
    description = _strip_legacy_submission_instructions(description)
    instructions = (
        "### 提交与验证\n"
        "完成题目目标后运行 `/challenge/check` 获取本次环境的动态 Flag，"
        "再将 Flag 提交到平台。"
    )
    return f"{description}\n\n{instructions}"[:24000]


def _append_manual_flag_instructions(description, runtime_environment="linux"):
    description = _strip_legacy_submission_instructions(description)
    checker = _runtime_check_command(runtime_environment)
    instructions = (
        "### 提交与验证\n"
        f"完成题目并取得验证答案后，运行 `{checker} <答案>` 获取本次环境的"
        "动态 Flag，再将 Flag 提交到平台。"
    )
    return f"{description}\n\n{instructions}"[:24000]


def _safe_public_state_action(spec):
    """Return a non-secret action that closes a generated Flag-Gate flow.

    Generated challenges occasionally describe an answer-style checker even
    though ``FLAG_GATE_V1`` deliberately accepts no learner argument.  The
    private solve path normally already contains the real state-changing
    request.  We may surface that *interface* when it still contains a learner
    placeholder (for example ``/verify?code=<extracted-code>``); the placeholder
    reveals no protected fact while making the public workflow executable.

    Literal payloads and private-only facts are never copied into the public
    description.  If no safe interface can be recovered, the caller keeps the
    instruction generic and lets the independent reviewer demand a fuller
    model repair when necessary.
    """

    private_solution = spec.get("privateSolution") or {}
    required_fields = {
        str(field).strip().lower()
        for field in (spec.get("oracleContract") or {}).get("requiredFields") or []
        if str(field).strip()
    }
    candidates = []
    for index, step in enumerate(private_solution.get("steps") or []):
        if not isinstance(step, dict):
            continue
        action = re.sub(r"\s+", " ", str(step.get("action") or "")).strip()
        evidence = str(step.get("expectedEvidence") or "").strip()
        lowered = f"{action} {evidence}".lower()
        if (
            not action
            or "/challenge/check" in lowered
            or not re.search(r"<[^>\n]{1,80}>", action)
            or not re.search(r"(?:https?://|\bcurl\b|\bwget\b)", action, re.IGNORECASE)
            or re.search(r"(?:flag\{|ctf\{|verificationanswer|protectedfacts)", lowered)
        ):
            continue
        field_matches = sum(field in lowered for field in required_fields)
        state_markers = sum(
            marker in lowered
            for marker in (
                "true",
                "完成",
                "成功",
                "accepted",
                "solved",
                "verified",
                "complete",
                "ok",
            )
        )
        # Prefer the action whose expected response demonstrates the actual
        # Flag-Gate state transition, then the later solve step on ties.
        candidates.append((field_matches, state_markers, index, action))
    if not candidates:
        return ""
    return max(candidates)[-1][:1200]


def _normalize_generated_check_contract(spec):
    """Deterministically repair answer-style use of the generated checker.

    This is intentionally limited to generated ``FLAG_GATE_V1`` challenges;
    manually authored answer gates retain their argument-taking contract.
    """

    repaired = copy.deepcopy(spec or {})
    if (
        repaired.get("mode") != "GENERATE_CUSTOM"
        or repaired.get("manualAuthoring")
        or (repaired.get("oracleContract") or {}).get("type") != "FLAG_GATE_V1"
    ):
        return repaired, False

    combined = "\n".join(
        (
            str(repaired.get("description") or ""),
            json.dumps(
                repaired.get("privateSolution") or {},
                ensure_ascii=False,
                sort_keys=True,
            ),
        )
    )
    if not _GENERATED_CHECK_ARGUMENT_RE.search(combined):
        return repaired, False

    public_action = _safe_public_state_action(repaired)
    transition = (
        f"完成分析后，{public_action}，确认题目服务达到目标完成状态。"
        if public_action
        else "完成核心解题操作并确认题目服务达到目标完成状态。"
    )
    description = str(repaired.get("description") or "")
    # Remove the complete sentence carrying the invalid answer submission so
    # wording such as “提交凭证” cannot remain attached to a no-argument check.
    description = re.sub(
        r"[^。！？\n]*"
        + _GENERATED_CHECK_ARGUMENT_RE.pattern
        + r"[^。！？\n]*[。！？]?",
        transition,
        description,
        flags=re.IGNORECASE,
    )
    repaired["description"] = _append_oracle_instructions(
        description,
        repaired.get("oracleContract") or {},
    )

    def normalize_private(value):
        if isinstance(value, dict):
            return {key: normalize_private(item) for key, item in value.items()}
        if isinstance(value, list):
            return [normalize_private(item) for item in value]
        if isinstance(value, str):
            value = re.sub(
                r"(?:不要|禁止|不得)\s*(?:手动)?\s*"
                r"(?:运行|执行|调用)?\s*`?"
                + _GENERATED_CHECK_ARGUMENT_RE.pattern
                + r"`?",
                "无需向 `/challenge/check` 传入答案参数",
                value,
                flags=re.IGNORECASE,
            )
            return _GENERATED_CHECK_ARGUMENT_RE.sub("/challenge/check", value)
        return value

    repaired["privateSolution"] = normalize_private(
        repaired.get("privateSolution") or {}
    )
    repaired["repairSummary"] = (
        "已将答案参数式检查改为真实服务状态操作，并统一为无参数动态 Flag 门禁。"
    )
    return repaired, True


def _normalize_model_spec(generated, fallback, allowed):
    generated = (
        generated.get("spec") if isinstance(generated.get("spec"), dict) else generated
    )
    refined = {
        **fallback,
        **{key: generated[key] for key in allowed if key in generated},
    }
    refined["id"] = _slug(str(refined.get("id") or fallback["id"]))
    refined["name"] = str(refined.get("name") or fallback["name"])[:128]
    refined["description"] = str(refined.get("description") or fallback["description"])[
        :24000
    ]
    refined["category"] = str(refined.get("category") or fallback["category"]).upper()[
        :64
    ]
    try:
        difficulty = int(refined.get("difficulty") or fallback["difficulty"])
    except (TypeError, ValueError):
        difficulty = fallback["difficulty"]
    refined["difficulty"] = max(1, min(5, difficulty))
    for key, item_limit, character_limit in (
        ("objectives", 12, 300),
        ("tags", 20, 64),
    ):
        value = refined.get(key)
        if isinstance(value, list):
            refined[key] = [str(item)[:character_limit] for item in value[:item_limit]]
        else:
            refined[key] = copy.deepcopy(fallback[key])
    for key in ("privileged", "allowPrivileged"):
        if not isinstance(refined.get(key), bool):
            refined[key] = fallback[key]
    refined["image"] = str(fallback["image"])[:256]
    starter_files = refined.get("starterFiles")
    if isinstance(starter_files, list):
        refined["starterFiles"] = []
        for item in starter_files[:100]:
            if not isinstance(item, dict):
                continue
            path = _canonical_package_path(str(item.get("path") or "")[:181])
            if path is None:
                continue
            refined["starterFiles"].append(
                {
                    "path": path,
                    "content": str(item.get("content") or "")[:100000],
                }
            )
    else:
        refined["starterFiles"] = copy.deepcopy(fallback.get("starterFiles") or [])
    for key in PROTECTED_SPEC_FIELDS:
        refined[key] = copy.deepcopy(fallback.get(key, "linux") if key == "runtimeEnvironment" else fallback[key])
    return refined


def _enforce_explicit_public_constraints(spec, baseline, constraints):
    """Keep explicit teacher fields authoritative across model stages."""

    result = copy.deepcopy(spec)
    for constraint_key, spec_key in (
        ("id", "id"),
        ("title", "name"),
        ("description", "description"),
        ("category", "category"),
        ("difficulty", "difficulty"),
        ("objectives", "objectives"),
        ("tags", "tags"),
        ("image", "image"),
        ("privileged", "privileged"),
        ("allowPrivileged", "allowPrivileged"),
        ("interfaces", "interfaces"),
        ("exerciseMode", "exerciseMode"),
        ("runtimeEnvironment", "runtimeEnvironment"),
    ):
        if (
            constraint_key in constraints
            and constraints.get(constraint_key) not in (None, "")
            and spec_key in baseline
        ):
            result[spec_key] = copy.deepcopy(baseline[spec_key])
    batch_topic = str(constraints.get("batchTopic") or "").strip()
    batch_category = _infer_category(batch_topic)
    if batch_topic and batch_category != "GENERAL" and "category" in baseline:
        result["category"] = batch_category
    if batch_topic and "difficulty" in baseline:
        result["difficulty"] = copy.deepcopy(baseline["difficulty"])
    return result


def draft_view(draft, include_private=True):
    from .prepared_drafts import runtime_view
    from .prepared_sources import source_materials
    runtime_challenge = linked_runtime_challenge(draft)
    spec = runtime_spec(draft, runtime_challenge) if runtime_challenge else dict(draft.spec or {})
    if not include_private:
        spec.pop("verificationAnswer", None)
        if isinstance(spec.get("simulation"), dict):
            simulation = copy.deepcopy(spec["simulation"])
            if isinstance(simulation.get("initialState"), dict):
                simulation["initialState"]["private"] = {}
            for objective in simulation.get("objectives") or []:
                objective.pop("conditions", None)
                objective.pop("failureConditions", None)
            spec["simulation"] = simulation
    module = draft.dojo.modules[draft.module_index]
    linked = None
    challenge_id = spec.get("challengeId") or spec.get("id")
    if challenge_id:
        challenge = DojoChallenges.query.filter_by(
            dojo_id=draft.dojo_id, id=str(challenge_id)
        ).first()
        if challenge is not None:
            challenge_module = challenge.module
            linked = {
                "id": challenge.id,
                "challengeId": challenge.challenge_id,
                "name": challenge.name,
                "description": challenge.description,
                "href": f"/{draft.dojo.reference_id}/{challenge_module.id}/{challenge.id}",
                "moduleId": challenge_module.id,
                "moduleName": challenge_module.name,
                "moduleIndex": challenge_module.module_index,
                "required": bool(challenge.required),
                "exerciseMode": challenge.exercise_mode,
                "runtimeEnvironment": challenge.runtime_environment,
                "publicationState": (challenge.data or {}).get("publication_state"),
                "state": challenge.challenge.state,
            }
    return {
        "id": draft.id,
        "dojoId": draft.dojo.reference_id,
        "moduleId": module.id,
        "authorId": draft.author_id,
        "status": ("DRAFT" if (runtime_challenge.data or {}).get("publication_state") == "DRAFT" else "PUBLISHED") if runtime_challenge else draft.status,
        "level": draft.level,
        "brief": draft.brief,
        "constraints": draft.constraints,
        "conversation": draft.conversation,
        "spec": spec,
        "candidates": draft.candidates,
        "validation": {"status": "NOT_APPLICABLE", "checks": []} if runtime_challenge else draft.validation,
        "runtimeManaged": bool(runtime_challenge),
        "revision": draft.revision,
        "publishedChallengeId": draft.published_challenge_id,
        "challenge": linked,
        "runtime": runtime_view(draft),
        "sourceMaterials": source_materials(draft),
        "created": draft.created.isoformat() + "Z",
        "updated": draft.updated.isoformat() + "Z",
    }


def draft_student_preview_view(draft):
    runtime_challenge = linked_runtime_challenge(draft)
    spec = runtime_spec(draft, runtime_challenge) if runtime_challenge else draft.spec if isinstance(draft.spec, dict) else {}
    module = draft.dojo.modules[draft.module_index]
    question = {
        "name": spec.get("name") or "未命名题目",
        "description": spec.get("description") or "",
        "category": spec.get("category"),
        "difficulty": spec.get("difficulty"),
        "objectives": copy.deepcopy(spec.get("objectives") or []),
        "tags": copy.deepcopy(spec.get("tags") or []),
        "required": bool(spec.get("required", True)),
        "exerciseMode": spec.get("exerciseMode") or spec.get("mode") or "CONTAINER",
        "interfaces": copy.deepcopy(spec.get("interfaces") or []),
        "hintPolicy": copy.deepcopy(spec.get("hintPolicy") or DEFAULT_HINT_POLICY),
        "rubric": copy.deepcopy(spec.get("rubric") or DEFAULT_RUBRIC),
    }
    return {
        "id": draft.id,
        "studentSafe": True,
        "course": {
            "id": draft.dojo.reference_id,
            "name": draft.dojo.name,
        },
        "module": {
            "id": module.id,
            "name": module.name,
        },
        "question": question,
    }


def catalog_item_view(dojo_challenge, include_private=False):
    profile = _profile_for(dojo_challenge)
    result = {
        "challengeId": dojo_challenge.challenge_id,
        "id": dojo_challenge.id,
        "name": dojo_challenge.name,
        "description": dojo_challenge.description,
        "dojoId": dojo_challenge.dojo.reference_id,
        "moduleId": dojo_challenge.module.id,
        "required": dojo_challenge.required,
        "image": dojo_challenge.image,
        "runtimeEnvironment": dojo_challenge.runtime_environment,
        "runtimeLabel": runtime_profile(dojo_challenge.runtime_environment).label,
        "exerciseMode": normalize_exercise_mode(dojo_challenge.exercise_mode),
        "category": profile.category
        if profile
        else _infer_category(dojo_challenge.description or ""),
        "difficulty": profile.difficulty
        if profile
        else min(5, dojo_challenge.challenge_index + 1),
        "objectives": profile.objectives if profile else [],
        "tags": profile.tags if profile else [],
        "rubric": profile.rubric if profile else DEFAULT_RUBRIC,
        "hintPolicy": copy.deepcopy(DEFAULT_HINT_POLICY),
        "packageDigest": profile.package_digest if profile else None,
        "validation": profile.validation if profile else None,
        "version": profile.version if profile else 1,
    }
    if include_private:
        result["package"] = profile.package if profile else {}
    return result
