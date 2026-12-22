# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for turning the config dicts of pynxtools-em into flat config files.

.. deprecated::
    These tests are removed together with ``legacy_configs.py``, once
    pynxtools-em uses the MultiFormatReader.
"""

import pytest

from pynxtools.dataconverter.helpers import convert_quantities
from pynxtools.dataconverter.readers.multi.legacy_configs import convert_functor_configs
from pynxtools.dataconverter.readers.multi.reader import (
    ParseJsonCallbacks,
    fill_from_config,
)
from pynxtools.units import ureg

#: The start of every key in the tests.
TARGET = "/ENTRY[entry*]/instrument"


class NoUnit:
    """Stands for a unit of pynxtools-em that means "no unit is written"."""

    def __str__(self) -> str:
        return "nx_dimensionless"


NX_DIMENSIONLESS = NoUnit()


@pytest.mark.parametrize(
    "parts, expected",
    [
        pytest.param(
            {"use": [("vendor", "FEI")]},
            {"/ENTRY/instrument/vendor": "FEI"},
            id="fixed-value",
        ),
        pytest.param(
            {"use": [("size", ureg.Quantity(2.0, ureg.meter))]},
            {"/ENTRY/instrument/size": 2.0, "/ENTRY/instrument/size/@units": "meter"},
            id="fixed-value-with-a-unit",
        ),
        pytest.param(
            {"map": ["model"]},
            {"/ENTRY/instrument/model": "@attrs:model"},
            id="same-name-in-the-key-and-the-data",
        ),
        pytest.param(
            {"map_to_str": [("model", "System/Type")]},
            {"/ENTRY/instrument/model": "@attrs:System/Type"},
            id="type-is-left-out",
        ),
        pytest.param(
            {"map_to_f8": [("voltage", ureg.volt, "HV")]},
            {
                "/ENTRY/instrument/voltage": "@attrs:HV",
                "/ENTRY/instrument/voltage/@units": "volt",
            },
            id="unit",
        ),
        pytest.param(
            {"map_to_f8": [("voltage", ureg.volt, "HV", ureg.volt)]},
            {
                "/ENTRY/instrument/voltage": "@attrs:HV",
                "/ENTRY/instrument/voltage/@units": "volt",
            },
            id="same-unit-needs-no-conversion",
        ),
        pytest.param(
            {"map_to_f8": [("voltage", ureg.volt, "HV", ureg.kilovolt)]},
            {
                "/ENTRY/instrument/voltage": "@formula:convert_units("
                "${@attrs:HV}, 'kilovolt', 'volt')",
                "/ENTRY/instrument/voltage/@units": "volt",
            },
            id="unit-conversion",
        ),
        pytest.param(
            {"map_to_f8": [("voltage", ureg.volt, "HV/value", "HV/unit")]},
            {
                "/ENTRY/instrument/voltage": "@formula:convert_units("
                "${@attrs:HV/value}, ${@attrs:HV/unit}, 'volt')",
                "/ENTRY/instrument/voltage/@units": "volt",
            },
            id="unit-of-the-data-from-the-data",
        ),
        pytest.param(
            {"map_to_f8": [("position", ["X", "Y"])]},
            {"/ENTRY/instrument/position": "@formula:[${@attrs:X}, ${@attrs:Y}]"},
            id="list-of-places-without-a-unit",
        ),
        pytest.param(
            {"map_to_f8": [("position", ureg.meter, ["X", "Y"])]},
            {
                "/ENTRY/instrument/position": "@formula:[${@attrs:X}, ${@attrs:Y}]",
                "/ENTRY/instrument/position/@units": "meter",
            },
            id="list-of-places",
        ),
        pytest.param(
            {"map_to_f8": [("position", ureg.meter, ["X", "Y"], ureg.millimeter)]},
            {
                "/ENTRY/instrument/position": "@formula:convert_units("
                "[${@attrs:X}, ${@attrs:Y}], 'millimeter', 'meter')",
                "/ENTRY/instrument/position/@units": "meter",
            },
            id="list-of-places-with-unit-conversion",
        ),
        pytest.param(
            {"map_to_f8": [("magnification", NX_DIMENSIONLESS, "Mag")]},
            {"/ENTRY/instrument/magnification": "@attrs:Mag"},
            id="no-unit-is-written-for-nx-dimensionless",
        ),
        pytest.param(
            {
                "map_to_f8": [
                    ("voltage", ureg.volt, "HV_1"),
                    ("voltage", ureg.volt, "HV_2"),
                ]
            },
            {
                "/ENTRY/instrument/voltage": "['@attrs:HV_2', '@attrs:HV_1']",
                "/ENTRY/instrument/voltage/@units": "volt",
            },
            id="last-value-found-wins",
        ),
        pytest.param(
            {"map": [("model", "Model")], "use": [("model", "unknown")]},
            {"/ENTRY/instrument/model": "unknown"},
            id="fixed-value-after-a-lookup-always-wins",
        ),
        pytest.param(
            {"use": [("model", "unknown")], "map": [("model", "Model")]},
            {"/ENTRY/instrument/model": "['@attrs:Model', 'unknown']"},
            id="fixed-value-before-a-lookup-is-the-fallback",
        ),
        pytest.param(
            {"unix_to_iso8601": [("start_time", "Time")]},
            {
                "/ENTRY/instrument/start_time": "@formula:parse_datetime("
                "${@attrs:Time}, 'unix', 'UTC')"
            },
            id="unix-time",
        ),
        pytest.param(
            {"unix_to_iso8601": [("start_time", "Time", "Europe/Berlin")]},
            {
                "/ENTRY/instrument/start_time": "@formula:parse_datetime("
                "${@attrs:Time}, 'unix', 'Europe/Berlin')"
            },
            id="unix-time-with-a-time-zone",
        ),
    ],
)
def test_convert_functor_configs(parts, expected):
    config, notes = convert_functor_configs(
        [{"prefix_trg": TARGET, "prefix_src": "", **parts}]
    )
    assert config == expected
    assert notes == []


def test_list_of_sources_uses_the_last_one_found_first():
    config, _ = convert_functor_configs(
        [{"prefix_trg": TARGET, "prefix_src": ["a/", "b/"], "map": [("model", "M")]}]
    )
    assert config == {"/ENTRY/instrument/model": "['@attrs:b/M', '@attrs:a/M']"}


def test_name_from_the_data():
    config, _ = convert_functor_configs(
        [
            {
                "prefix_trg": "/ENTRY[entry*]/eventID[event*]",
                "prefix_src": "",
                "map": [("model", "Model")],
            }
        ]
    )
    assert config == {"/ENTRY/eventID[event*]/model": "@attrs:*/Model"}


def test_other_prefix():
    config, _ = convert_functor_configs(
        [{"prefix_trg": TARGET, "prefix_src": "", "map": ["model"]}], prefix="@data"
    )
    assert config == {"/ENTRY/instrument/model": "@data:model"}


@pytest.mark.parametrize(
    "old",
    [
        pytest.param({"prefix_src": ""}, id="no-prefix-trg"),
        pytest.param({"prefix_trg": TARGET}, id="no-prefix-src"),
        pytest.param(
            {"prefix_trg": TARGET, "prefix_src": [1]}, id="prefix-src-not-text"
        ),
    ],
)
def test_config_that_is_not_understood(old):
    with pytest.raises(ValueError, match="prefix_trg"):
        convert_functor_configs([old])


def test_unknown_prefix():
    with pytest.raises(ValueError, match="The prefix must be one of"):
        convert_functor_configs([], prefix="@attr")


@pytest.mark.parametrize(
    "old, note",
    [
        pytest.param(
            {
                "prefix_trg": "/ENTRY[entry*]/eventID[event*]/detectorID[detector*]",
                "map": ["name"],
            },
            "/ENTRY/eventID[event*]/detectorID[detector*]/name is left out: "
            "it has more than one * besides the entry.",
            id="two-more-stars",
        ),
        pytest.param(
            {
                "prefix_trg": "/ENTRY[entry*]/eventID[event*]",
                "prefix_src": "Data.[*].",
                "map": ["name"],
            },
            "/ENTRY/eventID[event*]/name is left out: "
            "the place in the data has a * as well.",
            id="star-in-the-place-and-in-the-key",
        ),
        pytest.param(
            {"map_to_f8": [("area", ureg.meter**2, "Area", ureg.millimeter**2)]},
            None,
            id="star-in-a-unit-is-fine",
        ),
        pytest.param(
            {"map_to_str": [("mode", ["Mode", "SubMode"])]},
            "/ENTRY/instrument/mode is left out: "
            "it joins the values of ['Mode', 'SubMode'] in Python.",
            id="texts-joined-in-python",
        ),
        pytest.param(
            {"sha256": [("checksum", "File")]},
            "/ENTRY/instrument: sha256 is left out: it is filled in Python.",
            id="checksum",
        ),
        pytest.param(
            {"map_to_f8": [("voltage", "HV", "V")]},
            "/ENTRY/instrument/voltage is left out: ('voltage', 'HV', 'V') "
            "is not understood.",
            id="entry-not-understood",
        ),
        pytest.param(
            {"use": [("model", "@attrs:x")]},
            "/ENTRY/instrument/model: check the fixed value '@attrs:x', because the "
            "MultiFormatReader reads a value that starts with @ or ! in its own way.",
            id="fixed-value-with-at-sign",
        ),
    ],
)
def test_parts_that_are_left_out(old, note):
    config, notes = convert_functor_configs(
        [{"prefix_trg": TARGET, "prefix_src": "", **old}]
    )
    if note is None:
        assert notes == []
    else:
        assert note in notes


def test_notes_only_once_for_a_list_of_sources():
    _, notes = convert_functor_configs(
        [
            {
                "prefix_trg": TARGET,
                "prefix_src": ["a/", "b/"],
                "map_to_str": [("mode", ["Mode", "SubMode"])],
            }
        ]
    )
    assert len(notes) == 1


def test_converted_config_gives_the_same_values():
    """The MultiFormatReader fills the converted config like pynxtools-em."""
    old = {
        "prefix_trg": "/ENTRY[entry*]/eventID[event*]/instrument",
        "prefix_src": ["a/", "b/"],
        "use": [("vendor", "FEI")],
        "map_to_f8": [
            ("voltage", ureg.volt, "HV", ureg.kilovolt),
            ("position", ureg.meter, ["X", "Y"], ureg.millimeter),
        ],
    }
    data = {"b/HV": 30, "a/HV": 10, "a/X": 1, "a/Y": 2}
    config, _ = convert_functor_configs([old])
    callbacks = ParseJsonCallbacks(
        attrs_callback=lambda key, path: data.get(path.removeprefix("7/")),
        dims=lambda key, value: ["7"],
    )

    filled = fill_from_config(config, ["entry"], callbacks=callbacks)
    convert_quantities(filled)

    event = "/ENTRY[entry]/eventID[event7]/instrument"
    assert filled[f"{event}/vendor"] == "FEI"
    # "b/" is the last source, so its value wins, as in pynxtools-em.
    assert filled[f"{event}/voltage"] == pytest.approx(30000)
    assert filled[f"{event}/voltage/@units"] == "volt"
    assert list(filled[f"{event}/position"]) == pytest.approx([0.001, 0.002])
    assert filled[f"{event}/position/@units"] == "meter"
