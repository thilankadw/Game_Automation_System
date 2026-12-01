"""Parse and evaluate operator-defined balance check formulas.

Operators describe how a spin's balance should move with an arithmetic
expression such as ``prev_balance - bet + win``. Expressions are parsed with
``ast`` and interpreted with Decimal arithmetic; Python code is never
evaluated. Editing a game validates the formula through this module, and the
session check reuses the same parser so the saved rule and the applied rule
cannot drift.
"""

from __future__ import annotations

import ast
import re
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    Decimal,
    DecimalException,
)
from typing import Any

DEFAULT_BALANCE_FORMULA = "prev_balance - bet + win"

_CANONICAL_NAMES = frozenset(
    {
        "balance",
        "prev_balance",
        "bet",
        "win",
        "prev_bet",
        "prev_win",
        "is_freespin",
        "prev_is_freespin",
        "spin_number",
        "prev_spin_number",
    }
)

# Short and verbose spellings keep the common operator examples readable while
# the evaluator only has to know the canonical names above.
_NAME_ALIASES = {
    "bal": "balance",
    "current_balance": "balance",
    "previous_balance": "prev_balance",
    "prev_bal": "prev_balance",
    "last_balance": "prev_balance",
    "current_win": "win",
    "previous_win": "prev_win",
    "last_win": "prev_win",
    "current_bet": "bet",
    "previous_bet": "prev_bet",
    "last_bet": "prev_bet",
    "freespin": "is_freespin",
    "is_free_spin": "is_freespin",
    "prev_freespin": "prev_is_freespin",
    "previous_freespin": "prev_is_freespin",
}

_SPACED_NAME_PATTERN = re.compile(
    r"\b(prev|previous|last|current)\s+(bal|balance|win|bet)\b",
    re.IGNORECASE,
)
_ASSIGNMENT_PATTERN = re.compile(r"(?<![=!<>])=(?!=)")
_EQUATION_LHS_NAMES = frozenset(
    {"bal", "balance", "expected", "expected_balance"}
)
_BINARY_OPERATORS = (
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
)
_UNARY_OPERATORS = (ast.UAdd, ast.USub, ast.Not)
_COMPARISON_OPERATORS = (
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)
_BOOLEAN_OPERATORS = (ast.And, ast.Or)
_FUNCTION_NAMES = frozenset({"abs", "ceil", "floor", "max", "min", "round"})


class FormulaError(ValueError):
    """Raised when a balance formula cannot be parsed or evaluated."""


class MissingValueError(FormulaError):
    """Raised when a formula needs a reading value that is not available."""


def _alias_name(name: str) -> str:
    """Return the canonical variable name for an operator spelling."""
    lowered = name.lower()
    return _NAME_ALIASES.get(lowered, lowered)


def normalize_formula(formula: str) -> str:
    """Return a formula with the accepted equation and alias syntax applied.

    Operators may write a full equation such as ``balance = prev bal - bet +
    win`` or only the expression. Spaced aliases are folded into underscore
    names so the AST contains ordinary identifiers.

    Args:
        formula: Operator-entered balance check formula.

    Returns:
        The normalized expression used by ``ast``.

    Raises:
        FormulaError: If the formula is blank, uses a malformed equation, or
            assigns to something other than the balance.
    """
    text = formula.strip()
    if not text:
        raise FormulaError("Balance check formula is required.")

    text = _SPACED_NAME_PATTERN.sub(
        lambda match: f"{match.group(1)}_{match.group(2)}".lower(),
        text,
    )

    assignment = _ASSIGNMENT_PATTERN.search(text)
    if assignment is not None:
        if _ASSIGNMENT_PATTERN.search(text, assignment.end()) is not None:
            raise FormulaError(
                "Balance check formula may contain only one '=' assignment."
            )
        left = text[: assignment.start()].strip().lower()
        if left not in _EQUATION_LHS_NAMES:
            raise FormulaError(
                "An equation must assign to balance, for example "
                "'balance = prev_balance - bet + win'."
            )
        text = text[assignment.end() :].strip()

    if not text:
        raise FormulaError("Balance check formula is missing an expression.")
    return text


def _validate_node(node: ast.AST) -> None:
    """Reject syntax outside the balance formula's read-only expression set."""
    if isinstance(node, ast.Expression):
        _validate_node(node.body)
        return

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return
        if isinstance(node.value, (int, float, Decimal)):
            return
        raise FormulaError("Balance check formula only accepts numbers.")

    if isinstance(node, ast.Name):
        name = node.id.lower()
        if name not in _CANONICAL_NAMES and name not in _NAME_ALIASES:
            allowed = ", ".join(sorted(_CANONICAL_NAMES))
            raise FormulaError(
                f"Unknown balance check variable '{node.id}'. "
                f"Use one of: {allowed}."
            )
        return

    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, _BINARY_OPERATORS):
            raise FormulaError("Only +, -, *, /, and % are allowed.")
        _validate_node(node.left)
        _validate_node(node.right)
        return

    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _UNARY_OPERATORS):
            raise FormulaError("Only unary +, -, and 'not' are allowed.")
        _validate_node(node.operand)
        return

    if isinstance(node, ast.BoolOp):
        if not isinstance(node.op, _BOOLEAN_OPERATORS):
            raise FormulaError("Only 'and' and 'or' are allowed.")
        for value in node.values:
            _validate_node(value)
        return

    if isinstance(node, ast.Compare):
        for operator in node.ops:
            if not isinstance(operator, _COMPARISON_OPERATORS):
                raise FormulaError("Only numeric comparisons are allowed.")
        _validate_node(node.left)
        for comparator in node.comparators:
            _validate_node(comparator)
        return

    if isinstance(node, ast.IfExp):
        _validate_node(node.test)
        _validate_node(node.body)
        _validate_node(node.orelse)
        return

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise FormulaError("Only the supported math functions can be called.")
        if node.func.id.lower() not in _FUNCTION_NAMES:
            allowed = ", ".join(sorted(_FUNCTION_NAMES))
            raise FormulaError(
                f"Unknown balance check function '{node.func.id}'. "
                f"Use one of: {allowed}."
            )
        if node.keywords:
            raise FormulaError("Balance check functions do not accept keywords.")
        for argument in node.args:
            if isinstance(argument, ast.Starred):
                raise FormulaError("Starred arguments are not supported.")
            _validate_node(argument)
        return

    raise FormulaError(
        f"Unsupported syntax in balance check formula: "
        f"{node.__class__.__name__}."
    )


def validate_formula(formula: str) -> str:
    """Validate an operator-entered balance formula.

    Args:
        formula: Formula to validate.

    Returns:
        The original formula when it can be parsed.

    Raises:
        FormulaError: If the formula has invalid syntax, unknown variables, or
            unsupported operations.
    """
    compile_formula(formula)
    return formula


def compile_formula(formula: str) -> ast.Expression:
    """Parse and validate a balance formula once for repeated evaluation.

    Args:
        formula: Operator-entered balance check formula.

    Returns:
        A validated expression tree.

    Raises:
        FormulaError: If the formula has invalid syntax, unknown variables, or
            unsupported operations.
    """
    normalized = normalize_formula(formula)
    try:
        expression = ast.parse(normalized, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(
            f"Balance check formula is invalid: {exc.msg}."
        ) from exc

    _validate_node(expression)
    return expression


def _resolve_name(name: str, values: dict[str, Any]) -> Any:
    """Look up a reading value, failing when it was not read by OCR."""
    canonical = _alias_name(name)
    if canonical not in values or values[canonical] is None:
        raise MissingValueError(
            f"{canonical} is not available for this reading."
        )
    return values[canonical]


def _as_decimal(value: Any) -> Decimal:
    """Convert a formula value to a finite Decimal."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    raise FormulaError("Balance check formula produced a non-numeric value.")


def _compare(left: Any, right: Any, operator: ast.cmpop) -> bool:
    """Apply one comparison operator to two formula values."""
    if isinstance(operator, ast.Eq):
        return left == right
    if isinstance(operator, ast.NotEq):
        return left != right
    if isinstance(operator, ast.Lt):
        return left < right
    if isinstance(operator, ast.LtE):
        return left <= right
    if isinstance(operator, ast.Gt):
        return left > right
    if isinstance(operator, ast.GtE):
        return left >= right
    raise FormulaError("Unsupported comparison in balance check formula.")


def _call_function(name: str, arguments: list[Any]) -> Any:
    """Run one whitelisted math function with Decimal inputs."""
    lowered = name.lower()

    def require(count: int) -> None:
        if len(arguments) != count:
            raise FormulaError(
                f"{lowered}() expects {count} argument"
                f"{'' if count == 1 else 's'}."
            )

    if lowered == "abs":
        require(1)
        return abs(_as_decimal(arguments[0]))

    if lowered == "min":
        if not arguments:
            raise FormulaError("min() expects at least one argument.")
        return min(_as_decimal(argument) for argument in arguments)

    if lowered == "max":
        if not arguments:
            raise FormulaError("max() expects at least one argument.")
        return max(_as_decimal(argument) for argument in arguments)

    if lowered == "round":
        if len(arguments) not in {1, 2}:
            raise FormulaError("round() expects one or two arguments.")
        digits = 0
        if len(arguments) == 2:
            digits = int(_as_decimal(arguments[1]))
        return round(_as_decimal(arguments[0]), digits)

    if lowered == "floor":
        require(1)
        return _as_decimal(arguments[0]).to_integral_value(
            rounding=ROUND_FLOOR
        )

    if lowered == "ceil":
        require(1)
        return _as_decimal(arguments[0]).to_integral_value(
            rounding=ROUND_CEILING
        )

    raise FormulaError(f"Unknown balance check function '{name}'.")


def _evaluate_node(node: ast.AST, values: dict[str, Any]) -> Any:
    """Interpret one validated expression node."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value
        return _as_decimal(node.value)

    if isinstance(node, ast.Name):
        return _resolve_name(node.id, values)

    if isinstance(node, ast.BinOp):
        left = _as_decimal(_evaluate_node(node.left, values))
        right = _as_decimal(_evaluate_node(node.right, values))
        try:
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.Mod):
                return left % right
        except (DecimalException, ZeroDivisionError) as exc:
            raise FormulaError(
                "Balance check formula could not be calculated: division "
                "by zero or an out-of-range value."
            ) from exc
        raise FormulaError("Unsupported arithmetic in balance check formula.")

    if isinstance(node, ast.UnaryOp):
        operand = _evaluate_node(node.operand, values)
        if isinstance(node.op, ast.Not):
            return not bool(operand)
        number = _as_decimal(operand)
        return -number if isinstance(node.op, ast.USub) else +number

    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result: Any = True
            for value in node.values:
                result = _evaluate_node(value, values)
                if not bool(result):
                    return result
            return result

        result = False
        for value in node.values:
            result = _evaluate_node(value, values)
            if bool(result):
                return result
        return result

    if isinstance(node, ast.Compare):
        left = _evaluate_node(node.left, values)
        for operator, comparator in zip(
            node.ops, node.comparators, strict=True
        ):
            right = _evaluate_node(comparator, values)
            if not _compare(left, right, operator):
                return False
            left = right
        return True

    if isinstance(node, ast.IfExp):
        condition = _evaluate_node(node.test, values)
        branch = node.body if bool(condition) else node.orelse
        return _evaluate_node(branch, values)

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise FormulaError("Unsupported function call.")
        arguments = [_evaluate_node(argument, values) for argument in node.args]
        return _call_function(node.func.id, arguments)

    raise FormulaError("Unsupported syntax in balance check formula.")


def evaluate_expression(
    expression: ast.Expression, values: dict[str, Any]
) -> Decimal:
    """Evaluate a compiled formula against one reading's values.

    Args:
        expression: Tree returned by ``compile_formula``.
        values: Canonical reading values keyed by variable name.

    Returns:
        The expected balance as a finite Decimal.

    Raises:
        MissingValueError: If the formula uses a value OCR did not read.
        FormulaError: If the expression cannot produce a numeric balance.
    """
    result = _evaluate_node(expression.body, values)
    if isinstance(result, bool):
        raise FormulaError(
            "Balance check formula must produce a number, not true or false."
        )
    amount = _as_decimal(result)
    if not amount.is_finite():
        raise FormulaError(
            "Balance check formula produced a non-finite amount."
        )
    return amount


def evaluate_formula(formula: str, values: dict[str, Any]) -> Decimal:
    """Compile and evaluate a formula in one step.

    Args:
        formula: Operator-entered balance check formula.
        values: Canonical reading values keyed by variable name.

    Returns:
        The expected balance as a finite Decimal.

    Raises:
        FormulaError: If the formula is invalid or cannot be evaluated.
    """
    return evaluate_expression(compile_formula(formula), values)
