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
from pynxtools.dataconverter.readers.multi import config_check
from pynxtools.dataconverter.readers.multi.config_check import check_config
from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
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

KNOWN = "Known prefixes: @attrs, @data, @eln, @formula, @link."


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
            {"/ENTRY/program_name": "@example:name"},
            [f'Unknown prefix "@example" in /ENTRY/program_name. {KNOWN}'],
            id="unknown-prefix-without-a-known-start",
        ),
        pytest.param(
            {"/ENTRY/program_name": "user@example.com"},
            [],
            id="at-sign-inside-a-text-is-not-a-prefix",
        ),
        pytest.param(
            {"/ENTRY/program_name": "@formula:${@attrs:a} * 2"},
            [],
            id="formula-is-a-known-prefix",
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
            {"/ENTRY/specified_group/specified_field": "@link:other.nxs:/entry/x"},
            [],
            id="link-to-another-file-is-not-checked",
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


@pytest.mark.parametrize(
    "reader, error",
    [
        pytest.param(None, None, id="no-reader"),
        pytest.param("json_map", None, id="reader-that-reads-config-files"),
        pytest.param("example", "does not read config files", id="other-reader"),
        pytest.param("doesnotexist", "was not found", id="unknown-reader"),
    ],
)
def test_check_config_with_a_reader(reader, error):
    """With a reader, the prefixes of this reader are allowed."""
    if error is None:
        assert check_config(GOOD_CONFIG, "NXtest", reader=reader) == []
    else:
        with pytest.raises(ValueError, match=error):
            check_config(GOOD_CONFIG, "NXtest", reader=reader)


class SpecialReader(MultiFormatReader):
    """A reader that adds its own prefix "@special"."""

    supported_nxdls = ["NXtest"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.callbacks.special_key_map["@special"] = lambda key, value: value


def test_check_config_allows_the_prefixes_of_the_reader(monkeypatch):
    """A reader can add its own prefix, e.g. "@special"."""
    monkeypatch.setattr(config_check, "get_reader", lambda name: SpecialReader)
    config = {**GOOD_CONFIG, "/ENTRY/program_name": "@special:program"}

    assert check_config(config, "NXtest", reader="special") == []
    # Without the reader, only the prefixes of the MultiFormatReader count.
    assert check_config(config, "NXtest") == [
        f'Unknown prefix "@special" in /ENTRY/program_name. {KNOWN}'
    ]


@pytest.mark.parametrize(
    "supported_nxdls, expected",
    [
        pytest.param(["NXtest"], [], id="reader-supports-the-definition"),
        pytest.param(["*"], [], id="reader-supports-all-definitions"),
        pytest.param(
            ["NXraman"],
            ["The reader special does not support NXtest."],
            id="reader-does-not-support-the-definition",
        ),
    ],
)
def test_check_config_checks_the_definitions_of_the_reader(
    monkeypatch, supported_nxdls, expected
):
    monkeypatch.setattr(SpecialReader, "supported_nxdls", supported_nxdls)
    monkeypatch.setattr(config_check, "get_reader", lambda name: SpecialReader)
    assert check_config(GOOD_CONFIG, "NXtest", reader="special") == expected


def test_check_config_does_not_change_the_normal_validation():
    """After the check, the validation reports all problems again."""
    check_config(GOOD_CONFIG, "NXtest")
    assert collector.problems_to_report is None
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
    "changes, options, exit_code, output",
    [
        pytest.param({}, "--nxdl NXtest", 0, "No problems found in", id="good-config"),
        pytest.param(
            {"/ENTRY/program_name": "@attr:program"},
            "--nxdl NXtest",
            1,
            "Found 1 problem(s) in",
            id="config-with-a-problem",
        ),
        pytest.param(
            {},
            "--nxdl NXdoesnotexist",
            2,
            "Invalid value for --nxdl",
            id="unknown-nxdl",
        ),
        pytest.param(
            {},
            "--nxdl NXtest --reader json_map",
            0,
            "No problems found in",
            id="with-a-reader",
        ),
        pytest.param(
            {},
            "--nxdl NXtest --reader example",
            2,
            "Invalid value for --reader",
            id="reader-that-reads-no-config-files",
        ),
        pytest.param(
            {},
            "--nxdl NXtest --reader multi",
            1,
            "Found 1 problem(s) in",
            id="reader-that-does-not-support-the-definition",
        ),
    ],
)
def test_validate_config_command(tmp_path, changes, options, exit_code, output):
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({**GOOD_CONFIG, **changes}))

    result = CliRunner().invoke(
        pynx, ["convert", "validate-config", str(config_file), *options.split()]
    )

    assert result.exit_code == exit_code
    assert output in result.output
