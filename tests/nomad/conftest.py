# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Shared fixtures for the NOMAD parser tests.

NOMAD is imported inside the functions, because the tests also run without it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import h5py
import pytest

if TYPE_CHECKING:
    from nomad.datamodel import EntryArchive

ARPES_FILE = (
    Path(__file__).parents[2] / "src" / "pynxtools" / "data" / "201805_WSe2_arpes.nxs"
)

#: Entry name -> (title, definition) of the entries in ``multi_entry_nxs``.
MULTI_ENTRIES = {
    "entry_a": ("title A", "NXarpes"),
    "entry_b": ("title B", "NXarpes"),
    "entry_c": ("title C", "NXdoesnotexist"),
}


def _parse_v2(path: str | Path) -> tuple[EntryArchive, dict[str, EntryArchive]]:
    """Parse *path* with NexusParserV2 as NOMAD processing does.

    Return the archive of the file, and the archive of each NXentry by name.
    """
    from nomad.datamodel import EntryArchive
    from nomad.utils import get_logger

    from pynxtools.nomad.parsers.parser_v2 import NexusParserV2, _scan_entries

    with h5py.File(path, "r") as h5file:
        entry_names = sorted(_scan_entries(h5file))
    archive = EntryArchive()
    child_archives = {name: EntryArchive() for name in entry_names}
    NexusParserV2().parse(str(path), archive, get_logger(__name__), child_archives)
    return archive, child_archives


@pytest.fixture(scope="session")
def parse_v2():
    """Return a function that parses a file into (file archive, NXentry archives)."""
    return _parse_v2


@pytest.fixture(scope="session")
def parse_v2_entry():
    """Return a function that parses a file and returns its first NXentry archive."""

    def _parse_first_entry(path: str | Path) -> EntryArchive:
        _archive, child_archives = _parse_v2(path)
        return next(iter(child_archives.values()))

    return _parse_first_entry


@pytest.fixture
def multi_entries() -> dict[str, tuple[str, str]]:
    """Return entry name -> (title, definition) for ``multi_entry_nxs``."""
    return dict(MULTI_ENTRIES)


@pytest.fixture
def multi_entry_nxs(tmp_path: Path) -> Path:
    """Return a NeXus file with several NXentry groups built from the ARPES example.

    ``entry_c`` names an application definition that does not exist, and
    ``entry_b/sample_link`` is a soft link into ``entry_a``.
    """
    path = tmp_path / "multi_entry.nxs"
    with h5py.File(ARPES_FILE, "r") as src, h5py.File(path, "w") as dst:
        for key, value in src.attrs.items():
            dst.attrs[key] = value
        dst.attrs["file_name"] = "multi_entry.nxs"
        for name, (title, definition) in MULTI_ENTRIES.items():
            src.copy("entry", dst, name=name)
            del dst[f"{name}/title"], dst[f"{name}/definition"]
            dst[f"{name}/title"] = title
            dst[f"{name}/definition"] = definition
        dst["entry_b/sample_link"] = h5py.SoftLink("/entry_a/sample")
    return path
