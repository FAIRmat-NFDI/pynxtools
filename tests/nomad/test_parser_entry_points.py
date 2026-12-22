# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for the legacy_parser option of the NeXus parser entry point."""

from pathlib import Path

import pytest

try:
    from nomad.config import _merge
    from pydantic import ValidationError
except ImportError:
    pytest.skip("nomad not installed", allow_module_level=True)

from pynxtools.nomad.parsers import NexusParserEntryPoint, nexus_parser
from pynxtools.nomad.parsers.parser import NexusParser
from pynxtools.nomad.parsers.parser_v2 import NexusParserV2

DATA_DIR = Path(__file__).parents[2] / "src" / "pynxtools" / "data"


def _with_options(options: dict) -> NexusParserEntryPoint:
    """Build the entry point as the NOMAD config loader does."""
    return NexusParserEntryPoint.parse_obj(
        _merge(nexus_parser.dict(exclude_unset=True), options)
    )


def test_default_is_legacy_parser():
    assert nexus_parser.legacy_parser is True
    assert type(nexus_parser.load()) is NexusParser


def test_option_selects_annotation_based_parser():
    entry_point = _with_options({"legacy_parser": False})
    assert entry_point.legacy_parser is False
    assert type(entry_point.load()) is NexusParserV2


def test_invalid_option_value_is_rejected():
    with pytest.raises(ValidationError):
        _with_options({"legacy_parser": "maybe"})


@pytest.mark.parametrize("legacy", [True, False])
def test_both_parsers_match_nxs_files_only(legacy):
    parser = _with_options({"legacy_parser": legacy}).load()
    path = DATA_DIR / "201805_WSe2_arpes.nxs"
    buffer = path.read_bytes()[:1024]
    assert parser.is_mainfile(str(path), "application/x-hdf5", buffer, "")
    assert not parser.is_mainfile(str(DATA_DIR / "other.txt"), "text/plain", b"", "")
