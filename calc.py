"""Exact arithmetic for the models (they are bad at doing sums in their head, small ones especially).

Only numbers, + - * / // % **, parentheses and a few math functions are accepted: the expression is
parsed with ast and walked by hand, never passed to eval, so a model cannot run code with it.
"""
import ast
import math
import operator

TOOLS = [{"type": "function", "function": {
    "name": "calculate",
    "description": "Exact arithmetic. Use it for every calculation instead of working it out yourself (sums, "
                   "percentages, changes, averages, conversions). One Python-style expression, with . for "
                   "decimals and no thousands separators, e.g. (60012.33 - 59623.36) / 59623.36 * 100. "
                   "Functions: sqrt, log, log10, exp, abs, round, min, max; constants: pi, e.",
    "parameters": {"type": "object", "properties": {
        "expression": {"type": "string", "description": "The expression, e.g. 120 * 349.46"}},
        "required": ["expression"]}}}]

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
       ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCS = {"sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp,
         "abs": abs, "round": round, "min": min, "max": max}
CONSTS = {"pi": math.pi, "e": math.e}
MAX_EXP = 1000      # 9 ** 9 ** 9 would take forever
MAX_BITS = 100_000  # and so would (10 ** 1000) ** 1000


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name) and node.id in CONSTS:
        return CONSTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > MAX_EXP or (
                isinstance(left, int) and left.bit_length() * abs(right) > MAX_BITS)):
            raise ValueError("the result would be too large")
        return OPS[type(node.op)](left, right)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS
            and not node.keywords):
        return FUNCS[node.func.id](*[_eval(a) for a in node.args])
    if isinstance(node, ast.Tuple):
        raise ValueError("commas are not allowed: use . for decimals and no thousands separators")
    raise ValueError(f"'{ast.unparse(node)}' is not allowed: use only numbers, operators and "
                     + ", ".join([*FUNCS, *CONSTS]))


def run(args):
    expr = str(args.get("expression") or "").strip()
    if not expr:
        return "Error: write the expression to calculate."
    try:
        value = _eval(ast.parse(expr, mode="eval"))
    except SyntaxError:
        return f"Error: '{expr}' is not a valid expression (use . for decimals and no thousands separators)."
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as e:
        return f"Error: {e}"
    if isinstance(value, float):
        if not math.isfinite(value):
            return f"Error: the result is not a finite number ({value})."
        value = f"{value:.12g}"
    return f"{expr} = {value}"
