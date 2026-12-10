# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0
#
"""
Tests for the group that says how a NeXus file was made.

After the template is filled, ``finalize`` adds the group
``/ENTRY[<name>]/PROCESS[conversion]`` to each entry. It names the plugin and
its version, the pynxtools version, the config file and the input files.
"""

import json
from types import SimpleNamespace

import pytest

from pynxtools.dataconverter import convert
from pynxtools.dataconverter.convert import get_reader
from pynxtools.dataconverter.helpers import get_pynxtools_version
from pynxtools.dataconverter.readers.multi.reader import (
    MultiFormatReader,
    filled_entry_names,
)
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.template import Template
from pynxtools.testing.nexus_conversion import VERSION_FIELDS

GROUP = "/ENTRY[entry]/PROCESS[conversion]"


class SpectrumParser(FileParser):
    """A small test parser. It reads .spec files that start with e.g. "SPECTRUM 2.1"."""

    supported_file_extensions = (".spec",)

    @classmethod
    def matches_file(cls, probe):
        """Read the file only if it starts with SPECTRUM."""
        return probe.head.startswith(b"SPECTRUM")

    @classmethod
    def detect_version(cls, probe):
        """Take the file version from the first line, e.g. "2.1"."""
        return probe.head.split(b"\n")[0].split()[1].decode()

    def _parse(self, probe, **options):
        """Make one entry, called "entry", that has a title."""
        return {"entry": ParsedData(metadata={"title": "A spectrum"})}


class SpectrumReader(MultiFormatReader):
    """A small test reader that uses the SpectrumParser."""

    supported_nxdls = ["*"]
    file_parsers = [SpectrumParser]


class NoProvenanceReader(SpectrumReader):
    """The same reader, but it does not add the group."""

    provenance_group_name = None


def read_spectrum(tmp_path, reader_class, config):
    """Write a test file and a config file, read them, and return the template."""
    spectrum = tmp_path / "scan.spec"
    spectrum.write_text("SPECTRUM 2.1\n")
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(config))
    return reader_class().read(
        template=Template(), file_paths=(str(spectrum),), config_file=str(config_file)
    )


def group_values(template):
    """
    Get the values in the group of the entry "entry".

    The keys start after the group, e.g. "/program".
    """
    return {
        key.removeprefix(GROUP): value
        for key, value in template.items()
        if key.startswith(GROUP) and value is not None
    }


def test_provenance_group(tmp_path):
    """The group names the plugin, the versions, the config file and the input file."""
    template = read_spectrum(tmp_path, SpectrumReader, {"/ENTRY/title": "@attrs:title"})

    program, version = SpectrumReader().program()
    expected = {
        "/program": program,
        "/PARAMETERS[parameters]/PARAMETER[pynxtools_version]": get_pynxtools_version(),
        "/PARAMETERS[parameters]/PARAMETER[config_file]": "config.json",
        "/NOTE[input_file_1]/file_name": "scan.spec",
        "/NOTE[input_file_1]/description": (
            "Read with SpectrumParser (file version 2.1)."
        ),
    }
    if version is not None:
        expected["/version"] = version
    assert group_values(template) == expected


def test_program_of_a_reader_from_pynxtools():
    """A reader that comes with pynxtools gives "pynxtools" as its program."""
    reader = get_reader("json_map")()

    assert reader.program() == ("pynxtools", get_pynxtools_version())


# The first part of the module name of this test file, e.g. "tests".
TEST_MODULE = __name__.split(".")[0]


class PluginReader(SpectrumReader):
    """A reader that knows its package, as if get_reader had loaded it."""

    program_info = ("pynxtools-spectrum", "1.0")


class ChildReader(PluginReader):
    """A reader based on PluginReader that get_reader never loaded."""


@pytest.mark.parametrize(
    "reader_class, expected",
    [
        pytest.param(
            PluginReader, ("pynxtools-spectrum", "1.0"), id="set-on-the-reader"
        ),
        pytest.param(SpectrumReader, (TEST_MODULE, None), id="not-set"),
        pytest.param(ChildReader, (TEST_MODULE, None), id="not-taken-from-parent"),
    ],
)
def test_program(reader_class, expected):
    """
    The program is the package that get_reader found for the reader. A
    reader that get_reader did not load gives its module and no version.
    """
    assert reader_class().program() == expected


def test_program_of_a_reader_from_a_plugin(monkeypatch):
    """get_reader takes the package name and version from the entry point."""

    class MyPluginReader(SpectrumReader):
        """A reader that a plugin registered."""

    package = SimpleNamespace(metadata={"Name": "pynxtools-spectrum"}, version="1.2.3")
    plugin = SimpleNamespace(
        name="my_plugin", load=lambda: MyPluginReader, dist=package
    )
    monkeypatch.setattr(convert, "entry_points", lambda group: [plugin])
    get_reader.cache_clear()
    try:
        reader = get_reader("my_plugin")()
    finally:
        get_reader.cache_clear()

    assert reader.program() == ("pynxtools-spectrum", "1.2.3")


@pytest.mark.parametrize(
    "values, expected",
    [
        pytest.param(
            {"/ENTRY[entry_1]/title": "A", "/ENTRY[entry_2]/title": "B"},
            ["entry_1", "entry_2"],
            id="all-entries",
        ),
        pytest.param(
            {"/ENTRY[entry_1]/title": "A", "/ENTRY[entry_2]/title": None},
            ["entry_1"],
            id="entry-with-only-none",
        ),
        pytest.param(
            {"/ENTRY[entry_2]/title": "B", "/ENTRY[other]/title": "C"},
            ["entry_2"],
            id="unknown-entry-is-ignored",
        ),
        pytest.param({"/@default": "entry_1"}, [], id="no-entry-values"),
    ],
)
def test_filled_entry_names(values, expected):
    """Only entries with at least one value that is not None are listed."""
    template = Template()
    for key, value in values.items():
        template[key] = value

    assert filled_entry_names(template, ["entry_1", "entry_2"]) == expected


@pytest.mark.parametrize(
    "reader_class, config, expected",
    [
        pytest.param(
            SpectrumReader,
            {"/ENTRY/title": "@attrs:missing"},
            {},
            id="entry-without-values",
        ),
        pytest.param(
            NoProvenanceReader,
            {"/ENTRY/title": "@attrs:title"},
            {},
            id="reader-switches-it-off",
        ),
        pytest.param(
            SpectrumReader,
            {
                "/ENTRY/title": "@attrs:title",
                "/ENTRY/PROCESS[conversion]/program": "my-program",
            },
            {"/program": "my-program"},
            id="config-file-sets-it",
        ),
    ],
)
def test_no_provenance_group_added(tmp_path, reader_class, config, expected):
    """
    No group is added if the entry got no values, or if the reader switches
    the group off. If the config file already gives the program, nothing is
    added to it.
    """
    template = read_spectrum(tmp_path, reader_class, config)

    assert group_values(template) == expected


@pytest.mark.parametrize(
    "log_line, ignored",
    [
        pytest.param(
            "FIELD /entry/conversion/version  shape=()  dtype=object",
            True,
            id="program-version",
        ),
        pytest.param(
            "FIELD /entry/conversion/parameters/pynxtools_version  shape=()  dtype=object",
            True,
            id="pynxtools-version",
        ),
        pytest.param(
            "FIELD /entry/conversion/program  shape=()  dtype=object",
            False,
            id="program-name",
        ),
    ],
)
def test_version_values_are_not_compared_in_reader_tests(log_line, ignored):
    """
    The plugin tests do not compare the two version values, because they
    change with every release. All other lines are still compared.
    """
    assert bool(VERSION_FIELDS.match(log_line)) == ignored
