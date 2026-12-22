# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for turning nested config files (as used by pynxtools-spm) into flat ones.

.. deprecated::
    These tests are removed together with ``legacy_configs.py``, once
    pynxtools-spm uses the MultiFormatReader.
"""

import pytest

from pynxtools.dataconverter.readers.multi.legacy_configs import convert_nested_config


def name_with_part(key: str, part: str) -> str:
    """Name the fields of a list, e.g. "angle_N[angle_n]" and "x" give "angle_N[angle_x]"."""
    return key.replace("_n]", f"_{part}]")


@pytest.mark.parametrize(
    "nested, expected",
    [
        pytest.param(
            {"ENTRY[entry]": {"title": {"raw_path": "/Scan/Title"}}},
            {"/ENTRY[entry]/title": "@attrs:/Scan/Title"},
            id="place-in-the-data",
        ),
        pytest.param(
            {"ENTRY[entry]": {"title": {"raw_path": ["/Scan/Title", "/Title"]}}},
            {"/ENTRY[entry]/title": "['@attrs:/Scan/Title', '@attrs:/Title']"},
            id="list-of-places-becomes-a-list-of-choices",
        ),
        pytest.param(
            {"ENTRY[entry]": {"title": {"raw_path": ["", "/Title"]}}},
            {"/ENTRY[entry]/title": "@attrs:/Title"},
            id="list-with-one-place-becomes-that-place",
        ),
        pytest.param(
            {"ENTRY[entry]": {"scan_type": {"raw_path": "@default:mesh"}}},
            {"/ENTRY[entry]/scan_type": "mesh"},
            id="fixed-value",
        ),
        pytest.param(
            {
                "ENTRY[entry]": {
                    "angle": {"raw_path": "/Scan/Angle", "@units": "@default:deg"},
                    "offset": {"raw_path": "/Scan/Offset", "@units": "/Scan/Unit"},
                }
            },
            {
                "/ENTRY[entry]/angle": "@attrs:/Scan/Angle",
                "/ENTRY[entry]/angle/@units": "deg",
                "/ENTRY[entry]/offset": "@attrs:/Scan/Offset",
                "/ENTRY[entry]/offset/@units": "@attrs:/Scan/Unit",
            },
            id="units-fixed-or-from-the-data",
        ),
        pytest.param(
            {"ENTRY[entry]": {"bias": {"raw_path": "/Bias", "long_name": "Bias"}}},
            {
                "/ENTRY[entry]/bias": "@attrs:/Bias",
                "/ENTRY[entry]/bias/@long_name": "Bias",
            },
            id="other-key-becomes-an-attribute",
        ),
        pytest.param(
            {
                "ENTRY[entry]": {
                    "title": "",
                    "comment": None,
                    "angle": {"raw_path": "", "@units": "@default:deg"},
                    "scan_type": {"raw_path": "@default:"},
                    "INSTRUMENT[instrument]": {"name": {"raw_path": "/Name"}},
                }
            },
            {"/ENTRY[entry]/INSTRUMENT[instrument]/name": "@attrs:/Name"},
            id="empty-values-are-left-out",
        ),
        pytest.param(
            {"/ENTRY[entry]": {"title": {"raw_path": "/Scan/Title"}}},
            {"/ENTRY[entry]/title": "@attrs:/Scan/Title"},
            id="key-with-a-slash-at-the-start",
        ),
    ],
)
def test_convert_nested_config(nested, expected):
    """A nested config becomes the expected flat config, without notes."""
    config, notes = convert_nested_config(nested)
    assert config == expected
    assert notes == []


def test_other_prefix():
    """The prefix before each place in the data can be chosen."""
    nested = {"ENTRY[entry]": {"title": {"raw_path": "/Scan/Title"}}}
    config, _ = convert_nested_config(nested, prefix="@data")
    assert config == {"/ENTRY[entry]/title": "@data:/Scan/Title"}


def test_unknown_prefix():
    """Only @attrs, @data and @eln can be put before a place in the data."""
    with pytest.raises(ValueError, match="The prefix must be one of"):
        convert_nested_config({}, prefix="@link")


@pytest.mark.parametrize(
    "fixed, note",
    [
        pytest.param("me@lab.de", None, id="email-is-fine"),
        pytest.param("@home", "'@home'", id="starts-with-at-sign"),
        pytest.param("!important", "'!important'", id="starts-with-exclamation-mark"),
    ],
)
def test_fixed_value_with_at_sign_or_exclamation_mark(fixed, note):
    """A fixed value that starts with "@" or "!" is kept, but named in the notes."""
    nested = {"ENTRY[entry]": {"comment": {"raw_path": f"@default:{fixed}"}}}
    config, notes = convert_nested_config(nested)
    assert config == {"/ENTRY[entry]/comment": fixed}
    if note is None:
        assert notes == []
    else:
        assert len(notes) == 1
        assert note in notes[0]


def test_list_of_fields():
    """The fields of a list are named with item_name; only the first field of an item counts."""
    nested = {
        "ENTRY[entry]": {
            "angle_N[angle_n]": [
                {"x": {"raw_path": "/Angle/X", "@units": "@default:deg"}},
                {"y": {"raw_path": "/Angle/Y"}, "z": {"raw_path": "/Angle/Z"}},
            ]
        }
    }
    config, notes = convert_nested_config(nested, item_name=name_with_part)
    assert config == {
        "/ENTRY[entry]/angle_N[angle_x]": "@attrs:/Angle/X",
        "/ENTRY[entry]/angle_N[angle_x]/@units": "deg",
        "/ENTRY[entry]/angle_N[angle_y]": "@attrs:/Angle/Y",
    }
    assert notes == [
        "/ENTRY[entry]/angle_N[angle_n]: only the first of ['y', 'z'] is used."
    ]


@pytest.mark.parametrize(
    "target, expected",
    [
        pytest.param(
            "/ENTRY[entry]/INSTRUMENT[instrument]/temperature",
            "@link:/entry/instrument/temperature",
            id="full-target",
        ),
        pytest.param(
            "/ENTRY[entry]/INSTRUMENT/temperature",
            "@link:/entry/instrument/temperature",
            id="class-only-part",
        ),
        pytest.param(
            "/ENTRY[entry]/INSTRUMENT",
            "@link:/entry/instrument",
            id="target-is-a-group",
        ),
    ],
)
def test_link(target, expected):
    """A link becomes an @link to the place in the NeXus file."""
    nested = {
        "ENTRY[entry]": {
            "INSTRUMENT[instrument]": {"temperature": {"raw_path": "/Temp"}},
            "temperature_link": f"@default_link:{target}",
        }
    }
    config, notes = convert_nested_config(nested)
    assert config["/ENTRY[entry]/temperature_link"] == expected
    assert notes == []


def test_link_target_must_match_whole_names():
    """A link to "temp" does not point to "temperature"."""
    nested = {
        "ENTRY[entry]": {
            "temperature": {"raw_path": "/Temp"},
            "sensor": "@default_link:/ENTRY[entry]/temp",
        }
    }
    config, notes = convert_nested_config(nested)
    assert config == {"/ENTRY[entry]/temperature": "@attrs:/Temp"}
    assert notes == [
        "/ENTRY[entry]/sensor is left out: the link target /ENTRY[entry]/temp "
        "is not in the config (it may be filled in Python)."
    ]


def test_list_item_that_is_not_a_field():
    """An item of a list whose value is not a dict is left out."""
    nested = {"ENTRY[entry]": {"angle_N[angle_n]": [{"x": "/Angle/X"}]}}
    config, notes = convert_nested_config(nested, item_name=name_with_part)
    assert config == {}
    assert notes == [
        "/ENTRY[entry]/angle_N[angle_n] (x) is left out: it is not a field."
    ]


@pytest.mark.parametrize(
    "nested, note",
    [
        pytest.param(
            {"ENTRY[entry]": {"end_time": {"#note": "In Python.", "raw_path": "/End"}}},
            "/ENTRY[entry]/end_time is left out: it is filled in Python.",
            id="field-with-a-note",
        ),
        pytest.param(
            {
                "ENTRY[entry]": {
                    "scan": {"#note": "In Python.", "x": {"raw_path": "/X"}}
                }
            },
            "/ENTRY[entry]/scan is left out: it is filled in Python.",
            id="group-with-a-note",
        ),
        pytest.param(
            {"ENTRY[entry]": {"DATA[data]": [{"grp_name": "z", "data": {}}]}},
            "/ENTRY[entry]/DATA[data] (z) is left out: it is an NXdata group, "
            "which is filled in Python.",
            id="nxdata-group-in-a-list",
        ),
        pytest.param(
            {"ENTRY[entry]": {"DATA[data]": {"title": "Z", "data": {}}}},
            "/ENTRY[entry]/DATA[data] is left out: it is an NXdata group, "
            "which is filled in Python.",
            id="nxdata-group",
        ),
        pytest.param(
            {"ENTRY[entry]": {"angle_N[angle_n]": [{"x": {"raw_path": "/X"}}]}},
            "/ENTRY[entry]/angle_N[angle_n] is left out: "
            "lists need item_name to name the fields.",
            id="list-without-item-name",
        ),
        pytest.param(
            {"ENTRY[entry]": {"sensor": "@default_link:/ENTRY[entry]/missing"}},
            "/ENTRY[entry]/sensor is left out: the link target /ENTRY[entry]/missing "
            "is not in the config (it may be filled in Python).",
            id="link-to-a-missing-target",
        ),
        pytest.param(
            {"ENTRY[entry]": {"title": {"raw_path": 5}}},
            "/ENTRY[entry]/title is left out: 5 is not understood.",
            id="place-that-is-not-understood",
        ),
        pytest.param(
            {"ENTRY[entry]": {"title": {"raw_path": ["@default:x"]}}},
            "/ENTRY[entry]/title: @default:x in a list is left out.",
            id="fixed-value-in-a-list",
        ),
        pytest.param(
            {"ENTRY[entry]": {"title": "Some text"}},
            "/ENTRY[entry]/title is left out: it is only a text.",
            id="text-without-raw-path",
        ),
        pytest.param(
            {"ENTRY[entry]": {"count": 3}},
            "/ENTRY[entry]/count is left out: 3 is not understood.",
            id="value-that-is-not-understood",
        ),
    ],
)
def test_parts_that_are_left_out(nested, note):
    """Parts that are filled in Python are left out and named in the notes."""
    config, notes = convert_nested_config(nested)
    assert config == {}
    assert notes == [note]
