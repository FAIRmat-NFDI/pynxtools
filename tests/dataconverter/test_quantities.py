# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for values with a unit (pint quantities) in the converted data."""

import logging
from typing import Any

import numpy as np
import pint
import pytest

import pynxtools.dataconverter.convert as dataconverter
from pynxtools.dataconverter.helpers import convert_quantities
from pynxtools.dataconverter.helpers import logger as pynx_logger
from pynxtools.dataconverter.readers.base.reader import BaseReader
from pynxtools.units import ureg

#: A unit registry that is not the one of pynxtools, like a file parser may use.
#: It has a unit of its own, which pynxtools and NOMAD do not know, and it
#: prints units in short form, e.g. a micro sign for micrometer.
OTHER_UREG = pint.UnitRegistry()
OTHER_UREG.define("parser_meter = 2 * meter")
OTHER_UREG.formatter.default_format = "~P"


@pytest.fixture
def pynx_caplog(caplog):
    """
    Let caplog see the pynxtools messages.

    The pynxtools logger does not pass its messages on, so caplog would
    miss them otherwise.
    """
    pynx_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger="pynxtools")
    try:
        yield caplog
    finally:
        pynx_logger.removeHandler(caplog.handler)


@pytest.mark.parametrize(
    "values, expected_value, expected_units, warns",
    [
        pytest.param(
            {"voltage": ureg.Quantity(30000, "V"), "voltage/@units": "kV"},
            30.0,
            "kV",
            False,
            id="converted-to-the-unit-from-the-config",
        ),
        pytest.param(
            {"voltage": ureg.Quantity(30000, "V")},
            30000,
            "volt",
            False,
            id="own-unit-if-the-config-has-none",
        ),
        pytest.param(
            {"size": ureg.Quantity(np.array([1, 2]), "nm"), "size/@units": "pm"},
            [1000.0, 2000.0],
            "pm",
            False,
            id="array",
        ),
        pytest.param(
            {"share": ureg.Quantity(50, "percent")},
            50,
            "percent",
            False,
            id="percent-keeps-its-unit",
        ),
        pytest.param(
            {"count": ureg.Quantity(5)},
            5,
            None,
            False,
            id="no-unit-no-units-attribute",
        ),
        pytest.param(
            {"count": ureg.Quantity(5), "count/@units": "kV"},
            5,
            "kV",
            False,
            id="no-unit-keeps-the-unit-from-the-config",
        ),
        pytest.param(
            {"voltage": ureg.Quantity(30000, "V"), "voltage/@units": "s"},
            30000,
            "volt",
            True,
            id="unit-that-does-not-fit-warns",
        ),
        pytest.param(
            {"voltage": ureg.Quantity(30000, "V"), "voltage/@units": "not_a_unit"},
            30000,
            "volt",
            True,
            id="unknown-unit-warns",
        ),
        pytest.param(
            {"voltage": ureg.Quantity(30000, "V"), "voltage/@units": "V**(9**9**9)"},
            30000,
            "volt",
            True,
            id="unit-with-huge-exponent-warns",
        ),
        pytest.param(
            {"voltage": OTHER_UREG.Quantity(30000, "V"), "voltage/@units": "kV"},
            30.0,
            "kV",
            False,
            id="quantity-from-another-unit-registry",
        ),
        pytest.param(
            {"size": OTHER_UREG.Quantity(2, "um")},
            2,
            "micrometer",
            False,
            id="short-unit-text-from-another-unit-registry",
        ),
        pytest.param(
            {"temperature": OTHER_UREG.Quantity(25, "degC"), "temperature/@units": "K"},
            298.15,
            "K",
            False,
            id="temperature-with-an-offset",
        ),
        pytest.param(
            {
                "length": OTHER_UREG.Quantity(3, "parser_meter"),
                "length/@units": "m",
            },
            6,
            "m",
            False,
            id="unknown-unit-converted-to-the-unit-from-the-config",
        ),
        pytest.param(
            {"length": OTHER_UREG.Quantity(3, "parser_meter")},
            3,
            "parser_meter",
            True,
            id="unit-that-nomad-does-not-know-warns",
        ),
        pytest.param(
            {"voltage": 30000, "voltage/@units": "kV"},
            30000,
            "kV",
            False,
            id="plain-number-stays-as-it-is",
        ),
    ],
)
def test_convert_quantities(pynx_caplog, values, expected_value, expected_units, warns):
    """
    A value with a unit is written as a number and its unit.

    Example: 30000 V with "kV" in the config becomes 30.0 and "kV". If the
    unit in the config does not fit, a warning is logged and the value keeps
    its own unit.
    """
    convert_quantities(values)

    field = next(key for key in values if not key.endswith("/@units"))
    value = values[field]
    if isinstance(value, np.ndarray):
        value = value.tolist()
    # approx, because unit conversions can give e.g. 1000.0000000000001.
    assert value == pytest.approx(expected_value)
    assert not isinstance(values[field], ureg.Quantity)
    assert values.get(f"{field}/@units") == expected_units
    warnings = [r for r in pynx_caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == (1 if warns else 0)


class QuantityReader(BaseReader):
    """A reader that writes a voltage with a unit into the template."""

    supported_nxdls = ["*"]

    def read(
        self,
        template: dict = None,
        file_paths: tuple[str] = None,
        objects: tuple[Any] = None,
        **kwargs,
    ) -> dict:
        template["/ENTRY[my_entry]/voltage"] = ureg.Quantity(30000, "V")
        template["/ENTRY[my_entry]/voltage/@units"] = "kV"
        return template


def test_quantity_from_a_reader_is_converted(monkeypatch):
    """
    The converter converts the values that a reader gives.

    This works for every reader and however the value got into the
    template, e.g. from the config file or from post_process.
    """
    monkeypatch.setattr(dataconverter, "get_reader", lambda name: QuantityReader)

    data = dataconverter.transfer_data_into_template(
        input_file=(),
        reader="quantity",
        nxdl_name="NXtest",
        skip_verify=True,
    )

    assert data["/ENTRY[my_entry]/voltage"] == 30.0
    assert data["/ENTRY[my_entry]/voltage/@units"] == "kV"
