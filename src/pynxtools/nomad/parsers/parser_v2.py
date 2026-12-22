# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""
NOMAD parser v2: annotation-based NeXus HDF5 parser using generated Python metainfo.

Replaces XML/NXDL schema resolution with:
- NexusSchemaResolver for HDF5→NXDL concept matching (variadic names, NXdata hints)
- _SectionIndex for Python annotation lookup (NeXusGroup.nx_class → SubSection)

Key differences from parser_v1:
- The file gets its own NOMAD entry (Root), and so does each NXentry in it
- For an NXentry, archive.data is the Entry/<Technique> instance directly
- No get_nxdl_doc() calls; no _rename_nx_for_nomad() calls
- No __field/__group suffixes in quantity names
- m_nx_data_path stored as a JSON dict directly on archive.data (the Entry instance)
- Soft links inside an NXcollection are ignored
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from typing import Any

import h5py
import numpy as np

try:
    from ase.data import chemical_symbols
    from nomad.atomutils import Formula
    from nomad.datamodel import EntryArchive, EntryMetadata
    from nomad.datamodel.hdf5 import HDF5Reference
    from nomad.datamodel.results import ELN, Material, Results
    from nomad.metainfo import MSection, Package, SubSection
    from nomad.metainfo.util import MQuantity
    from nomad.parsing import MatchingParser
    from nomad.utils import get_logger
    from pint.errors import UndefinedUnitError

except ImportError as exc:
    raise ImportError(
        "Could not import nomad package. Please install the package 'nomad-lab'."
    ) from exc

from pynxtools.dataconverter.helpers import is_valid_data_type_hdf
from pynxtools.definitions.dev_tools.utils.nxdl_utils import get_nx_namefit
from pynxtools.nexus.handler import NexusFileHandler, NexusVisitor
from pynxtools.nexus.nexus_tree import NexusNode
from pynxtools.nexus.schema_resolver import NexusSchemaResolver
from pynxtools.nexus.utils import NEXUS_TO_PYTHON_DATA_TYPES
from pynxtools.nomad.metainfo.base_classes.entry import Entry
from pynxtools.nomad.metainfo.base_classes.root import Root
from pynxtools.nomad.parsers._field_io import (
    extract_iuf_scalar,
    get_field_stats_iuf_chunked,
    get_field_stats_iuf_contiguous,
    get_field_str,
)
from pynxtools.units import NXUnitSet, ureg

# ---------------------------------------------------------------------------
# _SectionIndex: per-Section-class annotation lookup table
# ---------------------------------------------------------------------------


class _SectionIndex:
    """Annotation lookup tables for a single NOMAD Section class.

    At parse time, the visitor must answer two questions per HDF5 node:
    - "Which SubSection in this class matches an HDF5 group with NX_class='NXdetector'?"
    - "Which Quantity in this class matches an HDF5 field with concept name 'start_time'?"

    These lookups happen for every node in the file.  Scanning ``m_def.all_sub_sections``
    and inspecting each annotation on every call would be O(n) per node per depth level.
    This class pre-builds four dict-based indexes on first access, reducing all lookups
    to O(1) after the first call for a given Section class.

    The index is keyed by Section class (not instance) and cached in ``_cache``.  The
    entry for a given class is built exactly once and shared across all archives parsed
    in the same process lifetime.

    Attribute coverage (set in ``__init__``):

    ``nx_class_to_subsections``: dict[str, list[tuple]]
        Maps NX_class string → list of ``(python_name, SubSection, NeXusGroup)`` candidates,
        sorted by name specificity: "specified" (exact HDF5 name) first, then "partial"
        (prefix match), then "any" (wildcard).  Used by ``find_subsection()``.

    ``choice_subsections``: dict[tuple[str, str], tuple]
        Maps ``(group_name, nx_class)`` → ``(python_name, SubSection, NeXusChoice)`` for
        NXDL ``<choice>`` alternatives.  Used by ``find_choice_subsection()``.

    ``field_map``: dict[str, Quantity]
        Maps NXDL concept name (e.g. "DATA", "start_time") → Quantity.
        Built from ``NeXusField.name`` on each Quantity.

    ``attr_map``: dict[str, Quantity]
        Maps NXDL attribute concept name → Quantity for group-level attributes.
        Built from ``NeXusAttribute.name`` where ``parent_field`` is None.

    ``field_attr_map``: dict[str, Quantity]
        Maps ``"{field_concept}__{attr_name}"`` → Quantity for field-level attributes.
        Built from ``NeXusAttribute`` where ``parent_field`` is set.

    ``link_map``: dict[str, Quantity]
        Maps NXDL link name → Quantity(type=str) for ``<link>`` elements.
        Built from ``NeXusLink.name`` on each Quantity.
    """

    _cache: dict[type, _SectionIndex] = {}

    @classmethod
    def for_cls(cls, section_cls: Any) -> _SectionIndex:
        if section_cls not in cls._cache:
            cls._cache[section_cls] = cls(section_cls)
        return cls._cache[section_cls]

    def __init__(self, section_cls: Any) -> None:
        nx_map: dict[str, list] = defaultdict(list)
        choice_map: dict[tuple[str, str], tuple] = {}
        field_map: dict[str, Any] = {}
        attr_map: dict[str, Any] = {}
        field_attr_map: dict[str, Any] = {}
        link_map: dict[str, Any] = {}

        for subsection_name, sub in section_cls.m_def.all_sub_sections.items():
            group_annotation = sub.m_get_annotations("nexus_group")
            choice_annotation = sub.m_get_annotations("nexus_choice")
            if group_annotation:
                nx_map[group_annotation.nx_class].append(
                    (subsection_name, sub, group_annotation)
                )
            elif choice_annotation:
                key = (choice_annotation.group_name, choice_annotation.nx_class)
                choice_map[key] = (subsection_name, sub, choice_annotation)
            else:
                # Named concept SubSections carry NeXusGroup on the referenced
                # class's m_def rather than on the SubSection itself.
                try:
                    cls_annotation = sub.section_def.m_get_annotations("nexus_group")
                    if cls_annotation:
                        nx_map[cls_annotation.nx_class].append(
                            (subsection_name, sub, cls_annotation)
                        )
                except Exception:
                    pass

        _priority = {"specified": 0, "partial": 1, "any": 2}
        self.nx_class_to_subsections = {
            nx: sorted(cands, key=lambda t: _priority.get(t[2].name_type, 99))
            for nx, cands in nx_map.items()
        }
        self.choice_subsections = choice_map

        all_quantities = section_cls.m_def.all_quantities
        shadow_map: dict[str, str] = {}

        for qty in all_quantities.values():
            field_annotation = qty.m_get_annotations("nexus_field")
            attr_annotation = qty.m_get_annotations("nexus_attribute")
            link_annotation = qty.m_get_annotations("nexus_link")
            if field_annotation:
                field_map[field_annotation.name] = qty
            elif attr_annotation:
                if attr_annotation.parent_field:
                    field_attr_map[
                        f"{attr_annotation.parent_field}__{attr_annotation.name}"
                    ] = qty
                else:
                    attr_map[attr_annotation.name] = qty
            elif link_annotation:
                link_map[link_annotation.name] = qty

            # Conflict-renamed quantities (e.g. "name_quantity" for NXDL "name",
            # see naming convention §5) shadow an inherited NOMAD-native quantity
            # of the un-suffixed name. Record that mapping so _populate_field can
            # mirror the parsed value into the NOMAD-native quantity too.
            if (
                field_annotation or attr_annotation or link_annotation
            ) and qty.name.endswith("_quantity"):
                shadowed = all_quantities.get(qty.name[: -len("_quantity")])
                if shadowed is not None and not (
                    shadowed.m_get_annotations("nexus_field")
                    or shadowed.m_get_annotations("nexus_attribute")
                    or shadowed.m_get_annotations("nexus_link")
                ):
                    shadow_map[qty.name] = shadowed.name

        self.field_map = field_map
        self.attr_map = attr_map
        self.field_attr_map = field_attr_map
        self.link_map = link_map
        self.shadow_map = shadow_map

    def find_subsection(
        self, nx_class: str, hdf_name: str
    ) -> tuple[str, SubSection, Any] | None:
        """Find best-matching SubSection for (nx_class, hdf_name)."""
        candidates = self.nx_class_to_subsections.get(nx_class, [])
        for subsection_name, sub, annotation in candidates:
            if annotation.name_type == "specified" and annotation.name == hdf_name:
                return subsection_name, sub, annotation
        for subsection_name, sub, annotation in candidates:
            if (
                annotation.name_type == "partial"
                and annotation.name
                and get_nx_namefit(hdf_name, annotation.name, name_partial=True) >= 0
            ):
                return subsection_name, sub, annotation
        for subsection_name, sub, annotation in candidates:
            if annotation.name_type == "any":
                return subsection_name, sub, annotation
        return None

    def find_choice_subsection(
        self, hdf_name: str, nx_class: str
    ) -> tuple[str, SubSection, Any] | None:
        return self.choice_subsections.get((hdf_name, nx_class))


# ---------------------------------------------------------------------------
# Application index: NX_class → Python class for all application definitions
# ---------------------------------------------------------------------------

# Indexed on first parse from the nexus_applications Package (the authoritative
# grouping of all generated application classes). Using the Package avoids
# re-scanning the filesystem at parse time and mirrors the way NOMAD's own
# entry-point system assembles application definitions.
#
# Keys:   NXDL nx_class string, e.g. "NXarpes"
# Values: the generated Python class, e.g. Arpes
# NX_class → Python class indexes built once from NOMAD's Package.registry.
# Any NOMAD package loaded via entry points that contains nexus_definition
# sections is included.
#
# The parser respects the the entry points configured in
# nomad.yaml: only those applications that are enabled are populated, whereas
# for disabled technique it falls back to the generic Entry class,
#
_APP_INDEX: dict[str, type] | None = None
_BASE_CLS_BY_NX: dict[str, type | None] | None = None


def _build_nx_class_index() -> tuple[dict[str, type], dict[str, type | None]]:
    """Scan all nexus-annotated Packages in NOMAD's registry and build two indexes.

    Returns:
        app_index: nx_class → Python class for application/contributed sections
        base_index: nx_class → Python class for ALL sections with nexus_definition
    """
    from nomad.config import config

    from pynxtools.nomad import metainfo as nxs_metainfo

    if not nxs_metainfo.any_entry_point_loaded():
        config.load_plugins()
        prefix = f"{nxs_metainfo.__name__}:"
        configured = [
            ep
            for ep in config.plugins.entry_points.filtered_values()
            if ep.id.startswith(prefix)
        ]
        if configured:
            for ep in configured:
                ep.load()
        else:
            nxs_metainfo.load_all_packages()

    app_index: dict[str, type] = {}
    base_index: dict[str, type | None] = {}
    for pkg in Package.registry.values():
        for sec_def in pkg.section_definitions:
            if sec_def.section_cls is None:
                continue
            ann = sec_def.m_get_annotations("nexus_definition")
            if ann is None:
                continue
            base_index[ann.nx_class] = sec_def.section_cls
            if ann.category in ("application", "contributed"):
                app_index[ann.nx_class] = sec_def.section_cls
    return app_index, base_index


def _get_app_index() -> dict[str, type]:
    """Return nx_class → Python class index for application/contributed definitions."""
    global _APP_INDEX, _BASE_CLS_BY_NX
    if _APP_INDEX is not None:
        return _APP_INDEX
    _APP_INDEX, _BASE_CLS_BY_NX = _build_nx_class_index()
    return _APP_INDEX


def _get_nx_class(hdf_node: h5py.Group) -> str:
    """Return the NX_class attribute as a string."""
    nx_class = hdf_node.attrs.get("NX_class", b"")
    if not nx_class:
        return ""
    return nx_class.decode() if isinstance(nx_class, bytes) else str(nx_class)


# ---------------------------------------------------------------------------
# NXentry scan
# ---------------------------------------------------------------------------


def _scan_entries(h5file: h5py.File) -> dict[str, str | None]:
    """Return ``{entry_name: definition}`` for the top-level NXentry groups.

    Only the direct children of the file root are read.  The cost is thus
    independent of the size of the entries.  The names are visited in sorted
    order, also in files written with ``track_order``.  Soft and external links
    are skipped, and a group that is hard-linked under several names is
    reported once, under the first name in sorted order.  The definition is
    ``None`` when the entry has no readable, non-empty ``definition`` field.
    """
    entry_definitions: dict[str, str | None] = {}
    seen: set[h5py.h5g.GroupID] = set()
    for name in sorted(h5file):
        if not isinstance(h5file.get(name, getlink=True), h5py.HardLink):
            continue
        node = h5file[name]
        if not isinstance(node, h5py.Group) or node.id in seen:
            continue
        seen.add(node.id)
        if _get_nx_class(node) != "NXentry":
            continue

        definition: str | None = None
        definition_ds = node.get("definition")
        if isinstance(definition_ds, h5py.Dataset):
            try:
                value = definition_ds[()]
                definition = (
                    value.decode() if isinstance(value, bytes) else str(value)
                ).strip() or None
            except Exception:
                pass
        entry_definitions[name] = definition
    return entry_definitions


# ---------------------------------------------------------------------------
# NomadVisitorV2: one instance per NXentry
# ---------------------------------------------------------------------------


class NomadVisitorV2(NexusVisitor):
    """Annotation-based NOMAD archive populator for one NXentry.

    One instance of this visitor handles exactly ONE NXentry group.
    ``NexusParserV2`` creates a separate ``NomadVisitorV2`` per NXentry and
    runs ``NexusFileHandler.process(visitor, start_path=entry_name)`` for each
    one, so only that entry's subtree is traversed.

    Nodes outside the ``target_entry_name`` subtree are skipped.  The visitor
    therefore also works on a whole-file traversal.

    ``archive.data`` is set to the application class (e.g. ``Arpes``) or the
    generic ``Entry`` fallback when the NXentry group is first encountered.
    All deeper groups are resolved via _SectionIndex by their NX_class attribute.

    Uses NexusSchemaResolver for HDF5→NXDL concept matching and _SectionIndex
    for annotation-based Python quantity lookup. No XML access at parse time.
    """

    _SKIP_ATTRS: frozenset[str] = frozenset({"NX_class", "target"})

    def __init__(
        self,
        archive: EntryArchive,
        target_entry_name: str,
        entry_definition: str | None,
        nxs_fname: str,
        logger: Any,
        resolver: NexusSchemaResolver | None = None,
    ) -> None:
        self._archive = archive
        self._target_entry_name = target_entry_name
        self._entry_definition = entry_definition  # e.g. "NXarpes"
        self._nxs_fname = nxs_fname
        self._logger = logger
        # A resolver shared across the entries of one file builds each
        # application definition tree only once.
        self._resolver = resolver or NexusSchemaResolver()
        self._appdef = self._schema_appdef(target_entry_name, entry_definition)

        # hdf_path → MSection (groups only, under the target entry)
        self._sections: dict[str, MSection] = {}
        # archive path → HDF5 path mapping for m_nx_data_path
        self._path_map: dict[str, str] = {}
        # hdf parent_path → (hdf_field_name, nxdl_concept_name), for on_attribute
        self._current_field_concept: dict[str, tuple[str, str]] = {}
        # (HDF5 file number, group path) -> raw (signal, axes) of the group
        # that holds a field. Each group is read only once.
        self._signal_axes: dict[tuple[int, str], tuple[Any, Any]] = {}
        # HDF5 paths of NXcollection groups under the target entry.
        self._collection_paths: set[str] = set()
        # The file that holds the target entry; set when the entry group is visited.
        self._h5file: h5py.File | None = None

        self.sample_class_refs: dict[str, list[MSection]] = {
            "NXsample": [],
            "NXsubstance": [],
            "NXsample_component": [],
        }

    # ------------------------------------------------------------------
    # Main traversal
    # ------------------------------------------------------------------

    def on_group(self, hdf_path: str, hdf_node: h5py.Group) -> None:
        """Map an HDF5 group to a NOMAD Section and register it in _sections.

        Nodes not under the target NXentry are silently skipped.  When the
        target NXentry itself is encountered, ``archive.data`` is set to the
        resolved application class (e.g. ``Arpes``) or the generic ``Entry``.
        All deeper groups are resolved via _SectionIndex by their NX_class.
        """
        if hdf_path == "":
            if self._target_entry_name == "":
                # Root visitor: populate Root() with the NXroot group's own
                # attributes (file_name, creator, NeXus_version, ...).
                self._sections[hdf_path] = self._create_root_section()
            return

        group_name = hdf_path.rsplit("/", 1)[-1]
        parent_path = hdf_path.rsplit("/", 1)[0] if "/" in hdf_path else ""

        if not parent_path:
            # Top-level HDF5 group
            if group_name != self._target_entry_name:
                return  # Not our entry
            self._h5file = hdf_node.file
            section = self._create_entry_section()
        else:
            if not hdf_path.startswith(self._target_entry_name + "/"):
                return  # Not under our entry
            parent_section = self._sections.get(parent_path)
            if parent_section is None:
                return
            if self._is_soft_link_below_collection(parent_path, group_name):
                return
            nx_class = _get_nx_class(hdf_node)
            if nx_class == "NXcollection":
                self._collection_paths.add(hdf_path)
            section = self._resolve_or_create_group(
                hdf_path, group_name, nx_class, parent_section
            )
            if section is not None:
                self._track_sample_refs(section, nx_class)

        if section is None:
            return
        self._sections[hdf_path] = section

    def on_field(self, hdf_path: str, hdf_node: h5py.Dataset) -> None:
        """Populate a NOMAD Quantity from an HDF5 dataset.

        Uses NexusSchemaResolver to identify the NXDL concept (e.g. 'DATA' for a
        variadic NXdata field named 'intensity'), then looks up the matching Python
        Quantity via _SectionIndex. For NeXusLink quantities, stores the HDF5 target
        path string instead of data. For numeric arrays, stores the mean value.
        Records the archive→HDF5 path mapping in self._path_map.
        """
        if (
            not hdf_path.startswith(self._target_entry_name + "/")
            and hdf_path != self._target_entry_name
        ):
            return

        field_name = hdf_path.rsplit("/", 1)[-1]
        parent_path = hdf_path.rsplit("/", 1)[0] if "/" in hdf_path else ""
        current = self._sections.get(parent_path)
        if current is None:
            return
        if self._is_soft_link_below_collection(parent_path, field_name):
            return

        hint = self._field_hint(hdf_node, field_name)
        nexus_node = self._resolver.node_for(
            hdf_path, hdf_node, hint=hint, appdef=self._appdef
        )

        qty = self._find_quantity(current, field_name, nexus_node)
        if qty is None:
            return

        concept_name = nexus_node.name if nexus_node is not None else field_name
        self._current_field_concept[parent_path] = (field_name, concept_name)

        self._populate_field(qty, hdf_node, current, field_name, concept_name, hdf_path)

    def on_attribute(
        self,
        hdf_path: str,
        attr_name: str,
        attr_value: Any,
        parent: h5py.Group | h5py.Dataset,
    ) -> None:
        """Populate a NOMAD Quantity from an HDF5 attribute.

        NX_class and target are skipped (structural navigation only).
        Group-level attributes: resolved via NexusSchemaResolver then looked up
        in _SectionIndex.attr_map by concept name.
        Field-level attributes: looked up by key '{field_concept}__{attr_name}'
        in _SectionIndex.field_attr_map, where field_concept was set by on_field.
        """
        if attr_name in self._SKIP_ATTRS:
            return

        if isinstance(parent, h5py.Group):
            if hdf_path and not (
                hdf_path == self._target_entry_name
                or hdf_path.startswith(self._target_entry_name + "/")
            ):
                return
            current = self._sections.get(hdf_path)
            if current is None:
                return
            attr_node = self._resolver.attr_node_for(
                hdf_path, attr_name, parent, appdef=self._appdef
            )
            concept_name = attr_node.name if attr_node is not None else attr_name
            idx = _SectionIndex.for_cls(type(current))
            qty = idx.attr_map.get(concept_name) or idx.attr_map.get(attr_name)
        else:
            parent_path = hdf_path.rsplit("/", 1)[0] if "/" in hdf_path else ""
            if not (
                parent_path == self._target_entry_name
                or parent_path.startswith(self._target_entry_name + "/")
            ):
                return
            current = self._sections.get(parent_path)
            if current is None:
                return
            field_info = self._current_field_concept.get(parent_path)
            if field_info is None:
                return
            _hdf_field_name, field_concept_name = field_info
            attr_node = self._resolver.attr_node_for(
                hdf_path, attr_name, parent, appdef=self._appdef
            )
            attr_concept_name = attr_node.name if attr_node is not None else attr_name
            lookup_key = f"{field_concept_name}__{attr_concept_name}"
            idx = _SectionIndex.for_cls(type(current))
            qty = idx.field_attr_map.get(lookup_key)

        if qty is None:
            return

        self._populate_attribute(qty, attr_name, attr_value, current)

    def _is_soft_link_below_collection(self, parent_path: str, name: str) -> bool:
        """Return True if ``parent_path/name`` is a soft link below an NXcollection.

        Such links and everything below them are not parsed.  NeXus does not
        validate NXcollection content, so there is no schema to map it to.  Its
        soft links often point into other NXentry groups.  Parsing them would
        copy the content of those entries into this entry.
        """
        if self._h5file is None or not any(
            parent_path == path or parent_path.startswith(path + "/")
            for path in self._collection_paths
        ):
            return False
        parent = self._h5file.get(parent_path)
        if not isinstance(parent, h5py.Group):
            return False
        return isinstance(parent.get(name, getlink=True), h5py.SoftLink)

    def on_complete(self, root: h5py.File) -> None:
        """Store the HDF5→archive path map on archive.data after traversal."""
        entry = self._archive.data
        if entry is None:
            return
        try:
            m_nx_data_path_qty = entry.m_def.all_quantities.get("m_nx_data_path")
            if m_nx_data_path_qty is not None:
                entry.m_set(m_nx_data_path_qty, json.dumps(self._path_map))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Section creation helpers
    # ------------------------------------------------------------------

    def _schema_appdef(
        self, target_entry_name: str, entry_definition: str | None
    ) -> str | None:
        """Return the application definition the entry's nodes resolve against.

        An NXentry without a ``definition`` field resolves against NXroot, the
        same fallback as ``NexusSchemaResolver.appdef_for``.  A definition with
        no NXDL file also falls back to NXroot, with one warning, so the entry
        is still parsed against the NeXus base classes.  The root visitor
        (empty *target_entry_name*) has no application definition.
        """
        if not target_entry_name:
            return None
        if not entry_definition:
            return "NXroot"
        if self._resolver.tree_for(entry_definition) is None:
            self._logger.warning(
                "application definition not found, parsing the entry "
                "against the NeXus base classes",
                target_name=target_entry_name,
                definition=entry_definition,
            )
            return "NXroot"
        return entry_definition

    def _field_hint(self, hdf_node: h5py.Dataset, field_name: str) -> Any:
        """Return the NXdata signal/axis hint for a field.

        The group is the parent of the field's HDF5 object, which is the link
        target for a soft-linked field.
        """
        try:
            group_path = hdf_node.name.rsplit("/", 1)[0] or "/"
            key = (hdf_node.id.fileno, group_path)
            if key not in self._signal_axes:
                self._signal_axes[key] = _read_signal_axes(hdf_node.file[group_path])
            signal, axes_raw = self._signal_axes[key]
        except Exception:
            return None
        return _nxdata_hint(signal, axes_raw, field_name)

    def _create_entry_section(self) -> MSection | None:
        """Create the Entry or application class and set as archive.data."""
        entry_cls = (
            _get_app_index().get(self._entry_definition or "")
            if self._entry_definition
            else None
        )
        if entry_cls is None:
            entry_cls = Entry

        new_entry = entry_cls()
        new_entry.__dict__["nx_name"] = self._target_entry_name
        self._archive.data = new_entry  # type: ignore[assignment]
        return new_entry

    def _create_root_section(self) -> MSection:
        """Create the Root section and set as archive.data (root visitor only)."""
        root_section = Root()
        self._archive.data = root_section  # type: ignore[assignment]
        return root_section

    def _resolve_or_create_group(
        self,
        hdf_path: str,
        group_name: str,
        nx_class: str,
        parent_section: MSection,
    ) -> MSection | None:
        """Find or create the NOMAD section for a non-NXentry HDF5 group."""
        idx = _SectionIndex.for_cls(type(parent_section))

        match = idx.find_subsection(nx_class, group_name) if nx_class else None
        if match:
            subsection_name, sub_def, ann = match
        else:
            choice = (
                idx.find_choice_subsection(group_name, nx_class) if nx_class else None
            )
            if choice:
                subsection_name, sub_def, ann = choice
            else:
                return None

        for existing in parent_section.m_get_sub_sections(sub_def):
            if existing.__dict__.get("nx_name") == group_name:
                return existing

        # Prefer the SubSection's specific class (e.g. XpsSample, ArpesInstrument)
        # over the generic NX base class.  The SubSection's section_def was chosen
        # by the application class to precisely match this group occurrence.
        # Fall back to the generic NX base class only if section_def is unavailable
        # or resolves to the same thing (e.g. for variadic base-class-only groups).
        try:
            sub_cls = sub_def.section_def.section_cls
        except Exception:
            sub_cls = None
        base_cls = _get_base_cls(nx_class) if nx_class else None
        if sub_cls is not None and (
            base_cls is None
            or (issubclass(sub_cls, base_cls) and sub_cls is not base_cls)
        ):
            final_cls: type | None = sub_cls
        elif base_cls is not None:
            final_cls = base_cls
        else:
            return None

        try:
            new_section = final_cls()
        except Exception:
            return None
        new_section.__dict__["nx_name"] = group_name
        parent_section.m_add_sub_section(sub_def, new_section)

        # Track in path map: archive path -> HDF5 path (entry-relative)
        entry_prefix = self._target_entry_name + "/"
        rel_path = (
            hdf_path[len(entry_prefix) :]
            if hdf_path.startswith(entry_prefix)
            else hdf_path
        )
        self._path_map[_archive_path_for(new_section)] = rel_path
        return new_section

    # ------------------------------------------------------------------
    # Field / attribute population
    # ------------------------------------------------------------------

    def _find_quantity(
        self,
        current: MSection,
        hdf_field_name: str,
        nexus_node: NexusNode | None,
    ) -> Any | None:
        """Find the NOMAD Quantity for an HDF5 field in the current section.

        Priority:
        1. NeXusLink quantities — matched by link name == hdf_field_name (e.g. 'data').
        2. NexusNode concept name — e.g. NexusSchemaResolver says 'intensity' is the
           'DATA' concept, so we look up field_map['DATA'].
        3. Direct name fallback — for base-class-only files where no NexusNode is resolved;
           looks up field_map[hdf_field_name] directly.
        Returns None if no matching Quantity is found in this section.
        """
        idx = _SectionIndex.for_cls(type(current))

        link_qty = idx.link_map.get(hdf_field_name)
        if link_qty is not None:
            return link_qty

        if nexus_node is not None:
            qty = idx.field_map.get(nexus_node.name)
            if qty is not None:
                return qty

        return idx.field_map.get(hdf_field_name)

    def _populate_field_statistics(
        self,
        qty: Any,
        hdf_node: h5py.Dataset,
        current: MSection,
        concept_name: str,
        hdf_field_name: str,
    ) -> None:
        """Populate the {concept_name}__min/__max/__size/__ndim quantities.

        No {concept_name}__mean quantity is written. __mean is still computed
        below purely as a finiteness check; it is not exposed as a quantity.

        When the main quantity is variadic (e.g. NXdata's DATA/AXISNAME, where
        multiple distinctly-named HDF5 datasets map to the same Python slot),
        the stat quantities are variadic too and each instance's stats are
        wrapped via MQuantity.wrap(..., hdf_field_name) instead of repeatedly
        overwriting one shared value across every named instance.
        """
        try:
            if hdf_node.chunks is not None:
                stats = get_field_stats_iuf_chunked(hdf_node)
            else:
                stats = get_field_stats_iuf_contiguous(hdf_node)
        except Exception as e:
            self._logger.debug(
                "error computing field statistics",
                target_name=hdf_field_name,
                exc_info=e,
            )
            return

        if not np.isfinite(float(stats["__mean"])):
            return

        for suffix in ("min", "max", "size", "ndim"):
            stat_qty = current.m_def.all_quantities.get(f"{concept_name}__{suffix}")
            if stat_qty is None:
                continue
            try:
                value = stats[f"__{suffix}"]
                # min/max carry the field's unit; size/ndim are dimensionless
                # counts (no unit= in the generated schema). Apply the unit before
                # any MQuantity.wrap so the MQuantity holds the pint Quantity,
                # matching _populate_field's order.
                if suffix in ("min", "max"):
                    unit = hdf_node.attrs.get("units", None)
                    if unit is not None:
                        try:
                            unit_str = (
                                unit.decode() if isinstance(unit, bytes) else str(unit)
                            )
                            if unit_str == "counts":
                                unit_str = "1"
                            pint_unit = ureg.parse_units(unit_str)
                            value = ureg.Quantity(value, pint_unit)
                        except (ValueError, UndefinedUnitError, Exception):
                            pass
                if qty.use_full_storage:
                    value = MQuantity.wrap(value, f"{hdf_field_name}__{suffix}")
                current.m_set(stat_qty, value)
            except Exception as e:
                self._logger.debug(
                    "error setting field statistic",
                    target_name=f"{hdf_field_name}__{suffix}",
                    exc_info=e,
                )

    def _populate_field(
        self,
        qty: Any,
        hdf_node: h5py.Dataset,
        current: MSection,
        hdf_field_name: str,
        concept_name: str,
        hdf_path: str,
    ) -> None:
        """Populate one NOMAD quantity from an HDF5 dataset."""
        link_ann = qty.m_get_annotations("nexus_link")
        if link_ann is not None and qty.type is str:
            # Link target type could not be resolved at generation time; fall
            # back to recording the resolved HDF5 path of the link target.
            try:
                value = hdf_node.name
                if qty.use_full_storage:
                    value = MQuantity.wrap(value, hdf_field_name)
                current.m_set(qty, value)
            except Exception as e:
                self._logger.debug(
                    "error setting link", target_name=hdf_field_name, exc_info=e
                )
            return

        # Link targets with a resolved numeric/typed Quantity are populated
        # like a regular field below — h5py transparently dereferences the
        # link, so hdf_node is already the target dataset's real data.

        # HDF5Reference is a custom Datatype: qty.type is an instance built per
        # Quantity, not the class itself, so isinstance is required here.
        is_reference = isinstance(qty.type, HDF5Reference)

        if (
            not is_reference
            and hdf_node.dtype.kind in "iufc"
            and hdf_node.dtype.itemsize > 8
        ):
            self._logger.debug(
                "precision too high, skipping field",
                target_name=hdf_field_name,
                itemsize=hdf_node.dtype.itemsize,
            )
            return

        if hdf_node.dtype.kind in "iuf" and hdf_node.shape != ():
            min_qty = current.m_def.all_quantities.get(f"{concept_name}__min")
            if min_qty is not None:
                self._populate_field_statistics(
                    qty, hdf_node, current, concept_name, hdf_field_name
                )
                # Only the stats quantities exist to hold a reduced value when
                # the main quantity has a real declared shape (e.g. a 3D NXdata
                # signal) — writing a scalar into it would fail. When the main
                # quantity has no declared shape (e.g. AXISNAME, DATA itself),
                # it can safely hold the mean too, same as before has_statistics
                # existed — fall through to populate it normally instead of
                # skipping it. HDF5Reference quantities are never shaped
                # themselves (the shape lives in the referenced dataset), so
                # they always fall through and get a reference below.
                if not is_reference and qty.shape:
                    return

        if is_reference:
            self._check_hdf5_reference(qty, hdf_node, hdf_field_name)
            value = f"{self._nxs_fname}#/{hdf_path}"
        else:
            try:
                if hdf_node.dtype.kind in "iuf":
                    if hdf_node.shape == ():
                        value = hdf_node[()]
                        if not np.isfinite(value):
                            return
                    else:
                        # No parallel __min/__max/__size/__ndim quantities exist for
                        # this field — fall back to writing the mean directly into
                        # the main quantity.
                        value, _ = extract_iuf_scalar(hdf_node)
                        if not np.isfinite(float(value)):  # type: ignore[arg-type]
                            return
                elif hdf_node.dtype.kind == "c":
                    value = (
                        hdf_node[(0,) * hdf_node.ndim]
                        if hdf_node.shape != ()
                        else hdf_node[()]
                    )
                    if not np.isfinite(value):
                        return
                elif np.issubdtype(hdf_node.dtype, np.bool_):
                    raw = (
                        hdf_node[(0,) * hdf_node.ndim]
                        if hdf_node.shape != ()
                        else hdf_node[()]
                    )
                    value = bool(raw)
                else:
                    value = get_field_str(hdf_node)
                    if value is None:
                        return
            except Exception as e:
                self._logger.debug(
                    "error reading field", target_name=hdf_field_name, exc_info=e
                )
                return

            unit = hdf_node.attrs.get("units", None)
            if unit is not None:
                try:
                    unit_str = unit.decode() if isinstance(unit, bytes) else str(unit)
                    if unit_str == "counts":
                        unit_str = "1"
                    pint_unit = ureg.parse_units(unit_str)
                    value = ureg.Quantity(value, pint_unit)
                except (ValueError, UndefinedUnitError, Exception):
                    pass

            # Wrap scalar values in a 1-element array when the quantity expects
            # an array. NXDL often allows both scalar and array for fields like
            # incident_energy.
            if qty.shape and not isinstance(value, (list, np.ndarray)):
                if isinstance(value, ureg.Quantity):
                    value = ureg.Quantity(np.array([value.magnitude]), value.units)
                else:
                    value = np.array([value])

        shadow_value = value

        if qty.use_full_storage:
            # Only a variadic quantity's real name can legitimately differ per
            # instance. use_full_storage can also be true for non-variadic
            # quantities (e.g. flexible_unit=True, or having attributes), and
            # for those the raw HDF5 field name may not match the Python
            # name at all after collision-avoidance renaming (e.g. "data" ->
            # "data_quantity"), which NOMAD's __set__ rejects.
            wrap_name = hdf_field_name if qty.variable else qty.name
            value = MQuantity.wrap(value, wrap_name)

        try:
            current.m_set(qty, value)
        except Exception as e:
            self._logger.debug(
                "error setting field", target_name=hdf_field_name, exc_info=e
            )
            return

        # Record path mapping: archive path -> HDF5 path (entry-relative)
        entry_prefix = self._target_entry_name + "/"
        rel_path = (
            hdf_path[len(entry_prefix) :]
            if hdf_path.startswith(entry_prefix)
            else hdf_path
        )
        container_path = _archive_path_for(current)
        archive_path = f"{container_path}/{qty.name}" if container_path else qty.name
        self._path_map[archive_path] = rel_path

        idx = _SectionIndex.for_cls(type(current))

        # Mirror conflict-renamed quantities (e.g. "name_quantity") into the
        # NOMAD-native quantity they shadow (e.g. "name").
        shadow_name = idx.shadow_map.get(qty.name)
        if shadow_name is not None:
            shadow_qty = type(current).m_def.all_quantities[shadow_name]
            try:
                current.m_set(shadow_qty, shadow_value)
            except Exception:
                pass

        if qty.variable:
            name_qty = idx.field_map.get(concept_name + "__name")
            if name_qty is not None:
                try:
                    name_val = MQuantity.wrap(hdf_field_name, hdf_field_name + "__name")
                    current.m_set(name_qty, name_val)
                except Exception:
                    pass

    def _check_hdf5_reference(
        self, qty: Any, hdf_node: h5py.Dataset, hdf_field_name: str
    ) -> None:
        """Warn if the referenced dataset disagrees with the NXDL declaration.

        HDF5Reference only checks that the string looks like ``file#path``;
        it never opens the file, so nothing validates the dataset's real
        type or unit against the schema. pynxtools does that check here
        instead, while the dataset is already open for parsing.

        Only numeric array fields become HDF5References, so no enumeration
        check is needed here: closed-enum fields are ``MEnum``-typed and never
        references, and open enums are advisory.
        """
        field_ann = qty.m_get_annotations("nexus_field")
        if field_ann is None:
            return

        accepted_types = NEXUS_TO_PYTHON_DATA_TYPES.get(field_ann.type)
        if accepted_types is not None and not is_valid_data_type_hdf(
            hdf_node, accepted_types
        ):
            self._logger.warning(
                "HDF5Reference dtype does not match NXDL type",
                target_name=hdf_field_name,
                nxdl_type=field_ann.type,
                dtype=str(hdf_node.dtype),
            )

        if field_ann.units:
            real_unit = hdf_node.attrs.get("units", "")
            real_unit_str = (
                real_unit.decode() if isinstance(real_unit, bytes) else str(real_unit)
            )
            if real_unit_str == "counts":
                real_unit_str = "1"
            if not NXUnitSet.matches(field_ann.units, real_unit_str):
                self._logger.warning(
                    "HDF5Reference units do not match NXDL unit category",
                    target_name=hdf_field_name,
                    nxdl_units=field_ann.units,
                    units=real_unit_str,
                )

    def _populate_attribute(
        self,
        qty: Any,
        attr_name: str,
        attr_value: Any,
        current: MSection,
    ) -> None:
        try:
            from nomad.metainfo import MEnum

            if isinstance(qty.type, MEnum):
                attribute = (
                    str(attr_value.tolist())
                    if isinstance(attr_value, np.ndarray)
                    else str(attr_value)
                )
            elif isinstance(attr_value, bytes):
                attribute = attr_value.decode("utf-8", errors="replace")
            elif isinstance(attr_value, np.ndarray):
                lst = attr_value.tolist()
                # Only collapse a single-element array to a scalar when the
                # quantity is itself scalar-shaped.
                attribute = lst[0] if len(lst) == 1 and not qty.shape else lst
            else:
                attribute = attr_value

            if qty.use_full_storage:
                attribute = MQuantity.wrap(attribute, attr_name)

            current.m_set(qty, attribute)
        except Exception as e:
            self._logger.debug(
                "error setting attribute", target_name=attr_name, exc_info=e
            )

    def _track_sample_refs(self, section: MSection, nx_class: str) -> None:
        if nx_class in self.sample_class_refs:
            self.sample_class_refs[nx_class].append(section)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_base_cls(nx_class: str) -> type | None:
    """Return the generated Python class for a given NX_class string.

    Looks up the class from NOMAD's loaded Package registry — no module
    imports or filesystem scanning.  Both indexes are built in one pass by
    _get_app_index(); calling it here ensures _BASE_CLS_BY_NX is populated.
    """
    if _BASE_CLS_BY_NX is None:
        _get_app_index()  # populates _BASE_CLS_BY_NX as a side effect
    if _BASE_CLS_BY_NX is None:
        return None
    return _BASE_CLS_BY_NX.get(nx_class)


def _read_signal_axes(group: h5py.Group) -> tuple[Any, Any]:
    """Return the raw ``signal`` and ``axes`` attributes of an NXdata group."""
    return group.attrs.get("signal", b""), group.attrs.get("axes", None)


def _nxdata_hint(signal: Any, axes_raw: Any, field_name: str) -> Any:
    """Detect the NXdata signal/axis hint for a field from its group's attributes."""
    try:
        if isinstance(signal, bytes):
            signal = signal.decode()
        if signal == field_name:
            return "signal"
        if axes_raw is not None:
            if isinstance(axes_raw, bytes):
                axes_raw = axes_raw.decode()
            if isinstance(axes_raw, str) and axes_raw == field_name:
                return "axis"
            if isinstance(axes_raw, (np.ndarray, list)):
                if field_name in [
                    (a.decode() if isinstance(a, bytes) else str(a)) for a in axes_raw
                ]:
                    return "axis"
    except Exception:
        pass
    return None


def _archive_path_for(section: MSection) -> str:
    """Build the real, navigable archive-JSON path for a section, relative to
    ``archive.data`` (the Entry) - e.g. "instrument/0/energy_resolution".

    Uses NOMAD's own ``MSection.m_path()`` (built from each ancestor's actual
    SubSection attribute name and repeat index via m_parent_sub_section/
    m_parent_index), not the section's own nx_name/class name - those don't
    necessarily match the Python attribute name declared on the parent, and
    never included repeat indices at all.
    """
    full_path = section.m_path()  # e.g. "/data/instrument/0/energy_resolution"
    prefix = "/data/"
    if full_path.startswith(prefix):
        return full_path[len(prefix) :]
    return full_path.lstrip("/") if full_path != "/data" else ""


# ---------------------------------------------------------------------------
# NexusParserV2
# ---------------------------------------------------------------------------


class NexusParserV2(MatchingParser):
    """NOMAD parser for NeXus files using generated Python Metainfo.

    Creates one NOMAD entry for the file and one for each NXentry in it.

    Multi-NXentry files use NOMAD's child-archive mechanism: the NOMAD entry
    created for the file is the parent; it is populated with only
    the NXroot attributes (file_name, creator, NeXus_version, ...).
    The `is_mainfile`` method returns the NXentry names as keys for the child
    entries; ``parse`` populates each one using a separate visitor that traverses
    only the NXentry itself.
    """

    creates_children = True

    def is_mainfile(
        self,
        filename: str,
        mime: str,
        buffer: bytes,
        decoded_buffer: str,
        compression: str | None = None,
    ) -> bool | list[str]:
        """Return the names of the NXentry groups; NOMAD creates an entry for each."""
        if not super().is_mainfile(filename, mime, buffer, decoded_buffer, compression):
            return False

        try:
            with h5py.File(filename, "r") as h5file:
                entry_names = sorted(_scan_entries(h5file))
        except Exception:
            return True

        if len(entry_names) == 0:
            return True

        return entry_names

    def parse(
        self,
        mainfile: str,
        archive: EntryArchive,
        logger: Any = None,
        child_archives: dict[str, EntryArchive] | None = None,
    ) -> None:
        logger = logger or get_logger(__name__)
        nxs_fname = "/".join(mainfile.split("/")[6:]) or mainfile

        with h5py.File(mainfile, "r") as h5file:
            self._parse_entries(
                h5file, nxs_fname, archive, logger, child_archives or {}
            )

    def _parse_entries(
        self,
        h5file: h5py.File,
        nxs_fname: str,
        archive: EntryArchive,
        logger: Any,
        child_archives: dict[str, EntryArchive],
    ) -> None:
        """Fill one archive for each NXentry, and one for the file (Root).

        Each visitor reads only its own NXentry, so a file with twice as many
        entries takes twice as long.
        """
        entry_definitions = _scan_entries(h5file)
        entry_names = sorted(entry_definitions)

        if not entry_names:
            logger.warning("no NXentry groups found", mainfile=nxs_fname)
            if archive.metadata is None:
                archive.metadata = EntryMetadata()
            archive.metadata.domain = "nexus"
            return

        # Build entry_name → archive mapping
        entry_archive_map: dict[str, EntryArchive] = {}
        for name in entry_names:
            if name in child_archives:
                entry_archive_map[name] = child_archives[name]
            else:
                logger.warning(
                    "NOMAD created no entry for this NXentry, it is not parsed",
                    target_name=name,
                )

        handler = NexusFileHandler(h5file, is_open=True)
        resolver = NexusSchemaResolver()
        all_sample_refs: dict[str, list[MSection]] = {
            "NXsample": [],
            "NXsubstance": [],
            "NXsample_component": [],
        }

        # One visitor per entry, each traversing only its own entry subtree
        for entry_name, entry_archive in entry_archive_map.items():
            defn = entry_definitions.get(entry_name)
            resolver.clear_node_cache()
            visitor = NomadVisitorV2(
                archive=entry_archive,
                target_entry_name=entry_name,
                entry_definition=defn,
                nxs_fname=nxs_fname,
                logger=logger,
                resolver=resolver,
            )
            handler.process(visitor, start_path=entry_name)

            for cls_name, refs in visitor.sample_class_refs.items():
                all_sample_refs[cls_name].extend(refs)

            self._set_entry_metadata(entry_archive, entry_name, defn, nxs_fname)

            # Chemical formula normalization
            self._normalize_chemical_formula(
                entry_archive, visitor.sample_class_refs, logger
            )

        # Fill the entry for the file itself. Only the NXroot attributes are needed.
        root_visitor = NomadVisitorV2(
            archive=archive,
            target_entry_name="",
            entry_definition=None,
            nxs_fname=nxs_fname,
            logger=logger,
        )
        handler.process(root_visitor, recursive=False)
        self._create_root_entry(
            archive,
            entry_names,
            list(entry_archive_map.values()),
            nxs_fname,
        )
        # Chemical formula normalization across all NXentry archives
        self._normalize_chemical_formula(archive, all_sample_refs, logger)

    def _set_entry_metadata(
        self,
        archive: EntryArchive,
        entry_name: str,
        entry_definition: str | None,
        nxs_fname: str,
    ) -> None:
        if archive.metadata is None:
            archive.metadata = EntryMetadata()
        # Entry name = "{file stem} - {HDF5 NXentry group name}", e.g.
        # "201805_WSe2_arpes - entry". The raw HDF5 group name alone (often just
        # "entry"/"entry1") is identical across countless NeXus files and would
        # make NOMAD's entry list unreadable.
        if archive.metadata.entry_name is None:
            file_stem = os.path.splitext(os.path.basename(nxs_fname))[0]
            archive.metadata.entry_name = f"{file_stem} - {entry_name}"
        # Entry type = Python class name (e.g. "Arpes", "Xps")
        if archive.metadata.entry_type is None:
            cls_name = type(archive.data).__name__ if archive.data is not None else None
            archive.metadata.entry_type = cls_name or (entry_definition or "NeXus")
        archive.metadata.domain = "nexus"
        archive.metadata.readonly = True

    def _create_root_entry(
        self,
        root_archive: EntryArchive,
        entry_names: list[str],
        entry_archives: list[EntryArchive],
        nxs_fname: str,
    ) -> None:
        """Fill the entry for the file, which lists all its NXentry groups."""

        # NomadVisitorV2 (target_entry_name="") already set root_archive.data to a
        # Root() populated with the NXroot HDF5 group's own attributes (file_name,
        # creator, NeXus_version, ...); reuse it instead of overwriting.
        root = root_archive.data if isinstance(root_archive.data, Root) else Root()
        root.m_entry_paths = list(entry_names)
        root_archive.data = root  # type: ignore[assignment]

        if root_archive.metadata is None:
            root_archive.metadata = EntryMetadata()
        file_stem = os.path.splitext(os.path.basename(nxs_fname))[0]
        root_archive.metadata.entry_name = f"{file_stem} (NeXus file)"
        root_archive.metadata.entry_type = "NeXus file"
        root_archive.metadata.domain = "nexus"
        root_archive.metadata.readonly = True

        # The methods are the application classes of the parsed NXentry groups.
        # An NXentry without a known application definition gets the generic
        # Entry class and adds no method.
        methods = sorted(
            {
                type(entry_archive.data).__name__
                for entry_archive in entry_archives
                if entry_archive.data is not None
                and type(entry_archive.data) is not Entry
            }
        )
        if methods:
            if root_archive.results is None:
                root_archive.results = Results()
            if root_archive.results.eln is None:
                root_archive.results.eln = ELN()
            root_archive.results.eln.methods = methods

    def _normalize_chemical_formula(
        self, archive: EntryArchive, sample_refs: dict[str, list], logger: Any
    ) -> None:
        """Derive results.material from sample chemical formula and element information.

        Sources, in order of precedence for the descriptive formula:
        - ``NXsample.chemical_formula``
        - ``NXsample_component.chemical_formula``
        - ``NXsubstance.molecular_formula_hill``
        ``NXsample.atom_types`` contributes additional elements that are merged
        into ``results.material.elements`` alongside any formula-derived elements.
        """
        element_set: set[str] = set()
        chemical_formulas: set[str] = set()

        for sample in sample_refs.get("NXsample", []):
            atom_types = getattr(sample, "atom_types", None)
            if atom_types is not None:
                if isinstance(atom_types, str):
                    atom_types = atom_types.replace(" ", "").split(",")
                for symbol in atom_types:
                    if symbol in chemical_symbols[1:]:
                        element_set.add(symbol)
                    else:
                        logger.warning(
                            f"Ignoring {symbol} as it is not for an element from "
                            "the periodic table"
                        )

            formula = getattr(sample, "chemical_formula", None)
            if formula:
                chemical_formulas.add(str(formula))

        for component in sample_refs.get("NXsample_component", []):
            formula = getattr(component, "chemical_formula", None)
            if formula:
                chemical_formulas.add(str(formula))

        for substance in sample_refs.get("NXsubstance", []):
            formula = getattr(substance, "molecular_formula_hill", None)
            if formula:
                chemical_formulas.add(str(formula))

        if archive.results is None:
            archive.results = Results()

        if not chemical_formulas and not element_set:
            logger.warning("No chemical formula found")
            return

        material = archive.results.material
        if material is None:
            material = archive.results.material = Material()

        if len(chemical_formulas) == 1 and not element_set:
            material.chemical_formula_descriptive = chemical_formulas.pop()
        else:
            if len(chemical_formulas) > 1:
                logger.warning(
                    f"Multiple chemical formulas found: {chemical_formulas}.\n"
                    "Cannot build a comprehensive chemical formula for the entry, "
                    "but will try to extract atomic elements."
                )
            for formula_str in chemical_formulas:
                element_set.update(Formula(formula_str).elements())

            material.elements = sorted(
                (set(material.elements) | element_set) & set(chemical_symbols[1:])
            )

        try:
            if material.chemical_formula_descriptive:
                Formula(material.chemical_formula_descriptive).populate(
                    material, overwrite=True
                )
        except Exception as e:
            logger.warning(
                "Could not normalize chemical formula(s) in Material", exc_info=e
            )
