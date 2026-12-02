# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for how the MultiFormatReader finds @attrs, @data and dimension values.

The file parsers store what they read in ``self.parsed``, one ``ParsedData``
per entry. While the template is filled, the reader looks up the values in
the ``ParsedData`` of the entry that is being filled.
"""

import json

import numpy as np
import pytest
import xarray as xr

from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.template import Template


class LookupReader(MultiFormatReader):
    """A small reader for the tests, without its own lookup methods."""

    supported_nxdls = ["*"]


def two_entries():
    """What file parsers could have read: two entries with different values."""
    return {
        "entry_1": ParsedData(
            metadata={
                "title": "Run 1",
                "instrument/analyser/energy/@units": "eV",
                "notes": "",
                "lens/A/voltage": 10,
                "instrument/lens/B/voltage": 20,
            },
            data={
                "intensity": np.array([1, 2, 3]),
                "energy.values": np.array([0.1, 0.2, 0.3]),
                "angle.values": np.array([5, 10]),
                "spectrum": xr.DataArray(np.array([4, 5]), dims=["energy"]),
            },
        ),
        "entry_2": ParsedData(metadata={"title": "Run 2"}),
    }


@pytest.mark.parametrize(
    "lookup, entry, path, expected",
    [
        pytest.param("get_attr", "entry_1", "title", "Run 1", id="attrs-exact-key"),
        pytest.param("get_attr", "entry_2", "title", "Run 2", id="attrs-other-entry"),
        pytest.param(
            "get_attr", "entry_1", "energy/@units", "eV", id="attrs-end-of-key"
        ),
        pytest.param("get_attr", "entry_1", "notes", None, id="attrs-empty-value"),
        pytest.param("get_attr", "entry_1", "comment", None, id="attrs-missing"),
        pytest.param("get_attr", "entry_3", "title", None, id="attrs-unknown-entry"),
        pytest.param("get_data", "entry_1", "intensity", [1, 2, 3], id="data"),
        pytest.param(
            "get_data", "entry_1", "spectrum", [4, 5], id="data-xarray-as-numpy"
        ),
        pytest.param("get_data", "entry_2", "intensity", None, id="data-missing"),
        pytest.param(
            "get_data_dims",
            "entry_1",
            "@data:*.values",
            ["energy", "angle"],
            id="star-from-data-keys",
        ),
        pytest.param(
            "get_data_dims",
            "entry_1",
            "@attrs:lens/*/voltage",
            ["A", "B"],
            id="star-from-metadata-keys",
        ),
        pytest.param(
            "get_data_dims", "entry_2", "@data:*.values", [], id="star-nothing-fits"
        ),
        pytest.param(
            "get_data_dims",
            "entry_1",
            "['@data:*.values', 'none']",
            ["energy", "angle"],
            id="star-in-a-list-of-options",
        ),
        pytest.param(
            "get_data_dims",
            "entry_1",
            "!@data:*.values",
            ["energy", "angle"],
            id="star-in-a-required-value",
        ),
    ],
)
def test_lookups_use_the_entry_being_filled(lookup, entry, path, expected):
    """
    @attrs, @data and the names for "*" come from the entry being filled.

    Example: while "entry_2" is filled, "@attrs:title" gives "Run 2", not
    the title of "entry_1". For "@data:*.values", the names are the parts of
    the data keys that fit "*", e.g. "energy" for "energy.values".
    """
    reader = LookupReader()
    reader.parsed = two_entries()
    reader.callbacks.entry_name = entry

    result = getattr(reader, lookup)(f"/ENTRY[{entry}]/some/key", path)

    # Compare arrays as lists, so one assert works for all cases.
    if isinstance(result, np.ndarray):
        result = result.tolist()
    assert result == expected


@pytest.mark.parametrize(
    "parsed, expected",
    [
        pytest.param({}, ["entry"], id="no-file-parser-read-anything"),
        pytest.param(two_entries(), ["entry_1", "entry_2"], id="parsed-entries"),
    ],
)
def test_entry_names_come_from_the_parsed_entries(parsed, expected):
    """The reader writes one NeXus entry for each entry the file parsers read."""
    reader = LookupReader()
    reader.parsed = parsed

    assert reader.get_entry_names() == expected


class RunParser(FileParser):
    """
    A fake parser for small test files with three lines.

    Example file: "RUN", then "entry_1", then "First run". The first line
    must be "RUN". The second line is the entry name, the third the title.
    """

    supported_file_extensions = (".txt",)

    @classmethod
    def matches_file(cls, probe):
        """Say yes if the first line is "RUN"."""
        return probe.head.split(b"\n")[0] == b"RUN"

    def _parse(self, probe, **options):
        """Give one entry with a title, an intensity array and an energy axis."""
        _, entry_name, title = probe.head.decode().splitlines()[:3]
        return {
            entry_name: ParsedData(
                metadata={"title": title},
                data={"intensity": np.array([1, 2]), "energy.values": np.array([5, 6])},
            )
        }


def test_a_reader_with_file_parsers_needs_no_lookup_methods(tmp_path):
    """A reader with file parsers fills the template without its own get_attr.

    Two files give two entries, and each entry gets its own title. The "*" in
    "AXISNAME[*]" becomes "energy", because the data key "energy.values" fits.
    """

    class RunReader(LookupReader):
        file_parsers = [RunParser]

    (tmp_path / "a.txt").write_text("RUN\nentry_1\nFirst run\n")
    (tmp_path / "b.txt").write_text("RUN\nentry_2\nSecond run\n")
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "/ENTRY/title": "@attrs:title",
                "/ENTRY/DATA[data]/y": "@data:intensity",
                "/ENTRY/DATA[data]/AXISNAME[*]": "@data:*.values",
            }
        )
    )

    template = RunReader().read(
        template=Template(),
        file_paths=(str(tmp_path / "a.txt"), str(tmp_path / "b.txt")),
        config_file=str(config),
    )

    assert template["/ENTRY[entry_1]/title"] == "First run"
    assert template["/ENTRY[entry_2]/title"] == "Second run"
    assert template["/ENTRY[entry_1]/DATA[data]/y"].tolist() == [1, 2]
    assert template["/ENTRY[entry_1]/DATA[data]/AXISNAME[energy]"].tolist() == [5, 6]
