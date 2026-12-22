# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Formulas in config files: calculate a value from other values.

Example: ``"@formula:${@attrs:laser/power} / ${@attrs:laser/rep_rate}"``.

To prevent arbitrary code execution, formulas are evaluated using a
restricted set of expressions rather than Python's ``eval``:

1. Python's ``ast`` module splits the formula into its parts, e.g. "a",
   "*" and "2" for "a * 2".
2. Each part is checked. Only numbers, text, the values in ``${...}``,
   ``+ - * / **``, brackets and the functions in ``FUNCTIONS`` are allowed.
3. This module calculates the result from the parts.
"""

import ast
import datetime
import inspect
import logging
import operator
import re
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pint

from pynxtools.units import check_unit, to_ureg_quantity, ureg

logger = logging.getLogger("pynxtools")

#: A value or NeXus path in a formula, e.g. ``${@attrs:laser/power}``.
FORMULA_REFERENCE = re.compile(r"\$\{([^{}]*)\}")

#: The largest exponent for ``**``, so that a formula cannot freeze the
#: converter with a huge number such as ``10 ** 10 ** 10``.
MAX_EXPONENT = 25

#: The most values that ``linspace`` can make, so that a formula cannot
#: fill the memory.
MAX_VALUES = 1_000_000

#: The longest formula, in characters. Real formulas are much shorter.
MAX_LENGTH = 1000

#: The longest chain of formulas that wait for each other, e.g. "a" needs
#: "b", which needs "c" (a chain of 3). Real chains have 2 or 3 formulas.
#: Without a limit, a chain of a few hundred formulas would stop the whole
#: conversion with a Python error (RecursionError).
MAX_CHAIN = 20

#: The range of whole numbers that a NeXus file can store (64 bits).
SMALLEST_WHOLE_NUMBER = -(2**63)
LARGEST_WHOLE_NUMBER = 2**63 - 1


class FormulaError(ValueError):
    """A formula is not allowed, or its calculation failed."""


def as_number(value: Any) -> Any:
    """
    Check that a value is a number before a formula calculates with it.

    Allowed are numbers, numpy arrays of numbers and values with a unit.
    A list or tuple becomes a numpy array, so that [1, 2] * 2 gives [2, 4]
    and not [1, 2, 1, 2]. A value with a unit is moved into ``ureg``, the
    unit registry of pynxtools, so that values from different file parsers
    can be used together.

    Everything else gives a FormulaError. Example: text is refused, because
    "a" * 10**12 would make a text with 10**12 letters and fill the memory.
    """
    if isinstance(value, pint.Quantity):
        try:
            value = to_ureg_quantity(value)
        except pint.errors.PintError as exc:
            raise FormulaError(f"The unit {value.units} is not known.") from exc
        return ureg.Quantity(as_number(value.magnitude), value.units)
    if type(value) is int and not (
        SMALLEST_WHOLE_NUMBER <= value <= LARGEST_WHOLE_NUMBER
    ):
        raise FormulaError("A whole number in the formula is too large.")
    if type(value) in (int, float, complex):
        return value
    if isinstance(value, str):
        raise FormulaError(f"{value!r} is text, not a number.")
    if type(value) in (list, tuple):
        value = np.asarray(value)
    if type(value) is np.ndarray or isinstance(value, np.generic):
        if value.dtype.kind in "iufc":
            return value
        if value.dtype.kind in "SU":
            raise FormulaError("Text cannot be used in a calculation.")
        raise FormulaError(
            f"Values of type {value.dtype} cannot be used in a calculation."
        )
    raise FormulaError(
        f"Values of type {type(value).__name__} cannot be used in a calculation."
    )


def whole_numbers_to_float(value: Any) -> Any:
    """
    Turn whole numbers into floats, also inside arrays and values with a unit.

    Python makes whole numbers as large as needed, which can take very long.
    A float fails fast instead. Example: 10 ** 25 ** 25 would be a whole number
    with more than 10**35 digits, while 10.0 ** 25 ** 25 fails at once.
    """
    if isinstance(value, ureg.Quantity):
        return ureg.Quantity(whole_numbers_to_float(value.magnitude), value.units)
    if isinstance(value, int | np.integer):
        return float(value)
    if isinstance(value, np.ndarray) and value.dtype.kind in "iu":
        return value.astype(np.float64)
    return value


def is_finite(value: Any) -> bool:
    """
    Return True if a number, or every number in an array, is not inf or nan.

    Values that are not numbers, e.g. a unit text, also give True.
    """
    magnitude = np.asarray(getattr(value, "magnitude", value))
    if magnitude.dtype.kind not in "iufc":
        return True
    return bool(np.all(np.isfinite(magnitude)))


def without_overflow(function: Callable[..., Any], *values: Any) -> Any:
    """
    Calculate ``function(*values)`` and check that the result is not too
    large to be stored.

    Without this check, some results would be wrong without any warning:

    - numpy keeps whole numbers in 64 bits. A larger result wraps around,
      e.g. 2**62 * 2 gives a negative number.
    - Python turns a float that is too large into inf, e.g. 1e308 * 10.
    - Python makes whole numbers as large as needed, but a NeXus file can only
      store them up to 64 bits.

    Values that are already inf or nan, e.g. from a file, stay allowed.
    """
    result = function(*values)
    magnitude = getattr(result, "magnitude", result)
    if type(magnitude) is int:
        if not SMALLEST_WHOLE_NUMBER <= magnitude <= LARGEST_WHOLE_NUMBER:
            raise FormulaError("The result is too large to be stored.")
    elif np.asarray(magnitude).dtype.kind in "iu":
        # Calculate again with floats, which do not wrap around.
        limits = np.iinfo(np.asarray(magnitude).dtype)
        as_float = function(*(whole_numbers_to_float(value) for value in values))
        as_float = getattr(as_float, "magnitude", as_float)
        # A float cannot hold the largest whole number exactly, so compare
        # with the next number above it, e.g. 2**63 for 64 bits.
        too_large = np.any(as_float >= float(limits.max) + 1)
        if too_large or np.any(as_float < limits.min):
            raise FormulaError("The result is too large to be stored.")
    elif not is_finite(result) and all(is_finite(value) for value in values):
        raise FormulaError("The result is too large to be stored.")
    return result


def convert_units(value: Any, from_unit: Any, to_unit: Any) -> Any:
    """
    Convert a value from one unit to another.

    The result keeps its new unit, so it is written with this unit.
    Example: ``convert_units(30000, "V", "kV")`` gives 30 kV. If the value
    already has a unit, ``from_unit`` must fit it.
    """
    for unit in (from_unit, to_unit):
        if not isinstance(unit, str):
            raise FormulaError(f"A unit must be text, e.g. 'kV', not {unit!r}.")
        # The unit text can come from a file, e.g. ${@attrs:unit}.
        try:
            check_unit(unit)
        except ValueError as exc:
            raise FormulaError(str(exc)) from exc
    value = as_number(value)
    if isinstance(value, ureg.Quantity):
        return value.to(from_unit).to(to_unit)
    return ureg.Quantity(value, from_unit).to(to_unit)


def can_have_unit(value: Any) -> bool:
    """Return True for a number or numbers without a unit, e.g. 3 or [1, 2]."""
    if value is None or isinstance(value, (bool, str, pint.Quantity)):
        return False
    return np.asarray(value).dtype.kind in "iuf"


def add_unit(value: Any, unit: Any) -> Any:
    """
    Give a number the unit that its file has for it.

    Example: the file has 3 for "size" and "mm" for "size/@units". Then
    ``${@data:size}`` is 3 mm in a formula.

    An empty unit or a unit that is not text changes nothing. A unit
    without a dimension, e.g. "1" for a count, changes nothing either, so
    the count can still be used in ``linspace`` or ``round``. Raises
    FormulaError if the unit is not allowed or not known.
    """
    # HDF5 files often give texts as bytes, e.g. b"mm".
    if isinstance(unit, bytes):
        unit = unit.decode(errors="replace")
    if not isinstance(unit, str) or not unit.strip():
        return value
    try:
        check_unit(unit)
        quantity = ureg.Quantity(value, unit)
    # pint raises many kinds of errors for unit texts it does not know.
    except Exception as exc:
        raise FormulaError(f"The unit {unit!r} is not known.") from exc
    if quantity.units == ureg.dimensionless:
        return value
    return quantity


def parse_datetime(
    value: Any, date_format: str | None = None, timezone: str | None = None
) -> str:
    """
    Turn a date and time into an ISO 8601 text.

    ``date_format`` is the format of the text, e.g. ``"%d.%m.%Y %H:%M:%S"``
    for ``"10.12.2026 15:00:00"``. Without it, the text must be ISO 8601.
    The format ``"unix"`` means seconds since 1970-01-01 UTC, e.g.
    ``1765375200``.

    The time zone is never guessed. A time zone in the value is kept.
    Otherwise ``timezone`` is used, e.g. ``"Europe/Berlin"``. Without either,
    the time is written without a time zone, and a warning is logged. A unix
    time is the same moment everywhere, so without ``timezone`` it is
    written in UTC.
    """
    text = str(value)
    if date_format == "unix":
        try:
            zone = ZoneInfo(timezone or "UTC")
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown time zone {timezone!r}.") from exc
        return datetime.datetime.fromtimestamp(float(text), tz=zone).isoformat()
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
    Make ``num`` evenly spaced values from ``start`` to ``stop``, based on
    numpy.linspace.

    Example: ``linspace(0, 1, 3)`` gives ``[0.0, 0.5, 1.0]``. Like in numpy,
    ``start`` can be larger than ``stop``: ``linspace(1, 0, 3)`` gives
    ``[1.0, 0.5, 0.0]``.
    """
    start = as_number(start)
    stop = as_number(stop)
    num = as_number(num)
    # numpy also takes arrays for start and stop and then makes a table of
    # values, e.g. linspace(0, linspace(0, 1, 3), 4). This is not allowed.
    if np.ndim(start) != 0 or np.ndim(stop) != 0:
        raise FormulaError("start and stop of linspace must be single numbers.")
    if np.ndim(num) != 0 or isinstance(num, ureg.Quantity):
        raise FormulaError("The number of values of linspace must be one number.")
    # The number of values can come from a file as a float, e.g. 3.0.
    if num != int(num) or not 0 <= num <= MAX_VALUES:
        raise FormulaError(
            f"linspace can make 0 to {MAX_VALUES} values, as a whole number."
        )
    return np.linspace(start, stop, int(num))


def round_number(value: Any, decimals: Any = 0) -> Any:
    """
    Round a value to ``decimals`` digits after the point, based on numpy.round.

    Example: ``round(3.14159, 2)`` gives 3.14.
    """
    decimals = as_number(decimals)
    if (
        np.ndim(decimals) != 0
        or isinstance(decimals, ureg.Quantity)
        or decimals != int(decimals)
    ):
        raise FormulaError("The number of digits for round must be a whole number.")
    return np.round(as_number(value), int(decimals))


#: The functions that a formula can use. Each numpy function only gets
#: numbers, checked with ``as_number``, and nothing else from the formula.
FUNCTIONS: dict[str, Callable[..., Any]] = {
    "convert_units": convert_units,
    "parse_datetime": parse_datetime,
    "linspace": linspace,
    "mean": lambda x: np.mean(as_number(x)),
    "sum": lambda x: without_overflow(np.sum, as_number(x)),
    "min": lambda x: np.min(as_number(x)),
    "max": lambda x: np.max(as_number(x)),
    "abs": lambda x: without_overflow(np.abs, as_number(x)),
    "sqrt": lambda x: np.sqrt(as_number(x)),
    "exp": lambda x: np.exp(as_number(x)),
    "log": lambda x: np.log(as_number(x)),
    "log10": lambda x: np.log10(as_number(x)),
    "radians": lambda x: np.radians(as_number(x)),
    "degrees": lambda x: np.degrees(as_number(x)),
    "sin": lambda x: np.sin(as_number(x)),
    "cos": lambda x: np.cos(as_number(x)),
    "tan": lambda x: np.tan(as_number(x)),
    "round": round_number,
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
#: attribute access (``x.y``), indexing (``x[0]``) or tuples (``1, 5``), is
#: refused.
ALLOWED_NODES = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.BinOp,
    ast.UnaryOp,
    ast.Call,
    ast.List,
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

    The exponent must be a finite number between -MAX_EXPONENT and
    MAX_EXPONENT. Whole numbers in the base become floats first, so that the
    result cannot grow without end (see ``whole_numbers_to_float``).
    """
    size = np.asarray(getattr(exponent, "magnitude", exponent))
    if (
        size.dtype.kind not in "iuf"
        or not np.all(np.isfinite(size))
        or np.any(np.abs(size) > MAX_EXPONENT)
    ):
        raise FormulaError(
            f"Exponents must be finite numbers between {-MAX_EXPONENT} "
            f"and {MAX_EXPONENT}."
        )
    result = whole_numbers_to_float(base) ** exponent
    # Python gives a complex number for e.g. (-8.0) ** 0.5, without an error.
    if np.iscomplexobj(getattr(result, "magnitude", result)) and not np.iscomplexobj(
        getattr(base, "magnitude", base)
    ):
        raise FormulaError(
            "A negative number cannot be raised to a fractional power, "
            "e.g. (-8) ** 0.5."
        )
    return result


def check_size(left: Any, right: Any) -> None:
    """
    Raise FormulaError if ``left`` and ``right`` together would make a
    larger array than each of them.

    numpy combines arrays of different shapes into a table, e.g. 1000 rows
    times 1000 columns give 1,000,000 values. A formula should only work
    value by value, so this is not allowed. Large arrays from a file still
    work, e.g. an image times 1000.
    """
    left_shape, right_shape = np.shape(left), np.shape(right)
    try:
        shape = np.broadcast_shapes(left_shape, right_shape)
    except ValueError as exc:
        raise FormulaError(
            f"Arrays with the shapes {left_shape} and {right_shape} do not fit."
        ) from exc
    size = int(np.prod(shape))
    if size > max(int(np.prod(left_shape)), int(np.prod(right_shape))):
        raise FormulaError(
            f"Arrays with the shapes {left_shape} and {right_shape} would make "
            f"a table of {size} values. Only value by value is allowed."
        )


def give_unit_of(number: Any, other: Any) -> Any:
    """
    Give a plain number the unit of the value it is used with.

    Example: in ``${energy} - 5`` with an energy of 100 eV, 5 means 5 eV,
    so the result is 95 eV. For a temperature in degC, 5 means a
    difference of 5 degC: 20 degC + 5 gives 25 degC.

    A number that has a unit already, or a value without a unit, changes
    nothing.
    """
    if isinstance(number, ureg.Quantity) or not isinstance(other, ureg.Quantity):
        return number
    unit = other.units
    # degC and degF start at another zero than K, so a number added to
    # them is a difference of temperatures.
    if not getattr(other, "_is_multiplicative", True):
        unit = ureg.Unit(f"delta_{unit}")
    return ureg.Quantity(number, unit)


def make_list(items: list[Any]) -> Any:
    """
    Put values into one array, e.g. ``[${x}, ${y}]`` gives ``[x, y]``.

    The array gets the unit of the first value that has one. Example:
    ``[1 mm, 2 cm]`` gives ``[1, 20] mm``. A plain number gets this unit
    too: ``[1 mm, 3]`` gives ``[1, 3] mm``.
    """
    if not items:
        raise FormulaError("A list needs at least one value.")
    first = next((item for item in items if isinstance(item, ureg.Quantity)), None)
    try:
        if first is not None:
            unit = first.units
            # In a list, a plain number is a value, not a difference, so it
            # gets the unit itself, also for degC.
            items = [
                item if isinstance(item, ureg.Quantity) else ureg.Quantity(item, unit)
                for item in items
            ]
            magnitudes = [item.to(unit).magnitude for item in items]
            return ureg.Quantity(np.asarray(magnitudes), unit)
        return np.asarray(items)
    except (pint.errors.PintError, ValueError) as exc:
        # e.g. "m" and "s" together, or values of different lengths.
        raise FormulaError(f"These values cannot be put into one list: {exc}") from exc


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
        return without_overflow(UNARY_OPERATORS[type(node.op)], operand)
    if isinstance(node, ast.BinOp):
        left = as_number(calculate(node.left, values))
        right = as_number(calculate(node.right, values))
        check_size(left, right)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            left, right = give_unit_of(left, right), give_unit_of(right, left)
        if isinstance(node.op, ast.Pow):
            return without_overflow(power, left, right)
        return without_overflow(BINARY_OPERATORS[type(node.op)], left, right)
    if isinstance(node, ast.List):
        return make_list([as_number(calculate(item, values)) for item in node.elts])
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        arguments = [calculate(argument, values) for argument in node.args]
        function = FUNCTIONS[node.func.id]
        try:
            inspect.signature(function).bind(*arguments)
        except TypeError as exc:
            raise FormulaError(
                f"{node.func.id} cannot take {len(arguments)} values."
            ) from exc
        # e.g. convert_units(1e300, "Tm", "fm") would give inf.
        return without_overflow(function, *arguments)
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

    text = FORMULA_REFERENCE.sub(to_name, expression).strip()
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
        # numpy normally only warns if a result is too large or not defined,
        # e.g. exp(1000) or log(0), and writes inf or nan. Here it fails.
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            result = calculate(tree, values)
            if is_date(tree):
                return result
            # The result must be a number, also for a formula without any
            # calculation, e.g. "${@attrs:x}" where x is a text or a link.
            return as_number(result)
    except FormulaError:
        raise
    except RecursionError as exc:
        raise FormulaError("The formula is too deeply nested.") from exc
    # Example: 2 mm + 3 s, or exp(2 s).
    except pint.DimensionalityError as exc:
        raise FormulaError(f"The units do not fit: {exc}.") from exc
    # Example: 20 degC + 30 degC. pint does not know if this is a
    # temperature or a difference of temperatures.
    except pint.OffsetUnitCalculusError as exc:
        raise FormulaError(
            "Values in degC or degF can only be subtracted or averaged. "
            "For other calculations, convert them to K first, "
            "e.g. convert_units(${...}, 'degC', 'K')."
        ) from exc
    # A formula never stops the whole conversion. pint, numpy and Python
    # raise many kinds of errors for values or units that do not fit, e.g.
    # a date format such as "%Y%Y".
    except Exception as exc:
        raise FormulaError(f"The calculation failed: {exc}") from exc


def is_date(tree: ast.Expression) -> bool:
    """Return True if the whole formula is ``parse_datetime(...)``, which gives a text."""
    body = tree.body
    return (
        isinstance(body, ast.Call)
        and isinstance(body.func, ast.Name)
        and body.func.id == "parse_datetime"
    )
