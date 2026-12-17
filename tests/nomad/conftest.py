# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Shared fixtures for the NOMAD parser tests."""

from pathlib import Path

import h5py
import pytest

ARPES_FILE = (
    Path(__file__).parents[2] / "src" / "pynxtools" / "data" / "201805_WSe2_arpes.nxs"
)

#: Entry name -> (title, definition) of the entries in ``multi_entry_nxs``.
MULTI_ENTRIES = {
    "entry_a": ("title A", "NXarpes"),
    "entry_b": ("title B", "NXarpes"),
    "entry_c": ("title C", "NXdoesnotexist"),
}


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
