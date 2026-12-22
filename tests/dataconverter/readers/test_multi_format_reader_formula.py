# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for formulas in the config file of the MultiFormatReader.

A formula calculates a value from other values, e.g.
``"@formula:${@attrs:laser/power} / ${@attrs:laser/rep_rate}"``.
"""

import logging

import numpy as np
import pytest

from pynxtools.dataconverter.readers.multi.reader import (
    MultiFormatReader,
    ParseJsonCallbacks,
    fill_from_config,
)
from pynxtools.dataconverter.readers.multi.reader import logger as pynx_logger
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.units import ureg

# The values a file parser could have read, for two entries.
METADATA = {
    "entry_1": {
        "power": 2,
        "rate": 1000,
        "text": "3",
        "voltage": 30000,
        "name": "laser",
        "long_number": "9" * 5000,
        "unit": "(" * 300 + "V" + ")" * 300,
        "time": "2026",
        "time_format": "%Y%Y",
        "size_x": 2,
        "size_x/@units": "mm",
        "size_y": "3",
        "size_y/@units": "cm",
        "angle": 90,
        "angle/@units": "deg",
        "signal": 5,
        "signal/@units": "a.u.",
        "size_bytes": 2,
        "size_bytes/@units": b"mm",
        "count": 3,
        "count/@units": "1",
        "temperature_1": 20,
        "temperature_1/@units": "degC",
        "temperature_2": 30,
        "temperature_2/@units": "degC",
    },
    "entry_2": {"power": 6, "rate": 2000},
}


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


def fill(config, entry_names=("entry_1",), missing_keys=None):
    """Fill the config, using the values in METADATA for @attrs."""
    callbacks = ParseJsonCallbacks(
        attrs_callback=lambda key, path: METADATA[callbacks.entry_name].get(path)
    )
    return fill_from_config(
        config,
        list(entry_names),
        callbacks=callbacks,
        suppress_warning=True,
        missing_keys=missing_keys,
    )


@pytest.mark.parametrize(
    "formula, expected",
    [
        pytest.param("${@attrs:power} / ${@attrs:rate}", 0.002, id="lookups"),
        pytest.param("${@attrs:text} * 2", 6, id="number-as-text"),
        pytest.param(
            "${/ENTRY/power} * 10", 20, id="nexus-path-filled-after-the-formula"
        ),
        pytest.param("${/ENTRY[entry]/power} + 1", 3, id="nexus-path-with-entry-name"),
        pytest.param("2 * 3", 6, id="no-values-needed"),
    ],
)
def test_formula_in_the_config(formula, expected):
    """
    A formula can use lookups and NeXus paths from the same config.

    Formulas are calculated after all other keys. So a formula can use a
    NeXus path even if that path comes after the formula in the config.
    """
    config = {"/ENTRY/result": f"@formula:{formula}", "/ENTRY/power": "@attrs:power"}

    result = fill(config)["/ENTRY[entry_1]/result"]

    assert result == pytest.approx(expected)


def test_convert_units_gives_a_value_with_a_unit():
    """
    convert_units gives a value with the new unit.

    Example: 30000 V becomes 30 kV. The unit is written to "@units" later,
    like for any value with a unit.
    """
    config = {"/ENTRY/voltage": "@formula:convert_units(${@attrs:voltage}, 'V', 'kV')"}

    result = fill(config)["/ENTRY[entry_1]/voltage"]

    assert result.magnitude == pytest.approx(30)
    assert result.units == ureg.kilovolt


@pytest.mark.parametrize(
    "formula, expected",
    [
        pytest.param("${@attrs:size_x}", ureg.Quantity(2, "mm"), id="lookup"),
        pytest.param(
            "[${@attrs:size_x}, ${@attrs:size_y}]",
            ureg.Quantity([2, 30], "mm"),
            id="list-gets-the-unit-of-the-first-value",
        ),
        pytest.param(
            "${@attrs:size_x} + ${@attrs:size_y}",
            ureg.Quantity(32, "mm"),
            id="different-units-are-added-correctly",
        ),
        pytest.param("${/ENTRY/size} * 2", ureg.Quantity(4, "mm"), id="nexus-path"),
        pytest.param(
            "convert_units(${@attrs:size_x}, 'mm', 'um')",
            ureg.Quantity(2000, "um"),
            id="convert-units",
        ),
        pytest.param(
            "sin(${@attrs:angle})", ureg.Quantity(1, ""), id="angle-in-degrees"
        ),
        pytest.param(
            "${@attrs:size_bytes}", ureg.Quantity(2, "mm"), id="unit-as-bytes"
        ),
        pytest.param(
            "mean([${@attrs:temperature_1}, ${@attrs:temperature_2}])",
            ureg.Quantity(25, "degC"),
            id="mean-of-temperatures-in-celsius",
        ),
        pytest.param(
            "${@attrs:size_x} - 1",
            ureg.Quantity(1, "mm"),
            id="plain-number-gets-the-unit-of-the-other-value",
        ),
        pytest.param(
            "[${@attrs:size_x}, 3]",
            ureg.Quantity([2, 3], "mm"),
            id="plain-number-in-a-list-gets-the-unit",
        ),
        pytest.param(
            "${@attrs:temperature_1} + 5",
            ureg.Quantity(25, "degC"),
            id="plain-number-added-to-a-temperature-in-celsius",
        ),
    ],
)
def test_value_gets_the_unit_from_the_file(formula, expected):
    """
    A value in a formula gets the unit that the file has for it.

    Example: the file has 2 for "size_x" and "mm" for "size_x/@units".
    Then ${@attrs:size_x} is 2 mm in the formula.
    """
    config = {
        "/ENTRY/result": f"@formula:{formula}",
        "/ENTRY/size": "@attrs:size_x",
        "/ENTRY/size/@units": "@attrs:size_x/@units",
    }

    result = fill(config)["/ENTRY[entry_1]/result"]

    assert result.to(expected.units).magnitude == pytest.approx(expected.magnitude)
    assert result.units == expected.units


def test_unit_without_dimension_is_left_out():
    """A count with the unit "1" stays a plain number, so linspace can use it."""
    config = {"/ENTRY/result": "@formula:linspace(0, 10, ${@attrs:count})"}

    result = fill(config)["/ENTRY[entry_1]/result"]

    assert list(result) == [0, 5, 10]


def test_unknown_unit_from_the_file_is_left_out(pynx_caplog):
    """A unit that is not known gives a warning, and the number is used without it."""
    config = {"/ENTRY/result": "@formula:${@attrs:signal} * 2"}

    result = fill(config)["/ENTRY[entry_1]/result"]

    assert result == 10
    warnings = [
        r.getMessage() for r in pynx_caplog.records if r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert "The unit 'a.u.' is not known. @attrs:signal is used without" in warnings[0]


def test_each_entry_uses_its_own_values():
    """Each entry calculates the formula with its own values."""
    config = {
        "/ENTRY/pulse_energy": "@formula:${@attrs:power} / ${/ENTRY/rate}",
        "/ENTRY/rate": "@attrs:rate",
    }

    result = fill(config, entry_names=("entry_1", "entry_2"))

    assert result["/ENTRY[entry_1]/pulse_energy"] == pytest.approx(0.002)
    assert result["/ENTRY[entry_2]/pulse_energy"] == pytest.approx(0.003)


def test_formula_can_use_another_formula():
    """
    A formula can use the result of another formula, wherever that formula
    is in the config file. A formula that is needed is calculated first.

    Example: "eight_times" needs "four_times" and "double", which both come
    further down in the file. "plus_one" needs "double", which comes earlier.
    """
    config = {
        "/ENTRY/eight_times": "@formula:${/ENTRY/four_times} * 2",
        "/ENTRY/four_times": "@formula:${/ENTRY/double} * 2",
        "/ENTRY/double": "@formula:${/ENTRY/power} * 2",
        "/ENTRY/power": "@attrs:power",
        "/ENTRY/plus_one": "@formula:${/ENTRY/double} + 1",
    }

    result = fill(config, entry_names=("entry_1", "entry_2"))

    # power is 2 in entry_1 and 6 in entry_2.
    for entry, power in (("entry_1", 2), ("entry_2", 6)):
        assert result[f"/ENTRY[{entry}]/double"] == power * 2
        assert result[f"/ENTRY[{entry}]/four_times"] == power * 4
        assert result[f"/ENTRY[{entry}]/eight_times"] == power * 8
        assert result[f"/ENTRY[{entry}]/plus_one"] == power * 2 + 1


#: 30 formulas in a chain: k0 needs k1, k1 needs k2, and so on.
LONG_CHAIN = {f"/ENTRY/k{i}": f"@formula:${{/ENTRY/k{i + 1}}} + 1" for i in range(30)}


@pytest.mark.parametrize(
    "config, message",
    [
        pytest.param(
            {
                "/ENTRY/a": "@formula:${/ENTRY/b} + 1",
                "/ENTRY/b": "@formula:${/ENTRY/a} + 1",
            },
            "need each other in a loop",
            id="two-formulas-need-each-other",
        ),
        pytest.param(
            {"/ENTRY/a": "@formula:${/ENTRY/a} + 1"},
            "need each other in a loop",
            id="formula-needs-itself",
        ),
        pytest.param(
            {**LONG_CHAIN, "/ENTRY/k30": "@attrs:power"},
            "wait for each other in a chain",
            id="chain-too-long",
        ),
    ],
)
def test_formulas_that_cannot_finish_give_a_warning(pynx_caplog, config, message):
    """
    Formulas that need each other, e.g. "a" needs "b" and "b" needs "a",
    give a warning and no value. Otherwise they would never finish.

    A very long chain of formulas that wait for each other also gives a
    warning, before Python stops with an error.
    """
    result = fill(config)

    assert "/ENTRY[entry_1]/a" not in result
    assert "/ENTRY[entry_1]/k0" not in result
    warnings = [
        r.getMessage() for r in pynx_caplog.records if r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert message in warnings[0]


def test_formula_with_star_in_the_key():
    """
    A key with "*" gets one formula for each name that fits.

    Only the "*" inside ${...} is replaced. The "*" between values still
    means "times".
    """
    reader = MultiFormatReader()
    reader.parsed = {
        "entry_1": ParsedData(
            data={
                "energy.values": np.array([1.0, 2.0]),
                "angle.values": np.array([3.0]),
            }
        )
    }
    config = {"/ENTRY/DATA[data]/AXISNAME[*]": "@formula:${@data:*.values} * 1000"}

    result = fill_from_config(config, ["entry_1"], callbacks=reader.callbacks)

    energy = result["/ENTRY[entry_1]/DATA[data]/AXISNAME[energy]"]
    angle = result["/ENTRY[entry_1]/DATA[data]/AXISNAME[angle]"]
    assert energy.tolist() == [1000.0, 2000.0]
    assert angle.tolist() == [3000.0]


def test_missing_value_is_like_a_missing_lookup(pynx_caplog):
    """
    A formula with a missing value gives no value, like a lookup.

    The key is added to the list of missing keys, and there is no warning.
    """
    missing_keys: list[str] = []
    config = {"/ENTRY/result": "@formula:${@attrs:unknown} * 2"}

    result = fill(config, missing_keys=missing_keys)

    assert "/ENTRY[entry_1]/result" not in result
    assert missing_keys == ["/ENTRY[entry_1]/result"]
    assert not [r for r in pynx_caplog.records if r.levelno >= logging.WARNING]


def test_fallback_after_a_formula():
    """In a list, the next option is used if the formula gives no value."""
    config = {"/ENTRY/result": "['@formula:${@attrs:unknown} * 2', 'none']"}

    assert fill(config)["/ENTRY[entry_1]/result"] == "none"


def test_required_formula_removes_its_group():
    """
    A "!" formula without a value removes its whole group.

    The formula is calculated last. So "power" is already filled when the
    formula finds no value, and it must be removed again.
    """
    config = {
        "/ENTRY/laser/pulse_energy": "!@formula:${@attrs:unknown} / 2",
        "/ENTRY/laser/power": "@attrs:power",
        "/ENTRY/title": "@attrs:text",
    }

    result = fill(config)

    assert result == {"/ENTRY[entry_1]/title": "3"}


@pytest.mark.parametrize(
    "formula, message",
    [
        pytest.param("${@attrs:power} +", "is not valid", id="broken-formula"),
        pytest.param("__import__('os')", "Unknown function", id="not-allowed"),
        pytest.param("${@link:/entry/x} * 2", "@link cannot be used", id="link"),
        pytest.param("${@attrs:name}", "is text, not a number", id="text"),
        pytest.param(
            "${@attrs:long_number} * 2",
            "has too many digits",
            id="number-with-too-many-digits",
        ),
        pytest.param(
            "convert_units(${@attrs:voltage}, ${@attrs:unit}, 'V')",
            "at most 100 characters",
            id="unit-with-too-many-brackets",
        ),
        pytest.param(
            "parse_datetime(${@attrs:time}, ${@attrs:time_format})",
            "The calculation failed",
            id="date-format-not-valid",
        ),
        pytest.param(
            "${@attrs:size_x} + ${@attrs:angle}",
            "The units do not fit",
            id="units-that-do-not-fit",
        ),
        pytest.param(
            "${@attrs:temperature_1} * 2",
            "convert them to K first",
            id="temperature-in-celsius-multiplied",
        ),
    ],
)
def test_formula_that_fails_gives_a_warning(pynx_caplog, formula, message):
    """A formula that is wrong gives a warning and no value."""
    config = {"/ENTRY/result": f"@formula:{formula}"}

    result = fill(config)

    assert "/ENTRY[entry_1]/result" not in result
    warnings = [
        r.getMessage() for r in pynx_caplog.records if r.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert "The formula for /ENTRY[entry_1]/result" in warnings[0]
    assert message in warnings[0]
