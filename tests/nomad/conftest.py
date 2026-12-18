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

import pytest

if TYPE_CHECKING:
    from nomad.datamodel import EntryArchive


def _parse_v2(path: str | Path) -> tuple[EntryArchive, dict[str, EntryArchive]]:
    """Parse *path* with NexusParserV2 as NOMAD processing does.

    Return the archive of the file, and the archive of each NXentry by name.
    """
    from nomad.datamodel import EntryArchive
    from nomad.utils import get_logger

    from pynxtools.nexus.handler import NexusFileHandler
    from pynxtools.nomad.parsers.parser_v2 import NexusParserV2, _PrescanVisitor

    prescan = _PrescanVisitor()
    NexusFileHandler(path).prescan(prescan)
    archive = EntryArchive()
    child_archives = {
        name: EntryArchive() for name in sorted(prescan.entry_definitions)
    }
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
