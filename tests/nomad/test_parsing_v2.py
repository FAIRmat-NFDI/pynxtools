# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""
Acceptance gate tests for NexusParserV2

A NeXus file gets one archive for the file (Root) and one for each NXentry
(Entry, or a technique such as Arpes).
"""

import json
import logging
import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import h5py
import pytest
import structlog

try:
    from nomad.datamodel import EntryArchive
    from nomad.datamodel.data import EntryData
    from nomad.datamodel.metainfo.basesections.v2 import Activity
    from nomad.units import ureg
    from nomad.utils import generate_entry_id, get_logger
except ImportError:
    pytest.skip("nomad not installed", allow_module_level=True)

from pynxtools.nomad.metainfo.base_classes.entry import Entry
from pynxtools.nomad.metainfo.base_classes.object import Object
from pynxtools.nomad.metainfo.base_classes.root import Root
from pynxtools.nomad.parsers import nexus_parser_v2

DATA_DIR = Path(__file__).parents[2] / "src" / "pynxtools" / "data"
TEST_DATA_DIR = Path(__file__).parents[1] / "data" / "nomad"
ARPES_FILE = str(DATA_DIR / "201805_WSe2_arpes.nxs")
ELLIPS_FILE = str(TEST_DATA_DIR / "SiO2onSi.ellips.nxs")
LAUETOF_FILE = str(TEST_DATA_DIR / "NXlauetof.hdf5")

# ---------------------------------------------------------------------------
# Fixtures and helper functions
# ---------------------------------------------------------------------------


@pytest.fixture
def arpes_file() -> str:
    """Return the path of the ARPES example file."""
    return ARPES_FILE


@pytest.fixture(scope="module")
def arpes_archive(parse_v2_entry):
    """Parse the ARPES example file and return the archive of its NXentry."""
    return parse_v2_entry(ARPES_FILE)


def extend_nexus_file(key_to_data: Mapping[str, Any], filename: Path):
    """Add fields, attributes, and/or empty groups to an existing NeXus file.

    A key with ``data in (None, "")`` creates the full group path (including its
    last segment) without writing a field. Otherwise the last path segment is the
    field to write, or — if it starts with ``@`` — the attribute to set on the
    last group.
    """
    with h5py.File(filename, "a") as f:
        for key, data in key_to_data.items():
            paths = key.split("/")[1:]
            group_only = data in (None, "")
            is_attr = not group_only and paths[-1].startswith("@")

            group_paths = paths if group_only else paths[:-1]
            leaf = None if group_only else paths[-1].lstrip("@")

            current = f["/"]
            for grp in group_paths:
                instance_name = grp
                nx_class = None
                if "[" in grp:
                    instance_name = grp[grp.index("[") + 1 : grp.index("]")]
                    nx_class = "NX" + grp[: grp.index("[")].lower()

                if instance_name not in current:
                    current = current.create_group(instance_name)
                    if nx_class:
                        current.attrs["NX_class"] = nx_class
                else:
                    current = current[instance_name]

            if leaf is None:
                continue

            if is_attr:
                current.attrs[leaf] = data
            else:
                current.create_dataset(leaf, data=data)


# ---------------------------------------------------------------------------
# ARPES golden output — archive.data is now the Entry directly
# ---------------------------------------------------------------------------
def test_arpes_example(arpes_archive):
    """Test contents of parsed arpes archive"""
    arpes_entry = arpes_archive.data

    assert arpes_entry is not None
    assert isinstance(arpes_entry, Entry)
    cls_name = type(arpes_entry).__name__
    assert cls_name in ("Arpes", "Entry"), f"Unexpected entry class: {cls_name}"
    assert arpes_entry.__dict__.get("nx_name") == "entry"
    assert getattr(arpes_entry, "definition", None) == "NXarpes"

    assert getattr(arpes_entry, "start_time", None) is not None

    # Instrument
    assert hasattr(arpes_entry, "instruments")
    assert len(arpes_entry.instruments) >= 1
    instrument = arpes_entry.instruments[0]
    assert instrument.nx_name == "instrument"

    # Source
    assert hasattr(instrument, "sources")
    assert len(instrument.sources) >= 1
    source = instrument.sources[0]
    assert source.nx_name == "source"
    # good ENUM - x-ray
    assert source.probe == "x-ray"
    # wrong inherited ENUM - Burst (accepted for open enum)
    assert source.mode == "Burst"
    # wrong inherited ENUM for extended field - 'Free Electron Laser' (accepted for open enum)
    assert source.type == "Free Electron Laser"

    # Unit check
    actual_slit_size = instrument.analyser.entrance_slit_size
    expected_slit_size = ureg.Quantity("750 micrometer")
    assert actual_slit_size.to(expected_slit_size.units).magnitude == pytest.approx(
        expected_slit_size.magnitude
    )

    # Data
    assert hasattr(arpes_entry, "data")
    assert len(arpes_entry.data) >= 1
    data = arpes_entry.data[0]
    assert data.__dict__.get("nx_name") == "data"
    assert data.nx_name == "data"

    assert len(data.AXISNAME) == 3
    assert data.delays is not None
    # angles/energies/delays are shape-ful, so they're HDF5References pointing
    # at their own dataset path rather than parsed values with units.
    assert data.angles.endswith("#/entry/data/angles")
    assert data.energies is not None
    assert data.energies.endswith("#/entry/data/energies")
    # manual name resolution
    assert data.AXISNAME["angles"] is not None
    # Field statistics are computed at parse time for NXdata numeric arrays; this
    # covers the variadic MQuantity-wrapped stats path.
    assert data.AXISNAME__max["angles__max"].value == pytest.approx(2.168025463513032)
    assert data.AXISNAME["angles"].value.endswith("#/entry/data/angles")
    assert data.AXISNAME["delays"].value.endswith("#/entry/data/delays")
    assert data.axes == ["angles", "energies", "delays"]


def test_arpes_m_nx_data_path(arpes_archive):
    """m_nx_data_path on archive.data must be a valid JSON dict."""
    arpes_entry = arpes_archive.data
    path_map_str = getattr(arpes_entry, "m_nx_data_path", None)
    assert path_map_str is not None, "m_nx_data_path not set on archive.data"
    path_map = json.loads(path_map_str)
    assert isinstance(path_map, dict)
    assert len(path_map) > 0


def test_arpes_serialization(arpes_archive):
    """Archive must serialize to dict without errors."""
    d = arpes_archive.m_to_dict(with_out_meta=True)
    assert isinstance(d, dict)


def test_arpes_metadata(arpes_archive):
    """Test metadata of the parsed ARPES archive."""
    # entry_type is the Python class name (Arpes if app loaded, Entry as fallback)."""
    metadata = arpes_archive.metadata
    entry_type = metadata.entry_type or ""
    assert entry_type in ("Arpes", "Entry"), f"Unexpected entry_type: {entry_type}"
    # entry_name is "{file stem} - {HDF5 NXentry group name}", not just "entry"."""
    assert metadata.entry_name == "201805_WSe2_arpes - entry"


# ---------------------------------------------------------------------------
# Ellipsometry file (no serialization errors)
# NXlauetof (renamed groups)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("file_path", "reason"),
    [
        pytest.param(ELLIPS_FILE, "ellips file not found", id="ellips"),
        pytest.param(LAUETOF_FILE, "lauetof file not found", id="lauetof"),
    ],
)
def test_parse_valid_files(file_path, reason, parse_v2_entry):
    pytest.skip(reason) if not Path(file_path).exists() else None

    archive = parse_v2_entry(file_path)

    assert archive.data is not None

    if file_path == ELLIPS_FILE:
        archive.m_to_dict(with_out_meta=True)

    elif file_path == LAUETOF_FILE:
        # Check some specific fields to ensure correct parsing of renamed groups
        # and links
        lauetof_obj = archive.data
        # time_of_flight is shape-ful, so it's an HDF5Reference pointing at the
        # renamed group's own (linked) path, not a parsed value.
        file_part, _, path_part = lauetof_obj.name_group.time_of_flight.partition("#")
        assert path_part == "/entry/name/time_of_flight"
        assert file_part.endswith("NXlauetof.hdf5")
        assert lauetof_obj.samples.name == "SAMPLE-CHAR-DATA"


@pytest.mark.parametrize(
    "data_to_add, results",
    [
        # Simple valid single formula
        pytest.param(
            {"/ENTRY[entry]/SAMPLE[sample]/chemical_formula": "BrBaHCoCIH"},
            {
                "data.samples[0].chemical_formula": "BrBaHCoCIH",
                "results.material.chemical_formula_anonymous": "A2BCDEF",
                "results.material.chemical_formula_descriptive": "BrBaHCoCIH",
                "results.material.chemical_formula_hill": "CH2BaBrCoI",
                "results.material.chemical_formula_iupac": "BaCoCH2IBr",
                "results.material.chemical_formula_reduced": "BaBrCCoH2I",
                "results.material.elements": ["Ba", "Br", "C", "Co", "H", "I"],
            },
            id="single-valid-formula",
        ),
        # No chemical formula → should log warning and leave material empty
        pytest.param(
            {},  # no formula field
            {
                "results.material": None,
            },
            id="no-formula-warning",
        ),
        # Multiple chemical formulas → should merge elements
        pytest.param(
            {
                "/ENTRY[entry]/SAMPLE[sample]/chemical_formula": "NaCl",
                "/ENTRY[entry]/SAMPLE[sample]/atom_types": ["Na", "Cl", "O"],
                "/ENTRY[entry]/SAMPLE[sample]/SAMPLE_COMPONENT[component]/chemical_formula": "H2O",
            },
            {
                "data.samples[0].chemical_formula": "NaCl",
                "results.material.elements": ["Cl", "H", "Na", "O"],
            },
            id="multiple-formulas-merge-elements",
        ),
        # Invalid atom types ignored.
        # TODO: Reactivate when atom_types is part of NXsample.
        # Works for NXapm (which has ENTRY/SAMPLE/atom_types) though.
        # pytest.param(
        #     {
        #         "/ENTRY[entry]/SAMPLE[sample]/atom_types": ["Na", "NotAnElement", "Fe"],
        #     },
        #     {
        #         "results.material.elements": ["Na", "Fe"],
        #     },
        #     id="invalid-atom-types-ignored",
        # ),
        # Chemical formula from NXsubstance
        # TODO: Reactivate when NXsubstance is actively used (i.e., added to NXsample)
        # Works if you add NXsubstance inside NXsample
        # pytest.param(
        #     {
        #         "/ENTRY[entry]/SAMPLE[sample]/SUBSTANCE[substance]/molecular_formula_hill": "H2O",
        #     },
        #     {
        #         "results.material.chemical_formula_descriptive": "H2O",
        #         "results.material.elements": ["H", "O"],
        #     },
        #     id="nxsubstance-formula",
        # ),
    ],
)
def test_sample_normalizer(
    data_to_add: dict[str, Any],
    results: dict[str, Any],
    tmp_path,
    caplog,
    request,
    parse_v2_entry,
):
    """Test chemical formula normalization and UTF-8 decoding."""

    example_data = Path.cwd() / Path("src/pynxtools/data/201805_WSe2_arpes.nxs")

    nxs_file = tmp_path / f"{request.node.callspec.id}.nxs"
    shutil.copy(example_data, nxs_file)
    extend_nexus_file(data_to_add, nxs_file)

    # Set level of all structlog loggers to "INFO"
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO)
    )
    archive = parse_v2_entry(nxs_file)

    # Dynamically evaluate each expected path and compare
    failures = []

    for path_str, expected_value in results.items():
        actual_value = eval(f"archive.{path_str}")

        if actual_value != expected_value:
            failures.append(
                f"{path_str}: expected {expected_value!r}, got {actual_value!r}"
            )

    assert not failures, "Validation failures:\n" + "\n".join(failures)


# ---------------------------------------------------------------------------
# Extension and string decoding
# ---------------------------------------------------------------------------


def test_nexus_string_decode_to_utf8(tmp_path, parse_v2_entry):
    """Test that Nexus string fields are decoded to UTF-8 correctly."""
    modified_file = Path(tmp_path) / ("nexus_string_to_utf8_.nxs")
    shutil.copy(ARPES_FILE, modified_file)

    data_to_add = {
        "/ENTRY[entry]/USER[user]/name": ["Any name", "name González (HU)", "straße"]
    }
    extend_nexus_file(data_to_add, modified_file)
    obj = parse_v2_entry(modified_file).data
    assert obj.users[0].name == "['Any name', 'name González (HU)', 'straße']"


# ---------------------------------------------------------------------------
# Entry is a valid EntryData subclass
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cls", "expected_bases"),
    [
        # Entry defaults to Activity (not Measurement) — not every NXentry is a
        # real measurement (e.g. simulation-only em/apm entries); application
        # definitions opt into Measurement explicitly.
        pytest.param(Entry, (Object, Activity, EntryData), id="entry"),
        pytest.param(Root, (Object, Activity, EntryData), id="root"),
    ],
)
def test_base_classes(cls, expected_bases):
    """Ensure schema root sections inherit from the intended NOMAD base sections."""
    for base in expected_bases:
        assert issubclass(cls, base)


# ---------------------------------------------------------------------------
# Parity with v1 parser (structural)
# ---------------------------------------------------------------------------


# This is good to have now, but will be useless when the v2 parser is the default
# TODO: remove this one the original NexusParser goes away
def test_nexus_v2_parity_structural(parse_v2_entry):
    """V2 produces same definition field value as v1."""
    from nomad.datamodel import EntryArchive
    from nomad.utils import get_logger

    from pynxtools.nomad.parsers.parser import NexusParser

    v1 = EntryArchive()
    NexusParser().parse(ARPES_FILE, v1, get_logger(__name__))
    v2 = parse_v2_entry(ARPES_FILE)

    # v1: archive.data.ENTRY[0].definition__field
    # v2: archive.data.definition (Entry is directly archive.data)
    v1_entries = getattr(v1.data, "ENTRY", [])
    v1_def = getattr(v1_entries[0], "definition__field", None) if v1_entries else None
    v2_def = getattr(v2.data, "definition", None)

    assert v1_def == v2_def, f"Definition mismatch: v1={v1_def!r}, v2={v2_def!r}"


# ---------------------------------------------------------------------------
# Pre-scan detection
# ---------------------------------------------------------------------------


def test_nexus_v2_prescan_detects_definition():
    """Pre-scan must detect the NXarpes definition in the ARPES file."""
    from pynxtools.nexus.handler import NexusFileHandler
    from pynxtools.nomad.parsers.parser_v2 import _PrescanVisitor

    prescan = _PrescanVisitor()
    NexusFileHandler(ARPES_FILE).prescan(prescan)
    assert prescan.entry_definitions == {"entry": "NXarpes"}


# ---------------------------------------------------------------------------
<<<<<<< HEAD
# Entry for the file (Root)
=======
# Root (Activity) entry
>>>>>>> c8d2f80f (Root: Experiment -> Activity (sub_activities replaces Experiment nesting))
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def arpes_root_archive(parse_v2):
    """Parse the ARPES file and return the archive of the file."""
    archive, _child_archives = parse_v2(ARPES_FILE)
    return archive


def test_nexus_v2_root_archive_data_is_root(arpes_root_archive):
    """The archive of the file is a Root that lists all NXentries."""
    from pynxtools.nomad.metainfo.base_classes.root import Root

    assert isinstance(arpes_root_archive.data, Root)
    assert arpes_root_archive.data.m_entry_paths == ["entry"]


def test_nexus_v2_root_archive_metadata(arpes_root_archive):
    """Root archive metadata must use the file-grouping naming convention."""
    assert arpes_root_archive.metadata.entry_name == "201805_WSe2_arpes (NeXus file)"
    assert arpes_root_archive.metadata.entry_type == "NeXus file"
    assert arpes_root_archive.results.eln.methods == ["Arpes"]


def test_nexus_v2_root_nxroot_attributes(arpes_root_archive):
    """NXroot HDF5 group attributes (file_name, HDF5_Version, ...) must be parsed."""
    root = arpes_root_archive.data
    assert root.file_name == "/home/tommaso/Desktop/NeXus/Test/201805_WSe2_arpes.nxs"
    assert root.HDF5_Version == "1.10.5"
    assert root.file_time is not None


# ---------------------------------------------------------------------------
# Entry fallback for files with no governing application definition
# ---------------------------------------------------------------------------


def _write_bare_nxentry_with_instrument(path: Path) -> None:
    """Write an NXentry with no ``definition`` field, holding an NXinstrument
    composed of NXsource + NXaperture — both legal children of NXinstrument's own
    NXDL, with no application definition governing the file."""
    with h5py.File(path, "w") as f:
        f.attrs["NX_class"] = "NXroot"
        entry = f.create_group("entry")
        entry.attrs["NX_class"] = "NXentry"
        instrument = entry.create_group("instrument")
        instrument.attrs["NX_class"] = "NXinstrument"
        source = instrument.create_group("source")
        source.attrs["NX_class"] = "NXsource"
        aperture = instrument.create_group("aperture")
        aperture.attrs["NX_class"] = "NXaperture"
        sample = entry.create_group("sample")
        sample.attrs["NX_class"] = "NXsample"
        sample["name"] = "test sample"


def test_nexus_v2_entry_fallback_no_definition(tmp_path, parse_v2_entry):
    """An NXentry without a ``definition`` field falls back to the generic ``Entry``
    class, with nested groups resolved by their own ``NX_class`` against the
    generated base-class package rather than by any application definition."""
    from pynxtools.nomad.metainfo.base_classes.aperture import Aperture
    from pynxtools.nomad.metainfo.base_classes.instrument import Instrument
    from pynxtools.nomad.metainfo.base_classes.source import Source

    nxs_file = tmp_path / "bare_entry.nxs"
    _write_bare_nxentry_with_instrument(nxs_file)

    archive = parse_v2_entry(nxs_file)

    assert type(archive.data) is Entry

    instruments = archive.data.instruments
    assert len(instruments) == 1
    assert isinstance(instruments[0], Instrument)

    assert len(instruments[0].sources) == 1
    assert isinstance(instruments[0].sources[0], Source)

    assert len(instruments[0].apertures) == 1
    assert isinstance(instruments[0].apertures[0], Aperture)

    assert len(archive.data.samples) == 1


def test_nexus_v2_entry_fallback_normalize_does_not_crash(tmp_path, parse_v2_entry):
    """Entry.normalize() must not call basesections v1 Measurement.normalize():
    that method assumes `samples` holds CompositeSystemReference entries with a
    `.reference` quantity, but Entry.samples embeds NeXus sample data directly
    and has no such quantity."""
    # TODO: revisit once the schema moves to basesections v2, which will have a
    # Measurement.normalize() that works with Entry.samples as-is.
    nxs_file = tmp_path / "bare_entry_with_sample.nxs"
    _write_bare_nxentry_with_instrument(nxs_file)

    archive = parse_v2_entry(nxs_file)

    archive.data.normalize(archive, get_logger(__name__))

    assert "Entry" in archive.results.eln.sections


# ---------------------------------------------------------------------------
# Files with several NXentry groups
# ---------------------------------------------------------------------------

#: Entry name -> (title, definition) of the entries in ``multi_entry_nxs``.
MULTI_ENTRIES = {
    "entry_a": ("title A", "NXarpes"),
    "entry_b": ("title B", "NXarpes"),
    "entry_c": ("title C", None),
}


@pytest.fixture
def multi_entry_nxs(tmp_path) -> Path:
    """Return a NeXus file with several NXentry groups."""
    path = tmp_path / "multi_entry.nxs"
    with h5py.File(path, "w") as f:
        f.attrs["NX_class"] = "NXroot"
        f.attrs["file_name"] = "multi_entry.nxs"
        for name, (title, definition) in MULTI_ENTRIES.items():
            entry = f.create_group(name)
            entry.attrs["NX_class"] = "NXentry"
            entry["title"] = title
            if definition is not None:
                entry["definition"] = definition
    return path


@pytest.mark.parametrize(
    "file_fixture, expected",
    [
        pytest.param("multi_entry_nxs", sorted(MULTI_ENTRIES), id="multiple"),
        pytest.param("arpes_file", ["entry"], id="single"),
    ],
)
def test_nexus_v2_is_mainfile_returns_entry_names(file_fixture, expected, request):
    """NOMAD is asked to create an entry for every NXentry."""
    path = request.getfixturevalue(file_fixture)
    buffer = Path(path).read_bytes()[:1024]
    parser = nexus_parser_v2.load()
    assert parser.is_mainfile(str(path), "application/x-hdf5", buffer, "") == expected


def test_nexus_v2_multi_entry_file(multi_entry_nxs, parse_v2):
    """The file and each NXentry get their own archive with their own data."""
    archive, child_archives = parse_v2(multi_entry_nxs)

    assert isinstance(archive.data, Root)
    assert archive.data.file_name == "multi_entry.nxs"
    assert archive.data.m_entry_paths == sorted(MULTI_ENTRIES)
    assert archive.results.eln.methods == ["Arpes"]

    assert sorted(child_archives) == sorted(MULTI_ENTRIES)
    for name, (title, definition) in MULTI_ENTRIES.items():
        data = child_archives[name].data
        assert data.title == title
        assert type(data).__name__ == ("Arpes" if definition else "Entry")
        assert child_archives[name].metadata.entry_name == f"multi_entry - {name}"


def test_nexus_v2_root_steps_reference_child_entries(multi_entry_nxs, parse_v2):
    """The entry of the file links to the entry of each NXentry."""
    archive, child_archives = parse_v2(multi_entry_nxs)
    archive.metadata.mainfile = "multi_entry.nxs"
    archive.m_context = SimpleNamespace(upload_id="test_upload")

    archive.data.normalize(archive, get_logger(__name__))

    steps = [step.m_to_dict() for step in archive.data.steps]
    assert steps == [
        {
            "name": name,
            "activity": "../upload/archive/"
            f"{generate_entry_id('test_upload', 'multi_entry.nxs', name)}#data",
        }
        for name in sorted(child_archives)
    ]

# ---------------------------------------------------------------------------
# Multi-entry files with subentries
# ---------------------------------------------------------------------------


@pytest.fixture
def multi_entry_with_subentries(tmp_path):
    """A file with two top-level NXentry groups, each with one NXsubentry."""
    nxs_file = tmp_path / "multi_entry_with_subentries.nxs"
    shutil.copy(ARPES_FILE, nxs_file)

    with h5py.File(nxs_file, "a") as f:
        f.copy(f["entry"], f, name="entry2")
        for entry_name in ("entry", "entry2"):
            sub = f[entry_name].create_group("subentry1")
            sub.attrs["NX_class"] = "NXsubentry"
            sub.create_dataset("start_time", data="2020-01-01T00:00:00")
            sub.create_dataset("end_time", data="2020-01-01T01:00:00")
            sub.create_dataset("definition", data="NXmpes")

    return str(nxs_file)


def test_multi_entry_subentry_normalize(multi_entry_with_subentries):
    """
    Each entry's own normalize() must run end-to-end without crashing, and a
    populated subentry must show up as a nested activity in sub_activities.

    basesections.Activity.normalize() doesn't yet build workflow2 from
    sub_activities (only from steps), so this only checks the bridge itself,
    not workflow2.tasks.
    """
    logger = get_logger(__name__)
    archive = EntryArchive()
    entry2_archive = EntryArchive()
    root_archive = EntryArchive()

    NexusParserV2().parse(
        multi_entry_with_subentries,
        archive,
        logger,
        child_archives={"entry2": entry2_archive, "root": root_archive},
    )

    assert root_archive.data.m_entry_paths == ["entry", "entry2"]

    for arch in (archive, entry2_archive):
        entry_data = arch.data
        assert len(entry_data.subentry) == 1

        for sub in entry_data.subentry:
            sub.normalize(arch, logger)
        entry_data.normalize(arch, logger)

        assert len(entry_data.sub_activities) == 1
        assert entry_data.sub_activities[0].nested_activity is entry_data.subentry[0]
       
        assert arch.workflow2 is not None
        assert len(arch.workflow2.tasks) == 1

        
# ---------------------------------------------------------------------------
# Entry-point loading (cold, i.e., without NOMAD plugin running before)
# ---------------------------------------------------------------------------


def test_build_nx_class_index_loads_only_configured_entry_points_when_cold(
    monkeypatch,
):
    """A worker process can reach the parser before NOMAD's own plugin loading
    has run in that process. In that case _build_nx_class_index() must load
    exactly the pynxtools entry points nomad.yaml configures, not every
    technique — otherwise a disabled technique loads anyway, just because this
    particular process hadn't loaded anything yet."""
    import nomad.config

    from pynxtools.nomad import metainfo as nxs_metainfo
    from pynxtools.nomad.parsers import parser_v2

    monkeypatch.setattr(nxs_metainfo, "any_entry_point_loaded", lambda: False)
    load_all_mock = MagicMock()
    monkeypatch.setattr(nxs_metainfo, "load_all_packages", load_all_mock)

    enabled_ep = MagicMock(id="pynxtools.nomad.metainfo:apm")
    unrelated_ep = MagicMock(id="some_other_plugin.schema_packages:thing")
    fake_entry_points = MagicMock()
    fake_entry_points.filtered_values.return_value = [enabled_ep, unrelated_ep]
    fake_config = MagicMock(plugins=MagicMock(entry_points=fake_entry_points))
    # `_build_nx_class_index()` re-imports `nomad.config.config` on every call,
    # so replacing the module attribute (rather than the real config object's
    # fields, which pydantic's __setattr__ rejects for a non-field like
    # load_plugins) is picked up without fighting pydantic validation.
    monkeypatch.setattr(nomad.config, "config", fake_config)

    parser_v2._build_nx_class_index()

    enabled_ep.load.assert_called_once()
    unrelated_ep.load.assert_not_called()
    load_all_mock.assert_not_called()


def test_build_nx_class_index_self_bootstraps_when_nothing_configured(monkeypatch):
    """If no pynxtools entry point is configured at all (e.g. a bare standalone
    script with no nomad.yaml plugin section), check that the parser falls back to
    loading every technique."""
    import nomad.config

    from pynxtools.nomad import metainfo as nxs_metainfo
    from pynxtools.nomad.parsers import parser_v2

    monkeypatch.setattr(nxs_metainfo, "any_entry_point_loaded", lambda: False)
    load_all_mock = MagicMock()
    monkeypatch.setattr(nxs_metainfo, "load_all_packages", load_all_mock)

    fake_entry_points = MagicMock()
    fake_entry_points.filtered_values.return_value = []
    fake_config = MagicMock(plugins=MagicMock(entry_points=fake_entry_points))
    monkeypatch.setattr(nomad.config, "config", fake_config)

    parser_v2._build_nx_class_index()

    load_all_mock.assert_called_once()


# ---------------------------------------------------------------------------
# Technique package naming and cross-technique dependencies
# ---------------------------------------------------------------------------


def test_technique_package_qualified_name_resolves_to_real_class():
    """NOMAD resolves an archive's stored "pkg.ClassName" m_def string by
    splitting off the class name and calling importlib.import_module() on
    the rest, then getattr() for the class name — a Package.registry entry
    alone is not enough. A technique package's name (e.g.
    "pynxtools.nomad.metainfo.diffraction") has no real .py file behind it,
    so this must resolve through the fake module _build_package() registers
    instead."""
    import importlib

    from pynxtools.nomad.metainfo import _build_package, packages
    from pynxtools.nomad.metainfo.applications.xrd_pan import XrdPan

    _build_package(
        "diffraction",
        packages["diffraction"],
        "pynxtools.nomad.metainfo.applications",
    )

    module = importlib.import_module("pynxtools.nomad.metainfo.diffraction")
    assert getattr(module, "XrdPan") is XrdPan

    with pytest.raises(AttributeError):
        getattr(module, "NotARealClassName")


def test_cross_technique_application_dependency_builds_both_packages():
    """NXspm extends NXsensor_scan, so importing `spm`'s own stems imports
    `scan`'s `sensor_scan` module too, as an ordinary Python side effect.
    Building `spm` alone must also build `scan` under its own package name,
    rather than leaving it in whatever disposable package NOMAD's metaclass
    auto-created — otherwise whether `scan`'s classes are recognized would
    depend on unrelated import order."""
    from nomad.metainfo.metainfo import Package

    from pynxtools.nomad.metainfo import _build_package, packages

    _build_package("spm", packages["spm"], "pynxtools.nomad.metainfo.applications")

    scan_package = Package.registry.get("pynxtools.nomad.metainfo.scan")
    assert scan_package is not None
    section_names = {sec_def.name for sec_def in scan_package.section_definitions}
    # One module can define several Section classes (a main one plus nested
    # concepts), so check specific names rather than counting modules.
    assert "SensorScan" in section_names


def test_nexus_applications_entry_point_exposes_entry_data_sections():
    """NOMAD's elasticsearch dynamic-quantity discovery
    (elasticsearch_extension.py's _get_dynamic_root_sections()) reads this
    entry point's load() return value directly to find every enabled
    EntryData section — it does not consult Package.registry. An empty
    marker package would make every application definition invisible to it
    whenever a deployment enables nexus_applications without also enabling
    a matching per-technique entry point."""
    from nomad.datamodel.data import EntryData

    from pynxtools.nomad.metainfo import nexus_applications

    combined = nexus_applications.load()

    entry_data_classes = [
        sec_def
        for sec_def in combined.section_definitions
        if sec_def.section_cls is not None
        and issubclass(sec_def.section_cls, EntryData)
    ]
    assert entry_data_classes
