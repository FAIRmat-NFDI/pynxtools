# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0
#
"""
Tests for how the MultiFormatReader uses entry names.

In these tests, a file parser reads entries such as "scan_1" and "scan_2".
The tests check three things:

- Links from the application definition, which can never work, are removed.
- Keys that start with "/ENTRY/" are written for every entry.
- A warning is given when the ELN file names an entry that does not exist.
"""

import json
import logging

import pytest

from pynxtools import logger as pynx_logger
from pynxtools.dataconverter import helpers
from pynxtools.dataconverter.readers.multi.reader import (
    MultiFormatReader,
    for_each_entry,
    is_nxdl_link,
)
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.template import Template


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


class ScanParser(FileParser):
    """A test parser for .scan files. Each line of the file is one entry name."""

    supported_file_extensions = (".scan",)

    @classmethod
    def matches_file(cls, probe):
        """Accept every .scan file."""
        return True

    def _parse(self, probe, **options):
        """Make one entry per line, with the line as its title."""
        names = probe.path.read_text().split()
        return {name: ParsedData(metadata={"title": name}) for name in names}


class ScanReader(MultiFormatReader):
    """A test reader. It reads .scan files and uses .yaml files as ELN files."""

    supported_nxdls = ["*"]
    file_parsers = [ScanParser]

    def __init__(self):
        super().__init__()
        self.extensions = {".yaml": self.handle_eln_file}


def read_scans(tmp_path, reader_class, names, config, eln_text=None, template=None):
    """Write the test files, read them with the reader, and return the template."""
    scan = tmp_path / "data.scan"
    scan.write_text("\n".join(names))
    files = [str(scan)]
    if eln_text is not None:
        eln = tmp_path / "eln.yaml"
        eln.write_text(eln_text)
        files.append(str(eln))
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(config))
    return reader_class().read(
        template=template if template is not None else Template(),
        file_paths=tuple(files),
        config_file=str(config_file),
    )


def nxxas_template():
    """
    Make the empty NXxas template, as pynxtools does before the reader runs.

    It has two links from the application definition, under the entry "entry".
    """
    nxdl_root, _ = helpers.get_nxdl_root_and_path("NXxas")
    template = Template()
    helpers.generate_template_from_nxdl(nxdl_root, template)
    return template


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param({"link": "/NXentry/energy"}, True, id="nxdl-link"),
        pytest.param({"link": "NXentry/NXdata/x"}, True, id="nxdl-link-no-slash"),
        pytest.param(
            {"link": "/NXentry/NXinstrument/detector:NXdetector/data"},
            True,
            id="nxdl-link-with-a-group-name",
        ),
        pytest.param({"link": "/entry/energy"}, False, id="link-in-the-file"),
        pytest.param({"link": "data.nxs:/NXentry/x"}, False, id="external-link"),
        pytest.param({"link": ["/entry/a", "/entry/b"]}, False, id="list-of-links"),
        pytest.param("/NXentry/energy", False, id="text"),
        pytest.param({"link": "/NXentry"}, False, id="link-to-an-entry-only"),
        pytest.param({"link": "/nxentry/energy"}, False, id="lowercase-nx"),
        pytest.param({"link": "/NXentry/data/x"}, False, id="mixed-classes-and-names"),
        pytest.param({"link": None}, False, id="none-target"),
        pytest.param({}, False, id="empty-dict"),
        pytest.param(None, False, id="none"),
    ],
)
def test_is_nxdl_link(value, expected):
    """
    A link whose target is a path of NeXus classes comes from the application
    definition. No other value does.
    """
    assert is_nxdl_link(value) == expected


@pytest.mark.parametrize(
    "values, entry_names, expected",
    [
        pytest.param(
            {"/ENTRY/title": "A"},
            ["scan_1", "scan_2"],
            {"/ENTRY[scan_1]/title": "A", "/ENTRY[scan_2]/title": "A"},
            id="one-key-per-entry",
        ),
        pytest.param(
            {"/ENTRY[scan_1]/title": "A"},
            ["scan_1", "scan_2"],
            {"/ENTRY[scan_1]/title": "A"},
            id="key-with-entry-name-kept",
        ),
        pytest.param({"/ENTRY/title": "A"}, [], {}, id="no-entries-drops-generic-keys"),
        pytest.param(
            {"/ENTRY": "A"}, ["scan_1"], {"/ENTRY": "A"}, id="bare-entry-key-kept"
        ),
        pytest.param(
            {"/@default": "scan_1"},
            ["scan_1"],
            {"/@default": "scan_1"},
            id="root-key-kept",
        ),
        pytest.param(
            {"/ENTRY/NOTE[note]/ENTRY/x": "A"},
            ["scan_1"],
            {"/ENTRY[scan_1]/NOTE[note]/ENTRY/x": "A"},
            id="only-first-entry-replaced",
        ),
        pytest.param({}, ["scan_1"], {}, id="empty"),
    ],
)
def test_for_each_entry(values, entry_names, expected):
    """
    Each key that starts with "/ENTRY/" is written once for every entry.
    All other keys stay as they are.
    """
    assert for_each_entry(values, entry_names) == expected


@pytest.mark.parametrize(
    "config, expected",
    [
        pytest.param(
            {"/ENTRY/title": "@attrs:title"},
            {},
            id="nxdl-links-are-removed",
        ),
        pytest.param(
            {
                "/ENTRY/title": "@attrs:title",
                "/ENTRY/DATA[data]/energy": "@link:/entry/energy",
            },
            {
                "/ENTRY[scan_1]/DATA[data]/energy": {"link": "/scan_1/energy"},
                "/ENTRY[scan_2]/DATA[data]/energy": {"link": "/scan_2/energy"},
            },
            id="link-from-the-config-file-is-kept",
        ),
    ],
)
def test_nxdl_links(tmp_path, config, expected):
    """
    The links from the application definition are removed. A link from the
    config file is written for every entry.
    """
    template = read_scans(
        tmp_path, ScanReader, ["scan_1", "scan_2"], config, template=nxxas_template()
    )

    links = {key: value for key, value in template.items() if isinstance(value, dict)}
    assert links == expected


class FixedValuesReader(ScanReader):
    """A test reader that gives values in setup_template and in post_process."""

    def setup_template(self):
        """Give one value for all entries and one value for scan_1 only."""
        return {
            "/ENTRY/INSTRUMENT[instrument]/name": "Spectrometer",
            "/ENTRY[scan_1]/experiment_type": "first scan",
        }

    def post_process(self):
        """Give one more value for all entries."""
        return {"/ENTRY/notes": "checked"}


# The values that FixedValuesReader gives for the entries scan_1 and scan_2.
TWO_ENTRIES = {
    "/ENTRY[scan_1]/INSTRUMENT[instrument]/name": "Spectrometer",
    "/ENTRY[scan_2]/INSTRUMENT[instrument]/name": "Spectrometer",
    "/ENTRY[scan_1]/experiment_type": "first scan",
    "/ENTRY[scan_1]/notes": "checked",
    "/ENTRY[scan_2]/notes": "checked",
}


class LateEntriesReader(FixedValuesReader):
    """A test reader that knows its entry names only after post_process, like igor."""

    def get_entry_names(self):
        """Before post_process, give only the default name "entry"."""
        return getattr(self, "late_names", ["entry"])

    def post_process(self):
        """Take the entry names from the files that were read."""
        self.late_names = list(self.parsed)
        return super().post_process()


@pytest.mark.parametrize(
    "reader_class, names, expected",
    [
        pytest.param(
            FixedValuesReader,
            ["scan_1"],
            {
                "/ENTRY[scan_1]/INSTRUMENT[instrument]/name": "Spectrometer",
                "/ENTRY[scan_1]/experiment_type": "first scan",
                "/ENTRY[scan_1]/notes": "checked",
            },
            id="one-entry",
        ),
        pytest.param(
            FixedValuesReader,
            ["scan_1", "scan_2"],
            TWO_ENTRIES,
            id="two-entries",
        ),
        pytest.param(
            LateEntriesReader,
            ["scan_1", "scan_2"],
            TWO_ENTRIES,
            id="entries-known-after-post-process",
        ),
    ],
)
def test_entry_keys_from_setup_template_and_post_process(
    tmp_path, reader_class, names, expected
):
    """
    A key that starts with "/ENTRY/" is written once for every entry. A key
    with an entry name, e.g. "/ENTRY[scan_1]/...", is kept as it is.
    """
    template = read_scans(tmp_path, reader_class, names, {})

    # Skip the group that says how the file was made. Other tests check it.
    values = {
        key: value
        for key, value in template.items()
        if value is not None
        and key.startswith("/ENTRY[")
        and "PROCESS[conversion]" not in key
    }
    assert values == expected


@pytest.mark.parametrize(
    "eln_text, expected",
    [
        pytest.param(
            "ENTRY[scan_22]:\n  title: Second",
            [
                "The ELN file has values for the entry scan_22, but there is no "
                "such entry. The entries are: scan_1, scan_2."
            ],
            id="mistyped-entry-name",
        ),
        pytest.param("ENTRY[scan_2]:\n  title: Second", [], id="correct-entry-name"),
        pytest.param("title: For all entries", [], id="values-for-all-entries"),
    ],
)
def test_eln_section_for_an_unknown_entry(tmp_path, pynx_caplog, eln_text, expected):
    """
    An ELN section for an entry that does not exist gives one warning. A
    correct entry name, or values for all entries, give no warning.
    """
    read_scans(
        tmp_path,
        ScanReader,
        ["scan_1", "scan_2"],
        {"/ENTRY/title": "@eln"},
        eln_text=eln_text,
    )

    # Keep only the warnings about the ELN file.
    warnings = [
        record.getMessage()
        for record in pynx_caplog.records
        if record.levelno == logging.WARNING and "ELN file" in record.getMessage()
    ]
    assert len(warnings) == len(expected)
    for warning, text in zip(warnings, expected):
        assert text in warning
