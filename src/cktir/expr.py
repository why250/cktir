"""Safe AST-based parameter expression evaluator for CktIR."""
from __future__ import annotations

import ast
import math
import operator
import re
from collections.abc import Callable, Mapping
from graphlib import TopologicalSorter

from .fmt import parse_eng_number
from .model import Module

_ENG_LITERAL_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<num>\d+(?:\.\d*)?|\.\d+)(?P<suffix>meg|[fpnukgtFPNUKGTmM])(?![A-Za-z0-9_])"
)

_BINARY_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS: dict[str, Callable[..., float]] = {
    "abs": abs,
    "acos": math.acos,
    "asin": math.asin,
    "atan": math.atan,
    "atan2": math.atan2,
    "ceil": lambda x: float(math.ceil(x)),
    "cos": math.cos,
    "cosh": math.cosh,
    "exp": math.exp,
    "floor": lambda x: float(math.floor(x)),
    "int": lambda x: float(int(x)),
    "ln": math.log,
    "log": math.log,
    "log10": math.log10,
    "max": max,
    "min": min,
    "pow": math.pow,
    "pwr": lambda x, y: math.pow(abs(x), y),
    "round": lambda x: float(round(x)),
    "sgn": lambda x: 1.0 if x > 0 else (-1.0 if x < 0 else 0.0),
    "sin": math.sin,
    "sinh": math.sinh,
    "sqrt": math.sqrt,
    "tan": math.tan,
    "tanh": math.tanh,
}

_SAFE_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}


def _expand_eng_literals(expr: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        val = parse_eng_number(match.group(0))
        return repr(val) if val is not None else match.group(0)

    return _ENG_LITERAL_RE.sub(_replace, expr)


def _eval_ast(node: ast.AST, scope: Mapping[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body, scope)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in scope:
            return float(scope[node.id])
        low = node.id.lower()
        if low in _SAFE_CONSTANTS:
            return _SAFE_CONSTANTS[low]
        raise ValueError(f"Undefined parameter '{node.id}' in expression.")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast(node.operand, scope))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_ast(node.left, scope)
        right = _eval_ast(node.right, scope)
        return _BINARY_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        fn = _SAFE_FUNCS.get(node.func.id.lower())
        if fn is None:
            raise ValueError(f"Unsupported function '{node.func.id}' in expression.")
        args = [_eval_ast(arg, scope) for arg in node.args]
        return float(fn(*args))
    raise ValueError(f"Unsupported syntax node '{type(node).__name__}' in parameter expression.")


def eval_param_expr(raw_value: str, scope: Mapping[str, float] | None = None) -> float:
    """Safely evaluate a CktIR parameter literal or `{EXPR}` arithmetic expression."""
    text = str(raw_value).strip()
    if text.startswith("{") and text.endswith("}"):
        text = text[1:-1].strip()
    direct = parse_eng_number(text)
    if direct is not None:
        return direct
    expanded = _expand_eng_literals(text)
    try:
        tree = ast.parse(expanded, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid parameter expression '{raw_value}': {exc.msg}") from exc
    return _eval_ast(tree, scope or {})


def resolve_module_params(
    module: Module,
    overrides: Mapping[str, str] | None = None,
    parent_scope: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Resolve all parameters of a Module in topological dependency order."""
    from .erc import _referenced_params

    merged: dict[str, str] = dict(module.params)
    resolved: dict[str, float] = {}

    # Evaluate explicit overrides in parent scope first
    if overrides:
        for k, v in overrides.items():
            resolved[k] = eval_param_expr(v, parent_scope or {})
            merged.pop(k, None)

    sorter: TopologicalSorter[str] = TopologicalSorter()
    for pname, pval in merged.items():
        deps = [ident for ident in _referenced_params(pval) if ident in merged]
        sorter.add(pname, *deps)

    for pname in sorter.static_order():
        if pname in merged:
            resolved[pname] = eval_param_expr(merged[pname], resolved)

    return resolved
