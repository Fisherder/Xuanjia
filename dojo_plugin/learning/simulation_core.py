"""Core simulation constants, validation diagnostics, and scenario preparation."""

import copy
import datetime
import hashlib
import json
import logging
import math
import re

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

from .simulation_presets_blueprints import DOMAIN_LAB_BLUEPRINTS, DOMAIN_SCENARIO_PRESETS

logger = logging.getLogger(__name__)
ENGINE_VERSION = "dojo-simulation-engine/1.0"
SCENARIO_VERSION = "dojo-simulation/1.0"
EXERCISE_MODES = {"CONTAINER", "SIMULATION", "HYBRID"}
COMPLETION_POLICIES = {"OBJECTIVES", "FLAG", "EITHER", "BOTH"}
RUN_VISIBLE_STATUSES = {"ACTIVE", "OBJECTIVES_COMPLETE", "COMPLETED", "FAILED"}
RUN_FINAL_STATUSES = {"COMPLETED", "FAILED", "STOPPED", "INTERRUPTED"}
ACTION_PARAMETER_TYPES = {"boolean", "choice", "entity", "number", "text"}
CONDITION_OPERATORS = {
    "contains",
    "eq",
    "exists",
    "gt",
    "gte",
    "in",
    "lt",
    "lte",
    "ne",
    "not_contains",
    "truthy",
}
EFFECT_OPERATIONS = {"append", "increment", "merge", "remove", "set", "toggle"}
VIEW_TYPES = {"metrics", "spectrum", "state", "table", "timeline", "topology"}
ID_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
TEMPLATE_PATTERN = re.compile(r"\{\{(param|state):([^{}]{1,180})\}\}|\{\{turn\}\}")
MAX_SCENARIO_BYTES = 768000
MAX_STATE_BYTES = 512000
MAX_ACTIONS = 64
MAX_RULES = 64
MAX_OBJECTIVES = 32
MAX_VIEWS = 12
MAX_EFFECTS = 64
MAX_CONDITIONS = 32


def requests_simulation_exercise(value):
    """Return whether natural language explicitly asks for a simulation.

    Merely mentioning that a challenge must stay inside an authorised teaching
    or simulated environment is a safety constraint, not a request to replace
    a runnable container challenge with the simulation engine.  Treating every
    occurrence of ``模拟``/``simulation`` as intent made ordinary CTF prompts
    silently become HYBRID exercises and could attach an unrelated scenario.
    Keep this heuristic deliberately intent-shaped; callers can always provide
    ``exerciseMode`` when they need an exact mode.
    """

    text = str(value or "").strip()
    if not text:
        return False
    clauses = re.split(r"[。！？；\n]+|(?<=[.!?])\s+", text)
    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        lower = clause.lower()
        policy_only = (
            re.search(r"只能|仅(?:能|限)|不得|禁止|授权演练|教学模拟环境", clause)
            or re.search(
                r"\b(?:only|must\s+not|do\s+not|authori[sz]ed)\b",
                lower,
            )
        )
        explicit_action = re.search(
            r"生成|创建|设计|构建|制作|开发|改成|采用|使用|"
            r"\b(?:create|generate|design|build|make|use|convert)\b",
            clause,
            re.I,
        )
        if policy_only and not explicit_action:
            continue
        if policy_only and re.search(
            r"(?:只能|仅(?:能|限)|授权演练).{0,24}(?:教学)?(?:模拟|仿真)环境|"
            r"\b(?:only|authori[sz]ed).{0,48}\bsimulat(?:ed|ion)\s+environment\b",
            clause,
            re.I,
        ):
            continue
        if re.search(
            r"(?:生成|创建|设计|构建|制作|开发|改成|采用|使用).{0,36}"
            r"(?:模拟|仿真)(?:器|引擎|环境|场景|实验|实训|演示|题|挑战|模式)?|"
            r"(?:模拟|仿真)(?:器|引擎|场景|实验|实训|演示|题|挑战|模式)|"
            r"\b(?:create|generate|design|build|make|use|convert).{0,64}"
            r"\bsimulat(?:e|ed|ion|or)\b|"
            r"\bsimulat(?:ed|ion|or)\b.{0,64}"
            r"\b(?:ctf|challenge|lab|exercise|demo|scenario)\b",
            clause,
            re.I,
        ):
            return True
    return False


class SimulationError(ValueError):
    def __init__(self, message, *, code="INVALID_SIMULATION", status=400, details=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}


def utcnow():
    return datetime.datetime.utcnow()


def normalize_exercise_mode(value):
    mode = str(value or "CONTAINER").strip().upper()
    return mode if mode in EXERCISE_MODES else "CONTAINER"


def _json_copy(value):
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as error:
        raise SimulationError(
            "模拟场景只能包含有效 JSON 数据。",
            code="SCENARIO_NOT_JSON",
        ) from error
    if len(encoded.encode()) > MAX_SCENARIO_BYTES:
        raise SimulationError(
            "模拟场景超过允许的大小。",
            code="SCENARIO_TOO_LARGE",
        )
    return json.loads(encoded)


def _pointer_segments(pointer):
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise SimulationError("状态路径必须使用 JSON Pointer。", code="INVALID_PATH")
    if len(pointer) > 512:
        raise SimulationError("状态路径过长。", code="INVALID_PATH")
    segments = [
        segment.replace("~1", "/").replace("~0", "~")
        for segment in pointer.split("/")[1:]
    ]
    if not segments or len(segments) > 16 or any(not segment for segment in segments):
        raise SimulationError("状态路径无效。", code="INVALID_PATH")
    if any(
        segment in {"__class__", "__dict__", "__proto__", "constructor"}
        for segment in segments
    ):
        raise SimulationError("状态路径包含保留名称。", code="INVALID_PATH")
    return segments


def _valid_state_pointer(pointer, *, public_only=False):
    try:
        segments = _pointer_segments(pointer)
    except SimulationError:
        return False
    if segments[0] not in {"public", "private"}:
        return False
    return not public_only or segments[0] == "public"


def _valid_write_pointer(pointer, *, public_only=False):
    try:
        segments = _pointer_segments(pointer)
    except SimulationError:
        return False
    return (
        len(segments) >= 2
        and segments[0] in {"public", "private"}
        and (not public_only or segments[0] == "public")
    )


def _value_references_private_state(value):
    if isinstance(value, dict):
        if set(value) == {"$path"}:
            return str(value["$path"]).startswith("/private/")
        return any(_value_references_private_state(item) for item in value.values())
    if isinstance(value, list):
        return any(_value_references_private_state(item) for item in value)
    return False


def _path_get(document, pointer, default=None):
    current = document
    try:
        for segment in _pointer_segments(pointer):
            if isinstance(current, list):
                current = current[int(segment)]
            else:
                current = current[segment]
    except (KeyError, IndexError, TypeError, ValueError, SimulationError):
        return default
    return current


def _path_parent(document, pointer, *, create=False):
    segments = _pointer_segments(pointer)
    current = document
    for segment in segments[:-1]:
        if isinstance(current, list):
            try:
                current = current[int(segment)]
            except (IndexError, TypeError, ValueError) as error:
                raise SimulationError(
                    "状态路径不存在。", code="PATH_NOT_FOUND"
                ) from error
            continue
        if not isinstance(current, dict):
            raise SimulationError("状态路径不是对象。", code="PATH_NOT_FOUND")
        if segment not in current:
            if not create:
                raise SimulationError("状态路径不存在。", code="PATH_NOT_FOUND")
            current[segment] = {}
        current = current[segment]
    return current, segments[-1]


def _path_set(document, pointer, value):
    parent, leaf = _path_parent(document, pointer, create=True)
    if isinstance(parent, list):
        try:
            index = int(leaf)
        except ValueError as error:
            raise SimulationError("数组路径索引无效。", code="INVALID_PATH") from error
        if index < 0 or index >= len(parent):
            raise SimulationError("数组路径越界。", code="PATH_NOT_FOUND")
        parent[index] = value
    elif isinstance(parent, dict):
        parent[leaf] = value
    else:
        raise SimulationError("状态路径无法写入。", code="PATH_NOT_FOUND")


def _path_remove(document, pointer):
    parent, leaf = _path_parent(document, pointer)
    if isinstance(parent, list):
        try:
            parent.pop(int(leaf))
        except (IndexError, TypeError, ValueError) as error:
            raise SimulationError("数组路径不存在。", code="PATH_NOT_FOUND") from error
    elif isinstance(parent, dict):
        parent.pop(leaf, None)


def _condition_value(condition, state, parameters):
    if "parameter" in condition:
        return parameters.get(str(condition.get("parameter") or ""))
    return _path_get(state, condition.get("path"), default=None)


def _compare(actual, operator, expected):
    if operator == "exists":
        return actual is not None
    if operator == "truthy":
        return bool(actual)
    if operator == "eq":
        return actual == expected
    if operator == "ne":
        return actual != expected
    if operator == "contains":
        try:
            return expected in actual
        except TypeError:
            return False
    if operator == "not_contains":
        try:
            return expected not in actual
        except TypeError:
            return True
    if operator == "in":
        try:
            return actual in expected
        except TypeError:
            return False
    if operator in {"gt", "gte", "lt", "lte"}:
        if (
            not isinstance(actual, (int, float))
            or isinstance(actual, bool)
            or not isinstance(expected, (int, float))
            or isinstance(expected, bool)
        ):
            return False
        return {
            "gt": actual > expected,
            "gte": actual >= expected,
            "lt": actual < expected,
            "lte": actual <= expected,
        }[operator]
    return False


def _conditions_match(conditions, state, parameters=None):
    parameters = parameters or {}
    for condition in conditions or []:
        actual = _condition_value(condition, state, parameters)
        if not _compare(actual, condition.get("operator"), condition.get("value")):
            return False
    return True


def _deterministic_number(seed, turn, salt):
    material = f"{int(seed)}:{int(turn)}:{salt}".encode()
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


def _resolve_value(value, state, parameters, seed, turn, salt):
    if isinstance(value, dict):
        if set(value) == {"$param"}:
            return copy.deepcopy(parameters.get(str(value["$param"])))
        if set(value) == {"$path"}:
            return copy.deepcopy(_path_get(state, str(value["$path"])))
        if set(value) == {"$turn"}:
            return turn
        if "$randomChoice" in value and isinstance(value["$randomChoice"], list):
            options = value["$randomChoice"]
            if not options:
                return None
            index = _deterministic_number(seed, turn, salt) % len(options)
            return _resolve_value(options[index], state, parameters, seed, turn, salt)
        if "$randomInt" in value and isinstance(value["$randomInt"], dict):
            minimum = int(value["$randomInt"].get("min", 0))
            maximum = int(value["$randomInt"].get("max", minimum))
            if maximum < minimum or maximum - minimum > 1000000:
                raise SimulationError("随机整数范围无效。", code="INVALID_EFFECT")
            return minimum + _deterministic_number(seed, turn, salt) % (
                maximum - minimum + 1
            )
        return {
            str(key): _resolve_value(
                item,
                state,
                parameters,
                seed,
                turn,
                f"{salt}.{key}",
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _resolve_value(item, state, parameters, seed, turn, f"{salt}.{index}")
            for index, item in enumerate(value)
        ]
    return copy.deepcopy(value)


def _render_template(value, state, parameters, turn):
    source = str(value or "")[:4000]

    def replace(match):
        if match.group(0) == "{{turn}}":
            return str(turn)
        kind = match.group(1)
        reference = match.group(2)
        if kind == "param":
            resolved = parameters.get(reference)
        elif _valid_state_pointer(reference, public_only=True):
            resolved = _path_get(state, reference)
        else:
            return "[HIDDEN]"
        if isinstance(resolved, (dict, list)):
            return json.dumps(resolved, ensure_ascii=False, sort_keys=True)[:800]
        return str(resolved if resolved is not None else "")

    return TEMPLATE_PATTERN.sub(replace, source)


def _apply_effect(effect, state, parameters, seed, turn, salt):
    if not _conditions_match(effect.get("when") or [], state, parameters):
        return
    operation = effect["op"]
    path = effect["path"]
    value = _resolve_value(
        effect.get("value"),
        state,
        parameters,
        seed,
        turn,
        salt,
    )
    if operation == "set":
        _path_set(state, path, value)
    elif operation == "remove":
        _path_remove(state, path)
    elif operation == "toggle":
        _path_set(state, path, not bool(_path_get(state, path)))
    elif operation == "increment":
        current = _path_get(state, path, 0)
        if (
            not isinstance(current, (int, float))
            or isinstance(current, bool)
            or not isinstance(value, (int, float))
            or isinstance(value, bool)
        ):
            raise SimulationError("increment 只能用于数值。", code="INVALID_EFFECT")
        result = current + value
        if not math.isfinite(result):
            raise SimulationError("状态数值超出范围。", code="INVALID_EFFECT")
        _path_set(state, path, result)
    elif operation == "append":
        current = _path_get(state, path)
        if not isinstance(current, list):
            raise SimulationError("append 只能用于数组。", code="INVALID_EFFECT")
        current.append(value)
        max_items = max(1, min(500, int(effect.get("maxItems") or 200)))
        if len(current) > max_items:
            del current[: len(current) - max_items]
    elif operation == "merge":
        current = _path_get(state, path)
        if not isinstance(current, dict) or not isinstance(value, dict):
            raise SimulationError("merge 只能用于对象。", code="INVALID_EFFECT")
        current.update(value)


def _diff_paths(before, after, prefix=""):
    if type(before) is not type(after):
        return [prefix or "/"]
    if isinstance(before, dict):
        paths = []
        for key in sorted(set(before) | set(after)):
            path = f"{prefix}/{str(key).replace('~', '~0').replace('/', '~1')}"
            if key not in before or key not in after:
                paths.append(path)
            else:
                paths.extend(_diff_paths(before[key], after[key], path))
            if len(paths) >= 100:
                return paths[:100]
        return paths
    if isinstance(before, list):
        if before == after:
            return []
        return [prefix or "/"]
    return [] if before == after else [prefix or "/"]


def _condition_diagnostic(condition, location):
    if not isinstance(condition, dict):
        return f"{location} 必须是对象"
    if "parameter" not in condition and not _valid_state_pointer(condition.get("path")):
        return f"{location}.path 必须指向 public 或 private 状态"
    if "parameter" in condition and not ID_PATTERN.fullmatch(
        str(condition.get("parameter") or "")
    ):
        return f"{location}.parameter 无效"
    if condition.get("operator") not in CONDITION_OPERATORS:
        return f"{location}.operator 不受支持"
    return None


def _effect_diagnostics(effect, location):
    diagnostics = []
    if not isinstance(effect, dict):
        return [f"{location} 必须是对象"]
    if effect.get("op") not in EFFECT_OPERATIONS:
        diagnostics.append(f"{location}.op 不受支持")
    effect_path = effect.get("path")
    if not _valid_write_pointer(effect_path):
        diagnostics.append(f"{location}.path 必须指向 public 或 private 状态中的字段")
    if str(effect_path or "").startswith(
        "/public/"
    ) and _value_references_private_state(effect.get("value")):
        diagnostics.append(f"{location}.value 不能把 private 状态复制到 public")
    conditions = effect.get("when") or []
    if not isinstance(conditions, list) or len(conditions) > MAX_CONDITIONS:
        diagnostics.append(f"{location}.when 超出限制")
    else:
        for index, condition in enumerate(conditions):
            diagnostic = _condition_diagnostic(condition, f"{location}.when[{index}]")
            if diagnostic:
                diagnostics.append(diagnostic)
    return diagnostics


def scenario_diagnostics(raw):
    diagnostics = []
    if not isinstance(raw, dict):
        return ["simulation 必须是对象"]
    try:
        encoded = json.dumps(
            raw,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        return ["simulation 不是有效 JSON"]
    if len(encoded.encode()) > MAX_SCENARIO_BYTES:
        diagnostics.append("simulation 超过 768KB")
    if raw.get("schemaVersion", SCENARIO_VERSION) != SCENARIO_VERSION:
        diagnostics.append(f"schemaVersion 必须是 {SCENARIO_VERSION}")
    initial = raw.get("initialState")
    if not isinstance(initial, dict):
        diagnostics.append("initialState 必须是对象")
    else:
        if not isinstance(initial.get("public"), dict):
            diagnostics.append("initialState.public 必须是对象")
        if not isinstance(initial.get("private", {}), dict):
            diagnostics.append("initialState.private 必须是对象")
        if (
            len(
                json.dumps(
                    initial,
                    ensure_ascii=False,
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            )
            > MAX_STATE_BYTES
        ):
            diagnostics.append("initialState 超过 512KB")
    actions = raw.get("actions")
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_ACTIONS:
        diagnostics.append(f"actions 必须包含 1 到 {MAX_ACTIONS} 个动作")
        actions = []
    action_ids = set()
    for action_index, action in enumerate(actions):
        location = f"actions[{action_index}]"
        if not isinstance(action, dict):
            diagnostics.append(f"{location} 必须是对象")
            continue
        action_id = str(action.get("id") or "")
        if not ID_PATTERN.fullmatch(action_id) or action_id in action_ids:
            diagnostics.append(f"{location}.id 无效或重复")
        action_ids.add(action_id)
        if not str(action.get("label") or "").strip():
            diagnostics.append(f"{location}.label 不能为空")
        for field in ("maxUses", "cooldownTurns"):
            try:
                value = int(action.get(field) or 0)
                upper_bound = 500 if field == "maxUses" else 100
                if not 0 <= value <= upper_bound:
                    diagnostics.append(f"{location}.{field} 超出范围")
            except (TypeError, ValueError):
                diagnostics.append(f"{location}.{field} 必须是整数")
        if not isinstance(action.get("observation") or {}, dict):
            diagnostics.append(f"{location}.observation 必须是对象")
        parameters = action.get("parameters") or []
        if not isinstance(parameters, list) or len(parameters) > 12:
            diagnostics.append(f"{location}.parameters 超出限制")
            parameters = []
        parameter_ids = set()
        for parameter_index, parameter in enumerate(parameters):
            parameter_location = f"{location}.parameters[{parameter_index}]"
            if not isinstance(parameter, dict):
                diagnostics.append(f"{parameter_location} 必须是对象")
                continue
            parameter_id = str(parameter.get("id") or "")
            if not ID_PATTERN.fullmatch(parameter_id) or parameter_id in parameter_ids:
                diagnostics.append(f"{parameter_location}.id 无效或重复")
            parameter_ids.add(parameter_id)
            parameter_type = parameter.get("type")
            if parameter_type not in ACTION_PARAMETER_TYPES:
                diagnostics.append(f"{parameter_location}.type 不受支持")
            if parameter_type in {"choice", "entity"}:
                options = parameter.get("options")
                if not isinstance(options, list) or not 1 <= len(options) <= 64:
                    diagnostics.append(f"{parameter_location}.options 必须包含选项")
            if parameter_type == "entity" and not _valid_state_pointer(
                parameter.get("entitiesPath") or "/public/entities",
                public_only=True,
            ):
                diagnostics.append(
                    f"{parameter_location}.entitiesPath 必须指向 public 状态"
                )
            if parameter_type == "number":
                for field in ("min", "max", "step", "default"):
                    value = parameter.get(field)
                    if value is not None and (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not math.isfinite(value)
                    ):
                        diagnostics.append(
                            f"{parameter_location}.{field} 必须是有限数值"
                        )
                if (
                    isinstance(parameter.get("min"), (int, float))
                    and isinstance(parameter.get("max"), (int, float))
                    and parameter["min"] > parameter["max"]
                ):
                    diagnostics.append(f"{parameter_location} 数值范围无效")
            if parameter_type == "text":
                try:
                    max_length = int(parameter.get("maxLength") or 1000)
                    if not 1 <= max_length <= 4000:
                        diagnostics.append(f"{parameter_location}.maxLength 超出范围")
                except (TypeError, ValueError):
                    diagnostics.append(f"{parameter_location}.maxLength 必须是整数")
        preconditions = action.get("preconditions") or []
        if not isinstance(preconditions, list) or len(preconditions) > MAX_CONDITIONS:
            diagnostics.append(f"{location}.preconditions 超出限制")
        else:
            for index, condition in enumerate(preconditions):
                diagnostic = _condition_diagnostic(
                    condition,
                    f"{location}.preconditions[{index}]",
                )
                if diagnostic:
                    diagnostics.append(diagnostic)
        effects = action.get("effects") or []
        if not isinstance(effects, list) or len(effects) > MAX_EFFECTS:
            diagnostics.append(f"{location}.effects 超出限制")
        else:
            for effect_index, effect in enumerate(effects):
                diagnostics.extend(
                    _effect_diagnostics(
                        effect,
                        f"{location}.effects[{effect_index}]",
                    )
                )
        branches = action.get("branches") or []
        if not isinstance(branches, list) or len(branches) > MAX_EFFECTS:
            diagnostics.append(f"{location}.branches 超出限制")
            branches = []
        for branch_index, branch in enumerate(branches):
            branch_location = f"{location}.branches[{branch_index}]"
            if not isinstance(branch, dict):
                diagnostics.append(f"{branch_location} 必须是对象")
                continue
            branch_conditions = branch.get("when") or []
            if (
                not isinstance(branch_conditions, list)
                or len(branch_conditions) > MAX_CONDITIONS
            ):
                diagnostics.append(f"{branch_location}.when 超出限制")
                branch_conditions = []
            for condition_index, condition in enumerate(branch_conditions):
                diagnostic = _condition_diagnostic(
                    condition,
                    f"{branch_location}.when[{condition_index}]",
                )
                if diagnostic:
                    diagnostics.append(diagnostic)
            branch_effects = branch.get("effects") or []
            if (
                not isinstance(branch_effects, list)
                or len(branch_effects) > MAX_EFFECTS
            ):
                diagnostics.append(f"{branch_location}.effects 超出限制")
                branch_effects = []
            for effect_index, effect in enumerate(branch_effects):
                diagnostics.extend(
                    _effect_diagnostics(
                        effect,
                        f"{branch_location}.effects[{effect_index}]",
                    )
                )
            if not isinstance(branch.get("observation") or {}, dict):
                diagnostics.append(f"{branch_location}.observation 必须是对象")
        semantic = action.get("semantic")
        if semantic is not None:
            if not isinstance(semantic, dict):
                diagnostics.append(f"{location}.semantic 必须是对象")
            else:
                allowed_paths = semantic.get("allowedPaths") or []
                if (
                    not isinstance(allowed_paths, list)
                    or len(allowed_paths) > 16
                    or any(
                        not _valid_write_pointer(path, public_only=True)
                        for path in allowed_paths
                    )
                ):
                    diagnostics.append(
                        f"{location}.semantic.allowedPaths 只能包含 public 状态路径"
                    )
                context_paths = semantic.get("contextPaths") or []
                if (
                    not isinstance(context_paths, list)
                    or len(context_paths) > 16
                    or any(
                        not _valid_state_pointer(path, public_only=True)
                        for path in context_paths
                    )
                ):
                    diagnostics.append(
                        f"{location}.semantic.contextPaths 只能包含 public 状态路径"
                    )
    rules = raw.get("rules") or []
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        diagnostics.append(f"rules 最多包含 {MAX_RULES} 条规则")
        rules = []
    rule_ids = set()
    for rule_index, rule in enumerate(rules):
        location = f"rules[{rule_index}]"
        if not isinstance(rule, dict):
            diagnostics.append(f"{location} 必须是对象")
            continue
        rule_id = str(rule.get("id") or "")
        if not ID_PATTERN.fullmatch(rule_id) or rule_id in rule_ids:
            diagnostics.append(f"{location}.id 无效或重复")
        rule_ids.add(rule_id)
        rule_conditions = rule.get("when") or []
        if (
            not isinstance(rule_conditions, list)
            or len(rule_conditions) > MAX_CONDITIONS
        ):
            diagnostics.append(f"{location}.when 超出限制")
            rule_conditions = []
        for condition_index, condition in enumerate(rule_conditions):
            diagnostic = _condition_diagnostic(
                condition,
                f"{location}.when[{condition_index}]",
            )
            if diagnostic:
                diagnostics.append(diagnostic)
        rule_effects = rule.get("effects") or []
        if not isinstance(rule_effects, list) or len(rule_effects) > MAX_EFFECTS:
            diagnostics.append(f"{location}.effects 超出限制")
            rule_effects = []
        for effect_index, effect in enumerate(rule_effects):
            diagnostics.extend(
                _effect_diagnostics(effect, f"{location}.effects[{effect_index}]")
            )
    objectives = raw.get("objectives")
    if not isinstance(objectives, list) or not 1 <= len(objectives) <= MAX_OBJECTIVES:
        diagnostics.append(f"objectives 必须包含 1 到 {MAX_OBJECTIVES} 个目标")
        objectives = []
    objective_ids = set()
    for objective_index, objective in enumerate(objectives):
        location = f"objectives[{objective_index}]"
        if not isinstance(objective, dict):
            diagnostics.append(f"{location} 必须是对象")
            continue
        objective_id = str(objective.get("id") or "")
        if not ID_PATTERN.fullmatch(objective_id) or objective_id in objective_ids:
            diagnostics.append(f"{location}.id 无效或重复")
        objective_ids.add(objective_id)
        if not str(objective.get("label") or "").strip():
            diagnostics.append(f"{location}.label 不能为空")
        conditions = objective.get("conditions") or []
        if not isinstance(conditions, list) or not conditions:
            diagnostics.append(f"{location}.conditions 不能为空")
        else:
            for condition_index, condition in enumerate(conditions):
                diagnostic = _condition_diagnostic(
                    condition,
                    f"{location}.conditions[{condition_index}]",
                )
                if diagnostic:
                    diagnostics.append(diagnostic)
        failure_conditions = objective.get("failureConditions") or []
        if (
            not isinstance(failure_conditions, list)
            or len(failure_conditions) > MAX_CONDITIONS
        ):
            diagnostics.append(f"{location}.failureConditions 超出限制")
        else:
            for condition_index, condition in enumerate(failure_conditions):
                diagnostic = _condition_diagnostic(
                    condition,
                    f"{location}.failureConditions[{condition_index}]",
                )
                if diagnostic:
                    diagnostics.append(diagnostic)
        try:
            weight = int(objective.get("weight") or 1)
            if not 1 <= weight <= 100:
                diagnostics.append(f"{location}.weight 超出范围")
        except (TypeError, ValueError):
            diagnostics.append(f"{location}.weight 必须是整数")
    views = raw.get("views")
    if not isinstance(views, list) or not 1 <= len(views) <= MAX_VIEWS:
        diagnostics.append(f"views 必须包含 1 到 {MAX_VIEWS} 个视图")
        views = []
    view_ids = set()
    for view_index, view in enumerate(views):
        location = f"views[{view_index}]"
        if not isinstance(view, dict):
            diagnostics.append(f"{location} 必须是对象")
            continue
        view_id = str(view.get("id") or "")
        if not ID_PATTERN.fullmatch(view_id) or view_id in view_ids:
            diagnostics.append(f"{location}.id 无效或重复")
        view_ids.add(view_id)
        if view.get("type") not in VIEW_TYPES:
            diagnostics.append(f"{location}.type 不受支持")
        paths = [
            value
            for key, value in view.items()
            if key == "path" or key.endswith("Path")
        ]
        if any(not _valid_state_pointer(path, public_only=True) for path in paths):
            diagnostics.append(f"{location} 只能绑定 public 状态路径")
    invariants = raw.get("invariants") or []
    if not isinstance(invariants, list) or len(invariants) > MAX_CONDITIONS:
        diagnostics.append("invariants 超出限制")
    else:
        for index, condition in enumerate(invariants):
            diagnostic = _condition_diagnostic(condition, f"invariants[{index}]")
            if diagnostic:
                diagnostics.append(diagnostic)
    completion_policy = str(raw.get("completionPolicy") or "OBJECTIVES").upper()
    if completion_policy not in COMPLETION_POLICIES:
        diagnostics.append("completionPolicy 不受支持")
    if str(raw.get("failurePolicy") or "CONTINUE").upper() not in {
        "CONTINUE",
        "STOP",
    }:
        diagnostics.append("failurePolicy 不受支持")
    initial_events = raw.get("initialEvents") or []
    if not isinstance(initial_events, list) or len(initial_events) > 64:
        diagnostics.append("initialEvents 超出限制")
    elif any(not isinstance(event, dict) for event in initial_events):
        diagnostics.append("initialEvents 中的事件必须是对象")
    try:
        max_turns = int(raw.get("maxTurns", 30))
        if not 1 <= max_turns <= 500:
            diagnostics.append("maxTurns 必须在 1 到 500 之间")
    except (TypeError, ValueError):
        diagnostics.append("maxTurns 必须是整数")
    return diagnostics[:200]


def prepare_scenario(raw, *, title=None, description=None):
    if isinstance(raw, dict) and raw.get("preset"):
        from .simulation_presets_domain import default_domain_scenario
        from .simulation_presets_scenarios import (
            default_security_scenario,
            default_wireless_scenario,
        )
        preset = str(raw.get("preset") or "").strip().upper()
        if preset == "WIRELESS":
            scenario = default_wireless_scenario(
                title=str(raw.get("title") or title or "企业无线接入异常诊断"),
                description=str(raw.get("description") or description or ""),
            )
        elif preset in {"GENERAL", "SECURITY"}:
            scenario = default_security_scenario(
                title=str(raw.get("title") or title or "安全系统调查与缓解"),
                description=str(raw.get("description") or description or ""),
                domain=str(raw.get("domain") or "GENERAL"),
            )
        elif preset in DOMAIN_SCENARIO_PRESETS:
            scenario = default_domain_scenario(
                preset,
                title=str(raw.get("title") or title or ""),
                description=str(raw.get("description") or description or ""),
            )
        else:
            raise SimulationError(
                "未知的模拟场景预设。",
                code="UNKNOWN_SCENARIO_PRESET",
                details={"preset": preset},
            )
        scenario = copy.deepcopy(scenario)
        for key in ("maxTurns", "completionPolicy", "failurePolicy"):
            if key in raw:
                scenario[key] = raw[key]
        scenario["sourcePreset"] = preset
        return prepare_scenario(scenario)
    scenario = _json_copy(raw)
    diagnostics = scenario_diagnostics(scenario)
    if diagnostics:
        raise SimulationError(
            "模拟场景未通过结构验证。",
            code="INVALID_SCENARIO",
            details={"diagnostics": diagnostics},
        )
    scenario["schemaVersion"] = SCENARIO_VERSION
    scenario["engineVersion"] = ENGINE_VERSION
    scenario["title"] = str(scenario.get("title") or title or "安全情景模拟")[:160]
    scenario["description"] = str(scenario.get("description") or description or "")[
        :12000
    ]
    scenario["version"] = max(1, int(scenario.get("version") or 1))
    scenario["maxTurns"] = max(1, min(500, int(scenario.get("maxTurns") or 30)))
    scenario["completionPolicy"] = str(
        scenario.get("completionPolicy") or "OBJECTIVES"
    ).upper()
    scenario["initialState"].setdefault("private", {})
    for action in scenario["actions"]:
        action.setdefault("description", "")
        action.setdefault("group", "操作")
        action.setdefault("parameters", [])
        action.setdefault("preconditions", [])
        action.setdefault("effects", [])
        action.setdefault("branches", [])
        action.setdefault("observation", {})
        action["maxUses"] = max(0, min(500, int(action.get("maxUses") or 0)))
        action["cooldownTurns"] = max(
            0, min(100, int(action.get("cooldownTurns") or 0))
        )
        try:
            action["turnCost"] = max(
                1, min(20, int(action.get("turnCost") or 1))
            )
        except (TypeError, ValueError):
            action["turnCost"] = 1
        for parameter in action["parameters"]:
            parameter.setdefault("label", parameter["id"])
            parameter.setdefault("required", True)
    for objective in scenario["objectives"]:
        objective.setdefault("description", "")
        objective.setdefault("required", True)
        objective.setdefault("hidden", False)
        objective.setdefault("persistent", True)
        objective["weight"] = max(1, min(100, int(objective.get("weight") or 1)))
        objective.setdefault("failureConditions", [])
    for view in scenario["views"]:
        view.setdefault("title", view["id"])
    scenario.setdefault("rules", [])
    scenario.setdefault("invariants", [])
    scenario.setdefault("failurePolicy", "CONTINUE")
    scenario.setdefault("initialEvents", [])
    scenario.setdefault("brief", {})
    scenario.setdefault("phaseModel", [])
    return scenario


def scenario_digest(scenario):
    material = copy.deepcopy(scenario)
    # The scenario identity is independent of the compatible runtime build
    # currently interpreting it. The run separately records ENGINE_VERSION.
    material.pop("engineVersion", None)
    return hashlib.sha256(canonical_json(material).encode()).hexdigest()


def challenge_exercise_package(dojo_challenge, *, version=None, digest=None):
    profile = LearningChallengeProfiles.query.get(dojo_challenge.challenge_id)
    packages = []
    if profile and isinstance(profile.package, dict):
        packages.append(profile.package)
        packages.extend(reversed(profile.package.get("history") or []))
    for package in packages:
        package_version = package.get("version")
        if version is not None and int(package_version or 0) != int(version):
            continue
        if digest and package.get("simulationDigest") not in {None, digest}:
            continue
        return package
    return {}


def challenge_exercise_mode(dojo_challenge, *, version=None):
    package = challenge_exercise_package(dojo_challenge, version=version)
    return normalize_exercise_mode(
        package.get("exerciseMode")
        or (dojo_challenge.data or {}).get("exercise_mode")
        or (dojo_challenge.data or {}).get("exerciseMode")
    )


def challenge_scenario(dojo_challenge, *, version=None, digest=None):
    package = challenge_exercise_package(
        dojo_challenge,
        version=version,
        digest=digest,
    )
    raw = package.get("simulation")
    if not isinstance(raw, dict):
        raw = (dojo_challenge.data or {}).get("simulation")
    if not isinstance(raw, dict):
        raise SimulationError(
            "该题目没有有效的模拟场景。",
            code="SCENARIO_NOT_FOUND",
            status=404,
        )
    scenario = prepare_scenario(
        raw,
        title=dojo_challenge.name,
        description=dojo_challenge.description,
    )
    if digest and scenario_digest(scenario) != digest:
        raise SimulationError(
            "运行绑定的场景版本已不可用。",
            code="SCENARIO_VERSION_MISMATCH",
            status=409,
        )
    return scenario
