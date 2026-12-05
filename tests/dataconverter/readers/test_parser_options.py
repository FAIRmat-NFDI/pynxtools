# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for parser options.

Some file parsers have settings, for example ``remove_align``. We call these
settings "options". A parser lists its options, each with a default value,
in a small class that it names in ``options_schema``.

The user sets options on the command line, for example
``--parser-option remove_align=false``, or in the params file. The reader
then gives each parser only the options that this parser knows.
"""

import io
from dataclasses import dataclass
from typing import ClassVar

import click
import pytest

from pynxtools.dataconverter.cli import parse_parser_options
from pynxtools.dataconverter.convert import parse_params_file
from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.template import Template


@dataclass
class SpectrumOptions:
    """The options of SpectrumParser and their default values."""

    remove_align: bool = True
    n_scans: int = 1
    scale: float = 1.0
    label: str = "spectrum"


class SpectrumParser(FileParser):
    """A fake parser for ".spe" files. It saves the options it gets."""

    supported_file_extensions = (".spe",)
    # Written with its full type, so the parsers below may use other classes.
    options_schema: ClassVar[type | None] = SpectrumOptions

    @classmethod
    def matches_file(cls, probe):
        """Accept every ".spe" file."""
        return True

    def _parse(self, probe, **options):
        """Return one entry. Its metadata are the options this parser got."""
        return {"spectrum": ParsedData(metadata=dict(options))}


@dataclass
class HeaderOptions:
    """Options of HeaderParser."""

    n_header_lines: int = 0


class HeaderParser(SpectrumParser):
    """A second fake parser, for ".hdr" files, with other options."""

    supported_file_extensions = (".hdr",)
    options_schema = HeaderOptions

    def _parse(self, probe, **options):
        """Return one entry. Its metadata are the options this parser got."""
        return {"header": ParsedData(metadata=dict(options))}


SPECTRUM_DEFAULTS = {
    "remove_align": True,
    "n_scans": 1,
    "scale": 1.0,
    "label": "spectrum",
}


@pytest.mark.parametrize(
    "options, expected",
    [
        pytest.param({}, SPECTRUM_DEFAULTS, id="defaults"),
        pytest.param(
            {"remove_align": False},
            {**SPECTRUM_DEFAULTS, "remove_align": False},
            id="value-given",
        ),
        pytest.param(
            {"remove_align": "false", "n_scans": "3", "scale": "0.5"},
            {**SPECTRUM_DEFAULTS, "remove_align": False, "n_scans": 3, "scale": 0.5},
            id="text-is-turned-into-the-type",
        ),
        pytest.param(
            {"remove_align": "Yes"},
            {**SPECTRUM_DEFAULTS, "remove_align": True},
            id="bool-text-in-any-case",
        ),
        pytest.param(
            {"remove_align": "off"},
            {**SPECTRUM_DEFAULTS, "remove_align": False},
            id="on-and-off-are-bools-too",
        ),
        pytest.param(
            {"label": "123"},
            {**SPECTRUM_DEFAULTS, "label": "123"},
            id="text-option-stays-text",
        ),
    ],
)
def test_options_are_filled_with_defaults_and_converted(options, expected):
    """Options that are not given get their default value.

    Text becomes the type of the option: "false" becomes False, "3" becomes 3.
    """
    assert SpectrumParser.check_options(options) == expected


@pytest.mark.parametrize(
    "options, error, message",
    [
        pytest.param(
            {"remove_algin": False},
            ValueError,
            "does not know the option(s) remove_algin",
            id="typo-in-the-name",
        ),
        pytest.param(
            {"remove_align": "maybe"},
            ValueError,
            "must be true or false",
            id="not-a-bool",
        ),
        pytest.param(
            {"n_scans": "three"},
            ValueError,
            "must be a number (int)",
            id="not-an-int",
        ),
    ],
)
def test_wrong_options_raise_a_clear_error(options, error, message):
    """A wrong name or value stops with an error that says what is wrong."""
    with pytest.raises(error) as error_info:
        SpectrumParser.check_options(options)
    assert message in str(error_info.value)


@pytest.mark.parametrize(
    "options, hint",
    [
        pytest.param(
            {"n_scan": 3}, "Did you mean n_scans instead of n_scan?", id="typo"
        ),
        pytest.param({"colour": "red"}, None, id="nothing-close"),
        pytest.param(
            {"n_scan": 3, "remove_algin": False},
            "Did you mean n_scans instead of n_scan, "
            "remove_align instead of remove_algin?",
            id="two-typos",
        ),
    ],
)
def test_an_unknown_option_suggests_the_closest_known_one(options, hint):
    """A typo in an option name gives a "Did you mean ...?" hint."""
    with pytest.raises(ValueError) as error_info:
        SpectrumParser.check_options(options)
    if hint is None:
        assert "Did you mean" not in str(error_info.value)
    else:
        assert hint in str(error_info.value)


def test_a_parser_without_options_schema_gets_the_options_unchanged():
    """A parser without options_schema gets the options as they are."""

    class OldParser(SpectrumParser):
        options_schema = None

    assert OldParser.check_options({"mode": "fast"}) == {"mode": "fast"}
    assert OldParser.option_names() == ()


@dataclass
class OptionsWithoutDefault:
    """Option class where "mode" has no default. This is not allowed."""

    mode: str


@pytest.mark.parametrize(
    "schema, message",
    [
        pytest.param({"mode": "fast"}, "must be a dataclass", id="not-a-dataclass"),
        pytest.param(
            OptionsWithoutDefault, "Missing for: mode", id="option-without-default"
        ),
    ],
)
def test_a_wrong_options_schema_fails_at_import(schema, message):
    """A wrong options_schema gives an error when the parser class is defined."""
    with pytest.raises(TypeError, match=message):

        class BrokenParser(SpectrumParser):
            options_schema = schema


class OptionsReader(MultiFormatReader):
    """A small reader with the two fake parsers."""

    supported_nxdls = ["*"]
    file_parsers = [SpectrumParser, HeaderParser]


def read_with_options(tmp_path, parser_options, **top_level):
    """
    Read one ".spe" and one ".hdr" file and return the reader.

    Extra keywords are passed on to ``read``, e.g. ``remove_align="false"``
    to test an option at the top level of an old params file.
    """
    (tmp_path / "scan.spe").write_text("spectrum")
    (tmp_path / "scan.hdr").write_text("header")
    reader = OptionsReader()
    reader.read(
        template=Template(),
        file_paths=(str(tmp_path / "scan.spe"), str(tmp_path / "scan.hdr")),
        parser_options=parser_options,
        **top_level,
    )
    return reader


def test_the_reader_gives_each_parser_only_its_own_options(tmp_path):
    """remove_align goes to SpectrumParser, n_header_lines to HeaderParser."""
    reader = read_with_options(
        tmp_path, {"remove_align": "false", "n_header_lines": "2"}
    )

    assert reader.parsed["spectrum"].metadata == {
        **SPECTRUM_DEFAULTS,
        "remove_align": False,
    }
    assert reader.parsed["header"].metadata == {"n_header_lines": 2}


def test_without_parser_options_every_parser_gets_its_defaults(tmp_path):
    """Nothing given: each parser gets the defaults of its options."""
    reader = read_with_options(tmp_path, None)

    assert reader.parsed["spectrum"].metadata == SPECTRUM_DEFAULTS
    assert reader.parsed["header"].metadata == {"n_header_lines": 0}


@pytest.mark.parametrize(
    "reader_class, message",
    [
        pytest.param(
            OptionsReader,
            "Known options: label, n_header_lines, n_scans, remove_align, scale.",
            id="no-parser-knows-it",
        ),
        pytest.param(MultiFormatReader, "Known options: <none>.", id="no-parsers"),
    ],
)
def test_an_option_no_parser_knows_stops_the_reader(tmp_path, reader_class, message):
    """An unknown option is an error, so a typo does not go unnoticed."""
    with pytest.raises(ValueError, match="knows the parser option") as error_info:
        reader_class().read(template=Template(), parser_options={"remove_algin": 0})
    assert message in str(error_info.value)


def test_an_option_at_the_top_level_still_works_with_a_warning(tmp_path):
    """
    Old params files have ``remove_align: false`` at the top level, not in a
    parser-options section. It still works, with a FutureWarning.
    Other top-level keys, like ``output``, are not parser options.
    """
    with pytest.warns(FutureWarning, match="remove_align at the top level") as record:
        reader = read_with_options(
            tmp_path, None, remove_align="false", output="output.nxs"
        )

    assert reader.parsed["spectrum"].metadata["remove_align"] is False
    assert len(record) == 1


def test_parser_options_win_over_the_same_option_at_the_top_level(tmp_path):
    """n_scans is 3 in parser-options and 5 at the top level: 3 wins."""
    with pytest.warns(FutureWarning, match="n_scans at the top level"):
        reader = read_with_options(tmp_path, {"n_scans": "3"}, n_scans="5")

    assert reader.parsed["spectrum"].metadata["n_scans"] == 3


@pytest.mark.parametrize(
    "pairs, expected",
    [
        pytest.param((), {}, id="nothing-given"),
        pytest.param(
            ("remove_align=false", "n_scans = 3"),
            {"remove_align": "false", "n_scans": "3"},
            id="two-options",
        ),
        pytest.param(("label=a=b",), {"label": "a=b"}, id="value-with-equals"),
    ],
)
def test_parser_options_from_the_command_line(pairs, expected):
    """Each "--parser-option KEY=VALUE" becomes one key and value."""
    assert parse_parser_options(pairs) == expected


@pytest.mark.parametrize("pair", ["remove_align", "=false"])
def test_a_parser_option_without_key_and_value_is_a_usage_error(pair):
    """Without "=" or without a key, the error shows how to write it."""
    with pytest.raises(click.BadParameter, match="Use KEY=VALUE"):
        parse_parser_options((pair,))


def test_parser_options_from_the_params_file():
    """A parser-options: section in the params file arrives as parser_options."""
    params_file = io.StringIO(
        "dataconverter:\n"
        "  reader: example\n"
        "  parser-options:\n"
        "    remove_align: false\n"
    )
    assert parse_params_file(params_file)["parser_options"] == {"remove_align": False}
