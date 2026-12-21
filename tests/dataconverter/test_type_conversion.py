# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for how the validation converts values to the NeXus type.

Example: a file stores the number 1e9 as the text "1E+9". The field has
the type NX_FLOAT, so the validation writes the number 1e9.
"""

import logging

import numpy as np
import pytest

from pynxtools.dataconverter.helpers import (
    collector,
    convert_to_nxdl_type,
    is_valid_for_nxdl_type,
)
from pynxtools.dataconverter.helpers import logger as pynx_logger


@pytest.fixture
def pynx_caplog(caplog):
    """
    Let caplog see the messages of pynxtools.

    pytest's caplog normally misses them, because the pynxtools logger
    keeps its messages to itself. So we connect caplog to it directly.
    """
    pynx_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger="pynxtools")
    # Each message is logged only once, so start with an empty collector.
    collector.clear()
    try:
        yield caplog
    finally:
        pynx_logger.removeHandler(caplog.handler)


#: Marks a value that must stay exactly as it is.
UNCHANGED = object()


@pytest.mark.parametrize(
    "value, nxdl_type, expected",
    [
        # Text becomes a number.
        pytest.param("1E+9", "NX_FLOAT", 1e9, id="text-to-float"),
        pytest.param("3", "NX_FLOAT", 3.0, id="whole-number-text-to-float"),
        pytest.param(" -2.5 ", "NX_FLOAT", -2.5, id="spaces-around-the-text"),
        pytest.param(".5", "NX_FLOAT", 0.5, id="no-digit-before-the-point"),
        pytest.param("1.", "NX_FLOAT", 1.0, id="no-digit-after-the-point"),
        pytest.param("3", "NX_INT", 3, id="text-to-int"),
        pytest.param("-12", "NX_INT", -12, id="negative-text-to-int"),
        pytest.param("+3", "NX_INT", 3, id="plus-sign"),
        pytest.param("9223372036854775807", "NX_INT", 2**63 - 1, id="largest-int64"),
        pytest.param(
            "9223372036854775808", "NX_INT", UNCHANGED, id="too-large-for-int64"
        ),
        pytest.param(
            "999999999999999999999999", "NX_NUMBER", UNCHANGED, id="too-large-number"
        ),
        pytest.param("7", "NX_POSINT", 7, id="text-to-posint"),
        pytest.param("3", "NX_NUMBER", 3, id="whole-number-text-to-number"),
        pytest.param("2.5", "NX_NUMBER", 2.5, id="text-to-number"),
        pytest.param(np.str_("4"), "NX_INT", 4, id="numpy-text"),
        pytest.param("nan", "NX_FLOAT", np.nan, id="nan"),
        pytest.param("NaN", "NX_NUMBER", np.nan, id="nan-in-capitals"),
        pytest.param("-inf", "NX_FLOAT", -np.inf, id="minus-inf"),
        pytest.param("Infinity", "NX_FLOAT", np.inf, id="infinity"),
        # Text stays text, because it is not a number of the right type.
        pytest.param("abc", "NX_FLOAT", UNCHANGED, id="text-that-is-not-a-number"),
        pytest.param("2.5", "NX_INT", UNCHANGED, id="no-whole-number-for-int"),
        pytest.param("1.0", "NX_INT", UNCHANGED, id="text-with-a-point-for-int"),
        pytest.param("1e5", "NX_INT", UNCHANGED, id="text-with-an-exponent-for-int"),
        pytest.param("nan", "NX_INT", UNCHANGED, id="nan-for-int"),
        pytest.param("1 2", "NX_INT", UNCHANGED, id="two-numbers-in-one-text"),
        pytest.param("1,5", "NX_FLOAT", UNCHANGED, id="comma-instead-of-point"),
        pytest.param("0x10", "NX_INT", UNCHANGED, id="hexadecimal"),
        pytest.param("1_000", "NX_INT", UNCHANGED, id="number-with-underscore"),
        pytest.param("\u0663", "NX_INT", UNCHANGED, id="digit-of-another-script"),
        pytest.param("1" * 5000, "NX_INT", UNCHANGED, id="too-many-digits-for-int"),
        pytest.param("1e400", "NX_FLOAT", UNCHANGED, id="too-large-for-float"),
        pytest.param("-1e400", "NX_NUMBER", UNCHANGED, id="too-small-for-float"),
        pytest.param("1e-400", "NX_FLOAT", UNCHANGED, id="would-become-zero"),
        pytest.param("0.1", "NX_FLOAT", 0.1, id="float-written-as-the-same-text"),
        pytest.param("1e23", "NX_FLOAT", 1e23, id="large-float"),
        pytest.param(
            "1234567890123456", "NX_FLOAT", 1234567890123456.0, id="16-exact-digits"
        ),
        pytest.param(
            "0.12345678901234567", "NX_FLOAT", UNCHANGED, id="too-many-digits-for-float"
        ),
        pytest.param(
            "12345678901234567890", "NX_FLOAT", UNCHANGED, id="long-whole-number-text"
        ),
        pytest.param("123456789012345", "NX_FLOAT", 123456789012345.0, id="15-digits"),
        pytest.param("1.50000000000000000", "NX_FLOAT", 1.5, id="trailing-zeros"),
        pytest.param("0.00000000000000025", "NX_FLOAT", 2.5e-16, id="leading-zeros"),
        pytest.param("", "NX_FLOAT", UNCHANGED, id="empty-text"),
        pytest.param(" ", "NX_FLOAT", UNCHANGED, id="only-spaces"),
        # Lists and arrays: every text in them becomes a number.
        pytest.param(["1", "2", "3"], "NX_INT", [1, 2, 3], id="list-of-texts"),
        pytest.param(["0", 1, 2], "NX_INT", [0, 1, 2], id="list-of-texts-and-ints"),
        pytest.param(("1", "2"), "NX_INT", [1, 2], id="tuple-of-texts"),
        pytest.param(
            np.array(["2.0", "3.5"]), "NX_FLOAT", [2.0, 3.5], id="array-of-texts"
        ),
        pytest.param(
            [["1", "2"], ["3", "4"]], "NX_INT", [[1, 2], [3, 4]], id="table-of-texts"
        ),
        # Lists and arrays stay as they are if one item cannot be converted.
        pytest.param(["1", "x"], "NX_INT", UNCHANGED, id="list-with-one-bad-text"),
        pytest.param(["1", True], "NX_INT", UNCHANGED, id="list-with-a-bool"),
        pytest.param(["1", None], "NX_INT", UNCHANGED, id="list-with-none"),
        pytest.param([], "NX_INT", UNCHANGED, id="empty-list"),
        pytest.param(
            [["1"], ["2", "3"]], "NX_INT", UNCHANGED, id="rows-of-different-length"
        ),
        pytest.param(
            [str(10**30)], "NX_INT", UNCHANGED, id="number-too-large-for-an-array"
        ),
        pytest.param(
            ["11111111111111111111"],
            "NX_INT",
            UNCHANGED,
            id="number-too-large-for-int64",
        ),
        pytest.param(
            ["9007199254740993", "0.5"],
            "NX_NUMBER",
            UNCHANGED,
            id="int-would-lose-digits-next-to-a-float",
        ),
        pytest.param([1.5, 2.5], "NX_INT", UNCHANGED, id="list-of-floats-for-int"),
        # A number becomes text.
        pytest.param(3000, "NX_CHAR", "3000", id="int-to-text"),
        pytest.param(2.5, "NX_CHAR", "2.5", id="float-to-text"),
        pytest.param(np.int64(7), "NX_CHAR", "7", id="numpy-int-to-text"),
        pytest.param(np.float32(0.5), "NX_CHAR", "0.5", id="numpy-float-to-text"),
        pytest.param(True, "NX_CHAR", UNCHANGED, id="bool-to-text"),
        pytest.param(np.bool_(True), "NX_CHAR", UNCHANGED, id="numpy-bool-to-text"),
        pytest.param([1, 2], "NX_CHAR", UNCHANGED, id="list-to-text"),
        # The text "true" or "false" becomes a bool.
        pytest.param("true", "NX_BOOLEAN", True, id="text-to-true"),
        pytest.param("False", "NX_BOOLEAN", False, id="text-to-false"),
        pytest.param("1", "NX_BOOLEAN", True, id="text-one-to-true"),
        pytest.param(" 0 ", "NX_BOOLEAN", False, id="text-zero-to-false"),
        pytest.param("yes", "NX_BOOLEAN", UNCHANGED, id="other-text-for-bool"),
        pytest.param("2", "NX_BOOLEAN", UNCHANGED, id="other-number-text-for-bool"),
        pytest.param(1, "NX_BOOLEAN", UNCHANGED, id="number-for-bool"),
        # A whole number becomes a float, if no digit is lost.
        pytest.param(3, "NX_FLOAT", 3.0, id="int-to-float"),
        pytest.param(np.int32(3), "NX_FLOAT", 3.0, id="numpy-int-to-float"),
        pytest.param([1, 2], "NX_FLOAT", [1.0, 2.0], id="list-of-ints-to-float"),
        pytest.param(
            np.array([1, 2]), "NX_FLOAT", [1.0, 2.0], id="array-of-ints-to-float"
        ),
        pytest.param(2**53, "NX_FLOAT", float(2**53), id="largest-exact-int"),
        pytest.param(2**53 + 1, "NX_FLOAT", UNCHANGED, id="int-too-large-for-float"),
        pytest.param(2**60, "NX_FLOAT", float(2**60), id="large-int-with-exact-float"),
        pytest.param(True, "NX_FLOAT", UNCHANGED, id="bool-for-float"),
        pytest.param([True, 2], "NX_FLOAT", UNCHANGED, id="list-with-a-bool-for-float"),
        pytest.param(2.5, "NX_FLOAT", UNCHANGED, id="already-the-right-type"),
        pytest.param(
            [1, 2**53 + 1], "NX_FLOAT", UNCHANGED, id="list-with-a-too-large-int"
        ),
        pytest.param(
            np.array([1, 2**53 + 1]),
            "NX_FLOAT",
            UNCHANGED,
            id="array-with-a-too-large-int",
        ),
        pytest.param(
            ["1.5", 2**53 + 1], "NX_FLOAT", UNCHANGED, id="text-and-a-too-large-int"
        ),
        pytest.param(["1.5", 2], "NX_FLOAT", [1.5, 2.0], id="text-and-int-to-float"),
        # Other values and other NeXus types are never converted.
        pytest.param(b"3", "NX_INT", UNCHANGED, id="bytes"),
        pytest.param(None, "NX_INT", UNCHANGED, id="none"),
        pytest.param({"link": "/entry/x"}, "NX_INT", UNCHANGED, id="link"),
        pytest.param("3", "NX_UINT", UNCHANGED, id="other-nexus-type"),
        pytest.param("2026-12-10", "NX_DATE_TIME", UNCHANGED, id="date"),
    ],
)
def test_convert_to_nxdl_type(value, nxdl_type, expected):
    """
    A value becomes the NeXus type of its field if nothing is lost.

    Otherwise it stays exactly as it is, so that the validation can warn.
    Example: "2.5" is not a whole number, so it does not become an NX_INT.
    """
    result = convert_to_nxdl_type(value, nxdl_type)

    if expected is UNCHANGED:
        assert result is value
        return
    if isinstance(result, np.ndarray):
        result = result.tolist()
    # assert_equal also treats nan as equal to nan.
    np.testing.assert_equal(result, expected)
    assert type(result) is type(expected)


def test_compressed_value_is_converted():
    """The value inside a compressed value is converted, too."""
    value = {"compress": ["1", "2"], "strength": 3}

    result = convert_to_nxdl_type(value, "NX_INT")

    np.testing.assert_equal(result["compress"], [1, 2])
    assert result["strength"] == 3


@pytest.mark.parametrize(
    "value, nxdl_type, expected, warns",
    [
        pytest.param("1E+9", "NX_FLOAT", 1e9, False, id="converted-without-warning"),
        pytest.param("abc", "NX_FLOAT", "abc", True, id="not-converted-with-warning"),
        pytest.param("-5", "NX_POSINT", -5, True, id="negative-text-for-posint"),
        pytest.param("0", "NX_POSINT", 0, True, id="zero-text-for-posint"),
    ],
)
def test_conversion_before_the_check(pynx_caplog, value, nxdl_type, expected, warns):
    """
    During a conversion, a value is converted first and then checked.

    A warning comes only if the value cannot be converted, or if it is
    still wrong after converting. Example: "-5" becomes -5, but NX_POSINT
    needs a positive number.
    """
    converted = convert_to_nxdl_type(value, nxdl_type)
    valid = is_valid_for_nxdl_type(converted, nxdl_type, "/ENTRY[entry]/value")

    assert converted == expected
    assert valid is not warns
    warnings = [r for r in pynx_caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == (1 if warns else 0)


@pytest.mark.parametrize(
    "value, nxdl_type",
    [
        pytest.param("1E+9", "NX_FLOAT", id="text-for-float"),
        pytest.param(3, "NX_FLOAT", id="int-for-float"),
        pytest.param("true", "NX_BOOLEAN", id="text-for-bool"),
        pytest.param(3000, "NX_CHAR", id="number-for-text"),
    ],
)
def test_check_does_not_convert(pynx_caplog, value, nxdl_type):
    """
    The check alone never changes a value.

    This is how an existing file is checked: the value has the wrong type
    in the file, so the check warns about it.
    """
    valid = is_valid_for_nxdl_type(value, nxdl_type, "/ENTRY[entry]/value")

    assert valid is False
    warnings = [r for r in pynx_caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
