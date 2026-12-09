# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0
#
"""
Tests for the last steps of the MultiFormatReader.

After the template is filled from the config file, ``read`` calls
``finalize``. By default, it sets ``/@default``, the entry that viewers
open first. A reader can override ``finalize`` and ``default_entry``.
"""

import json

import pytest

from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
from pynxtools.dataconverter.template import Template


class TwoEntryReader(MultiFormatReader):
    """A small reader that writes the entries entry_1 and entry_2."""

    supported_nxdls = ["*"]

    def get_entry_names(self):
        """Write two entries."""
        return ["entry_1", "entry_2"]


class DictKeysReader(TwoEntryReader):
    """A reader that gives its entry names as dict keys, like igor does."""

    def get_entry_names(self):
        """Write two entries, named by the keys of a dict."""
        return {"entry_1": None, "entry_2": None}.keys()


class LastEntryReader(TwoEntryReader):
    """A reader that chooses the last entry for /@default."""

    def default_entry(self, entry_names):
        """Choose the last entry."""
        return entry_names[-1]


class FinalizeReader(TwoEntryReader):
    """A reader that adds its own last step and keeps the default one."""

    def finalize(self, template):
        """Add a note to entry_1, then do the default steps."""
        template["/ENTRY[entry_1]/note"] = "added in finalize"
        super().finalize(template)


class NestedDefaultsReader(TwoEntryReader):
    """A reader that sets defaults inside entry_1, like xps does for fits."""

    def finalize(self, template):
        """Set the defaults inside entry_1, then do the default steps."""
        template["/ENTRY[entry_1]/@default"] = "instrument"
        template["/ENTRY[entry_1]/INSTRUMENT[instrument]/@default"] = "detector"
        super().finalize(template)


def read_with_config(tmp_path, reader_class, config, **kwargs):
    """Write the config into a file, read with it and return the template."""
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(config))
    return reader_class().read(
        template=Template(), config_file=str(config_file), **kwargs
    )


@pytest.mark.parametrize(
    "reader_class, config, expected",
    [
        pytest.param(
            TwoEntryReader, {"/ENTRY/title": "A title"}, "entry_1", id="first-entry"
        ),
        pytest.param(
            TwoEntryReader,
            {"/@default": "entry_2", "/ENTRY/title": "A title"},
            "entry_2",
            id="config-file-sets-it",
        ),
        pytest.param(
            LastEntryReader,
            {"/ENTRY/title": "A title"},
            "entry_2",
            id="reader-chooses-another-entry",
        ),
        pytest.param(
            DictKeysReader,
            {"/ENTRY/title": "A title"},
            "entry_1",
            id="entry-names-as-dict-keys",
        ),
        pytest.param(
            TwoEntryReader,
            {"/ENTRY/title": "@attrs:title"},
            None,
            id="entry-without-values",
        ),
    ],
)
def test_default_entry(tmp_path, reader_class, config, expected):
    """
    /@default names the first entry, unless the config file or the reader
    chooses another one. An entry without any value is not chosen.
    """
    template = read_with_config(tmp_path, reader_class, config)

    assert template.get("/@default") == expected


def test_a_reader_can_add_its_own_last_steps(tmp_path):
    """A reader overrides finalize and calls super() to keep /@default."""
    template = read_with_config(tmp_path, FinalizeReader, {"/ENTRY/title": "A title"})

    assert template["/ENTRY[entry_1]/note"] == "added in finalize"
    assert template["/@default"] == "entry_1"


@pytest.mark.parametrize(
    "reader_class, config, expected",
    [
        pytest.param(
            TwoEntryReader,
            {"/ENTRY/title": "A title", "/ENTRY/@default": "data"},
            {
                "/@default": "entry_1",
                "/ENTRY[entry_1]/@default": "data",
                "/ENTRY[entry_2]/@default": "data",
            },
            id="config-file-sets-defaults-inside-entries",
        ),
        pytest.param(
            NestedDefaultsReader,
            {"/ENTRY/title": "A title"},
            {
                "/@default": "entry_1",
                "/ENTRY[entry_1]/@default": "instrument",
                "/ENTRY[entry_1]/INSTRUMENT[instrument]/@default": "detector",
            },
            id="reader-sets-defaults-inside-an-entry",
        ),
    ],
)
def test_nested_defaults(tmp_path, reader_class, config, expected):
    """
    Defaults inside the entries stay as they are, and /@default
    still names the first entry.
    """
    template = read_with_config(tmp_path, reader_class, config)

    for key, value in expected.items():
        assert template[key] == value
