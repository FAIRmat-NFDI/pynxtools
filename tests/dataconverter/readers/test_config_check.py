# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for checking a config file of the MultiFormatReader, without data."""

import json

import pytest
from click.testing import CliRunner

from pynxtools.cli import pynx
from pynxtools.dataconverter.helpers import collector
from pynxtools.dataconverter.readers.multi.config_check import check_config
from pynxtools.testing.config_check import assert_valid_config

#: A small config file that fits the test definition NXtest.
GOOD_CONFIG = {
    "/ENTRY/program_name": "@attrs:program",
    "/ENTRY/definition": "NXtest",
    "/ENTRY/NXODD_name[nxodd_name]/float_value": "@data:energy",
    "/ENTRY/NXODD_name[nxodd_name]/float_value/@units": "eV",
    "/ENTRY/NXODD_name[nxodd_name]/int_value": "['@eln:length', '@attrs:length']",
    "/ENTRY/NXODD_name[nxodd_name]/char_value": "!@attrs:name",
    "/ENTRY/USER[user]/name": "@eln",
    "/ENTRY/specified_group/specified_field": "@link:/entry/nxodd_name/float_value",
}

KNOWN = "Known prefixes: @attrs, @data, @eln, @link."


@pytest.mark.parametrize(
    "changes, expected",
    [
        pytest.param({}, [], id="good-config"),
        pytest.param(
            {"/ENTRY/program_name": "@attr:program"},
            [f'Unknown prefix "@attr" in /ENTRY/program_name. {KNOWN}'],
            id="unknown-prefix",
        ),
        pytest.param(
            {"/ENTRY/program_name": "!@attr:program"},
            [f'Unknown prefix "@attr" in /ENTRY/program_name. {KNOWN}'],
            id="unknown-prefix-after-exclamation-mark",
        ),
        pytest.param(
            {"/ENTRY/program_name": "['@eln:program', '@attributes:program']"},
            [f'Unknown prefix "@attributes" in /ENTRY/program_name. {KNOWN}'],
            id="unknown-prefix-in-a-list-of-choices",
        ),
        pytest.param(
            {"/ENTRY/program_name": "user@example.com"},
            [f'Unknown prefix "@example" in /ENTRY/program_name. {KNOWN}'],
            id="at-sign-inside-a-text-is-read-as-a-prefix",
        ),
        pytest.param(
            {"/ENTRY/program_name": "['@eln:a,b', '@attrs:c']"},
            [],
            id="comma-inside-a-path-in-a-list-of-choices",
        ),
        pytest.param(
            {"/ENTRY/NXODD_name[nxodd_name]/unknown_field": "@attrs:x"},
            [
                "Field /ENTRY[entry]/NXODD_name[nxodd_name]/unknown_field has no documentation."
            ],
            id="key-not-in-the-definition",
        ),
        pytest.param(
            {"/ENTRY/specified_group/specified_field": "@link:/entry/missing"},
            [
                "Broken link at /ENTRY[entry]/specified_group/specified_field "
                "to /entry/missing."
            ],
            id="link-to-a-key-that-is-not-in-the-config",
        ),
        pytest.param(
            {"/ENTRY/NXODD_name[nxodd_name]/int_value/@units": "m"},
            [],
            id="unit-next-to-its-field",
        ),
        pytest.param(
            {"/ENTRY/NXODD_name[nxodd_name]/posint_value/@units": "m"},
            [
                "There were attributes set for the field "
                "/ENTRY[entry]/NXODD_name[nxodd_name]/posint_value, "
                "but the field does not exist.",
                "Unit /ENTRY[entry]/NXODD_name[nxodd_name]/posint_value/@units "
                "in dataset without its field /ENTRY[entry]/NXODD_name[nxodd_name]/posint_value.",
            ],
            id="unit-without-its-field",
        ),
        pytest.param(
            {"ENTRY/title": "@attrs:title"},
            ['The key ENTRY/title must start with "/".'],
            id="key-without-slash-at-the-start",
        ),
        pytest.param(
            {"/ENTRY/required_group": None},
            [],
            id="empty-value-is-not-checked",
        ),
        pytest.param(
            {
                "/ENTRY/NXODD_name[nxodd_name]/AXISNAME[*]": "@data:*.data",
                "/ENTRY/NXODD_name[nxodd_name]/AXISNAME[energy]/@units": "eV",
            },
            [],
            id="name-from-a-star-key",
        ),
    ],
)
def test_check_config(changes, expected):
    config = {**GOOD_CONFIG, **changes}
    assert check_config(config, "NXtest") == expected


def test_check_config_can_ignore_keys_not_in_the_definition():
    config = {**GOOD_CONFIG, "/ENTRY/NXODD_name[nxodd_name]/unknown_field": "@attrs:x"}
    assert check_config(config, "NXtest", ignore_undocumented=True) == []


def test_check_config_reads_a_nested_config_file(tmp_path):
    """A config file can also be written with nested groups."""
    config_file = tmp_path / "config.json"
    nested = {"/ENTRY": {"program_name": "@attr:program", "definition": "NXtest"}}
    config_file.write_text(json.dumps(nested))

    assert check_config(config_file, "NXtest") == [
        f'Unknown prefix "@attr" in /ENTRY/program_name. {KNOWN}'
    ]


def test_check_config_does_not_change_the_normal_validation():
    """After the check, the validation reports all problems again."""
    check_config(GOOD_CONFIG, "NXtest")
    assert collector.only is None
    assert not collector.has_validation_problems()


def test_assert_valid_config_lists_all_problems():
    config = {
        **GOOD_CONFIG,
        "/ENTRY/program_name": "@attr:program",
        "/ENTRY/NXODD_name[nxodd_name]/unknown_field": "@attrs:x",
    }
    with pytest.raises(AssertionError) as error:
        assert_valid_config(config, "NXtest")

    assert "has 2 problem(s)" in str(error.value)
    assert '- Unknown prefix "@attr"' in str(error.value)
    assert "unknown_field has no documentation." in str(error.value)
    assert_valid_config(GOOD_CONFIG, "NXtest")


@pytest.mark.parametrize(
    "changes, nxdl, exit_code, output",
    [
        pytest.param({}, "NXtest", 0, "No problems found in", id="good-config"),
        pytest.param(
            {"/ENTRY/program_name": "@attr:program"},
            "NXtest",
            1,
            "Found 1 problem(s) in",
            id="config-with-a-problem",
        ),
        pytest.param(
            {}, "NXdoesnotexist", 2, "Invalid value for --nxdl", id="unknown-nxdl"
        ),
    ],
)
def test_validate_config_command(tmp_path, changes, nxdl, exit_code, output):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({**GOOD_CONFIG, **changes}))

    result = CliRunner().invoke(
        pynx, ["validate-config", str(config_file), "--nxdl", nxdl]
    )

    assert result.exit_code == exit_code
    assert output in result.output
