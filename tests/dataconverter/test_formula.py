# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for the calculator behind formulas in config files.

Example formula: ``@formula:${@attrs:a} * 2``.
"""

import logging

import numpy as np
import pint
import pytest

from pynxtools.dataconverter.formula import (
    FormulaError,
    evaluate_formula,
    parse_datetime,
)
from pynxtools.dataconverter.formula import logger as pynx_logger
from pynxtools.units import ureg


@pytest.fixture
def pynx_caplog(caplog):
    """
    Let caplog see the messages of pynxtools.

    pytest's caplog normally misses them, because the pynxtools logger
    keeps its messages to itself. So we connect caplog to it directly.
    """
    pynx_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger="pynxtools")
    try:
        yield caplog
    finally:
        pynx_logger.removeHandler(caplog.handler)


#: A unit registry that is not the one of pynxtools, like a file parser may use.
OTHER_UREG = pint.UnitRegistry()

# The values that ${...} stands for in these tests.
VALUES = {
    "a": 3,
    "b": 4,
    "text": "3",
    "numbers": np.array([1.0, 2.0, 3.0]),
    "list": [1, 2],
    "count": 3.0,
    "voltage": 30000,
    "unit": "V",
    "power": ureg.Quantity(2.0, "W"),
    "rate": ureg.Quantity(1000.0, "Hz"),
    "other_power": OTHER_UREG.Quantity(2.0, "W"),
    "flag": True,
    "words": ["a", "b"],
    "not_a_number": float("nan"),
    "column": np.ones((1000, 1)),
    "row": np.ones((1, 1000)),
    "negative": -8,
    "infinity": float("inf"),
    "empty": np.array([]),
    "whole_numbers": np.array([1, 2]),
    "large_whole_numbers": np.array([2**62, 2**62]),
    "smallest_whole_number": np.array([-(2**63)]),
    "large_float": 1e308,
    "huge_whole_number": 10**400,
    "ragged": [[1, 2], [3]],
    "raw_bytes": b"3",
    "dates": np.array(["2026-12-14"], dtype="datetime64[D]"),
    "extent_x": ureg.Quantity(2.0, "mm"),
    "extent_y": ureg.Quantity(3.0, "cm"),
    "angle": 30.0,
    "angle_in_degrees": ureg.Quantity(30.0, "deg"),
    "link": {"link": "/entry/data"},
    "exponent_unit": "m**(9**9**9)",
    "bracket_unit": "(" * 300 + "m" + ")" * 300,
    "date": "2026",
    "date_format": "%Y%Y",
}


@pytest.mark.parametrize(
    "formula, expected",
    [
        pytest.param("${a} + ${b} * 2", 11, id="order-of-operators"),
        pytest.param("(${a} + 10) / ${b}", 3.25, id="brackets"),
        pytest.param("-${a} ** 2", -9.0, id="minus-and-power"),
        pytest.param("sqrt(${a} ** 2 + ${b} ** 2)", 5.0, id="function"),
        pytest.param("mean(${numbers})", 2.0, id="mean-of-an-array"),
        pytest.param("max(${numbers}) - min(${numbers})", 2.0, id="max-and-min"),
        pytest.param("round(${a} / 7, 2)", 0.43, id="function-with-two-values"),
        pytest.param("linspace(0, 1, ${count})", [0.0, 0.5, 1.0], id="linspace"),
        pytest.param("${numbers} * 2", [2.0, 4.0, 6.0], id="array-times-a-number"),
        pytest.param("${ a } * 2", 6, id="spaces-in-braces"),
        pytest.param("${list} * 2", [2, 4], id="list-times-a-number"),
        pytest.param("${a} ** 25", 3.0**25, id="largest-exponent"),
        pytest.param("${a} ** -25", 3.0**-25, id="smallest-exponent"),
        pytest.param("linspace(1, 0, 3)", [1.0, 0.5, 0.0], id="linspace-down"),
        pytest.param("${numbers} * ${numbers}", [1.0, 4.0, 9.0], id="value-by-value"),
        pytest.param("${negative} ** 3", -512.0, id="negative-number-whole-power"),
        pytest.param("2 ** 0.5 ** 2", 2**0.25, id="power-of-a-power"),
        pytest.param("${whole_numbers} * 2", [2, 4], id="whole-numbers-stay"),
        pytest.param("${infinity} * 2", float("inf"), id="inf-from-the-file-stays"),
        pytest.param("${empty} * 2", [], id="empty-array"),
        pytest.param("linspace(0, 1, 0)", [], id="linspace-no-values"),
        pytest.param("round(3.14159, 2)", 3.14, id="round"),
        pytest.param("[${a}, 2]", [3, 2], id="list"),
        pytest.param("[[1, 2], [3, 4]]", [[1, 2], [3, 4]], id="list-of-lists"),
        pytest.param(
            "[${numbers}, ${numbers}] * 2", [[2.0, 4.0, 6.0]] * 2, id="list-of-arrays"
        ),
        pytest.param(
            "[1, cos(2 * radians(${angle})), sin(2 * radians(${angle})), 0]",
            [1.0, 0.5, 3**0.5 / 2, 0.0],
            id="stokes-vector-from-an-angle-in-degrees",
        ),
        pytest.param("radians(180)", np.pi, id="degrees-to-radians"),
        pytest.param("degrees(1)", 180 / np.pi, id="radians-to-degrees"),
        pytest.param("${a}", 3, id="value-without-calculation"),
    ],
)
def test_formula_calculates(formula, expected):
    """
    A formula is calculated like normal maths.

    Example: "${a} + ${b} * 2" with a = 3 and b = 4 gives 11.
    """
    result = evaluate_formula(formula, VALUES.get)

    np.testing.assert_allclose(result, expected)


@pytest.mark.parametrize(
    "formula, expected_value, expected_unit",
    [
        pytest.param(
            "convert_units(${voltage}, 'V', 'kV')", 30.0, "kV", id="convert-units"
        ),
        pytest.param(
            "convert_units(${voltage}, ${unit}, 'kV')",
            30.0,
            "kV",
            id="unit-from-the-file",
        ),
        pytest.param(
            "convert_units(${power}, 'W', 'mW')", 2000.0, "mW", id="value-with-unit"
        ),
        pytest.param("${power} / ${rate}", 2.0, "mJ", id="units-in-a-calculation"),
        pytest.param(
            "${other_power} / ${rate}", 2.0, "mJ", id="unit-from-another-registry"
        ),
        pytest.param(
            "[${extent_x}, ${extent_y}]",
            [2.0, 30.0],
            "mm",
            id="list-gets-the-unit-of-the-first-value",
        ),
        pytest.param(
            "cos(${angle_in_degrees})", 3**0.5 / 2, "", id="cos-of-an-angle-in-degrees"
        ),
        pytest.param(
            "convert_units(2, 'm**2', 'cm**2')",
            20000.0,
            "cm**2",
            id="unit-with-exponent",
        ),
    ],
)
def test_formula_with_units(formula, expected_value, expected_unit):
    """
    Values keep their unit in a formula, and convert_units changes it.

    Example: 2 W / 1000 Hz gives 2 mJ.
    """
    result = evaluate_formula(formula, VALUES.get)

    np.testing.assert_allclose(result.to(expected_unit).magnitude, expected_value)


@pytest.mark.parametrize(
    "value, date_format, timezone, expected, warns",
    [
        pytest.param(
            "10.12.2026 15:00:00",
            "%d.%m.%Y %H:%M:%S",
            "Europe/Berlin",
            "2026-12-10T15:00:00+01:00",
            False,
            id="format-and-time-zone",
        ),
        pytest.param(
            "2026-12-10T15:00:00+02:00",
            None,
            "Europe/Berlin",
            "2026-12-10T15:00:00+02:00",
            False,
            id="time-zone-in-the-value-wins",
        ),
        pytest.param(
            "2026-12-10T15:00:00",
            None,
            None,
            "2026-12-10T15:00:00",
            True,
            id="no-time-zone-warns",
        ),
        pytest.param(
            1765375200,
            "unix",
            None,
            "2025-12-10T14:00:00+00:00",
            False,
            id="unix-time-is-written-in-utc",
        ),
        pytest.param(
            "1765375200",
            "unix",
            "Europe/Berlin",
            "2025-12-10T15:00:00+01:00",
            False,
            id="unix-time-as-text-in-a-time-zone",
        ),
    ],
)
def test_parse_datetime(pynx_caplog, value, date_format, timezone, expected, warns):
    """
    parse_datetime writes a time in the ISO 8601 form, e.g.
    "2026-12-10T15:00:00+01:00".

    It never guesses a time zone. If neither the value nor the timezone
    argument has one, the time is written without one, with a warning.
    """
    assert parse_datetime(value, date_format, timezone) == expected
    warnings = [r for r in pynx_caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == (1 if warns else 0)


def test_missing_value_gives_no_value():
    """If a value in ${...} is missing, the formula gives None."""
    assert evaluate_formula("${a} * ${missing}", VALUES.get) is None


@pytest.mark.parametrize(
    "formula",
    [
        pytest.param("__import__('os')", id="unknown-function"),
        pytest.param("load('data.npy')", id="numpy-function-not-in-the-list"),
        pytest.param("${a}.real", id="attribute"),
        pytest.param("${numbers}[0]", id="indexing"),
        pytest.param("1, 5", id="tuple"),
        pytest.param("[]", id="empty-list"),
        pytest.param("[${power}, ${rate}]", id="list-with-units-that-do-not-fit"),
        pytest.param("[${numbers}, ${list}]", id="list-of-arrays-of-different-lengths"),
        pytest.param("[${a}, ${text}]", id="list-with-text"),
        pytest.param("${text}", id="text-without-calculation"),
        pytest.param("${words}", id="list-of-text-without-calculation"),
        pytest.param("${link}", id="link-without-calculation"),
        pytest.param("99999999999999999999999", id="whole-number-too-large"),
        pytest.param(
            "convert_units(1, 'm**(9**9**9)', 'm')", id="unit-with-huge-exponent"
        ),
        pytest.param(
            "convert_units(1, ${exponent_unit}, 'm')",
            id="unit-from-the-file-with-huge-exponent",
        ),
        pytest.param(
            "convert_units(1, ${bracket_unit}, 'm')", id="unit-with-too-many-brackets"
        ),
        pytest.param("convert_units(1e300, 'Tm', 'fm')", id="converted-unit-too-large"),
        pytest.param(
            "parse_datetime(${date}, ${date_format})", id="date-format-not-valid"
        ),
        pytest.param("lambda: 1", id="lambda"),
        pytest.param("a + 1", id="unknown-name"),
        pytest.param("sqrt", id="function-without-call"),
        pytest.param("round(${a}, decimals=2)", id="name-equals-value"),
        pytest.param("${a} ** 26", id="big-exponent"),
        pytest.param("${a} ** -26", id="big-negative-exponent"),
        pytest.param("2 ** ${not_a_number}", id="exponent-not-a-number"),
        pytest.param("10 ** 10 ** 10", id="huge-number"),
        pytest.param("((10 ** 25) ** 25) ** 25", id="powers-too-large"),
        pytest.param("exp(1000)", id="function-result-too-large"),
        pytest.param("log(0)", id="function-result-not-defined"),
        pytest.param("${column} * ${row}", id="array-table"),
        pytest.param("${flag} + 1", id="true-or-false-in-a-calculation"),
        pytest.param("${words} * 2", id="list-of-text"),
        pytest.param("mean(${text})", id="text-in-a-function"),
        pytest.param("convert_units(${text}, 'V', 'kV')", id="text-converted"),
        pytest.param("convert_units(${voltage}, 1, 'kV')", id="unit-not-text"),
        pytest.param("${large_whole_numbers} * 2", id="whole-numbers-too-large"),
        pytest.param("sum(${large_whole_numbers})", id="sum-too-large"),
        pytest.param("-${smallest_whole_number}", id="minus-too-large"),
        pytest.param(
            "1000000000000000000 * 1000000000000000000", id="product-too-large"
        ),
        pytest.param("${huge_whole_number} + 1", id="whole-number-from-file-too-large"),
        pytest.param("${large_float} * 10", id="float-too-large"),
        pytest.param("${negative} ** 0.5", id="negative-number-fractional-power"),
        pytest.param("round(1.5, 2.7)", id="round-digits-not-whole"),
        pytest.param("mean(1, 2)", id="too-many-values-for-a-function"),
        pytest.param("${ragged} * 2", id="rows-of-different-lengths"),
        pytest.param("${raw_bytes} * 2", id="bytes"),
        pytest.param("${dates} * 2", id="dates"),
        pytest.param("${numbers} + ${empty}", id="arrays-do-not-fit"),
        pytest.param("${a} +", id="not-valid"),
        pytest.param("${a} / 'x'", id="calculation-fails"),
        pytest.param("convert_units(${voltage}, 'V', 's')", id="unit-does-not-fit"),
        pytest.param("'a' * 10 ** 12", id="text-in-a-calculation"),
        pytest.param("${text} * 3", id="text-value-in-a-calculation"),
        pytest.param("linspace(0, 1, 1e10)", id="too-many-values"),
        pytest.param("linspace(0, 1, 2.5)", id="linspace-number-not-whole"),
        pytest.param("linspace(0, 1, -1)", id="linspace-number-negative"),
        pytest.param("linspace(0, linspace(0, 1, 3), 4)", id="linspace-in-linspace"),
        pytest.param("linspace(0, ${infinity}, 3)", id="linspace-to-inf"),
        pytest.param("linspace(0, 1, ${infinity})", id="linspace-inf-values"),
        pytest.param("${} * 2", id="empty-braces"),
        pytest.param("", id="empty-formula"),
        pytest.param("1" + " + 1" * 300, id="too-long"),
    ],
)
def test_formula_not_allowed(formula):
    """
    Only maths and the listed functions are allowed. Anything else gives
    an error.

    Example: "__import__('os')" could run other code on the computer, so it
    is refused. Formulas that could fill the memory or take very long are
    refused, too, e.g. "'a' * 10 ** 12", which would make a text with
    10 ** 12 letters, or "((10 ** 25) ** 25) ** 25", a number with 625 digits.
    """
    with pytest.raises(FormulaError):
        evaluate_formula(formula, VALUES.get)
