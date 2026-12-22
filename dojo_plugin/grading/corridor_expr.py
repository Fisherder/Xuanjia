from __future__ import annotations

import ast
import operator
from typing import Any


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_}
_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}
_SAFE_FUNCS = {
    "min": min,
    "max": max,
    "round": round,
    "abs": abs,
    "int": int,
    "float": float,
    "bool": bool,
    "len": len,
}


class CorridorExpressionError(ValueError):
    pass


def evaluate_corridor_expr(expr: str, probes: dict[str, Any], extra_vars: dict[str, Any] | None = None) -> Any:
    """Safely evaluate restricted arithmetic/boolean corridor expressions without eval()."""
    if not isinstance(expr, str) or not expr.strip():
        raise CorridorExpressionError("Corridor expression must be a non-empty string")
    if len(expr) > 512:
        raise CorridorExpressionError("Corridor expression exceeds maximum length")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise CorridorExpressionError(f"Invalid corridor syntax: {exc}") from exc

    env: dict[str, Any] = {"probes": probes or {}, "True": True, "False": False, "None": None}
    if extra_vars:
        for k, v in extra_vars.items():
            if k not in _SAFE_FUNCS and not k.startswith("_"):
                env[k] = v

    def _eval(node: ast.AST, depth: int = 0) -> Any:
        if depth > 24:
            raise CorridorExpressionError("Corridor expression nesting too deep")
        if isinstance(node, ast.Expression):
            return _eval(node.body, depth + 1)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, bool, str)) or node.value is None:
                return node.value
            raise CorridorExpressionError(f"Unsupported constant type: {type(node.value).__name__}")
        if isinstance(node, ast.Name):
            if node.id.startswith("_") or node.id not in env:
                raise CorridorExpressionError(f"Unknown or forbidden identifier: {node.id}")
            return env[node.id]
        if isinstance(node, ast.Subscript):
            container = _eval(node.value, depth + 1)
            key = _eval(node.slice, depth + 1)
            if isinstance(container, dict):
                return container.get(key)
            if isinstance(container, (list, tuple)) and isinstance(key, int):
                return container[key]
            raise CorridorExpressionError("Subscript target must be dict or sequence")
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left, right = _eval(node.left, depth + 1), _eval(node.right, depth + 1)
            if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                return 0.0
            return _BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_eval(node.operand, depth + 1))
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                val = True
                for item in node.values:
                    val = _eval(item, depth + 1)
                    if not val:
                        return val
                return val
            if isinstance(node.op, ast.Or):
                val = False
                for item in node.values:
                    val = _eval(item, depth + 1)
                    if val:
                        return val
                return val
        if isinstance(node, ast.Compare):
            left = _eval(node.left, depth + 1)
            for op, comp in zip(node.ops, node.comparators):
                if type(op) not in _CMP_OPS:
                    raise CorridorExpressionError(f"Unsupported comparator: {type(op).__name__}")
                right = _eval(comp, depth + 1)
                if not _CMP_OPS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return _eval(node.body, depth + 1) if _eval(node.test, depth + 1) else _eval(node.orelse, depth + 1)
        if isinstance(node, ast.Call):
            if node.keywords:
                raise CorridorExpressionError("Keyword arguments forbidden in corridor expression")
            if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                target = _eval(node.func.value, depth + 1)
                if not isinstance(target, dict) or not (1 <= len(node.args) <= 2):
                    raise CorridorExpressionError("Only dict.get(key[, default]) is permitted")
                args = [_eval(arg, depth + 1) for arg in node.args]
                return target.get(*args)
            if isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
                args = [_eval(arg, depth + 1) for arg in node.args]
                return _SAFE_FUNCS[node.func.id](*args)
            raise CorridorExpressionError("Forbidden function call in corridor expression")
        if isinstance(node, (ast.List, ast.Tuple)):
            return [_eval(el, depth + 1) for el in node.elts]
        raise CorridorExpressionError(f"Disallowed AST node in corridor expression: {type(node).__name__}")

    return _eval(tree)
