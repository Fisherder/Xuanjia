"""AST and static preflight checks for starter files and runtime contracts."""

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
    HTTP_SERVER_PUBLIC_ATTRIBUTES,
    ORACLE_SERVICE_PATTERN,
    SOURCE_RUNTIME_ENTRY_LIMIT,
    SOURCE_RUNTIME_FILE_BYTES,
    _canonical_package_path,
    _invents_source_report_protocol,
    _is_source_native_spec,
    _starter_files,
)
from .authoring_contracts import (
    PRIVATE_FLAG_PATH_PATTERN,
    PYTHON_MUTATING_PATH_METHODS,
    _normalize_oracle_contract,
    _normalize_runtime_contract,
)

def _source_runtime_static_diagnostics(source):
    if source is None or not bool(getattr(source, "importable", False)):
        return ["源题不可导入"]
    source_path = getattr(source, "path", None)
    if not source_path:
        return ["源题目录不可读取"]
    root = pathlib.Path(source_path)
    if not root.is_dir():
        return ["源题目录不可读取"]
    launchers = [
        path
        for path in (root / ".init", root / "init", root / ".setup")
        if path.is_file()
    ]
    entrypoints = set()
    image_entrypoints = set()
    python_command = re.compile(
        r"(?m)\bpython(?:3(?:\.\d+)?)?\b(?:\s+-[A-Za-z]+)*\s+"
        r"[\"']?(?P<path>(?:/challenge/)?[A-Za-z0-9_./-]+\.py)"
    )
    challenge_path = re.compile(
        r"(?P<path>/challenge/[A-Za-z0-9_./-]+\.py)\b"
    )
    diagnostics = []
    for launcher in launchers:
        try:
            content = launcher.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            diagnostics.append(f"启动文件 {launcher.name} 无法读取")
            continue
        if content.startswith(("#!/usr/bin/python", "#!/usr/bin/env python")):
            entrypoints.add(launcher)
        for pattern in (python_command, challenge_path):
            for match in pattern.finditer(content):
                value = match.group("path").removeprefix("/challenge/")
                relative = pathlib.PurePosixPath(value)
                if ".." in relative.parts:
                    diagnostics.append(f"启动文件引用了不安全路径 {value}")
                    continue
                if relative.is_absolute():
                    image_entrypoints.add(value)
                    continue
                entrypoints.add(root.joinpath(*relative.parts))
    if not launchers:
        for path in sorted(root.rglob("*")):
            if len(entrypoints) >= SOURCE_RUNTIME_ENTRY_LIMIT:
                break
            if not path.is_file():
                continue
            try:
                with path.open(encoding="utf-8") as stream:
                    first_line = stream.readline(256)
            except (OSError, UnicodeError):
                continue
            if first_line.startswith(("#!/usr/bin/python", "#!/usr/bin/env python")):
                entrypoints.add(path)
    for entrypoint in sorted(entrypoints)[:SOURCE_RUNTIME_ENTRY_LIMIT]:
        try:
            relative = entrypoint.relative_to(root)
        except ValueError:
            diagnostics.append("启动文件引用超出源题目录")
            continue
        if not entrypoint.is_file():
            diagnostics.append(f"启动入口 {relative.as_posix()} 不存在")
            continue
        try:
            size = entrypoint.stat().st_size
            if size > SOURCE_RUNTIME_FILE_BYTES:
                diagnostics.append(f"启动入口 {relative.as_posix()} 超出静态检查大小限制")
                continue
            content = entrypoint.read_text(encoding="utf-8")
            ast.parse(content, filename=relative.as_posix())
        except (OSError, UnicodeError):
            diagnostics.append(f"启动入口 {relative.as_posix()} 无法读取")
        except SyntaxError as exception:
            diagnostics.append(
                f"启动入口 {relative.as_posix()} 存在 Python 语法错误"
                f"（第 {exception.lineno or 0} 行）"
            )
    if image_entrypoints:
        from .runtime_source import image_entrypoint_diagnostics
        diagnostics.extend(image_entrypoint_diagnostics(getattr(source, 'image', None), image_entrypoints))
    return diagnostics


def _candidate_source_runtime_static_diagnostics(candidate):
    if (candidate or {}).get("origin") != "PLATFORM_CATALOG":
        return []
    challenge_id = (candidate or {}).get("challengeId")
    if not challenge_id:
        return ["题库候选缺少源题标识"]
    source = DojoChallenges.query.filter_by(challenge_id=challenge_id).first()
    return _source_runtime_static_diagnostics(source)


def _python_static_string(node, constants):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _python_static_string(node.left, constants)
        right = _python_static_string(node.right, constants)
        if left is not None and right is not None:
            return left + right
    return None


def _python_module_string_constants(tree):
    constants = {}
    for node in tree.body:
        targets = []
        value = None
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        if value is None:
            continue
        literal = _python_static_string(value, constants)
        if literal is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                constants[target.id] = literal
    return constants


def _python_path_constructor_value(node, constants):
    if not isinstance(node, ast.Call) or not node.args:
        return None
    function = node.func
    if (
        isinstance(function, ast.Name)
        and function.id in {"Path", "PurePath", "PurePosixPath"}
    ) or (
        isinstance(function, ast.Attribute)
        and function.attr in {"Path", "PurePath", "PurePosixPath"}
    ):
        return _python_static_string(node.args[0], constants)
    return None


def _python_mutated_starter_paths(tree, starter_paths):
    """Return immutable starter files a Python runtime attempts to mutate."""

    constants = _python_module_string_constants(tree)
    mutated = set()

    def record(value):
        canonical = _canonical_package_path(value) if value is not None else None
        if canonical in starter_paths:
            mutated.add(canonical)

    def keyword_value(call, name):
        return next(
            (keyword.value for keyword in call.keywords if keyword.arg == name),
            None,
        )

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Name) and function.id == "open":
            path_node = node.args[0] if node.args else keyword_value(node, "file")
            mode_node = (
                node.args[1] if len(node.args) > 1 else keyword_value(node, "mode")
            )
            mode = _python_static_string(mode_node, constants) if mode_node else "r"
            if mode and any(marker in mode for marker in "wax+"):
                record(_python_static_string(path_node, constants))
            continue
        if not isinstance(function, ast.Attribute):
            continue
        method = function.attr
        path_value = _python_path_constructor_value(function.value, constants)
        if method == "open" and path_value is not None:
            mode_node = node.args[0] if node.args else keyword_value(node, "mode")
            mode = _python_static_string(mode_node, constants) if mode_node else "r"
            if mode and any(marker in mode for marker in "wax+"):
                record(path_value)
        elif method in PYTHON_MUTATING_PATH_METHODS and path_value is not None:
            record(path_value)
            if method in {"rename", "replace"} and node.args:
                record(_python_static_string(node.args[0], constants))
        elif (
            isinstance(function.value, ast.Name)
            and function.value.id == "os"
            and method in {"remove", "replace", "rename", "truncate", "unlink"}
        ):
            if node.args:
                record(_python_static_string(node.args[0], constants))
            if method in {"replace", "rename"} and len(node.args) > 1:
                record(_python_static_string(node.args[1], constants))
        elif (
            isinstance(function.value, ast.Name)
            and function.value.id == "os"
            and method == "open"
            and node.args
        ):
            flags = ast.unparse(node.args[1]) if len(node.args) > 1 else ""
            if re.search(r"\bO_(?:APPEND|CREAT|RDWR|TRUNC|WRONLY)\b", flags):
                record(_python_static_string(node.args[0], constants))
    return sorted(mutated)


def _text_runtime_mutated_starter_paths(content, interpreter, starter_paths):
    """Bounded fallback for common Bash and Node mutation APIs."""

    if interpreter not in {"bash", "node"}:
        return []
    mutated = []
    for path in starter_paths:
        alternatives = rf"(?:\./|/challenge/)?{re.escape(path)}"
        if interpreter == "bash":
            pattern = (
                rf"(?:>>?\s*|\b(?:rm|truncate)\s+(?:-[^\s]+\s+)*)"
                rf"{alternatives}(?![\w./-])"
            )
        else:
            pattern = (
                rf"\b(?:appendFile|rename|truncate|unlink|writeFile)(?:Sync)?\s*\(\s*"
                rf"['\"]{alternatives}['\"]"
            )
        if re.search(pattern, content):
            mutated.append(path)
    return mutated


def _runtime_references_private_flag(content, interpreter, tree=None):
    if tree is not None:
        return any(
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and PRIVATE_FLAG_PATH_PATTERN.search(node.value)
            for node in ast.walk(tree)
        )
    if interpreter == "bash":
        searchable = "\n".join(line.split("#", 1)[0] for line in content.splitlines())
    elif interpreter == "node":
        searchable = re.sub(r"/\*.*?\*/|//[^\n]*", "", content, flags=re.DOTALL)
    else:
        searchable = content
    return bool(PRIVATE_FLAG_PATH_PATTERN.search(searchable))


def _runtime_contract_diagnostics(spec, normalized):
    raw_contract = spec.get("runtimeContract")
    raw_services = (
        raw_contract.get("services")
        if isinstance(raw_contract, dict)
        and isinstance(raw_contract.get("services"), list)
        else None
    )
    if raw_services is None:
        return ["运行合约 services 必须是列表"]
    diagnostics = []
    services = normalized.get("services") or []
    if not 0 <= len(raw_services) <= 4 or len(services) != len(raw_services):
        diagnostics.append("运行合约含有被规范化器拒绝或超出上限的服务")
        return diagnostics
    starter_files = {
        str(item.get("path")): str(item.get("content") or "")
        for item in _starter_files(spec)
        if isinstance(item, dict) and item.get("path")
    }
    local_modules = {
        pathlib.PurePosixPath(path).stem
        for path in starter_files
        if path.endswith(".py")
    }
    local_modules.update(
        pathlib.PurePosixPath(path).parts[0]
        for path in starter_files
        if pathlib.PurePosixPath(path).parts
    )
    raw_names = [
        str(item.get("name") or f"service-{index + 1}")[:64]
        for index, item in enumerate(raw_services)
        if isinstance(item, dict)
    ]
    if any(not ORACLE_SERVICE_PATTERN.fullmatch(name) for name in raw_names) or len(
        set(raw_names)
    ) != len(raw_names):
        diagnostics.append("运行服务名称必须唯一且只含安全的字母数字标识")
    generated_custom = bool(
        spec.get("mode") == "GENERATE_CUSTOM" and not spec.get("manualAuthoring")
    )
    starter_paths = set(starter_files)
    for index, (raw, service) in enumerate(zip(raw_services, services), 1):
        if not isinstance(raw, dict):
            diagnostics.append(f"服务 {index} 不是对象")
            continue
        raw_arguments = raw.get("arguments") or []
        if (
            not isinstance(raw_arguments, list)
            or len(raw_arguments) > 16
            or any("\x00" in str(argument) for argument in raw_arguments)
            or len(service.get("arguments") or []) != len(raw_arguments)
        ):
            diagnostics.append(f"服务 {index} 的参数不符合受限运行合约")
        raw_port = raw.get("port")
        if raw_port is not None and (
            not isinstance(raw_port, int)
            or isinstance(raw_port, bool)
            or not 1024 <= raw_port <= 65535
            or service.get("port") != raw_port
        ):
            diagnostics.append(f"服务 {index} 使用无效或特权端口")
        entrypoint = service["entrypoint"]
        content = starter_files.get(entrypoint)
        if content is None:
            diagnostics.append(f"服务 {index} 引用不存在的 starter file")
            continue
        interpreter = service["interpreter"]
        if interpreter not in runtime_profile(spec.get("runtimeEnvironment")).interpreters:
            diagnostics.append(f"服务 {index} 的解释器与所选运行环境不兼容")
        environment_dependency = (
            re.search(r"\bos\s*\.\s*(?:environ|getenv)\b", content)
            or re.search(
                r"\bfrom\s+os\s+import\s+[^\n]*(?:environ|getenv)\b",
                content,
            )
            or (interpreter == "node" and re.search(r"\bprocess\s*\.\s*env\b", content))
            or (
                interpreter == "bash"
                and re.search(
                    r"\$(?:\{)?[A-Za-z_][A-Za-z0-9_]*(?:\})?",
                    content,
                )
            )
        )
        if environment_dependency:
            diagnostics.append(f"服务 {index} 依赖运行合约不会注入的题目环境变量")
        if generated_custom and interpreter != "python3" and _runtime_references_private_flag(
            content, interpreter
        ):
            diagnostics.append(
                f"服务 {index} 直接引用平台私有 Flag 路径；题目服务与学生同为非特权用户，"
                "目标状态必须与 Flag 签发解耦"
            )
        text_mutations = _text_runtime_mutated_starter_paths(
            content, interpreter, starter_paths
        )
        if generated_custom and text_mutations:
            diagnostics.append(
                f"服务 {index} 会修改受完整性保护的 starter file："
                + "、".join(text_mutations[:8])
            )
        if interpreter != "python3":
            continue
        try:
            tree = ast.parse(content, filename=entrypoint)
        except SyntaxError:
            diagnostics.append(f"服务 {index} 的 Python 入口存在语法错误")
            continue
        if generated_custom and _runtime_references_private_flag(
            content, interpreter, tree
        ):
            diagnostics.append(
                f"服务 {index} 直接引用平台私有 Flag 路径；题目服务与学生同为非特权用户，"
                "目标状态必须与 Flag 签发解耦"
            )
        python_mutations = _python_mutated_starter_paths(tree, starter_paths)
        if generated_custom and python_mutations:
            diagnostics.append(
                f"服务 {index} 会修改受完整性保护的 starter file："
                + "、".join(python_mutations[:8])
            )
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".", 1)[0])
        unavailable = sorted(
            module
            for module in imports
            if module not in sys.stdlib_module_names and module not in local_modules
        )
        if unavailable:
            diagnostics.append(
                f"服务 {index} 依赖未声明的第三方 Python 模块："
                + "、".join(unavailable[:8])
            )
        http_server_aliases = {"http.server"}
        invalid_http_attributes = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "http.server":
                        http_server_aliases.add(alias.asname or "http.server")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "http":
                    for alias in node.names:
                        if alias.name == "server":
                            http_server_aliases.add(alias.asname or "server")
                elif node.module == "http.server":
                    for alias in node.names:
                        if (
                            alias.name != "*"
                            and alias.name not in HTTP_SERVER_PUBLIC_ATTRIBUTES
                        ):
                            invalid_http_attributes.add(alias.name)
            elif isinstance(node, ast.Attribute):
                owner = None
                if isinstance(node.value, ast.Name):
                    owner = node.value.id
                elif isinstance(node.value, ast.Attribute) and isinstance(
                    node.value.value, ast.Name
                ):
                    owner = f"{node.value.value.id}.{node.value.attr}"
                if (
                    owner in http_server_aliases
                    and node.attr not in HTTP_SERVER_PUBLIC_ATTRIBUTES
                ):
                    invalid_http_attributes.add(node.attr)
        if invalid_http_attributes:
            diagnostics.append(
                f"服务 {index} 引用了不存在或不受支持的 http.server 属性："
                + "、".join(sorted(invalid_http_attributes)[:8])
            )
        port = service.get("port")
        if port is not None and not (
            re.search(rf"(?<!\d){port}(?!\d)", content)
            or str(port) in (service.get("arguments") or [])
        ):
            diagnostics.append(f"服务 {index} 声明的端口未出现在入口实现或启动参数中")
    return diagnostics


def _public_private_flag_path_claims(spec):
    """Return learner-facing claims that expose a platform-private Flag path.

    Generated challenges prove completion through a live state transition and
    let the platform-owned ``/challenge/check`` mint the session Flag.  A model
    must therefore never tell learners to read, reset, or submit ``/flag`` (or
    one of its historical aliases), even when the runtime implementation itself
    has already been repaired.  Keep explicit negative architecture statements
    out of the result so reviewer explanations such as "不得读取 /flag.txt" do
    not become false positives.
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
    claims = []
    # A bare ASCII period may be part of ``/flag.txt``; only treat it as a
    # sentence boundary when followed by whitespace or end-of-input.
    for segment in re.split(
        r"(?<=[。！？；!?;])|\.(?=\s|$)|\n+", public_copy
    ):
        segment = segment.strip()
        if not segment:
            continue
        matches = list(PRIVATE_FLAG_PATH_PATTERN.finditer(segment))
        if not matches:
            continue
        positive_matches = []
        for match in matches:
            before = segment[max(0, match.start() - 64) : match.start()]
            negative = re.search(
                r"(?i)(?:不(?:会|应|得|要|可|再)?|无需|禁止|避免|"
                r"never|must\s+not|do(?:es)?\s+not|should\s+not)"
                r"[^。！？；.!?;\n]{0,36}$",
                before,
            )
            if not negative:
                positive_matches.append(match.group(0))
        if positive_matches:
            claims.append(
                {
                    "segment": segment[:240],
                    "paths": list(dict.fromkeys(positive_matches)),
                }
            )
    return claims


def _private_solution_runtime_diagnostics(spec, runtime_contract):
    private_solution = spec.get("privateSolution")
    if not isinstance(private_solution, dict):
        return []
    solution_text = json.dumps(private_solution, ensure_ascii=False, sort_keys=True)
    diagnostics = []
    for service in runtime_contract.get("services") or []:
        interpreter = re.escape(str(service.get("interpreter") or ""))
        entrypoint = re.escape(str(service.get("entrypoint") or ""))
        manual_start = re.search(
            rf"(?i)(?:^|[\s`'\"]){interpreter}(?:\s+-\S+)*\s+"
            rf"(?:/challenge/|\./)?{entrypoint}(?:[\s`'\"&;]|$)",
            solution_text,
        )
        if manual_start:
            diagnostics.append(
                f"私有解法手动启动已由平台自动启动的服务 {service['name']}"
            )
    return diagnostics


def _public_protected_disclosures(spec):
    public_material = "\n".join(
        [
            str(spec.get("name") or ""),
            str(spec.get("description") or ""),
            *[
                str(item.get("content") or "")
                for item in _starter_files(spec)
                if isinstance(item, dict)
            ],
        ]
    )
    protected = {
        str(spec.get("verificationAnswer") or "").strip(),
        *[
            str(value).strip()
            for value in (
                (spec.get("privateSolution") or {}).get("protectedFacts") or {}
            ).values()
        ],
    }
    return [
        literal
        for literal in protected
        if len(literal) >= 4 and literal in public_material
    ]


def _oracle_assertion_accepts_literal(assertion, candidate):
    """Evaluate the bounded assertion forms used by the generated Flag Gate."""

    operator = str(assertion.get("operator") or "")
    expected = assertion.get("value")
    if operator == "equals":
        return candidate == expected
    if operator == "not_equals":
        return candidate != expected
    if operator == "contains":
        try:
            return expected in candidate
        except TypeError:
            return False
    if operator == "one_of":
        return isinstance(expected, list) and candidate in expected
    return False


def _python_static_request_paths(test, constants):
    """Return literal request paths used by an equality branch."""

    def request_path_expression(node):
        return (
            isinstance(node, ast.Name)
            and node.id.lower() in {"path", "request_path", "request_uri"}
        ) or (
            isinstance(node, ast.Attribute)
            and node.attr.lower() in {"path", "request_path", "request_uri"}
        )

    paths = set()
    for node in ast.walk(test):
        if not isinstance(node, ast.Compare):
            continue
        operands = [node.left, *node.comparators]
        for index, operator in enumerate(node.ops):
            if not isinstance(operator, ast.Eq):
                continue
            left, right = operands[index], operands[index + 1]
            for path_node, value_node in ((left, right), (right, left)):
                if not request_path_expression(path_node):
                    continue
                value = _python_static_string(value_node, constants)
                if isinstance(value, str) and value.startswith("/"):
                    paths.add(value)
    return sorted(paths)


def _python_assignment_gate_fields(statement, aliases):
    """Return Flag Gate fields satisfied by one literal assignment."""

    if isinstance(statement, ast.Assign):
        targets = statement.targets
        value_node = statement.value
    elif isinstance(statement, ast.AnnAssign):
        targets = [statement.target]
        value_node = statement.value
    else:
        return set()
    if value_node is None:
        return set()
    try:
        candidate = ast.literal_eval(value_node)
    except (ValueError, TypeError, SyntaxError):
        return set()

    target_names = set()
    for target in targets:
        if isinstance(target, ast.Name):
            target_names.add(target.id)
        elif isinstance(target, ast.Attribute):
            target_names.add(target.attr)
        elif isinstance(target, ast.Subscript):
            key_node = target.slice
            if isinstance(key_node, ast.Constant) and isinstance(key_node.value, str):
                target_names.add(key_node.value)

    matched = set()
    for target_name in target_names:
        normalized = re.sub(r"[^a-z0-9]", "", target_name.lower())
        for field, assertions in aliases.get(normalized, []):
            concrete = [
                assertion
                for assertion in assertions
                if assertion.get("operator") != "exists"
            ]
            if concrete and all(
                _oracle_assertion_accepts_literal(assertion, candidate)
                for assertion in concrete
            ):
                matched.add(field)
    return matched


def _unguarded_python_gate_assignments(statements, aliases):
    """Find terminal gate assignments without an additional learner action."""

    matched = set()
    for statement in statements:
        matched.update(_python_assignment_gate_fields(statement, aliases))
        # Exceptions and context managers do not add a learner-controlled
        # predicate. Nested if/match/loop blocks do, so deliberately do not
        # descend into those branches.
        if isinstance(statement, (ast.With, ast.AsyncWith)):
            matched.update(
                _unguarded_python_gate_assignments(statement.body, aliases)
            )
        elif isinstance(statement, ast.Try):
            matched.update(
                _unguarded_python_gate_assignments(statement.body, aliases)
            )
            matched.update(
                _unguarded_python_gate_assignments(statement.orelse, aliases)
            )
            matched.update(
                _unguarded_python_gate_assignments(statement.finalbody, aliases)
            )
    return matched


def _static_route_completion_shortcuts(spec):
    """Detect source-visible, one-request completion shortcuts.

    A generated service may expose a stable discovery endpoint, but a literal
    GET path in learner-readable source must not itself flip the exact field
    used by the private Flag Gate. A second input-dependent action (for
    example replaying a per-process nonce) remains valid because the terminal
    assignment then lives behind an additional predicate.
    """

    oracle = _normalize_oracle_contract(
        spec.get("oracleContract"), spec.get("oracleContract")
    )
    assertions_by_field = {}
    for assertion in oracle.get("assertions") or []:
        assertions_by_field.setdefault(str(assertion.get("field") or ""), []).append(
            assertion
        )
    aliases = {}

    def add_alias(alias, field):
        normalized = re.sub(r"[^a-z0-9]", "", str(alias or "").lower())
        assertions = assertions_by_field.get(field) or []
        if normalized and assertions:
            aliases.setdefault(normalized, []).append((field, assertions))

    for field in oracle.get("requiredFields") or []:
        field = str(field)
        add_alias(field, field)
    for binding in oracle.get("liveBindings") or []:
        field = str(binding.get("field") or "")
        add_alias(binding.get("selector"), field)
    if not aliases:
        return []

    shortcuts = []
    for item in _starter_files(spec):
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(str(item.get("content") or ""))
        except SyntaxError:
            continue
        constants = _python_module_string_constants(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            request_paths = _python_static_request_paths(node.test, constants)
            if not request_paths:
                continue
            fields = _unguarded_python_gate_assignments(node.body, aliases)
            for request_path in request_paths:
                for field in fields:
                    shortcuts.append(
                        {"file": path, "path": request_path, "field": field}
                    )
    return shortcuts


def _student_file_protocol_findings(spec):
    """Detect answer/Flag protocols that must never live in learner files.

    Custom challenge services may expose observable completion state for the
    private Flag Gate, but they must not carry a readable answer constant or
    return a Flag themselves. The platform-owned `/challenge/check` process is
    the only component allowed to mint the per-session dynamic Flag.
    """

    contents = [
        str(item.get("content") or "")
        for item in _starter_files(spec)
        if isinstance(item, dict)
    ]
    findings = []
    answer_assignment = re.compile(
        r"(?im)^\s*(?:correct|expected|secret|target)_"
        r"(?:shift|answer|key|password|plaintext|token|payload)\s*=\s*"
        r"(?:[-+]?\d+(?:\.\d+)?|true|false|null|none|['\"][^'\"\n]{1,512}['\"])\s*;?\s*$"
    )
    if any(answer_assignment.search(content) for content in contents):
        findings.append(
            {
                "id": "det-starter-answer-disclosure",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "STARTERFILES",
                "message": "学生可见 starter file 硬编码了可直接读取的正确答案、密钥或目标值。",
                "recommendation": (
                    "重建题目服务：运行时在内存中产生隐藏样本，只通过题目行为暴露"
                    "必要观察；学生文件不得含正确答案常量。"
                ),
            }
        )
    starter_flag_protocol = re.compile(
        r"(?is)(?:pwn\.college\s*\{|['\"]flag['\"]\s*:|"
        r"/api/(?:flag|verify)[^\n]{0,240}['\"]flag['\"]\s*:|"
        r"(?m:^\s*(?:[A-Z][A-Z0-9_]*_)?FLAG\s*=)|"
        r"flag\s*\{|"
        r"\b(?:return|send|write)\w*\s*\([^\n]{0,240}\bflag\b)"
    )
    if any(starter_flag_protocol.search(content) for content in contents):
        findings.append(
            {
                "id": "det-starter-flag-protocol",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "STARTERFILES",
                "message": "学生可见题目服务嵌入或直接返回了 Flag 协议。",
                "recommendation": (
                    "服务只暴露可观察完成状态；由平台私有 Flag Gate 核验该状态，"
                    "并仅通过 `/challenge/check` 返回本次会话的动态 Flag。"
                ),
            }
        )
    static_shortcuts = _static_route_completion_shortcuts(spec)
    if static_shortcuts:
        examples = "、".join(
            f"{item['file']}:{item['path']}→{item['field']}"
            for item in static_shortcuts[:4]
        )
        findings.append(
            {
                "id": "det-static-route-completion",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "STARTERFILES",
                "message": (
                    "学生可读源码包含一次静态请求即可直接满足 Flag Gate 的捷径："
                    + examples
                ),
                "recommendation": (
                    "整体重建题目闭环：启动时生成实例专属样本，让学生先通过漏洞"
                    "获得证据，再用第二个输入相关操作触发完成状态；固定路由本身"
                    "不得直接翻转验收字段。"
                ),
            }
        )
    return findings


def _spec_searchable_text(spec):
    parts = [
        spec.get("name"),
        spec.get("category"),
        spec.get("description"),
        " ".join(str(item) for item in spec.get("objectives") or []),
        " ".join(str(item) for item in spec.get("tags") or []),
        json.dumps(spec.get("implementation") or {}, ensure_ascii=False, sort_keys=True),
        json.dumps(spec.get("authoringPlan") or {}, ensure_ascii=False, sort_keys=True),
    ]
    return "\n".join(str(part or "") for part in parts)


def _requests_native_pwn_mechanic(spec):
    searchable = "\n".join(str(value or "") for value in [
        spec.get("name"), spec.get("description"), *(spec.get("objectives") or [])
    ])
    mechanic = re.compile(
        r"栈溢出|缓冲区溢出|堆溢出|(?:覆盖|改写|劫持).{0,8}返回地址|"
        r"返回地址.{0,8}(?:覆盖|改写|劫持)|控制流(?:劫持|利用)|"
        r"\b(?:ret2\w*|rop|shellcode|pwn)\b|"
        r"(?:stack|buffer|heap)\s+overflow|binary\s+exploit|"
        r"(?:overwrite|hijack).{0,16}(?:return\s+address|control[-\s]?flow)|"
        r"(?:return\s+address|control[-\s]?flow).{0,16}(?:overwrite|hijack)",
        re.I,
    )
    for clause in re.split(r"[。；;\n，,]", searchable):
        for match in mechanic.finditer(clause):
            prefix = clause[max(0, match.start() - 24):match.start()]
            if not re.search(r"(?:不需要|不要求|不涉及|不包含|不进行|禁止|无需|无须|不是|without|not\s+(?:perform|include|require)).{0,12}$", prefix, re.I):
                return True
    return False


def _native_pwn_artifact_diagnostics(spec):
    if not _requests_native_pwn_mechanic(spec):
        return []
    files = [
        item
        for item in _starter_files(spec)
        if isinstance(item, dict) and item.get("path")
    ]
    text = "\n".join(
        "\n".join(
            (
                str(item.get("path") or ""),
                str(item.get("content") or ""),
            )
        )
        for item in files
    )
    runtime_text = json.dumps(
        spec.get("runtimeContract") or {}, ensure_ascii=False, sort_keys=True
    )
    combined = f"{_spec_searchable_text(spec)}\n{text}\n{runtime_text}"
    c_sources = [
        item
        for item in files
        if str(item.get("path") or "").lower().endswith(".c")
    ]
    c_text = "\n".join(str(item.get("content") or "") for item in c_sources)
    has_native_source = bool(
        c_sources
        and re.search(
            r"\b(?:char|uint8_t|unsigned\s+char)\s+\w+\s*\[\s*\d+\s*\]|"
            r"\b(?:gets|strcpy|strcat|scanf|read|recv|memcpy)\s*\(",
            c_text,
            re.I,
        )
    )
    has_compile_flow = bool(
        re.search(r"\bgcc\b|\bclang\b|\bmake\b", combined, re.I)
        and re.search(
            r"-fno-stack-protector|-no-pie|-z\s+execstack|m32|"
            r"no[-_ ]?stack[-_ ]?protector",
            combined,
            re.I,
        )
    )
    simulated_outcome = bool(
        re.search(
            r"solution\.json|/home/hacker/solution\.json|"
            r"\b(?:pwned|accepted|success|verified)\b\s*[:=]\s*(?:true|false)|"
            r"POST\s+/overflow",
            combined,
            re.I,
        )
    )
    diagnostics = []
    if not has_native_source:
        diagnostics.append("缺少学生可交互的 C/C++ 原生漏洞源码")
    if not has_compile_flow:
        diagnostics.append("缺少把原生漏洞编译为可运行二进制的自包含构建流程")
    if simulated_outcome:
        diagnostics.append("使用 JSON/布尔状态或普通 HTTP 字段模拟 PWN 完成结果")
    return diagnostics


def _deterministic_preflight_findings(spec, constraints=None):
    findings = []
    constraints = constraints if isinstance(constraints, dict) else {}
    try:
        batch_count = int(constraints.get("batchCount") or 1)
    except (TypeError, ValueError):
        batch_count = 1
    if batch_count > 1:
        chinese_count = {2: "二两", 3: "三", 4: "四", 5: "五"}.get(
            batch_count, ""
        )
        count_pattern = (
            rf"(?:{batch_count}|[{chinese_count}])"
            if chinese_count
            else str(batch_count)
        )
        public_text = "\n".join(
            [
                str(spec.get("name") or ""),
                str(spec.get("description") or ""),
                " ".join(str(item) for item in spec.get("objectives") or []),
                " ".join(str(item) for item in spec.get("tags") or []),
            ]
        )
        composite_batch = re.search(
            count_pattern
            + r"\s*(?:个|道)?\s*(?:关卡?|小问|子题|题目|任务)(?:线|链)?"
            + rf"|\b{batch_count}\s+(?:gates?|questions?|subtasks?|challenges?)\b",
            public_text,
            re.IGNORECASE,
        )
        if composite_batch:
            findings.append(
                {
                    "id": "det-batch-collapsed-into-one",
                    "status": "OPEN",
                    "severity": "CRITICAL",
                    "stage": "BATCH",
                    "message": (
                        f"本调用只应生成批次中的第 {constraints.get('batchIndex')} 道独立题，"
                        f"但公开题目仍把整批 {batch_count} 道实现成了一题内的复合任务。"
                    ),
                    "recommendation": (
                        "删除整批题量和内部多关结构，只保留当前 batchIndex 与 batchTopic "
                        "对应的一道可独立发布、独立运行和独立取得动态 Flag 的题目。"
                    ),
                }
            )
    source_native = _is_source_native_spec(spec)
    manual_answer_gate = bool(
        spec.get("manualAuthoring") and spec.get("verificationAnswer")
    )
    model_build_started = bool(spec.get("implementation") or spec.get("authoringPlan"))
    disclosures = _public_protected_disclosures(spec)
    if disclosures:
        findings.append(
            {
                "id": "det-public-secret",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "DISCLOSURE",
                "message": "学生可见题面或 starter file 包含服务端受保护事实。",
                "recommendation": "删除公开材料中的受保护字面量，并改为由实验行为产生可观察证据。",
            }
        )
    if spec.get("exerciseMode") in {"SIMULATION", "HYBRID"}:
        diagnostics = scenario_diagnostics(spec.get("simulation"))
        if diagnostics:
            findings.append(
                {
                    "id": "det-simulation-schema",
                    "status": "OPEN",
                    "severity": "CRITICAL",
                    "stage": "SIMULATION",
                    "message": "结构化模拟场景未通过安全 DSL 校验："
                    + "；".join(diagnostics[:8]),
                    "recommendation": "只使用允许的状态、动作、条件、效果和视图声明重新生成场景。",
                }
            )
            return findings
        scenario = prepare_scenario(spec["simulation"])
        if spec.get("exerciseMode") == "SIMULATION" and scenario[
            "completionPolicy"
        ] not in {"OBJECTIVES", "EITHER"}:
            findings.append(
                {
                    "id": "det-simulation-completion",
                    "status": "OPEN",
                    "severity": "HIGH",
                    "stage": "SIMULATION",
                    "message": "纯模拟题不能依赖隐藏的 Flag 完成策略。",
                    "recommendation": "将 completionPolicy 改为 OBJECTIVES 或 EITHER。",
                }
            )
        reachability = verify_scenario_reachability(scenario)
        if not reachability["reachable"]:
            findings.append(
                {
                    "id": "det-simulation-reachability",
                    "status": "OPEN",
                    "severity": "CRITICAL",
                    "stage": "SIMULATION",
                    "message": (
                        "确定性状态空间搜索未找到在 maxTurns 内完成所有必需目标的路径"
                        f"（已检查 {reachability['exploredStates']} 个状态）。"
                    ),
                    "recommendation": "修正动作前置条件、状态效果、目标条件或回合上限。",
                }
            )
        if not scenario.get("views"):
            findings.append(
                {
                    "id": "det-simulation-views",
                    "status": "OPEN",
                    "severity": "HIGH",
                    "stage": "SIMULATION",
                    "message": "模拟题没有学生可观察的安全视图。",
                    "recommendation": "至少绑定一个 topology、metrics、table、timeline、spectrum 或 state 视图。",
                }
            )
        if spec.get("exerciseMode") == "SIMULATION":
            return findings
    if spec.get("mode") == "GENERATE_CUSTOM" and model_build_started:
        findings.extend(_student_file_protocol_findings(spec))
        public_flag_path_claims = _public_private_flag_path_claims(spec)
        if public_flag_path_claims and not manual_answer_gate:
            exposed_paths = list(
                dict.fromkeys(
                    path
                    for claim in public_flag_path_claims
                    for path in claim.get("paths") or []
                )
            )
            findings.append(
                {
                    "id": "det-public-private-flag-path",
                    "status": "OPEN",
                    "severity": "CRITICAL",
                    "stage": "PUBLICSPEC",
                    "message": (
                        "学生可见题面要求访问平台私有 Flag 路径："
                        + "、".join(exposed_paths[:4])
                        + "；这与实时状态门禁的实际运行方式不一致。"
                    ),
                    "recommendation": (
                        "删除公开题面和学习目标中的私有 Flag 路径；让学生通过真实"
                        "题目操作改变可观察完成状态，再无参数运行 `/challenge/check` "
                        "取得本次会话的动态 Flag。"
                    ),
                }
            )
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and not source_native
        and not manual_answer_gate
    ):
        generated_check_text = "\n".join(
            (
                str(spec.get("description") or ""),
                json.dumps(
                    spec.get("privateSolution") or {},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            )
        )
        # FLAG_GATE_V1 validates live service state and its injected checker
        # intentionally takes no learner answer. An argument in the published
        # solve path is therefore a deterministic contract mismatch, not a
        # matter for a probabilistic reviewer to debate.
        check_with_answer = bool(
            re.search(
                r"/challenge/check\s+(?:<[^>\n]{1,80}>|[A-Za-z0-9_.:-]{4,})",
                generated_check_text,
            )
        )
        if check_with_answer:
            findings.append(
                {
                    "id": "det-generated-check-argument",
                    "status": "OPEN",
                    "severity": "CRITICAL",
                    "stage": "ORACLECONTRACT",
                    "message": (
                        "生成题把答案参数传给 `/challenge/check`，但 FLAG_GATE_V1 "
                        "只核验题目服务的实时完成状态，公开解题路径与私有门禁不一致。"
                    ),
                    "recommendation": (
                        "让学生先通过真实题目操作改变可观察服务状态，再无参数运行 "
                        "`/challenge/check` 获取动态 Flag；同时让实时断言验证该完成状态。"
                    ),
                }
            )
    if source_native:
        public_text = "\n".join(
            (
                str(spec.get("name") or ""),
                str(spec.get("description") or ""),
            )
        )
        invented_report_protocol = _invents_source_report_protocol(public_text)
        if invented_report_protocol:
            findings.append(
                {
                    "id": "det-source-native-protocol",
                    "status": "OPEN",
                    "severity": "HIGH",
                    "stage": "PUBLICSPEC",
                    "message": (
                        "源题复用/改编的公开题面引入了源包不存在的自定义报告协议。"
                    ),
                    "recommendation": (
                        "删除 solution.json/REPORT_JSON_V1 要求，继续使用源题原生"
                        "启动、checker 或 flag 提交流程。"
                    ),
                }
            )
    raw_oracle = spec.get("oracleContract")
    normalized_oracle = _normalize_oracle_contract(raw_oracle, raw_oracle)
    raw_assertions = (
        raw_oracle.get("assertions")
        if isinstance(raw_oracle, dict)
        and isinstance(raw_oracle.get("assertions"), list)
        else []
    )
    raw_live_bindings = (
        raw_oracle.get("liveBindings")
        if isinstance(raw_oracle, dict)
        and isinstance(raw_oracle.get("liveBindings"), list)
        else []
    )
    raw_integrity_files = (
        raw_oracle.get("integrityFiles")
        if isinstance(raw_oracle, dict)
        and isinstance(raw_oracle.get("integrityFiles"), list)
        else []
    )
    if (
        not source_native
        and not manual_answer_gate
        and (
            not isinstance(raw_oracle, dict)
            or raw_oracle.get("type") != "FLAG_GATE_V1"
            or len(raw_assertions) != len(normalized_oracle.get("assertions") or [])
            or len(raw_live_bindings)
            != len(normalized_oracle.get("liveBindings") or [])
            or len(raw_integrity_files)
            != len(normalized_oracle.get("integrityFiles") or [])
        )
    ):
        findings.append(
            {
                "id": "det-oracle-contract",
                "status": "OPEN",
                "severity": "HIGH",
                "stage": "ORACLECONTRACT",
                "message": "声明式 Flag Gate 缺失或包含被安全规范化器拒绝的条件。",
                "recommendation": "重建 FLAG_GATE_V1 合约，确保每个字段都由真实运行状态提供且断言有效。",
            }
        )
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and not any(
            assertion.get("operator") != "exists"
            for assertion in normalized_oracle.get("assertions") or []
        )
        and not (normalized_oracle.get("liveBindings") or [])
    ):
        findings.append(
            {
                "id": "det-oracle-semantic",
                "status": "OPEN",
                "severity": "HIGH",
                "stage": "ORACLECONTRACT",
                "message": "自定义题 Flag Gate 只检查字段存在，不能证明学生完成了具体实验。",
                "recommendation": "加入至少一个可由实际运行行为推导的具体值断言。",
            }
        )
    assertions_by_field = {}
    for assertion in normalized_oracle.get("assertions") or []:
        assertions_by_field.setdefault(assertion["field"], []).append(assertion)
    live_fields = {
        binding["field"] for binding in normalized_oracle.get("liveBindings") or []
    }
    unbound_gate_fields = [
        field
        for field in normalized_oracle.get("requiredFields") or []
        if field not in live_fields
    ]
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and not manual_answer_gate
        and unbound_gate_fields
    ):
        findings.append(
            {
                "id": "det-flag-gate-live-state",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "ORACLECONTRACT",
                "message": (
                    "Flag 获取条件包含未绑定真实运行状态的字段："
                    + "、".join(unbound_gate_fields[:8])
                ),
                "recommendation": (
                    "为每个判定字段声明 liveBindings，由私有检查器直接读取"
                    "原始服务状态；不得要求学生自报结果。"
                ),
            }
        )
    weak_goal_fields = [
        field
        for field in normalized_oracle.get("requiredFields") or []
        if not any(
            assertion.get("operator") != "exists"
            for assertion in assertions_by_field.get(field, [])
        )
    ]
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and not manual_answer_gate
        and weak_goal_fields
    ):
        findings.append(
            {
                "id": "det-oracle-outcome",
                "status": "OPEN",
                "severity": "HIGH",
                "stage": "ORACLECONTRACT",
                "message": (
                    "Flag 条件字段缺少具体目标值断言："
                    + "、".join(weak_goal_fields[:8])
                ),
                "recommendation": "为每个实时状态字段声明可由真实题目行为推导的非 exists 断言。",
            }
        )
    normalized_runtime = _normalize_runtime_contract(spec.get("runtimeContract"))
    runtime_diagnostics = _runtime_contract_diagnostics(spec, normalized_runtime)
    if not source_native and runtime_diagnostics:
        findings.append(
            {
                "id": "det-runtime-contract",
                "status": "OPEN",
                "severity": "HIGH",
                "stage": "RUNTIMECONTRACT",
                "message": "；".join(runtime_diagnostics)[:600],
                "recommendation": (
                    "让运行合约逐项引用可解析、无第三方依赖的真实 starter file，并使用"
                    "非特权端口；服务不得读取私有 Flag 或修改受保护初始文件，可变状态放入"
                    "内存或 /tmp。"
                ),
            }
        )
    private_runtime_diagnostics = _private_solution_runtime_diagnostics(
        spec, normalized_runtime
    )
    if not source_native and private_runtime_diagnostics:
        findings.append(
            {
                "id": "det-private-solution-runtime",
                "status": "OPEN",
                "severity": "HIGH",
                "stage": "PRIVATEBUILD",
                "message": "；".join(private_runtime_diagnostics)[:600],
                "recommendation": (
                    "runtimeContract 服务会在学生进入题目时自动启动；私有解法应先确认"
                    "端口/进程，再直接与现有服务交互，禁止重复启动造成端口冲突。"
                ),
            }
        )
    services_by_name = {
        service["name"]: service for service in normalized_runtime.get("services") or []
    }
    integrity_files = set(normalized_oracle.get("integrityFiles") or [])
    live_diagnostics = []
    for binding in normalized_oracle.get("liveBindings") or []:
        service = services_by_name.get(binding["service"])
        if not service or not service.get("port"):
            live_diagnostics.append(
                f"实时字段 {binding['field']} 未引用带端口的有效运行服务"
            )
            continue
        if service["entrypoint"] not in integrity_files:
            live_diagnostics.append(
                f"实时字段 {binding['field']} 的服务入口未纳入完整性保护"
            )
    requires_live_evidence = (
        spec.get("mode") == "GENERATE_CUSTOM"
        and not manual_answer_gate
        and bool(normalized_runtime.get("services"))
    )
    if requires_live_evidence and not (normalized_oracle.get("liveBindings") or []):
        live_diagnostics.append("自定义服务题缺少平台实时服务取证")
    elif requires_live_evidence and not any(
        binding.get("capture") in {"body_sha256", "json_field"}
        for binding in normalized_oracle.get("liveBindings") or []
    ):
        live_diagnostics.append(
            "自定义服务题只绑定了易猜测的状态码，缺少响应体或动态 JSON 实时证据"
        )
    if not source_native and live_diagnostics:
        findings.append(
            {
                "id": "det-oracle-live-evidence",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "ORACLECONTRACT",
                "message": "；".join(live_diagnostics[:8])[:600],
                "recommendation": (
                    "为 Flag 条件声明受限 liveBindings，让私有检查器向 runtimeContract "
                    "中的本地服务独立发起请求；绑定服务入口必须纳入 integrityFiles。"
                ),
            }
        )
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and str(spec.get("category") or "").upper() == "WEB"
        and not (normalized_runtime.get("services") or [])
    ):
        findings.append(
            {
                "id": "det-web-runtime",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "RUNTIMECONTRACT",
                "message": "自定义 Web 题没有声明任何可启动的本地服务，学生无法执行题面要求的请求。",
                "recommendation": "提供自包含的本地 HTTP 服务 starter file，并在 runtimeContract 中启动它。",
            }
        )
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and model_build_started
        and not _starter_files(spec)
    ):
        findings.append(
            {
                "id": "det-starter-files",
                "status": "OPEN",
                "severity": "CRITICAL",
                "stage": "STARTERFILES",
                "message": "自定义题没有学生可用的 starter file。",
                "recommendation": "生成完成实验所需的最小、可运行且无互联网依赖的文件集。",
            }
        )
    if (
        spec.get("mode") == "GENERATE_CUSTOM"
        and model_build_started
        and not source_native
        and not manual_answer_gate
    ):
        native_pwn_diagnostics = _native_pwn_artifact_diagnostics(spec)
        if native_pwn_diagnostics:
            findings.append(
                {
                    "id": "det-pwn-real-binary",
                    "status": "OPEN",
                    "severity": "CRITICAL",
                    "stage": "STARTERFILES",
                    "message": (
                        "教师要求的是 PWN/栈溢出等真实利用题，但当前产物没有形成真实"
                        "原生漏洞闭环："
                        + "；".join(native_pwn_diagnostics[:4])
                    ),
                    "recommendation": (
                        "整体重建 starterFiles、runtimeContract、oracleContract 和"
                        " privateSolution：提供可编译的 C/C++ 漏洞目标，由 Python/Bash"
                        " 启动脚本编译到 /tmp 并托管交互；学生必须通过真实 payload 改变"
                        "可观察运行状态后，再无参数运行 `/challenge/check` 获取动态 Flag。"
                    ),
                }
            )
    private_solution = spec.get("privateSolution")
    if (
        not source_native
        and model_build_started
        and not (
            isinstance(private_solution, dict)
            and private_solution.get("overview")
            and private_solution.get("steps")
            and private_solution.get("successIndicators")
        )
    ):
        findings.append(
            {
                "id": "det-private-solution",
                "status": "OPEN",
                "severity": "HIGH",
                "stage": "PRIVATEBUILD",
                "message": "私有标准解法缺少概览、可执行步骤或成功证据。",
                "recommendation": "重建与真实文件、运行时和 Flag Gate 逐项闭环的私有标准解法。",
            }
        )
    return findings
