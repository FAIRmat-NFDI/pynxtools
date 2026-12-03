# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0
#
"""
Tests for how the MultiFormatReader reads ELN files.

An ELN file is a yaml file where the user writes extra information,
e.g. the sample name. The config file uses "@eln" to take a value from it.
"""

import json

import pytest

from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
from pynxtools.dataconverter.template import Template


class ElnReader(MultiFormatReader):
    """A small reader for the tests: .yaml files are ELN files, .json files are configs."""

    supported_nxdls = ["*"]

    def __init__(self):
        super().__init__()
        self.extensions = {
            ".yaml": self.handle_eln_file,
            ".json": self.set_config_file,
        }


# The sample is Si in every entry, except in entry_2, where it is Ge.
SI_AND_GE = "sample:\n  name: Si\nENTRY[entry_2]:\n  sample:\n    name: Ge"


def write_eln(tmp_path, name, text):
    """Write the text into a file in tmp_path and return the file path."""
    path = tmp_path / name
    path.write_text(text)
    return str(path)


@pytest.mark.parametrize(
    "eln_text, key, path, expected",
    [
        pytest.param(
            "title: A", "/ENTRY[entry_1]/title", "", "A", id="value-for-all-entries"
        ),
        pytest.param(
            "title: A\nENTRY[entry_1]:\n  title: B",
            "/ENTRY[entry_1]/title",
            "",
            "B",
            id="value-for-one-entry-comes-first",
        ),
        pytest.param(
            "title: A\nENTRY[entry_1]/title: B",
            "/ENTRY[entry_1]/title",
            "",
            "B",
            id="flat-key-for-one-entry",
        ),
        pytest.param(
            SI_AND_GE,
            "/ENTRY[entry]/sample/name",
            "",
            "Si",
            id="entry-without-own-value",
        ),
        pytest.param(
            SI_AND_GE, "/ENTRY/sample/name", "", "Si", id="key-for-all-entries"
        ),
        pytest.param(
            SI_AND_GE,
            "/ENTRY[entry_2]/sample/name",
            "",
            "Ge",
            id="entry-with-its-own-value",
        ),
        pytest.param(
            "ENTRY[entry_2]:\n  title: B",
            "/ENTRY[entry_1]/title",
            "",
            None,
            id="value-for-another-entry-is-not-used",
        ),
        pytest.param(
            "sample:\n  name: Si",
            "/ENTRY[entry_1]/SAMPLE[sample]/name",
            "/ENTRY/sample/name",
            "Si",
            id="path-is-used",
        ),
        pytest.param(
            "sample:\n  name: Si",
            "/ENTRY[entry_1]/SAMPLE[sample]/name",
            "/ENTRY[entry]/sample/name",
            "Si",
            id="path-with-entry-name",
        ),
        pytest.param("title: A", "/ENTRY[entry_1]/notes", "", None, id="no-value"),
    ],
)
def test_eln_value_is_found_for_an_entry(tmp_path, eln_text, key, path, expected):
    """@eln looks for the value of this entry first, then for the value of all entries.

    Example: for "/ENTRY[entry_1]/title" it tries "/ENTRY[entry_1]/title" first,
    then "/ENTRY/title". A value for another entry, e.g. "/ENTRY[entry_2]/title",
    is never used.
    """
    reader = ElnReader()
    reader.handle_eln_file(write_eln(tmp_path, "eln.yaml", eln_text))

    assert reader.get_eln_data(key, path) == expected


@pytest.mark.parametrize(
    "eln_text, key, expected",
    [
        pytest.param(
            "start_time: 2024-05-01T10:00:00+00:00",
            "/ENTRY/start_time",
            "2024-05-01T10:00:00+00:00",
            id="date-and-time-become-text",
        ),
        pytest.param(
            "date: 2024-05-01", "/ENTRY/date", "2024-05-01", id="date-becomes-text"
        ),
        pytest.param(
            "temperature:\n  value: 300\n  unit: K",
            "/ENTRY/temperature/@units",
            "K",
            id="unit-becomes-units-attribute",
        ),
        pytest.param(
            "user:\n  name: Ada", "/ENTRY/USER[user]/name", "Ada", id="convert-dict"
        ),
        pytest.param(
            "column_names: [a, b]", "/ENTRY/column_names", None, id="ignored-key"
        ),
    ],
)
def test_eln_values_are_cleaned(tmp_path, eln_text, key, expected):
    """The values in the ELN file are cleaned before they are used.

    - A date becomes text, e.g. "2024-05-01".
    - "unit: K" becomes the attribute "@units".
    - CONVERT_DICT renames a key, e.g. "user" becomes "USER[user]".
    - Keys in ELN_IGNORE_KEYS are skipped, e.g. options for a file parser.
    """

    class CleaningReader(ElnReader):
        CONVERT_DICT = {"user": "USER[user]"}
        ELN_IGNORE_KEYS = ["column_names"]

    reader = CleaningReader()
    reader.handle_eln_file(write_eln(tmp_path, "eln.yaml", eln_text))

    assert reader.eln_data.get(key) == expected


@pytest.mark.parametrize(
    "first, second, expected",
    [
        pytest.param(
            "title: A",
            "notes: B",
            {"/ENTRY/title": "A", "/ENTRY/notes": "B"},
            id="different-keys-are-merged",
        ),
        pytest.param(
            "title: A", "title: A", {"/ENTRY/title": "A"}, id="same-value-twice"
        ),
        pytest.param("title: A", "title: B", None, id="different-values-raise"),
    ],
)
def test_several_eln_files(tmp_path, first, second, expected):
    """Several ELN files are merged into one.

    The same value in two files is fine. Two different values for the same
    key raise an error that names both files, because we cannot know which
    value is right.
    """
    reader = ElnReader()
    first_path = write_eln(tmp_path, "first.yaml", first)
    second_path = write_eln(tmp_path, "second.yaml", second)
    reader.handle_eln_file(first_path)

    # expected is None when the two files do not fit together.
    if expected is None:
        with pytest.raises(ValueError, match="first.yaml and .*second.yaml"):
            reader.handle_eln_file(second_path)
        return

    reader.handle_eln_file(second_path)
    assert reader.eln_data == expected
    assert list(reader.eln_raw) == [first_path, second_path]


def test_post_process_can_change_the_eln_data(tmp_path):
    """A plugin can change the ELN data in post_process.

    post_process runs once, after all ELN files are read, so it sees the
    values of all files. The changed ELN data is used to fill the template.
    """
    # Remember the ELN data that post_process saw.
    calls = []

    class PostProcessReader(ElnReader):
        def post_process(self):
            calls.append(dict(self.eln_data))
            # Add a value that is not in any ELN file.
            self.eln_data["/ENTRY/notes"] = "added by the plugin"
            return {}

    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"/ENTRY/title": "@eln", "/ENTRY/notes": "@eln:/ENTRY/notes"})
    )
    paths = (
        write_eln(tmp_path, "a.yaml", "title: A"),
        write_eln(tmp_path, "b.yaml", "user: Ada"),
        str(config),
    )

    template = PostProcessReader().read(template=Template(), file_paths=paths)

    assert calls == [{"/ENTRY/title": "A", "/ENTRY/user": "Ada"}]
    assert template["/ENTRY[entry]/title"] == "A"
    assert template["/ENTRY[entry]/notes"] == "added by the plugin"


def test_a_second_read_starts_without_eln_data(tmp_path):
    """Using the same reader twice does not mix the ELN files.

    Without a fresh start, the title "A" from the first run and "B" from the
    second run would clash and raise an error.
    """
    reader = ElnReader()
    reader.read(
        template=Template(), file_paths=(write_eln(tmp_path, "a.yaml", "title: A"),)
    )
    reader.read(
        template=Template(), file_paths=(write_eln(tmp_path, "b.yaml", "title: B"),)
    )

    assert reader.eln_data == {"/ENTRY/title": "B"}


# A real NeXus key: an NXbeam group (BEAM) in NXinstrument, and its field.
BEAM_WAVELENGTH = (
    "/ENTRY[entry_1]/INSTRUMENT[instrument]/BEAM[beam_incident]/incident_wavelength"
)


@pytest.mark.parametrize(
    "eln_text, key, path, expected",
    [
        pytest.param(
            "instrument:\n  beam_incident:\n    incident_wavelength: 532",
            BEAM_WAVELENGTH,
            "",
            532,
            id="same-instance-names",
        ),
        pytest.param(
            "instrument:\n  name: A\nENTRY[entry_1]:\n  instrument:\n    name: B",
            "/ENTRY[entry_1]/INSTRUMENT[instrument]/name",
            "",
            "B",
            id="value-for-this-entry-comes-first",
        ),
        pytest.param(
            SI_AND_GE,
            "/ENTRY[entry]/SAMPLE[sample]/name",
            "",
            "Si",
            id="entry-without-own-value",
        ),
        pytest.param(
            SI_AND_GE,
            "/ENTRY/SAMPLE[sample]/name",
            "",
            "Si",
            id="key-for-all-entries",
        ),
        pytest.param(
            SI_AND_GE,
            "/ENTRY[entry_2]/SAMPLE[sample]/name",
            "",
            "Ge",
            id="entry-with-its-own-value",
        ),
        pytest.param(
            "INSTRUMENT[instrument]:\n  beam_incident:\n    incident_wavelength: 532",
            BEAM_WAVELENGTH,
            "",
            532,
            id="concept-name-in-the-eln-file",
        ),
        pytest.param(
            "instrument:\n  beam_incident:\n    incident_wavelength:\n"
            "      value: 532\n      unit: nm",
            f"{BEAM_WAVELENGTH}/@units",
            "",
            "nm",
            id="units-attribute",
        ),
        pytest.param(
            "instrument:\n  beam_scattered:\n    incident_wavelength: 532",
            BEAM_WAVELENGTH,
            "",
            None,
            id="other-instance-name",
        ),
        pytest.param(
            "instrument:\n  beam_incident:\n    incident_wavelength: 532",
            BEAM_WAVELENGTH,
            "/ENTRY/INSTRUMENT[instrument]/beam_incident/incident_wavelength",
            None,
            id="path-is-not-guessed",
        ),
    ],
)
def test_bare_eln_finds_value_by_instance_names(
    tmp_path, eln_text, key, path, expected
):
    """A bare @eln also finds a value when the ELN file uses only instance names.

    Example: the ELN file has
    "instrument: {beam_incident: {incident_wavelength: 532}}". The config key
    "/ENTRY[entry_1]/INSTRUMENT[instrument]/BEAM[beam_incident]/incident_wavelength"
    has the same instance names (instrument, beam_incident, incident_wavelength),
    so it finds 532. A path from "@eln:path" is used as it is, without guessing.
    """
    reader = ElnReader()
    reader.handle_eln_file(write_eln(tmp_path, "eln.yaml", eln_text))

    assert reader.get_eln_data(key, path) == expected


def test_two_eln_values_with_the_same_instance_names_raise(tmp_path):
    """Two ELN keys with the same instance names raise an error, because both fit."""
    eln_text = (
        "instrument:\n  beam_incident:\n    incident_wavelength: 1\n"
        "INSTRUMENT[instrument]:\n  beam_incident:\n    incident_wavelength: 2"
    )
    reader = ElnReader()
    reader.handle_eln_file(write_eln(tmp_path, "eln.yaml", eln_text))

    with pytest.raises(ValueError, match="More than one ELN value fits"):
        reader.get_eln_data(BEAM_WAVELENGTH, "")
