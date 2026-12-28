"""Zero-cost offline local utility tools: desktop notification, text transforms, and safe AST math calculator."""

from __future__ import annotations

import ast
import base64
import json
import math
import operator
from typing import Any, Literal
from urllib.parse import quote, unquote

from pydantic import BaseModel, Field

from local_agent.tools import ToolRegistry, ToolResult
from local_agent.tools.win_power import notify_desktop

_SAFE_OPS: dict[type[ast.AST], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
_SAFE_FUNCS: dict[str, Any] = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "floor": math.floor,
    "ceil": math.ceil,
}
_SAFE_CONSTS: dict[str, float] = {"pi": math.pi, "e": math.e}


def _eval_ast_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _SAFE_CONSTS:
        return _SAFE_CONSTS[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large")
        return float(_SAFE_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return float(_SAFE_OPS[type(node.op)](_eval_ast_node(node.operand)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        args = [_eval_ast_node(a) for a in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))
    raise ValueError("Unsupported math expression")


def safe_calculate(expression: str) -> float:
    cleaned = expression.strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    tree = ast.parse(cleaned, mode="eval")
    val = _eval_ast_node(tree)
    return int(val) if isinstance(val, float) and val.is_integer() and abs(val) < 1e15 else round(val, 8)


class NotifyArgs(BaseModel):
    title: str = Field(default="Fawri", max_length=120)
    message: str = Field(min_length=1, max_length=240)
    sound: bool = True


class TextTransformArgs(BaseModel):
    action: Literal[
        "count",
        "upper",
        "lower",
        "sort_lines",
        "dedupe_lines",
        "json_format",
        "base64_encode",
        "base64_decode",
        "url_encode",
        "url_decode",
    ] = Field(description="Local text utility transform.")
    text: str = Field(description="Input text to inspect or transform.")


class CalcArgs(BaseModel):
    expression: str = Field(min_length=1, max_length=200, description="Arithmetic expression like '(2500*1.19)/12'.")


def _handle_notify(args: NotifyArgs) -> ToolResult:
    ok = notify_desktop(args.title, args.message, sound=args.sound)
    return ToolResult(ok=ok, summary=f"تم إرسال الإشعار: {args.title}" if ok else "تعذّر إرسال إشعار Windows.")


def _handle_text_transform(args: TextTransformArgs) -> ToolResult:
    t = args.text
    if args.action == "count":
        stats = {"chars": len(t), "words": len(t.split()), "lines": len(t.splitlines()) if t else 0}
        return ToolResult(ok=True, summary=f"{stats['words']} كلمة · {stats['chars']} حرف · {stats['lines']} سطر.", data=stats)
    if args.action == "upper":
        out = t.upper()
    elif args.action == "lower":
        out = t.lower()
    elif args.action == "sort_lines":
        out = "\n".join(sorted(t.splitlines()))
    elif args.action == "dedupe_lines":
        out = "\n".join(dict.fromkeys(t.splitlines()))
    elif args.action == "json_format":
        out = json.dumps(json.loads(t), indent=2, ensure_ascii=False)
    elif args.action == "base64_encode":
        out = base64.b64encode(t.encode("utf-8")).decode("ascii")
    elif args.action == "base64_decode":
        out = base64.b64decode(t.encode("ascii")).decode("utf-8")
    elif args.action == "url_encode":
        out = quote(t, safe="")
    else:
        out = unquote(t)
    return ToolResult(ok=True, summary=out[:300], data={"result": out})


def _handle_calc(args: CalcArgs) -> ToolResult:
    try:
        value = safe_calculate(args.expression)
        return ToolResult(ok=True, summary=f"{args.expression} = {value}", data={"expression": args.expression, "result": value})
    except Exception as exc:
        return ToolResult(ok=False, summary="تعبير رياضي غير صالح.", error=str(exc))


def register_quick_util_tools(registry: ToolRegistry) -> None:
    """Register 3 zero-cost offline local utility tools."""
    registry.register(
        name="send_notification",
        description="Display a native Windows toast notification with optional sound chime.",
        args_model=NotifyArgs,
        handler=_handle_notify,
    )
    registry.register(
        name="text_transform",
        description="Offline text/data transforms: count, upper, lower, sort_lines, dedupe_lines, json_format, base64/url encode/decode.",
        args_model=TextTransformArgs,
        handler=_handle_text_transform,
    )
    registry.register(
        name="calculate_math",
        description="Safe offline arithmetic & scientific calculator (no eval).",
        args_model=CalcArgs,
        handler=_handle_calc,
    )
