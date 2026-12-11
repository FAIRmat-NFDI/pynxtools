# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Formulas in config files: calculate a value from other values.

Example: ``"@formula:${@attrs:laser/power} / ${@attrs:laser/rep_rate}"``.

Config files can come from users, so a formula must not be able to run
other code. That is why Python's ``eval`` is never used. Instead:

1. Python's ``ast`` module splits the formula into its parts, e.g. "a",
   "*" and "2" for "a * 2".
2. Each part is checked. Only numbers, text, the values in ``${...}``,
   ``+ - * / **``, brackets and the functions in ``FUNCTIONS`` are allowed.
3. This module calculates the result from the parts.
"""

import ast
import datetime
import logging
import operator
import re
import sys
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

logger = logging.getLogger("pynxtools")

#: A value or NeXus path in a formula, e.g. ``${@attrs:laser/power}``.
REFERENCE = re.compile(r"\$\{([^{}]*)\}")

#: The largest exponent for ``**``, so that a formula cannot freeze the
#: converter with a huge number such as ``10 ** 10 ** 10``.
MAX_EXPONENT = 100

#: The most values that ``linspace`` can make, so that a formula cannot
#: fill the memory.
MAX_VALUES = 10_000_000

#: The longest formula, in characters. Real formulas are much shorter.
MAX_LENGTH = 1000


class FormulaError(ValueError):
    """A formula is not allowed, or its calculation failed."""


def convert_units(value: Any, from_unit: str, to_unit: str) -> Any:
    """
    Convert a value from one unit to another.

    The result keeps its new unit, so it is written with this unit.
    Example: ``convert_units(30000, "V", "kV")`` gives 30 kV. If the value
    already has a unit, ``from_unit`` must fit it.
    """
    # pint is only loaded when a formula converts units.
    from pynxtools.units import ureg

    pint = sys.modules["pint"]
    if isinstance(value, pint.Quantity):
        return value.to(from_unit).to(to_unit)
    if not np.isscalar(value):
        value = np.asarray(value)
    return ureg.Quantity(value, from_unit).to(to_unit)


def parse_datetime(
    value: Any, date_format: str | None = None, timezone: str | None = None
) -> str:
    """
    Turn a date and time into an ISO 8601 text.

    ``date_format`` is the format of the text, e.g. ``"%d.%m.%Y %H:%M:%S"``
    for ``"10.12.2026 15:00:00"``. Without it, the text must be ISO 8601.

    The time zone is never guessed. A time zone in the value is kept.
    Otherwise ``timezone`` is used, e.g. ``"Europe/Berlin"``. Without either,
    the time is written without a time zone, and a warning is logged.
    """
    text = str(value)
    if date_format is None:
        moment = datetime.datetime.fromisoformat(text)
    else:
        moment = datetime.datetime.strptime(text, date_format)
    if moment.tzinfo is None and timezone is not None:
        try:
            moment = moment.replace(tzinfo=ZoneInfo(timezone))
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown time zone {timezone!r}.") from exc
    if moment.tzinfo is None:
        logger.warning(
            f"The time {text!r} has no time zone, so it is written without one."
        )
    return moment.isoformat()


def linspace(start: Any, stop: Any, num: Any) -> Any:
    """
    Make ``num`` evenly spaced values from ``start`` to ``stop``.

    Example: ``linspace(0, 1, 3)`` gives ``[0.0, 0.5, 1.0]``.
    """
    # The number of values can come from a file as a float, e.g. 3.0.
    num = int(num)
    if num > MAX_VALUES:
        raise FormulaError(f"linspace can make at most {MAX_VALUES} values.")
    return np.linspace(start, stop, num)


#: The functions that a formula can use.
FUNCTIONS: dict[str, Callable[..., Any]] = {
    "convert_units": convert_units,
    "parse_datetime": parse_datetime,
    "linspace": linspace,
    "mean": np.mean,
    "sum": np.sum,
    "min": np.min,
    "max": np.max,
    "abs": np.abs,
    "sqrt": np.sqrt,
    "exp": np.exp,
    "log": np.log,
    "log10": np.log10,
    "sin": np.sin,
    "cos": np.cos,
    "tan": np.tan,
    "round": np.round,
}

BINARY_OPERATORS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}

UNARY_OPERATORS: dict[type, Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

#: The parts of a parsed formula that are allowed. Everything else, e.g.
#: attribute access (``x.y``), indexing (``x[0]``) or lists, is refused.
ALLOWED_NODES = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.BinOp,
    ast.UnaryOp,
    ast.Call,
    *BINARY_OPERATORS,
    *UNARY_OPERATORS,
)


def check_formula(tree: ast.Expression, names: set[str]) -> None:
    """
    Raise FormulaError if the formula has a part that is not allowed.

    ``names`` are the names that stand for the ``${...}`` values, e.g.
    ``__ref0`` for the first one.
    """
    # The function names in calls, e.g. "sqrt" in "sqrt(2)".
    called = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise FormulaError(f"{type(node).__name__} is not allowed.")
        if isinstance(node, ast.Constant) and not isinstance(
            node.value, int | float | str
        ):
            raise FormulaError(f"The value {node.value!r} is not allowed.")
        if (
            isinstance(node, ast.Name)
            and node.id not in names
            and id(node) not in called
        ):
            raise FormulaError(f"Unknown name {node.id!r}.")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                raise FormulaError(
                    f"Unknown function. Allowed: {', '.join(FUNCTIONS)}."
                )
            if node.keywords:
                raise FormulaError("Functions only take values, not names=values.")


def power(base: Any, exponent: Any) -> Any:
    """
    Calculate ``base ** exponent``.

    Exponents larger than MAX_EXPONENT give an error.
    """
    size = np.abs(np.asarray(getattr(exponent, "magnitude", exponent)))
    if np.any(size > MAX_EXPONENT):
        raise FormulaError(f"Exponents larger than {MAX_EXPONENT} are not allowed.")
    # Python makes whole numbers as large as needed, which can take very long.
    # A float fails fast instead, e.g. 10.0 ** 100 ** 100.
    if isinstance(base, int):
        base = float(base)
    return base**exponent


def as_number(value: Any) -> Any:
    """
    Check a value before ``+ - * / **`` use it.

    Text is refused: "abc" * 3 would give "abcabcabc", and "a" * 10**12
    would fill the memory. A list becomes a numpy array, so that [1, 2] * 2
    gives [2, 4] and not [1, 2, 1, 2].
    """
    if isinstance(value, str | bytes | dict):
        raise FormulaError(f"{value!r} is not a number.")
    if isinstance(value, list | tuple):
        return np.asarray(value)
    return value


def calculate(node: ast.AST, values: dict[str, Any]) -> Any:
    """
    Calculate a checked formula, part by part.

    Example: for "__ref0 * 2", it first gets the value of __ref0 and the
    number 2, then multiplies them.
    """
    if isinstance(node, ast.Expression):
        return calculate(node.body, values)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return values[node.id]
    if isinstance(node, ast.UnaryOp):
        operand = as_number(calculate(node.operand, values))
        return UNARY_OPERATORS[type(node.op)](operand)
    if isinstance(node, ast.BinOp):
        left = as_number(calculate(node.left, values))
        right = as_number(calculate(node.right, values))
        if isinstance(node.op, ast.Pow):
            return power(left, right)
        return BINARY_OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        arguments = [calculate(argument, values) for argument in node.args]
        return FUNCTIONS[node.func.id](*arguments)
    raise FormulaError(f"{type(node).__name__} is not allowed.")


def evaluate_formula(expression: str, resolve: Callable[[str], Any]) -> Any:
    """
    Calculate a formula.

    ``resolve`` gets the text inside each ``${...}``, e.g. ``@attrs:power``,
    and returns its value. If it returns None for any of them, the formula
    gives None, like a lookup that finds nothing.

    Raises FormulaError if the formula is not allowed or its calculation fails.

    Example: ``evaluate_formula("${a} * 2", {"a": 3}.get)`` gives 6.
    """
    references: list[str] = []

    def to_name(match: re.Match) -> str:
        # Example: "${@attrs:power} / 2" becomes "__ref0 / 2".
        reference = match.group(1).strip()
        if not reference:
            raise FormulaError("${} is empty.")
        references.append(reference)
        return f"__ref{len(references) - 1}"

    text = REFERENCE.sub(to_name, expression).strip()
    if not text:
        raise FormulaError("The formula is empty.")
    if len(text) > MAX_LENGTH:
        raise FormulaError(f"A formula can have at most {MAX_LENGTH} characters.")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"The formula is not valid: {exc.msg}.") from exc
    # Python gives up on formulas with too many brackets inside each other.
    except (MemoryError, RecursionError) as exc:
        raise FormulaError("The formula is too deeply nested.") from exc
    names = {f"__ref{index}" for index in range(len(references))}
    check_formula(tree, names)

    values = {}
    for index, reference in enumerate(references):
        value = resolve(reference)
        if value is None:
            return None
        values[f"__ref{index}"] = value
    try:
        return calculate(tree, values)
    except FormulaError:
        raise
    # pint and numpy raise these for values or units that do not fit.
    except (ArithmeticError, AttributeError, TypeError, ValueError) as exc:
        raise FormulaError(f"The calculation failed: {exc}") from exc
    except RecursionError as exc:
        raise FormulaError("The formula is too deeply nested.") from exc
