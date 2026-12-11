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
    ],
)
def test_formula_calculates(formula, expected):
    """
    A formula is calculated like normal maths.

    Example: "${a} + ${b} * 2" with a = 3 and b = 4 gives 11.
    """
    result = evaluate_formula(formula, VALUES.get)

    if isinstance(result, np.ndarray):
        result = result.tolist()
    assert result == pytest.approx(expected)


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
    ],
)
def test_formula_with_units(formula, expected_value, expected_unit):
    """
    Values keep their unit in a formula, and convert_units changes it.

    Example: 2 W / 1000 Hz gives 2 mJ.
    """
    result = evaluate_formula(formula, VALUES.get)

    assert result.to(expected_unit).magnitude == pytest.approx(expected_value)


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
        pytest.param("[1, 2]", id="list"),
        pytest.param("lambda: 1", id="lambda"),
        pytest.param("a + 1", id="unknown-name"),
        pytest.param("sqrt", id="function-without-call"),
        pytest.param("round(${a}, decimals=2)", id="name-equals-value"),
        pytest.param("${a} ** 1000", id="big-exponent"),
        pytest.param("10 ** 10 ** 10", id="huge-number"),
        pytest.param("${a} +", id="not-valid"),
        pytest.param("${a} / 'x'", id="calculation-fails"),
        pytest.param("convert_units(${voltage}, 'V', 's')", id="unit-does-not-fit"),
        pytest.param("'a' * 10 ** 12", id="text-in-a-calculation"),
        pytest.param("${text} * 3", id="text-value-in-a-calculation"),
        pytest.param("linspace(0, 1, 1e10)", id="too-many-values"),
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
    is refused. Formulas that could fill the memory are refused, too, e.g.
    "'a' * 10 ** 12", which would make a text with 10 ** 12 letters.
    """
    with pytest.raises(FormulaError):
        evaluate_formula(formula, VALUES.get)
