# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

DEBUG_VALIDATION = False
import os
import re
from collections import defaultdict
from collections.abc import Mapping, MutableMapping, Sequence
from functools import reduce
from operator import getitem
from typing import Any, Literal

if DEBUG_VALIDATION:
    import debugpy  # will connect to debugger if in debug mode
import logging

import h5py
import lxml.etree as ET
import numpy as np

from pynxtools.dataconverter.helpers import (
    Collector,
    ValidationProblem,
    check_reserved_prefix,
    check_reserved_suffix,
    collector,
    convert_data_dict_path_to_hdf5_path,
    convert_nexus_to_caps,
    decode_if_bytes,
    get_custom_attr_path,
    is_valid_data_field,
    is_valid_data_field_hdf,
    is_valid_enum,
    is_valid_enum_hdf,
    path_in_data_dict,
    split_class_and_name_of,
)
from pynxtools.definitions.dev_tools.utils.nxdl_utils import get_nx_namefit
from pynxtools.nexus.handler import NexusFileHandler, NexusVisitor
from pynxtools.nexus.nexus_tree import (
    NexusField,
    NexusGroup,
    NexusNode,
    _select_best_namefit,
    generate_tree_from,
)
from pynxtools.nexus.nxdata import (
    NXdataViolation,
    NXdataViolationKind,
    check_nxdata,
    inspect_nxdata,
)
from pynxtools.nexus.schema_resolver import NexusSchemaResolver, resolve_path
from pynxtools.units import NXUnitSet, ureg

logger = logging.getLogger(__file__)

_NXDATA_VIOLATION_TO_PROBLEM: dict[NXdataViolationKind, ValidationProblem] = {
    NXdataViolationKind.MissingSignalData: ValidationProblem.NXdataMissingSignalData,
    NXdataViolationKind.MissingAxisData: ValidationProblem.NXdataMissingAxisData,
    NXdataViolationKind.AxisShapeMismatch: ValidationProblem.NXdataAxisShapeMismatch,
    NXdataViolationKind.AxesRankMismatch: ValidationProblem.NXdataAxesRankMismatch,
    NXdataViolationKind.IndicesCountMismatch: ValidationProblem.NXdataIndicesCountMismatch,
    NXdataViolationKind.IndicesNotSubset: ValidationProblem.NXdataIndicesNotSubset,
    NXdataViolationKind.AuxSignalShapeMismatch: ValidationProblem.NXdataAuxSignalShapeMismatch,
    NXdataViolationKind.NoSignalConvention: ValidationProblem.NXdataNoSignalConvention,
}

if DEBUG_VALIDATION:
    debugpy.debug_this_thread()
    # set break points like this
    # debugpy.breakpoint()


def build_nested_dict_from(
    mapping: Mapping[str, Any],
) -> Mapping[str, Any]:
    """
    Creates a nested mapping from a `/` separated flat mapping.

    Args:
        mapping (Mapping[str, Any]):
            The mapping to nest.

    Returns:
        Mapping[str, Any]: The nested mapping.
    """

    # Based on
    # https://stackoverflow.com/questions/50607128/
    # creating-a-nested-dictionary-from-a-flattened-dictionary
    def get_from(data_tree, map_list):
        """Iterate nested dictionary"""
        return reduce(getitem, map_list, data_tree)

    # instantiate nested defaultdict of defaultdicts
    def tree():
        return defaultdict(tree)

    def default_to_regular_dict(d):
        """Convert nested defaultdict to regular dict of dicts."""
        if isinstance(d, defaultdict):
            d = {k: default_to_regular_dict(v) for k, v in d.items()}
        return d

    data_tree = tree()

    # iterate input dictionary
    for k, v in mapping.items():
        if v is None:
            continue
        _, *keys, final_key = k.split("/")
        # if final_key.startswith("@") and "/" + "/".join(keys) not in mapping:
        # Don't add attributes if the field is not present
        # continue
        data = get_from(data_tree, keys)
        if not isinstance(data, defaultdict):
            # Deal with attributes for fields
            # Store them in a new key with the name `field_name@attribute_name``
            get_from(data_tree, keys[:-1])[f"{keys[-1]}{final_key}"] = v
        else:
            data[final_key] = v

    return default_to_regular_dict(data_tree)


def is_valid_unit_for_node(
    node: NexusField, unit: str, unit_path: str, hints: dict[str, Any]
) -> None:
    """
    Validate whether a unit string is compatible with the expected unit category for a given NeXus node.

    This function checks if the provided `unit` string matches the expected unit dimensionality
    defined in the node's `unit` field. Special logic is applied for "NX_TRANSFORMATION", where
    the dimensionality depends on the `transformation_type` hint.

    If the unit does not match the expected dimensionality, a validation problem is logged.

    Args:
        node (NexusNode): The node containing unit metadata to validate against.
        unit (str): The unit string to validate (e.g., "m", "eV", "1", "").
        unit_path (str): The path to the unit in the NeXus template, used for logging.
        hints (dict[str, Any]): Additional metadata used during validation. For example,
            hints["transformation_type"] may be used to determine the expected unit category
            if the node represents a transformation.
    """

    # Need to use a list as `NXtransformation` is a special use case
    if node.unit == "NX_TRANSFORMATION":
        # NX_TRANSFORMATIONS is a pseudo unit
        # and can be either an angle, a length or unitless
        # depending on the transformation type.
        if (transformation_type := hints.get("transformation_type")) is not None:
            category_map: dict[str, str] = {
                "translation": "NX_LENGTH",
                "rotation": "NX_ANGLE",
            }
            transformation_type = decode_if_bytes(transformation_type)
            node_unit_category = category_map.get(transformation_type, "NX_UNITLESS")
        else:
            node_unit_category = "NX_UNITLESS"
        log_input = node_unit_category
    else:
        node_unit_category = node.unit
        log_input = None

    unit = decode_if_bytes(unit)

    if NXUnitSet.matches(node_unit_category, unit):
        return

    collector.collect_and_log(
        unit_path, ValidationProblem.InvalidUnit, node, unit, log_input
    )


class ValidationVisitor(NexusVisitor):
    """
    Validate an HDF5 entry group against a NeXus application definition.

    Implements :class:`~pynxtools.nexus.handler.NexusVisitor` so it can be
    driven by :class:`~pynxtools.nexus.handler.NexusFileHandler`.  File
    traversal (including link resolution) is fully delegated to the handler;
    this class only contains schema-resolution and problem-collection logic.

    Hook responsibilities:

    * ``on_group`` - validates the group's NX_class and required child concepts;
      skips nodes outside the target entry.
    * ``on_field`` - validates type, unit, enum, and NXdata constraints;
      records dimension sizes for NXDL symbols into ``_symbol_registry``.
    * ``on_attribute`` - validates attribute type and enum membership.
    * ``on_complete`` - emits ``MissingRequired*`` problems for every required
      concept not encountered during traversal, then checks that all fields
      sharing the same NXDL symbol within a group agree on its size
      (``SymbolSizeMismatch``).
    * ``on_broken_link`` - emits a ``BrokenLink`` problem for soft or external
      links whose target cannot be resolved.  The link type (``h5py.SoftLink``
      vs ``h5py.ExternalLink``) is available via the *link* argument.

    Usage::

        visitor = ValidationVisitor(appdef, entry_name, ignore_undocumented)
        NexusFileHandler(filename).process(visitor)
        is_valid = not collector.has_validation_problems()
    """

    _POSSIBLE_NODE_TYPES: tuple[str, ...] = ("group", "field", "attribute")
    _SKIP_ATTRS: frozenset[str] = frozenset({"NX_class", "units", "target", "custom"})

    def __init__(
        self,
        appdef: str,
        entry_name: str,
        ignore_undocumented: bool = False,
    ) -> None:
        """
        Args:
            appdef: Application definition name (e.g. ``"NXarpes"``).
            entry_name: Absolute HDF5 path of the NXentry to validate
                (e.g. ``"/entry"``).
            ignore_undocumented: When ``True`` undocumented fields and groups
                are silently skipped; only required concepts are checked.
        """
        collector.clear()

        self._resolver = NexusSchemaResolver()
        appdef_node = self._resolver.tree_for(appdef)
        self._tree: NexusNode = appdef_node.search_add_child_for("ENTRY")
        self._appdef_node: NexusNode = appdef_node
        self._entry_name: str = entry_name
        self._ignore_undocumented: bool = ignore_undocumented

        self._required_groups: set[str] = set()
        self._required_entities: set[str] = set()
        self._update_required_concepts("", self._tree)

        # Set in on_group when the NXentry group is first seen; used by
        # is_valid_enum for open-enumeration custom-attribute lookups.
        self._data: h5py.Group | None = None

        # Keyed by group path; maps NXDL symbol name → list of (field_name, size) pairs.
        # Populated in _handle_field; checked in on_complete.
        self._symbol_registry: dict[str, dict[str, list[tuple[str, int]]]] = {}

    # ------------------------------------------------------------------
    # NexusVisitor interface
    # ------------------------------------------------------------------

    def on_group(self, hdf_path: str, hdf_node: h5py.Group) -> None:
        """Validate an HDF5 group and its attributes."""
        rel = self._entry_relative(hdf_path)
        if rel is None:
            return
        if rel == "":
            # This IS the NXentry group — store for is_valid_enum lookups.
            self._data = hdf_node
            return
        self._check_soft_link(rel, hdf_node)
        self._handle_group(rel, hdf_node)
        self._handle_attributes(rel, hdf_node.attrs, hdf_node)

    def on_field(self, hdf_path: str, hdf_node: h5py.Dataset) -> None:
        """Validate an HDF5 dataset (field) and its attributes."""
        rel = self._entry_relative(hdf_path)
        if rel is None or rel == "":
            return
        self._check_soft_link(rel, hdf_node)
        self._handle_field(rel, hdf_node)
        check_reserved_suffix(f"{self._entry_name}/{rel}", hdf_node.parent)
        self._handle_attributes(rel, hdf_node.attrs, hdf_node)

    def on_attribute(
        self,
        hdf_path: str,
        attr_name: str,
        attr_value: Any,
        parent: h5py.Group | h5py.Dataset,
    ) -> None:
        # Attributes are handled inside on_group / on_field via
        # _handle_attributes so that the full attrs dict is available.
        pass

    def on_complete(self, root: h5py.File) -> None:
        """Emit problems for required concepts not seen and for symbol-size mismatches."""
        self._report_missing()
        self._check_symbol_consistency()

    def on_broken_link(self, hdf_path: str, link) -> None:
        """Log a broken soft or external link as a validation problem."""
        rel = self._entry_relative(hdf_path)
        if rel is None:
            return
        target = getattr(link, "path", str(link))
        collector.collect_and_log(
            f"{self._entry_name}/{rel}",
            ValidationProblem.BrokenLink,
            target,
        )

    def _entry_relative(self, hdf_path: str) -> str | None:
        """Return *hdf_path* relative to this entry, or ``None`` if outside.

        Returns ``""`` when *hdf_path* IS the entry itself.
        """
        entry_stripped = self._entry_name.lstrip("/")
        if hdf_path == entry_stripped:
            return ""
        if hdf_path.startswith(entry_stripped + "/"):
            return hdf_path[len(entry_stripped) + 1 :]
        return None

    def _check_soft_link(
        self, rel_path: str, hdf_node: h5py.Group | h5py.Dataset
    ) -> None:
        """Validate the ``@target`` attribute of a direct soft link within the entry.

        If the immediate parent path of *rel_path* contains a soft link to
        *rel_path*'s last component, checks that the node has a ``@target``
        attribute and that it matches the link's target path.
        """
        if self._data is None:
            return
        parts = rel_path.split("/")
        child_name = parts[-1]
        parent_rel = "/".join(parts[:-1]) if len(parts) > 1 else ""
        parent = self._data if parent_rel == "" else self._data.get(parent_rel)
        if parent is None or not isinstance(parent, h5py.Group):
            return
        link = parent.get(child_name, getlink=True)
        if not isinstance(link, h5py.SoftLink):
            return
        target_path = link.path
        full_path = f"{self._entry_name}/{rel_path}"
        if "target" not in hdf_node.attrs:
            collector.collect_and_log(
                full_path,
                ValidationProblem.MissingTargetAttribute,
                None,
            )
        else:
            attr_target = hdf_node.attrs["target"]
            if isinstance(attr_target, bytes):
                attr_target = attr_target.decode()
            if attr_target != target_path:
                collector.collect_and_log(
                    full_path,
                    ValidationProblem.TargetAttributeMismatch,
                    attr_target,
                    target_path,
                )

    # ------------------------------------------------------------------
    # Schema resolution
    # ------------------------------------------------------------------

    def _find_node_for(
        self,
        path: str,
        node_type: Literal["group", "field", "attribute"] | None = None,
        nx_class: str | None = None,
        hint: Literal["axis", "signal"] | None = None,
    ) -> NexusNode | None:
        """Find the NexusNode for *path*, delegating to the schema resolver.

        Uses :meth:`~pynxtools.nexus.schema_resolver.NexusSchemaResolver.node_for_path`
        for resolution and caching, then adds type-conflict detection on top: if the
        path matches a concept of a different type (e.g. a field path that refers to a
        group concept), a validation problem is logged and ``TypeError`` is raised.

        Raises:
            TypeError: If the path matches a concept of a conflicting type.
        """
        if not path:
            return self._tree

        node = self._resolver.node_for_path(
            self._tree, path, node_type=node_type, nx_class=nx_class, hint=hint
        )

        if node is None:
            *parent_parts, last_seg = path.rsplit("/", 1)
            parent_path = parent_parts[0] if parent_parts else ""
            parent_node = (
                self._resolver.node_for_path(self._tree, parent_path)
                if parent_path
                else self._tree
            )
            if parent_node is not None:
                for other_type in self._POSSIBLE_NODE_TYPES:
                    if other_type == node_type:
                        continue
                    other = parent_node.best_child_for(last_seg, node_type=other_type)
                    if other is not None and not other.variadic:
                        collector.collect_and_log(
                            path,
                            ValidationProblem.InvalidNexusTypeForNamedConcept,
                            other,
                            node_type,
                        )
                        raise TypeError(
                            f"The type ('{node_type}') of {path} conflicts with another existing "
                            f"concept {other.get_path()} (which is of type '{other.nx_type}')."
                        )

        return node

    # ------------------------------------------------------------------
    # Required-concept tracking
    # ------------------------------------------------------------------

    def _update_required_concepts(self, path: str, node: NexusNode) -> None:
        """
        Update the sets of required groups and entities based on the current node.

        Args:
            path (str): Current path in the HDF5 tree.
            node (NexusNode): The node to extract required concepts from.
        """
        prefix = f"{path}/" if path else ""

        self._required_groups.update(
            f"{prefix}{grp.lstrip('/')}"
            for grp in node.required_groups(recurse_children=False)
        )
        self._required_entities.update(
            f"{prefix}{ent.lstrip('/')}"
            for ent in node.required_fields_and_attrs_names(recurse_children=False)
        )

    def _variadic_node_exists_for(
        self,
        path: str,
        variadic_name: str,
        node_type: Literal["group", "field", "attribute"] | None = None,
    ) -> bool:
        """Check if a required NXDL concept path *variadic_name* is satisfied by *path*.

        *variadic_name* is a schema-level concept path (e.g. ``"instrument/DETECTOR"``);
        *path* is the actual HDF5 instance path visited (e.g. ``"instrument/detector_1"``).
        Returns ``True`` when the concept at *variadic_name* is variadic and the last
        segment of *path* namefits it.

        Uses :func:`~pynxtools.nexus.schema_resolver.resolve_path` directly on the schema
        tree — deliberately bypassing the resolver cache to avoid mixing NXDL concept
        paths with HDF5 instance paths in the shared cache.
        """

        def _parent_of(p: str) -> str:
            return p.rstrip("/").rsplit("/", 1)[0] if "/" in p.strip("/") else ""

        if _parent_of(variadic_name) != _parent_of(path):
            return False

        # Both `variadic_name` and `path` carry the "@" on their last segment for
        # attributes (e.g. ".../@AXISNAME_indices"), but `resolve_path`/`best_child_for`
        # match against bare concept names (e.g. "AXISNAME_indices") and don't strip
        # it themselves — an unstripped "@" makes both the schema lookup and the
        # namefit comparison fail even for a legitimate variadic match.
        concept_lookup_path = (
            variadic_name.replace("/@", "/")
            if node_type == "attribute"
            else variadic_name
        )
        concept_node = resolve_path(
            self._tree, concept_lookup_path, node_type=node_type
        )
        if concept_node is None or not concept_node.variadic:
            return False

        instance_name = path.rsplit("/", 1)[-1]
        if node_type == "attribute":
            instance_name = instance_name.removeprefix("@")

        return (
            get_nx_namefit(
                instance_name,
                concept_node.name,
                concept_node.name_type == "any",
                concept_node.name_type == "partial",
            )
            >= 0
        )

    def _remove_from_req_groups(self, path: str) -> None:
        """
        Remove a path from the set of required groups, accounting for variadic nodes.

        Args:
            path (str): The path to remove.
        """
        if path in self._required_groups:
            self._required_groups.remove(path)
        else:
            # Check if a variadic required group exists
            for grp in list(self._required_groups):
                if self._variadic_node_exists_for(path, grp, node_type="group"):
                    self._required_groups.remove(grp)

    def _remove_from_req_entities(self, path: str):
        """
        Remove a path from the set of required entities (fields/attributes),
        accounting for variadic nodes.

        Args:
            path (str): The path to remove.
        """
        if path in self._required_entities:
            self._required_entities.remove(path)
        else:
            for ent in list(self._required_entities):
                node_type: Literal["attribute", "field"] = (
                    "attribute" if "@" in ent else "field"
                )
                clean_path = (
                    path.rstrip("/@units")
                    if path.endswith("@units") and ent.endswith("@units")
                    else path
                )
                clean_ent = (
                    ent.rstrip("/@units")
                    if path.endswith("@units") and ent.endswith("@units")
                    else ent
                )
                if self._variadic_node_exists_for(
                    clean_path, clean_ent, node_type=node_type
                ):
                    self._required_entities.remove(ent)

    # ------------------------------------------------------------------
    # HDF5 handlers
    # ------------------------------------------------------------------

    def _is_canonical_path(self, rel_path: str) -> bool:
        """Return ``True`` if *rel_path* does not pass through any soft link ancestor.

        Suppresses undocumented-node warnings for nodes reachable only via a link.
        """
        if self._data is None:
            return True
        parts = rel_path.split("/")
        for depth in range(1, len(parts) + 1):
            ancestor_path = "/".join(parts[:depth])
            parent_path = "/".join(parts[: depth - 1]) if depth > 1 else None
            if parent_path is not None:
                parent = self._data.get(parent_path)
            else:
                parent = self._data
            if parent is not None and isinstance(parent, h5py.Group):
                child_name = parts[depth - 1]
                link = parent.get(child_name, getlink=True)
                if isinstance(link, h5py.SoftLink):
                    return False
        return True

    def _has_breakpoint_at(self, rel_path: str, include_self: bool = False) -> bool:
        """Return ``True`` if any ancestor of *rel_path* within the NXentry is
        an NXcollection or lacks an NX_class attribute.

        *rel_path* is a slash-separated path relative to the NXentry, e.g.
        ``"identified_calibration/identifier_1"``.  Each *ancestor* component
        (not the leaf itself, unless *include_self* is ``True``) is looked up in
        ``self._data`` (the NXentry group) so that soft-link paths are walked by
        their link path, not by the target's actual parent chain.

        Dataset ancestors are skipped (they have no NX_class themselves).

        Args:
            rel_path: Path relative to the NXentry to check.
            include_self: When ``True``, also check the node at *rel_path*
                itself (useful for attribute-owner groups).
        """
        if self._data is None:
            return False
        parts = rel_path.split("/")
        upper = len(parts) + 1 if include_self else len(parts)
        # Walk from outermost ancestor up to (but not including) the node itself,
        # or including it when include_self=True.
        for depth in range(1, upper):
            ancestor_path = "/".join(parts[:depth])
            ancestor = self._data.get(ancestor_path)
            if ancestor is None:
                return True
            if isinstance(ancestor, h5py.Dataset):
                continue
            nx_class = decode_if_bytes(ancestor.attrs.get("NX_class"))
            if nx_class == "NXcollection" or nx_class is None:
                return True
        return False

    def _handle_group(self, path: str, group: h5py.Group) -> None:
        """
        Handle validation logic for HDF5 groups.

        Args:
            path (str): Relative HDF5 path to the group.
            group (h5py.Group): The group object.
        """
        full_path = f"{self._entry_name}/{path}"
        check_reserved_prefix(full_path, self._appdef_node.name, "group")

        nx_class = decode_if_bytes(group.attrs.get("NX_class"))
        if not nx_class:
            if not self._ignore_undocumented and self._is_canonical_path(path):
                collector.collect_and_log(
                    full_path, ValidationProblem.MissingNXclass, None
                )
            return

        try:
            node = self._find_node_for(
                path,
                node_type="group",
                nx_class=nx_class,
            )
        except TypeError:
            return

        if node is None:
            if not self._ignore_undocumented and self._is_canonical_path(path):
                collector.collect_and_log(
                    full_path, ValidationProblem.MissingDocumentation, None
                )
            return

        if node.nx_type != "group":
            # In case a field was accidentally linked to a group.
            collector.collect_and_log(full_path, ValidationProblem.ExpectedField, None)
            return

        self._update_required_concepts(path, node)
        self._remove_from_req_groups(path)

        if node.has_nxcollection_parent():
            # NXcollection found in parents, stop checking
            return

        if node.nx_class == "NXdata":
            self._handle_nxdata(path, group)

    def _handle_nxdata(self, path: str, group: h5py.Group) -> None:
        """Validate an NXdata group: signal, axes, aux signals, and AXISNAME_indices."""
        info = inspect_nxdata(group)

        # All structural NXdata violations via check_nxdata (uniform loop).
        # Runs before the @signal guard so MissingSignalData is always reported.
        for violation in check_nxdata(group, info):
            problem = _NXDATA_VIOLATION_TO_PROBLEM.get(violation.kind)
            if problem is not None:
                collector.collect_and_log(violation.subject, problem, violation.message)

        # Validate NXdata-specific attributes against the schema
        nxdata_attr_names = ("signal", "auxiliary_signals", "axes")
        data_attrs = {k: group.attrs[k] for k in nxdata_attr_names if k in group.attrs}
        self._handle_attributes(path, data_attrs, group)

        # Schema validation for signal/axis fields only when @signal is explicitly set (v3).
        # Groups without @signal are skipped here — on_field covers their fields normally.
        # Avoids false-positive v1/v2 signal detection contaminating the resolver cache.
        if group.attrs.get("signal") is None or info.signal is None:
            return

        self._handle_field(f"{path}/{info.signal_name}", info.signal, hint="signal")
        seen_axes: set[str] = set()
        for ax_list in info.axes:
            for ax_ds in ax_list:
                ax_name = ax_ds.name.split("/")[-1]
                if ax_name not in seen_axes:
                    seen_axes.add(ax_name)
                    self._handle_field(f"{path}/{ax_name}", ax_ds, hint="axis")

    def _handle_field(
        self,
        path: str,
        dataset: h5py.Dataset,
        hint: Literal["axis", "signal"] | None = None,
    ) -> None:
        """
        Validate an HDF5 dataset (NeXus field) against the schema tree.

        Args:
            path (str): Path to the dataset.
            dataset (h5py.Dataset): Dataset object.
            hint (str):
                If the field is in an NXdata group, this is used to figure out
                if it is an AXISNAME or a DATA.
        """
        full_path = f"{self._entry_name}/{path}"

        if self._has_breakpoint_at(path):
            return

        check_reserved_prefix(full_path, self._appdef_node.name, "field")

        try:
            node = self._find_node_for(path, node_type="field", hint=hint)
        except TypeError:
            return

        if node is None:
            if not self._ignore_undocumented and self._is_canonical_path(path):
                collector.collect_and_log(
                    full_path, ValidationProblem.MissingDocumentation, None
                )
            return

        if node.nx_type != "field":
            # In case a group was accidentally linked to a field.
            collector.collect_and_log(
                full_path,
                ValidationProblem.ExpectedGroup,
                None,
            )
            return

        self._update_required_concepts(path, node)
        self._remove_from_req_entities(path)

        if node.has_nxcollection_parent():
            # NXcollection found in parents, stop checking
            return

        is_valid_data_field_hdf(
            dataset,
            node.dtype,
            full_path,
        )

        is_valid_enum_hdf(
            dataset,
            node.items,
            node.open_enum,
            full_path,
            self._data,
        )

        units = decode_if_bytes(dataset.attrs.get("units"))
        units_path = f"{full_path}/@units"
        if node.unit is not None:
            self._remove_from_req_entities(f"{path}/@units")
            if node.unit != "NX_UNITLESS":
                if units is None:
                    collector.collect_and_log(
                        full_path, ValidationProblem.MissingUnit, node.unit
                    )
                    return
            hints: dict[str, Any] = {}
            # Special case: NX_TRANSFORMATION unit depends on `@transformation_type` attribute
            if (
                transformation_type := dataset.attrs.get("transformation_type")
            ) is not None:
                hints = {"transformation_type": transformation_type}
            is_valid_unit_for_node(node, units, units_path, hints)
        elif units is not None:
            if not self._ignore_undocumented and self._is_canonical_path(path):
                collector.collect_and_log(
                    units_path,
                    ValidationProblem.UnitWithoutDocumentation,
                    units,
                )

        # Record actual dimension sizes for any NXDL symbols on this field so
        # that cross-field consistency can be checked in on_complete.
        if node.dim_symbols is not None and len(node.dim_symbols) == dataset.ndim:
            group_path = path.rsplit("/", 1)[0] if "/" in path else ""
            field_name = path.rsplit("/", 1)[-1]
            sym_map = self._symbol_registry.setdefault(group_path, {})
            for dim_idx, sym in enumerate(node.dim_symbols):
                if sym is not None:
                    sym_map.setdefault(sym, []).append(
                        (field_name, dataset.shape[dim_idx])
                    )

    def _check_symbol_consistency(self) -> None:
        """Warn when fields in the same group disagree on a shared NXDL symbol size."""
        for group_path, sym_map in self._symbol_registry.items():
            for sym_name, field_sizes in sym_map.items():
                field_to_size: dict[str, int] = dict(field_sizes)
                if len(set(field_to_size.values())) > 1:
                    collector.collect_and_log(
                        f"{self._entry_name}/{group_path}"
                        if group_path
                        else self._entry_name,
                        ValidationProblem.SymbolSizeMismatch,
                        sym_name,
                        field_to_size,
                    )

    def _handle_attributes(
        self,
        path: str,
        attrs: h5py.AttributeManager,
        parent_obj: h5py.Group | h5py.Dataset,
    ) -> None:
        """
        Validate attributes on a given HDF5 object.

        Args:
            path (str): Path to the object the attributes belong to.
            attrs (h5py.AttributeManager): The attributes collection.
            parent_obj (Union[h5py.Group, h5py.Dataset])): Parent object of these attributes.
        """
        for attr_name in attrs:
            if attr_name in self._SKIP_ATTRS or attr_name.endswith("_custom"):
                # Ignore special attrs
                continue

            full_path = f"{self._entry_name}/{path}/@{attr_name}"

            if self._has_breakpoint_at(path, include_self=True):
                continue

            check_reserved_prefix(full_path, self._appdef_node.name, "attribute")

            try:
                node = self._find_node_for(f"{path}/{attr_name}", node_type="attribute")
            except TypeError:
                return

            if node is None:
                if not self._ignore_undocumented and self._is_canonical_path(path):
                    collector.collect_and_log(
                        full_path,
                        ValidationProblem.MissingDocumentation,
                        None,
                    )
                continue

            self._remove_from_req_entities(f"{path}/@{attr_name}")

            if node.has_nxcollection_parent():
                # NXcollection found in parents, stop checking
                return

            attr_data = decode_if_bytes(attrs.get(attr_name))

            is_valid_data_field(
                attr_data,
                node.dtype,
                full_path,
            )

            is_valid_enum(
                attr_data,
                node.items,
                node.open_enum,
                full_path,
                parent_obj,
            )

    def _report_missing(self) -> None:
        """Emit validation problems for all required concepts not found during traversal."""
        for req_concept in sorted(self._required_groups):
            collector.collect_and_log(
                f"{self._entry_name}/{req_concept}",
                ValidationProblem.MissingRequiredGroup,
                None,
            )

        for req_concept in sorted(self._required_entities):
            if any(req_concept.startswith(grp + "/") for grp in self._required_groups):
                continue
            if "@" in req_concept:
                # Suppress attribute if its parent field is itself missing —
                # fixing the field implicitly fixes the attribute.
                # Use the exact parent path (before "/@") to avoid false matches
                # where one field name is a prefix of another
                # (e.g. "sensor/@attr" vs "my_sensor/@attr").
                if req_concept.rsplit("/@", 1)[0] in self._required_entities:
                    continue
                collector.collect_and_log(
                    f"{self._entry_name}/{req_concept}",
                    ValidationProblem.MissingRequiredAttribute,
                    None,
                )
            else:
                collector.collect_and_log(
                    f"{self._entry_name}/{req_concept}",
                    ValidationProblem.MissingRequiredField,
                    None,
                )


def validate_hdf_group_against(
    appdef: str,
    data: h5py.Group,
    filename: str,
    ignore_undocumented: bool = False,
) -> bool:
    """
    Validate an HDF5 group against the NeXus tree for the application definition *appdef*.

    Args:
        appdef: The application definition name.
        data: The h5py entry group to validate.
        filename: Path to the HDF5 file (used for link resolution).
        ignore_undocumented: If True, skip undocumented concepts and only check
            that required concepts are present.

    Returns:
        True if the group is valid, False otherwise.
    """
    visitor = ValidationVisitor(appdef, data.name, ignore_undocumented)
    NexusFileHandler(filename).process(visitor)
    return not collector.has_validation_problems()


def validate_dict_against(
    appdef: str,
    mapping: MutableMapping[str, Any],
    ignore_undocumented: bool = False,
    verbose: bool = True,
) -> bool:
    """
    Validates a mapping against the NeXus tree for application definition `appdef`.

    Args:
        appdef (str): The appdef name to validate against.
        mapping (MutableMapping[str, Any]):
            The mapping containing the data to validate.
            This should be a dict of `/` separated paths elements.
            Attributes are denoted with `@` in front of the last element.
        ignore_undocumented (bool, optional):
            Ignore all undocumented keys in the verification
            and just check if the required fields are properly set.
            Defaults to False.
        verbose (bool, optional):
            Log all INFO messages. If False, the INFO message about a value
            outside an open enumeration that has custom=True is not logged.
            Warnings are always logged. Defaults to True.

    Returns:
        bool: True if the mapping is valid according to `appdef`, False otherwise.
    """

    def get_variations_of(node: NexusNode, keys: Mapping[str, Any]) -> list[str]:
        variations = []

        prefix = f"{'@' if node.nx_type == 'attribute' else ''}"
        if not node.variadic:
            if f"{prefix}{node.name}" in keys:
                variations += [node.name]
            elif (
                hasattr(node, "nx_class")
                and f"{convert_nexus_to_caps(node.nx_class)}[{node.name}]" in keys
            ):
                variations += [f"{convert_nexus_to_caps(node.nx_class)}[{node.name}]"]

            # Also add all variations like CONCEPT[node.name] for inherited concepts
            inherited_names = []
            for elem in node.inheritance:
                inherited_name = elem.attrib.get("name")
                if not inherited_name:
                    inherited_name = elem.attrib.get("type")[2:].upper()
                if inherited_name.startswith("NX"):
                    inherited_name = inherited_name[2:].upper()
                inherited_names += [inherited_name]
            for name in set(inherited_names):
                if f"{prefix}{name}[{prefix}{node.name}]" in keys:
                    variations += [f"{prefix}{name}[{prefix}{node.name}]"]

            return variations

        for key in keys:
            concept_name, instance_name = split_class_and_name_of(key)

            if node.nx_type == "attribute":
                # Remove the starting @ from attributes
                if concept_name:
                    concept_name = (
                        concept_name[1:]
                        if concept_name.startswith("@")
                        else concept_name
                    )

                instance_name = (
                    instance_name[1:]
                    if instance_name.startswith("@")
                    else instance_name
                )

            if not concept_name or concept_name != node.name:
                continue

            name_any = node.name_type == "any"
            name_partial = node.name_type == "partial"

            if (
                get_nx_namefit(instance_name, node.name, name_any, name_partial) >= 0
                and key not in node.parent.get_all_direct_children_names()
            ):
                variations.append(key)

            if not variations:
                collector.collect_and_log(
                    concept_name, ValidationProblem.FailedNamefitting, keys
                )
        return variations

    def get_field_attributes(name: str, keys: Mapping[str, Any]) -> Mapping[str, Any]:
        prefix = f"{name}@"
        return {
            # Preserve everything after the field name, keeping '@attr[@attr]' or '@attr'
            k[len(prefix) - 1 :]: v
            for k, v in keys.items()
            if k.startswith(prefix)
        }

    def handle_nxdata(node: NexusGroup, keys: Mapping[str, Any], prev_path: str):
        resolved_keys = _follow_link(keys, prev_path)
        signal = resolved_keys.get("@signal")
        aux_signals = decode_if_bytes(resolved_keys.get("@auxiliary_signals", []))
        if isinstance(aux_signals, str):
            aux_signals = [aux_signals]
        axes = decode_if_bytes(resolved_keys.get("@axes", []))
        if isinstance(axes, str):
            axes = [axes]

        def _collect_violations() -> list[NXdataViolation]:
            """Pure structural NXdata constraint checks for the dict/template path (v3 only)."""
            if signal is None:
                return []  # dict path: unprovided NXdata groups are normal in templates
            viol: list[NXdataViolation] = []
            data_key = (
                f"DATA[{signal}]" if f"DATA[{signal}]" in resolved_keys else signal
            )
            data = resolved_keys.get(data_key)

            if data is None:
                viol.append(
                    NXdataViolation(
                        kind=NXdataViolationKind.MissingSignalData,
                        message=f"@signal='{signal}' but no data found in the NXdata group.",
                        subject=f"{prev_path}/{signal}",
                    )
                )
                return viol

            # Rule 1: @axes length must equal signal rank
            if isinstance(data, np.ndarray) and len(axes) != data.ndim:
                viol.append(
                    NXdataViolation(
                        kind=NXdataViolationKind.AxesRankMismatch,
                        message=(
                            f"@axes has {len(axes)} entries but signal "
                            f"'{signal}' has rank {data.ndim}."
                        ),
                        subject=f"{prev_path}@axes",
                    )
                )

            # Auxiliary signal shape must match primary signal shape
            if isinstance(data, np.ndarray):
                for aux in aux_signals:
                    aux_key = f"DATA[{aux}]" if f"DATA[{aux}]" in resolved_keys else aux
                    aux_data = resolved_keys.get(aux_key)
                    if (
                        isinstance(aux_data, np.ndarray)
                        and aux_data.shape != data.shape
                    ):
                        viol.append(
                            NXdataViolation(
                                kind=NXdataViolationKind.AuxSignalShapeMismatch,
                                message=(
                                    f"Auxiliary signal '{aux}' has shape {aux_data.shape} "
                                    f"but signal '{signal}' has shape {data.shape}; "
                                    f"they must be equal."
                                ),
                                subject=f"{prev_path}/{aux}",
                            )
                        )

            # FIELDNAME_errors shape must match shape of its associated field
            for err_base in (signal, *aux_signals, *[a for a in axes if a != "."]):
                err_key = f"{err_base}_errors"
                if err_key not in resolved_keys:
                    continue
                err_data = resolved_keys.get(err_key)
                ref_key = (
                    f"DATA[{err_base}]"
                    if f"DATA[{err_base}]" in resolved_keys
                    else err_base
                )
                ref_data = resolved_keys.get(ref_key)
                if (
                    isinstance(err_data, np.ndarray)
                    and isinstance(ref_data, np.ndarray)
                    and err_data.shape != ref_data.shape
                ):
                    viol.append(
                        NXdataViolation(
                            kind=NXdataViolationKind.AxisShapeMismatch,
                            message=(
                                f"'{err_key}' has shape {err_data.shape} but '{err_base}' "
                                f"has shape {ref_data.shape}; errors must match field shape."
                            ),
                            subject=f"{prev_path}/{err_key}",
                        )
                    )

            # Per-axis rules 2, 5, 6
            for i, axis in enumerate(axes):
                if axis == ".":
                    continue
                raw_index = resolved_keys.get(f"@{axis}_indices", i)
                if isinstance(raw_index, (list, np.ndarray)):
                    idx_list = [int(v) for v in np.asarray(raw_index).ravel()]
                else:
                    idx_list = [int(raw_index)]
                axis_key = (
                    f"AXISNAME[{axis}]"
                    if f"AXISNAME[{axis}]" in resolved_keys
                    else axis
                )
                axis_data = resolved_keys.get(axis_key)
                if axis_data is None:
                    viol.append(
                        NXdataViolation(
                            kind=NXdataViolationKind.MissingAxisData,
                            message=f"@axes references axis '{axis}' which has no data.",
                            subject=f"{prev_path}/{axis}",
                        )
                    )
                    continue
                if isinstance(data, np.ndarray) and isinstance(axis_data, np.ndarray):
                    if len(idx_list) != axis_data.ndim:
                        viol.append(
                            NXdataViolation(
                                kind=NXdataViolationKind.IndicesCountMismatch,
                                message=(
                                    f"@{axis}_indices has {len(idx_list)} value(s) but "
                                    f"'{axis}' has rank {axis_data.ndim}; must be equal."
                                ),
                                subject=f"{prev_path}@{axis}_indices",
                            )
                        )
                    else:
                        if i not in idx_list and f"@{axis}_indices" in resolved_keys:
                            viol.append(
                                NXdataViolation(
                                    kind=NXdataViolationKind.IndicesNotSubset,
                                    message=(
                                        f"'{axis}' at position {i} in @axes but "
                                        f"@{axis}_indices={idx_list} does not include {i}."
                                    ),
                                    subject=f"{prev_path}@{axis}_indices",
                                )
                            )
                        for dim_i, data_dim in enumerate(idx_list):
                            if data_dim < data.ndim:
                                expected = data.shape[data_dim]
                                actual = axis_data.shape[dim_i]
                                if actual != expected and actual != expected + 1:
                                    viol.append(
                                        NXdataViolation(
                                            kind=NXdataViolationKind.AxisShapeMismatch,
                                            message=(
                                                f"'{axis}'.shape[{dim_i}]={actual} does not "
                                                f"match signal dimension {data_dim} "
                                                f"(expected {expected} or {expected + 1})."
                                            ),
                                            subject=f"{prev_path}/{axis}",
                                        )
                                    )
            return viol

        # Emit all structural violations via uniform mapping
        for violation in _collect_violations():
            problem = _NXDATA_VIOLATION_TO_PROBLEM.get(violation.kind)
            if problem is not None:
                collector.collect_and_log(violation.subject, problem, violation.message)

        # Add the signal, axis and NXdata attribute concepts to the tree, so that
        # recurse_tree validates them.
        if signal is not None:
            data_key = (
                f"DATA[{signal}]" if f"DATA[{signal}]" in resolved_keys else signal
            )
            if resolved_keys.get(data_key) is not None:
                data_node = node.search_add_child_for_multiple((signal, "DATA"))
                data_bc_node = node.search_add_child_for("DATA")
                if not any(
                    elem is data_bc_node.inheritance[0]
                    for elem in data_node.inheritance
                ):
                    data_node.inheritance.append(data_bc_node.inheritance[0])
                for child in data_node.get_all_direct_children_names():
                    data_node.search_add_child_for(child)
            for attr in ("signal", "auxiliary_signals", "axes"):
                node.search_add_child_for(attr)
            for axis in axes:
                if axis == ".":
                    continue
                axis_key = (
                    f"AXISNAME[{axis}]"
                    if f"AXISNAME[{axis}]" in resolved_keys
                    else axis
                )
                if resolved_keys.get(axis_key) is None:
                    continue
                axis_node = node.search_add_child_for_multiple((axis, "AXISNAME"))
                axis_bc_node = node.search_add_child_for("AXISNAME")
                if not any(
                    elem is axis_bc_node.inheritance[0]
                    for elem in axis_node.inheritance
                ):
                    axis_node.inheritance.append(axis_bc_node.inheritance[0])
                for child in axis_node.get_all_direct_children_names():
                    axis_node.search_add_child_for(child)

        # `handle_group` expects group links to be resolved, `handle_field` does not.
        recurse_tree(
            node,
            {
                key: keys[key] if _is_field_link(keys.get(key), value) else value
                for key, value in resolved_keys.items()
            },
            prev_path=prev_path,
        )

    def handle_group(node: NexusGroup, keys: Mapping[str, Any], prev_path: str):
        variants = get_variations_of(node, keys)

        if node.parent_of:
            for child in node.parent_of:
                variants += get_variations_of(child, keys)
        if (
            not variants
            and node.optionality == "required"
            and node.nx_type in missing_type_err
        ):
            collector.collect_and_log(
                f"{prev_path}/{node.name}",
                missing_type_err.get(node.nx_type),
                None,
            )
            return

        for variant in variants:
            variant_path = remove_from_not_visited(f"{prev_path}/{variant}")
            if variant in [node.name for node in node.parent_of]:
                # Don't process if this is actually a sub-variant of this group
                continue
            nx_class, _ = split_class_and_name_of(variant)
            if variant.endswith("target"):
                # We need to do this for cases where the target was added automatically,
                # but the group was incorrectly linked to a field.
                continue
            if not isinstance(keys[variant], Mapping):
                # Groups should have sub-elements

                collector.collect_and_log(
                    variant_path,
                    ValidationProblem.InvalidNexusTypeForNamedConcept,
                    node,
                    "field",
                )
                collector.collect_and_log(
                    variant_path,
                    ValidationProblem.ExpectedGroup,
                    None,
                )
                collector.collect_and_log(
                    variant_path,
                    ValidationProblem.KeyToBeRemoved,
                    "field",
                )
                keys_to_remove.append(variant_path)

                # If this is the only variant of a required group, that group is not supplied.
                if (
                    len(variants) == 1
                    and node.optionality == "required"
                    and node.nx_type in missing_type_err
                ):
                    collector.collect_and_log(
                        f"{prev_path}/{node.name}",
                        missing_type_err.get(node.nx_type),
                        None,
                    )

                # Additionally remove all associated sub-keys.
                for sub_key in mapping.keys():
                    if sub_key.startswith(f"{variant_path}/"):
                        name = sub_key.split(f"{variant_path}/")[-1]
                        collector.collect_and_log(
                            sub_key,
                            ValidationProblem.KeyToBeRemoved,
                            "attribute" if name.startswith("@") else "group",
                        )
                        keys_to_remove.append(sub_key)
                        remove_from_not_visited(sub_key)

                continue

            if node.nx_class == "NXdata":
                handle_nxdata(node, keys[variant], prev_path=variant_path)
            elif node.nx_class == "NXcollection":
                return
            else:
                variant_keys = _follow_link(keys[variant], variant_path)
                recurse_tree(node, variant_keys, prev_path=variant_path)

    def remove_from_not_visited(path: str) -> str:
        if path in not_visited:
            not_visited.remove(path)
        return path

    def _is_field_link(value: Any, resolved_value: Any) -> bool:
        """Return True if `value` is a link entry that points to a field."""
        if not isinstance(value, Mapping) or "link" not in value:
            return False
        return (
            not isinstance(resolved_value, Mapping)
            or "compress" in resolved_value
            or "link" in resolved_value
        )

    def _apply_link_shape(value: Any, shape: Any) -> Any:
        """
        Select `shape` from a linked field value, as the writer does for a
        virtual dataset.

        Raises:
            IndexError: If `shape` does not fit the linked field.
        """
        if isinstance(value, Mapping):
            return value
        # The writer stores a selection without dimensions with shape (1,).
        return np.atleast_1d(np.asarray(value)[shape])

    def _follow_link(keys: Mapping[str, Any] | None, prev_path: str) -> Any | None:
        """
        Resolves internal dictionary "links" by replacing any keys containing a
        {"link": "/path/to/target"} structure with the actual referenced content.
        If the structure has a "shape", only that selection of the content is used.

        Note that the keys are only replaced in copies of the incoming keys, NOT in
        the global mapping. That is, links are resolved for checking, but we still write
        links into the HDF5 file.

        This function traverses the mapping and recursively resolves any keys that
        contain a "link" to another path (relative to the global template).
        If the link cannot be resolved or its "shape" does not fit the target, the
        issue is logged and the key is removed.

        Args:
            keys (Optional[Mapping[str, Any]]): The dictionary structure to process.
                May be None or a non-dict value, in which case it's returned as-is.
            prev_path (str): The path leading up to the current `keys` context, used
                for logging and error reporting.

        Returns:
            Optional[Any]: A dictionary with resolved links, the original value if
            `keys` is not a dict, or None if `keys` is None.
        """
        if keys is None:
            return None

        if not isinstance(keys, dict):
            return keys

        # Only keys of this level are replaced, added or removed below, so a shallow copy
        # keeps `keys` unchanged; a deep copy would also copy every array of the subtree,
        # once per group level.
        resolved_keys = dict(keys)
        for key, value in keys.copy().items():
            if isinstance(value, dict) and "link" in value:
                link_value = value["link"]
                key_path = f"{prev_path}/{key}" if prev_path else key

                # Virtual datasets: link is a list of "filepath:hdfpath" sources.
                # The VDS assembly is performed by the writer; nothing to resolve here.
                if isinstance(link_value, list):
                    continue

                link_key = None  # Track is linked path exists
                file_path = None
                if re_groups := re.match(r"^(.+\.(?:nxs|h5|hdf5)):(.+)$", link_value):
                    file_path, link_path = re_groups.groups()[0:2]
                else:
                    link_path = link_value

                # Allow link path with and without leading /
                link_path = link_path[1:] if link_path.startswith("/") else link_path

                # External link resolution (file_path:link_path)
                if ":" in link_value:

                    def get_node(_, obj):
                        if obj.name[1:] == link_path:
                            return obj
                        return None

                    if not os.path.isfile(file_path):
                        collector.collect_and_log(
                            key_path,
                            ValidationProblem.ExternalLinkedFileNotFound,
                            file_path,
                        )
                    else:
                        link_key = link_path  # activate flag
                        with h5py.File(file_path, "r") as hdf_file:
                            ext_node = hdf_file.visititems(get_node)

                            if ext_node is not None and isinstance(
                                ext_node, h5py.Dataset
                            ):
                                dataset = decode_if_bytes(ext_node[()])

                                # Resolve external field links to the dataset value so field
                                # validation does not treat link dicts as groups.
                                resolved_keys[key] = dataset
                            else:
                                link_key = None  # Clean up keys

                            # For groups no need to check the external Group type and content

                # Internal link resolution
                else:
                    current_keys = nested_keys
                    for path_elem in link_path.split("/"):
                        link_key = None
                        for dict_path_elem in current_keys:
                            _, hdf_name = split_class_and_name_of(dict_path_elem)
                            if hdf_name == path_elem:
                                link_key = hdf_name
                                current_keys = current_keys[dict_path_elem]
                                break

                if link_key is None:
                    collector.collect_and_log(
                        key_path, ValidationProblem.BrokenLink, value["link"]
                    )
                    collector.collect_and_log(
                        key_path,
                        ValidationProblem.KeyToBeRemoved,
                        "key",
                    )
                    keys_to_remove.append(key_path)
                    keys_to_remove.append(f"{key_path}/@target")
                    del resolved_keys[key]
                else:
                    if not file_path:  # exclude external link
                        resolved_keys[key] = current_keys

                    if "shape" in value:
                        try:
                            resolved_keys[key] = _apply_link_shape(
                                resolved_keys[key], value["shape"]
                            )
                        except IndexError:
                            collector.collect_and_log(
                                key_path,
                                ValidationProblem.InvalidLinkShape,
                                value["shape"],
                                value["link"],
                            )
                            collector.collect_and_log(
                                key_path,
                                ValidationProblem.KeyToBeRemoved,
                                "key",
                            )
                            keys_to_remove.append(key_path)
                            keys_to_remove.append(f"{key_path}/@target")
                            del resolved_keys[key]
                            continue

                    if f"{key_path}/@target" not in mapping:
                        # Target attribute added automatically
                        mapping[f"{key_path}/@target"] = value["link"]
                        resolved_keys[f"{key}@target"] = value["link"]
                    else:
                        attr_target = mapping[f"{key_path}/@target"]
                        remove_from_not_visited(f"{key_path}/@target")
                        target_path = value["link"]
                        if attr_target != target_path:
                            collector.collect_and_log(
                                key_path,
                                ValidationProblem.TargetAttributeMismatch,
                                attr_target,
                                target_path,
                            )

        return resolved_keys

    def handle_field(node: NexusNode, keys: Mapping[str, Any], prev_path: str):
        full_path = f"{prev_path}/{node.name}"
        variants = get_variations_of(node, keys)
        if (
            not variants
            and node.optionality == "required"
            and node.nx_type in missing_type_err
        ):
            collector.collect_and_log(
                full_path, missing_type_err.get(node.nx_type), None
            )
            return

        for variant in variants:
            variant_path = remove_from_not_visited(f"{prev_path}/{variant}")

            variant_value = keys[variant]
            is_link_value = (
                isinstance(variant_value, Mapping) and "link" in variant_value
            )
            if is_link_value:
                resolved_link = _follow_link({variant: variant_value}, prev_path)
                if (
                    not isinstance(resolved_link, Mapping)
                    or variant not in resolved_link
                ):
                    continue
                variant_value = resolved_link[variant]

            if isinstance(variant_value, Mapping) and "link" in variant_value:
                # Multi-source VDS link (list) - _follow_link deliberately leaves it
                # unresolved, so accept it rather than flag it as an invalid struct.
                continue

            if (
                isinstance(variant_value, Mapping)
                and not all(k.startswith("@") for k in variant_value)
                and "compress" not in list(variant_value.keys())
            ):
                # A field should not have a dict of keys that are _not_ all attributes,
                # i.e. there should be no sub-fields or sub-groups.
                collector.collect_and_log(
                    variant_path,
                    ValidationProblem.InvalidNexusTypeForNamedConcept,
                    node,
                    "group",
                )

                collector.collect_and_log(
                    variant_path,
                    ValidationProblem.ExpectedField,
                    None,
                )
                collector.collect_and_log(
                    variant_path,
                    ValidationProblem.KeyToBeRemoved,
                    "group",
                )
                keys_to_remove.append(variant_path)

                # If this is the only variant of a required field, that field is not supplied.
                if (
                    len(variants) == 1
                    and node.optionality == "required"
                    and node.nx_type in missing_type_err
                ):
                    collector.collect_and_log(
                        full_path, missing_type_err.get(node.nx_type), None
                    )

                # Additionally remove all associated sub-keys.
                for sub_key in mapping.keys():
                    if sub_key.startswith(f"{variant_path}/"):
                        name = sub_key.split(f"{variant_path}/")[-1]
                        collector.collect_and_log(
                            sub_key,
                            ValidationProblem.KeyToBeRemoved,
                            "attribute" if name.startswith("@") else "field",
                        )
                        keys_to_remove.append(sub_key)
                        remove_from_not_visited(sub_key)

                continue

            if node.optionality == "required" and isinstance(variant_value, Mapping):
                # Check if all fields in the dict are actual attributes (startswith @)
                all_attrs = True
                for entry in variant_value:
                    if not entry.startswith("@"):
                        all_attrs = False
                        break
                if all_attrs:
                    collector.collect_and_log(
                        variant_path, missing_type_err.get(node.nx_type), None
                    )
                    collector.collect_and_log(
                        variant_path,
                        ValidationProblem.AttributeForNonExistingConcept,
                        "field",
                    )
                    return
            if variant not in keys or mapping.get(variant_path) is None:
                continue

            if node.nx_type == "link":
                target = node.target
                nxdl_target = "/".join(
                    seg[2:].upper() if seg.startswith("NX") else seg
                    for seg in target.split("/")
                )
                mapping_keys = tuple(mapping.keys())
                target_exists = bool(
                    path_in_data_dict(nxdl_target, mapping_keys)
                ) or any(
                    convert_data_dict_path_to_hdf5_path(k) == target
                    for k in mapping_keys
                )
                if not target_exists:
                    # TODO: make this its own ValidationProblem items
                    collector.collect_and_log(
                        not_visited_key, ValidationProblem.BrokenLink, target
                    )
                continue

            # Check general validity - for a link, `mapping` must keep the original
            # {"link": ...} entry, not the resolved value used for this check.
            checked_value = is_valid_data_field(
                variant_value,
                node.dtype,
                variant_path,
            )
            if not is_link_value:
                mapping[variant_path] = checked_value
            is_valid_enum(
                checked_value,
                node.items,
                node.open_enum,
                variant_path,
                mapping,
            )
            remove_from_not_visited(get_custom_attr_path(variant_path))

            check_reserved_suffix(variant_path, keys)
            check_reserved_prefix(variant_path, get_definition(variant_path), "field")

            # Check unit category
            if node.unit is not None:
                unit_path = remove_from_not_visited(f"{variant_path}/@units")
                if f"{variant}@units" not in keys and (
                    node.unit != "NX_TRANSFORMATION"
                    or mapping.get(f"{variant_path}/@transformation_type")
                    in ("translation", "rotation")
                ):
                    if node.unit != "NX_UNITLESS":
                        collector.collect_and_log(
                            variant_path,
                            ValidationProblem.MissingUnit,
                            node.unit,
                        )

                else:
                    unit = keys.get(f"{variant}@units")
                    # Special case: NX_TRANSFORMATION unit depends on `@transformation_type` attribute
                    if (
                        transformation_type := keys.get(
                            f"{variant}@transformation_type"
                        )
                    ) is not None:
                        hints = {"transformation_type": transformation_type}
                    else:
                        hints = {}
                    is_valid_unit_for_node(node, unit, unit_path, hints)

            field_attributes = get_field_attributes(variant, keys)
            field_attributes = _follow_link(field_attributes, variant_path)

            recurse_tree(
                node,
                field_attributes,
                prev_path=variant_path,
            )

            # Record dimension sizes for NXDL symbol consistency checks.
            value = keys.get(variant)
            if (
                node.dim_symbols is not None
                and isinstance(value, np.ndarray)
                and value.ndim == len(node.dim_symbols)
            ):
                sym_map = dict_symbol_registry.setdefault(prev_path, {})
                for dim_idx, sym in enumerate(node.dim_symbols):
                    if sym is not None:
                        sym_map.setdefault(sym, []).append(
                            (variant, value.shape[dim_idx])
                        )

    def handle_attribute(node: NexusNode, keys: Mapping[str, Any], prev_path: str):
        full_path = f"{prev_path}/@{node.name}"
        variants = get_variations_of(node, keys)

        if (
            not variants
            and node.optionality == "required"
            and node.nx_type in missing_type_err
        ):
            collector.collect_and_log(
                full_path, missing_type_err.get(node.nx_type), None
            )
            return

        for variant in variants:
            variant_path = remove_from_not_visited(
                f"{prev_path}/{variant if variant.startswith('@') else f'@{variant}'}"
            )
            mapping[variant_path] = is_valid_data_field(
                mapping[
                    f"{prev_path}/{variant if variant.startswith('@') else f'@{variant}'}"
                ],
                node.dtype,
                variant_path,
            )
            is_valid_enum(
                mapping[variant_path],
                node.items,
                node.open_enum,
                variant_path,
                mapping,
            )
            remove_from_not_visited(get_custom_attr_path(variant_path))
            check_reserved_prefix(
                variant_path, get_definition(variant_path), "attribute"
            )

    def handle_choice(node: NexusNode, keys: Mapping[str, Any], prev_path: str):
        global collector
        old_collector = collector
        collector = Collector()
        collector.logging = False
        for child in node.children:
            collector.clear()
            child.name = node.name
            handle_group(child, keys, prev_path)

            if not collector.has_validation_problems():
                collector = old_collector
                return

        collector = old_collector
        collector.collect_and_log(
            f"{prev_path}/{node.name}",
            ValidationProblem.ChoiceValidationError,
            None,
        )

    def handle_unknown_type(node: NexusNode, keys: Mapping[str, Any], prev_path: str):
        # This should normally not happen if
        # the handling map includes all types allowed in NexusNode.type
        # Still, it's good to have a fallback
        # TODO: Raise error or log the issue?
        pass

    def best_namefit_of(
        name: str,
        nodes: Sequence[NexusNode],
        expected_types: list[str],
        check_types: bool = False,
    ) -> NexusNode | None:
        """
        Get the best namefit of `name` in `keys`.

        Args:
            name (str): The name to fit against the keys.
            nodes (Sequence[NexusNode]): The nodes to fit `name` against.

        Returns:
            Optional[NexusNode]: The best fitting node. None if no fit was found.
        """
        if not nodes:
            return None

        concept_name, instance_name = split_class_and_name_of(name)

        for node in nodes:
            if not node.variadic:
                if instance_name == node.name:
                    if node.nx_type not in expected_types and check_types:
                        expected_types_str = " or ".join(expected_types)
                        collector.collect_and_log(
                            name,
                            ValidationProblem.InvalidNexusTypeForNamedConcept,
                            node,
                            expected_types_str,
                        )
                        raise TypeError(
                            f"The type ('{expected_types_str if expected_types else '<unknown>'}') "
                            f"of the given concept {name} conflicts with another existing concept {node.name} (which is of "
                            f"type '{node.nx_type}')."
                        )
                    if concept_name and concept_name != node.name:
                        inherited_names = [
                            name
                            if (name := elem.attrib.get("name")) is not None
                            else type_attr[2:].upper()
                            for elem in node.inheritance
                            if (name := elem.attrib.get("name")) is not None
                            or (type_attr := elem.attrib.get("type"))
                            and len(type_attr) > 2
                        ]
                        if concept_name not in inherited_names:
                            if node.nx_type == "group":
                                if concept_name != node.nx_class[2:].upper():
                                    collector.collect_and_log(
                                        concept_name,
                                        ValidationProblem.InvalidConceptForNonVariadic,
                                        node,
                                    )
                            else:
                                collector.collect_and_log(
                                    concept_name,
                                    ValidationProblem.InvalidConceptForNonVariadic,
                                    node,
                                )
                            return None
                    return node
        # Variadic branch: a concept-name prefix is required to identify which
        # variadic schema node to match against.  Keys without a prefix (e.g. plain
        # "internal_link") must not match variadic schema nodes.
        variadic_candidates = [
            n for n in nodes if n.variadic and concept_name and n.name == concept_name
        ]
        return _select_best_namefit(instance_name, variadic_candidates)

    def add_best_matches_for(
        key: str, node: NexusNode, check_types: bool = False
    ) -> NexusNode | None:
        key_components = key[1:].split("/")
        is_last_attr = key_components[-1].startswith("@")
        if is_last_attr:
            key_components[-1] = key_components[-1].replace("@", "")

        key_len = len(key_components)

        expected_types = []
        for ind, name in enumerate(key_components):
            index = ind + 1
            children_to_check = [
                node.search_add_child_for(child)
                for child in node.get_all_direct_children_names()
            ]

            if index < key_len - 1:
                expected_types = ["group"]
            elif index == key_len - 1:
                expected_types = (
                    ["group"] if not is_last_attr else ["group", "field", "link"]
                )
            elif index == key_len:
                expected_types = ["attribute"] if is_last_attr else ["field", "link"]
                if "link" in str(mapping.get(key, "")):
                    expected_types += ["group"]

            node = best_namefit_of(name, children_to_check, expected_types, check_types)

            if node is None:
                return None

        return node

    def is_documented(key: str, tree: NexusNode) -> bool:
        if mapping.get(key) is None:
            # This value is not really set. Skip checking its documentation.
            return True

        try:
            node = add_best_matches_for(key, tree, check_types=True)
        except TypeError:
            node = None
            nx_type = (
                "attribute"
                if key.rsplit("/", maxsplit=1)[-1].startswith("@")
                else "field"
            )

            collector.collect_and_log(
                key,
                ValidationProblem.KeyToBeRemoved,
                nx_type,
            )
            keys_to_remove.append(key)

        if node is None:
            key_path = key.replace("@", "")
            while "/" in key_path:
                key_path = key_path.rsplit("/", 1)[0]  # Remove last segment
                parent_node = add_best_matches_for(key_path, tree)
                if (
                    parent_node
                    and parent_node.nx_type == "group"
                    and parent_node.nx_class == "NXcollection"
                ):
                    # Collection found for parents, mark as documented
                    return True

            return False

        if node.nx_type == "group" and node.nx_class == "NXcollection":
            # Collection found, mark as documented
            return True

        if isinstance(mapping[key], Mapping) and "link" in mapping[key]:
            resolved_link = _follow_link({key: mapping[key]}, "")

            if key not in resolved_link:
                # Link is broken and key will be removed; no need to check further
                return False

            is_mapping = isinstance(resolved_link[key], Mapping)

            if node.nx_type == "group" and not is_mapping:
                # Groups must have sub-elements
                collector.collect_and_log(
                    key,
                    ValidationProblem.ExpectedGroup,
                    None,
                )
                collector.collect_and_log(
                    key,
                    ValidationProblem.KeyToBeRemoved,
                    "group",
                )
                keys_to_remove.append(key)
                return False

            elif node.nx_type == "field":
                # A field should not have a dict of keys that are _not_ all attributes,
                # i.e. no sub-fields or sub-groups.
                if is_mapping and not all(
                    k.startswith("@") for k in resolved_link[key]
                ):
                    collector.collect_and_log(
                        key,
                        ValidationProblem.ExpectedField,
                        None,
                    )
                    collector.collect_and_log(
                        key,
                        ValidationProblem.KeyToBeRemoved,
                        "field",
                    )
                    keys_to_remove.append(key)
                    return False
                resolved_link[key] = is_valid_data_field(
                    resolved_link[key],
                    node.dtype,
                    key,
                )
                is_valid_enum(
                    resolved_link[key],
                    node.items,
                    node.open_enum,
                    key,
                    mapping,
                )
                remove_from_not_visited(get_custom_attr_path(key))

            return True

        if "@" not in key and node.nx_type != "field":
            return False
        if "@" in key and node.nx_type != "attribute":
            return False

        # if we arrive here, the key is supposed to be documented.
        # We still do some further checks before returning.

        # Check general validity
        mapping[key] = is_valid_data_field(
            mapping[key],
            node.dtype,
            key,
        )
        is_valid_enum(
            mapping[key],
            node.items,
            node.open_enum,
            key,
            mapping,
        )
        remove_from_not_visited(get_custom_attr_path(key))

        # Check main field exists for units
        if (
            isinstance(node, NexusField)
            and node.unit is not None
            and f"{key}/@units" not in mapping
        ):
            # Workaround for NX_UNITLESS of NX_TRANSFORMATION unit category
            if node.unit != "NX_TRANSFORMATION" or mapping.get(
                f"{key}/@transformation_type"
            ) in ("translation", "rotation"):
                collector.collect_and_log(
                    f"{key}", ValidationProblem.MissingUnit, node.unit
                )

        return True

    def recurse_tree(
        node: NexusNode,
        keys: Mapping[str, Any],
        prev_path: str = "",
    ):
        for child in node.children:
            if keys is None:
                return

            handling_map.get(child.nx_type, handle_unknown_type)(child, keys, prev_path)

    def find_instance_name_conflicts(mapping: MutableMapping[str, str]) -> None:
        """
        Detect and log conflicts where the same variadic instance name is reused across
        different concept names.

        This function ensures that a given instance name (e.g., 'my_name') is only used
        for a single concept (e.g., SAMPLE or USER, but not both). Reusing the same instance
        name for different concept names (e.g., SAMPLE[my_name] and USER[my_name]) is
        considered a conflict.

        For example, this is a conflict:
            /ENTRY[entry1]/SAMPLE[my_name]/...
            /ENTRY[entry1]/USER[my_name]/...

        But this is NOT a conflict:
            /ENTRY[entry1]/INSTRUMENT[instrument]/FIELD[my_name]/...
            /ENTRY[entry1]/INSTRUMENT[instrument]/DETECTOR[detector]/FIELD[my_name]/...

        When such conflicts are found, an error is logged indicating the instance name
        and the conflicting concept names. Additionally, all keys involved in the conflict
        are logged and added to the `keys_to_remove` list.

        Args:
            mapping (MutableMapping[str, str]):
                The mapping containing the data to validate.
                This should be a dict of `/` separated paths, such as
                "/ENTRY[entry1]/SAMPLE[sample1]/name".
            keys_to_remove (list[str]):
                List of keys that will be removed from the template. This is extended here
                in the case of conflicts.

        """
        pattern = re.compile(r"(?P<concept_name>[^\[\]/]+)\[(?P<instance>[^\]]+)\]")

        # Tracks instance usage with respect to their parent group
        instance_usage: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)

        for key in mapping:
            matches = list(pattern.finditer(key))
            if not matches:
                # The keys contains no concepts with variable name, no need to further check
                continue
            for match in matches:
                concept_name = match.group("concept_name")
                instance_name = match.group("instance")

                # Determine the parent path up to just before this match
                parent_path = key[: match.start()]
                child_path = key[match.start() :].split("/", 1)[-1]

                # Here we check if for this key with a concept name, another valid key
                # with a non-concept name exists.
                non_concept_key = f"{parent_path}{instance_name}/{child_path}"

                if non_concept_key in mapping:
                    try:
                        node = add_best_matches_for(non_concept_key, tree)
                        if node is not None:
                            collector.collect_and_log(
                                key,
                                ValidationProblem.KeysWithAndWithoutConcept,
                                non_concept_key,
                                concept_name,
                            )
                            collector.collect_and_log(
                                key, ValidationProblem.KeyToBeRemoved, "key"
                            )
                            keys_to_remove.append(key)
                            continue
                    except TypeError:
                        pass

                instance_usage[(instance_name, parent_path)].append((concept_name, key))

        for (instance_name, parent_path), entries in sorted(instance_usage.items()):
            concept_names = {c for c, _ in entries}
            if len(concept_names) > 1:
                keys = sorted(k for _, k in entries)
                collector.collect_and_log(
                    instance_name,
                    ValidationProblem.DifferentVariadicNodesWithTheSameName,
                    entries,
                )
                # Now that we have name conflicts, we still need to check that there are
                # at least two valid keys in that conflict. Only then we remove these.
                # This takes care of the example with keys like
                # /ENTRY[my_entry]/USER[some_name]/name and /ENTRY[my_entry]/USERS[some_name]/name,
                #  where we only want to keep the first one.
                valid_keys_with_name_conflicts = []

                for key in keys:
                    try:
                        node = add_best_matches_for(key, tree)
                        if node is not None:
                            valid_keys_with_name_conflicts.append(key)
                            continue
                    except TypeError:
                        pass
                    collector.collect_and_log(
                        key, ValidationProblem.KeyToBeRemoved, "key"
                    )
                    keys_to_remove.append(key)

                if len(valid_keys_with_name_conflicts) >= 1:
                    # At this point, all invalid keys have been removed.
                    # If more than one valid concept still uses the same instance name under the same parent path,
                    # this indicates a semantic ambiguity (e.g., USER[alex] and SAMPLE[alex]).
                    # We remove these keys as well to avoid conflicts in the writer.
                    remaining_concepts = {
                        pattern.findall(k)[-1][0]
                        for k in valid_keys_with_name_conflicts
                        if pattern.findall(k)
                    }
                    # If multiple valid concept names reuse the same instance name, remove them too
                    if len(remaining_concepts) > 1:
                        for valid_key in valid_keys_with_name_conflicts:
                            collector.collect_and_log(
                                valid_key, ValidationProblem.KeyToBeRemoved, "key"
                            )
                            keys_to_remove.append(valid_key)

    def get_definition(
        key: str,
    ) -> str | None:
        """
        Get the definition value (application definition) for a given key.

        Args:
            key (str): The full key path (e.g., "/ENTRY[entry1]/instrument/detector/@DECTRIS_config").
        """
        match = re.match(r"(/ENTRY\[[^]]+])", key)
        definition = None
        if match:
            definition_key = f"{match.group(1)}/definition"
            definition = mapping.get(definition_key)

        return definition

    missing_type_err = {
        "field": ValidationProblem.MissingRequiredField,
        "group": ValidationProblem.MissingRequiredGroup,
        "attribute": ValidationProblem.MissingRequiredAttribute,
    }

    handling_map = {
        "group": handle_group,
        "field": handle_field,
        "attribute": handle_attribute,
        "choice": handle_choice,
    }

    keys_to_remove: list[str] = []
    # Accumulates {group_path: {symbol_name: [(field_name, size)]}} as fields
    # with NXDL symbolic dimensions are processed.  Checked after recurse_tree.
    dict_symbol_registry: dict[str, dict[str, list[tuple[str, int]]]] = {}

    tree = generate_tree_from(appdef)
    collector.clear()
    collector.verbose = verbose
    find_instance_name_conflicts(mapping)
    nested_keys = build_nested_dict_from(mapping)
    not_visited = list(mapping)
    keys = _follow_link(nested_keys, "")
    recurse_tree(tree, nested_keys)

    for group_path, sym_map in dict_symbol_registry.items():
        for sym_name, field_sizes in sym_map.items():
            field_to_size: dict[str, int] = dict(field_sizes)
            if len(set(field_to_size.values())) > 1:
                collector.collect_and_log(
                    group_path,
                    ValidationProblem.SymbolSizeMismatch,
                    sym_name,
                    field_to_size,
                )

    for not_visited_key in not_visited:
        if mapping.get(not_visited_key) is None:
            # This value is not really set. Skip checking its validity.
            continue

        if not_visited_key.endswith("/@units"):
            # check that parent exists
            if not_visited_key.rsplit("/", 1)[0] not in mapping.keys():
                collector.collect_and_log(
                    not_visited_key,
                    ValidationProblem.UnitWithoutField,
                    not_visited_key.rsplit("/", 1)[0],
                )
                collector.collect_and_log(
                    not_visited_key,
                    ValidationProblem.KeyToBeRemoved,
                    "attribute",
                )
                keys_to_remove.append(not_visited_key)
            else:
                # check that parent has units
                node = add_best_matches_for(not_visited_key.rsplit("/", 1)[0], tree)

                # Search if unit is somewhere in an NXcollection
                if node is None:
                    key_path = not_visited_key.replace("@", "")
                    while "/" in key_path:
                        key_path = key_path.rsplit("/", 1)[0]  # Remove last segment
                        parent_node = add_best_matches_for(key_path, tree)
                        if (
                            parent_node
                            and parent_node.nx_type == "group"
                            and parent_node.nx_class == "NXcollection"
                        ):
                            # NXcollection found → break while, continue outer loop
                            break
                    continue

                if node.nx_type == "link":
                    target = node.target
                    nxdl_target = "/".join(
                        seg[2:].upper() if seg.startswith("NX") else seg
                        for seg in target.split("/")
                    )

                    mapping_keys = tuple(mapping.keys())
                    target_exists = bool(
                        path_in_data_dict(nxdl_target, mapping_keys)
                    ) or any(
                        convert_data_dict_path_to_hdf5_path(k) == target
                        for k in mapping_keys
                    )
                    if not target_exists:
                        # TODO: make this its own ValidationProblem items
                        collector.collect_and_log(
                            not_visited_key, ValidationProblem.BrokenLink, target
                        )

                    continue

                if node.nx_type != "field" or node.unit is None:
                    if not ignore_undocumented:
                        collector.collect_and_log(
                            not_visited_key,
                            ValidationProblem.UnitWithoutDocumentation,
                            mapping[not_visited_key],
                        )

                if node.unit is not None:
                    # Special case: NX_TRANSFORMATION unit depends on `@transformation_type` attribute
                    if (
                        transformation_type := mapping.get(
                            not_visited_key.replace("/@units", "/@transformation_type")
                        )
                    ) is not None:
                        hints = {"transformation_type": transformation_type}
                    else:
                        hints = {}
                    is_valid_unit_for_node(
                        node, mapping[not_visited_key], not_visited_key, hints
                    )

            # parent key will be checked on its own if it exists, because it is in the list
            continue

        if "@" in not_visited_key.rsplit("/")[-1]:
            # check that parent exists
            parent_key = not_visited_key.rsplit("/", 1)[0]
            # Root-level attributes ("/@attr") have an empty parent key. Their
            # parent is the NXroot group, which always exists, so keep them.
            if parent_key and parent_key not in mapping.keys():
                # check that parent is not a group
                node = add_best_matches_for(not_visited_key.rsplit("/", 1)[0], tree)

                remove_attr = False

                if node is None:
                    collector.collect_and_log(
                        parent_key,
                        ValidationProblem.AttributeForNonExistingConcept,
                        "group or field",
                    )
                    remove_attr = True
                elif node.nx_type != "group":
                    collector.collect_and_log(
                        parent_key,
                        ValidationProblem.AttributeForNonExistingConcept,
                        "field",
                    )
                    remove_attr = True

                if remove_attr:
                    collector.collect_and_log(
                        not_visited_key,
                        ValidationProblem.KeyToBeRemoved,
                        "attribute",
                    )
                    keys_to_remove.append(not_visited_key)
                    continue

        if "@" not in not_visited_key.rsplit("/", 1)[-1]:
            check_reserved_suffix(not_visited_key, mapping)
            check_reserved_prefix(
                not_visited_key, get_definition(not_visited_key), "field"
            )

        else:
            associated_field = not_visited_key.rsplit("/", 1)[-2]
            # Check the prefix both for this attribute and the field it belongs to
            check_reserved_prefix(
                not_visited_key, get_definition(not_visited_key), "attribute"
            )
            check_reserved_prefix(
                associated_field, get_definition(associated_field), "field"
            )

        if is_documented(not_visited_key, tree):
            continue

        if not ignore_undocumented and not_visited_key not in keys_to_remove:
            collector.collect_and_log(
                not_visited_key, ValidationProblem.MissingDocumentation, None
            )

    # clear lru_cache
    NexusNode.search_add_child_for.cache_clear()

    # remove keys that are incorrect
    for key in set(keys_to_remove):
        if key in mapping:
            del mapping[key]

    is_valid = not collector.has_validation_problems()
    # Other validations, e.g. of a written file, show all messages again.
    collector.verbose = True
    return is_valid


# Backwards compatibility
def validate_data_dict(
    _: MutableMapping[str, Any], read_data: MutableMapping[str, Any], root: ET._Element
) -> bool:
    return validate_dict_against(root.attrib["name"], read_data)
