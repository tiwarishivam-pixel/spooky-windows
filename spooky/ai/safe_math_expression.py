"""
Turns a formula Claude writes for a graph, like "2*x + 1" or "sin(x)/x", into
a function of x, without ever running it as Python code.

The text is parsed into a syntax tree and only arithmetic, x, a few constants
and a list of maths functions are allowed. Anything else (names, attributes,
imports, calls to other things) is refused, so a reply can never make Spooky
run code.
"""

import ast
import re
from typing import Callable

import numpy

ALLOWED_FUNCTIONS = {
    "sin": numpy.sin,
    "cos": numpy.cos,
    "tan": numpy.tan,
    "asin": numpy.arcsin,
    "acos": numpy.arccos,
    "atan": numpy.arctan,
    "sinh": numpy.sinh,
    "cosh": numpy.cosh,
    "tanh": numpy.tanh,
    "exp": numpy.exp,
    "log": numpy.log,
    "ln": numpy.log,
    "log10": numpy.log10,
    "log2": numpy.log2,
    "sqrt": numpy.sqrt,
    "abs": numpy.abs,
    "floor": numpy.floor,
    "ceil": numpy.ceil,
}
ALLOWED_CONSTANTS = {"pi": numpy.pi, "e": numpy.e}
ALLOWED_BINARY_OPERATORS = {
    ast.Add: numpy.add,
    ast.Sub: numpy.subtract,
    ast.Mult: numpy.multiply,
    ast.Div: numpy.divide,
    ast.Pow: numpy.power,
    ast.Mod: numpy.mod,
}
ALLOWED_UNARY_OPERATORS = {ast.UAdd: numpy.positive, ast.USub: numpy.negative}
MAXIMUM_EXPRESSION_LENGTH = 200


class UnsafeExpressionError(ValueError):
    pass


def compile_function_of_x(expression_text: str) -> Callable[[numpy.ndarray], numpy.ndarray]:
    """Returns f(x) for an array of x values. Raises UnsafeExpressionError for anything not plain maths."""
    if len(expression_text) > MAXIMUM_EXPRESSION_LENGTH:
        raise UnsafeExpressionError("expression is too long")
    # People write powers as ^; Python's ^ is something else entirely.
    normalized_text = expression_text.replace("^", "**").strip()
    # "y = ..." and "f(x) = ..." are the same formula.
    normalized_text = re.sub(r"^\s*(?:y|f\s*\(\s*x\s*\))\s*=", "", normalized_text, flags=re.IGNORECASE).strip()
    try:
        syntax_tree = ast.parse(normalized_text, mode="eval")
    except SyntaxError as error:
        raise UnsafeExpressionError(f"not a formula: {expression_text!r}") from error
    _check_node(syntax_tree.body)

    def evaluate(x_values: numpy.ndarray) -> numpy.ndarray:
        with numpy.errstate(all="ignore"):
            result = _evaluate_node(syntax_tree.body, x_values)
        return numpy.broadcast_to(numpy.asarray(result, dtype=float), numpy.shape(x_values)).astype(float)

    return evaluate


def _check_node(node: ast.AST) -> None:
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)) or isinstance(node.value, bool):
            raise UnsafeExpressionError("only numbers are allowed as constants")
    elif isinstance(node, ast.Name):
        if node.id != "x" and node.id not in ALLOWED_CONSTANTS:
            raise UnsafeExpressionError(f"unknown name {node.id!r}")
    elif isinstance(node, ast.BinOp):
        if type(node.op) not in ALLOWED_BINARY_OPERATORS:
            raise UnsafeExpressionError("operator not allowed")
        _check_node(node.left)
        _check_node(node.right)
    elif isinstance(node, ast.UnaryOp):
        if type(node.op) not in ALLOWED_UNARY_OPERATORS:
            raise UnsafeExpressionError("operator not allowed")
        _check_node(node.operand)
    elif isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_FUNCTIONS:
            raise UnsafeExpressionError("function not allowed")
        if node.keywords or len(node.args) != 1:
            raise UnsafeExpressionError("maths functions take exactly one value")
        _check_node(node.args[0])
    else:
        raise UnsafeExpressionError(f"{type(node).__name__} is not allowed in a formula")


def _evaluate_node(node: ast.AST, x_values: numpy.ndarray):
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return x_values if node.id == "x" else ALLOWED_CONSTANTS[node.id]
    if isinstance(node, ast.BinOp):
        return ALLOWED_BINARY_OPERATORS[type(node.op)](
            _evaluate_node(node.left, x_values), _evaluate_node(node.right, x_values)
        )
    if isinstance(node, ast.UnaryOp):
        return ALLOWED_UNARY_OPERATORS[type(node.op)](_evaluate_node(node.operand, x_values))
    return ALLOWED_FUNCTIONS[node.func.id](_evaluate_node(node.args[0], x_values))
