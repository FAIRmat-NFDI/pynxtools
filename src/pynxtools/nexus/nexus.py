# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

# pylint: disable=too-many-lines
"""Legacy XML-element utilities for NeXus NXDL inspection.

.. deprecated::
    All public functions in this module are used solely by the NOMAD parser
    (``get_nxdl_doc``) via the legacy XML-element traversal
    interface.  Once a dedicated ``NomadVisitor`` (implementing ``NexusVisitor``)
    is implemented, this entire module can be removed.  No other pynxtools code
    depends on it.
"""

import logging
from functools import cache

import h5py
import lxml.etree as ET

# TODO: this module is marked for deprecation, remove when NomadVisitor uses NexusNode
from pynxtools.definitions.dev_tools.utils.nxdl_utils import (
    add_base_classes,
    check_attr_name_nxdl,
    get_best_child,
    get_hdf_info_parent,
    get_node_name,
    get_nx_class,
    get_nxdl_child,
    get_required_string,
    other_attrs,
    try_find_default,
    try_find_units,
    walk_elist,
)
from pynxtools.nexus.utils import decode_if_string

_logger = logging.getLogger(__file__)


def get_nxdl_entry(hdf_info):
    """Get the NXDL application definition for an HDF5 node.

    .. deprecated:: Will be removed with the rest of this module when NomadVisitor uses NexusNode.
    """
    entry = hdf_info
    if (
        "NX_class" in entry["hdf_node"].attrs.keys()
        and decode_if_string(entry["hdf_node"].attrs["NX_class"]) == "NXroot"
    ):
        return "NXroot"
    while (
        isinstance(entry["hdf_node"], h5py.Dataset)
        or "NX_class" not in entry["hdf_node"].attrs.keys()
        or decode_if_string(entry["hdf_node"].attrs["NX_class"]) != "NXentry"
    ):
        entry = get_hdf_info_parent(entry)
        if entry["hdf_node"].name == "/":
            return "NO NXentry found"
    try:
        nxdef = entry["hdf_node"]["definition"][()]
        return nxdef.decode()
    except KeyError:  # 'NO Definition referenced'
        return "NXroot"


def get_nx_class_path(hdf_info):
    """Get the full path of an HDF5 node using nexus classes; end with the field name.

    .. deprecated:: Will be removed with the rest of this module when NomadVisitor uses NexusNode.
    """
    hdf_node = hdf_info["hdf_node"]
    if hdf_node.name == "/":
        return ""
    if isinstance(hdf_node, h5py.Group):
        return (
            get_nx_class_path(get_hdf_info_parent(hdf_info))
            + "/"
            + (
                decode_if_string(hdf_node.attrs["NX_class"])
                if "NX_class" in hdf_node.attrs.keys()
                else hdf_node.name.split("/")[-1]
            )
        )
    if isinstance(hdf_node, h5py.Dataset):
        return (
            get_nx_class_path(get_hdf_info_parent(hdf_info))
            + "/"
            + hdf_node.name.split("/")[-1]
        )
    return ""


def _get_nxdl_attr_doc(elem_list, attr, hdf_node, nxdl_path, req_str, hdf_info, logger):
    """Get the requiredness and NXDL path of an attribute of an HDF5 node.

    .. deprecated:: Will be removed with the rest of this module when NomadVisitor uses NexusNode.
    """
    attr_inheritance_chain: list = []
    for elem_index, act_elem1 in enumerate(elem_list):
        act_elem = act_elem1
        # NX_class is a compulsory attribute for groups in a nexus file
        # which should match the type of the corresponding NXDL element
        if (
            attr == "NX_class"
            and not isinstance(hdf_node, h5py.Dataset)
            and elem_index == 0
        ):
            break
        # units category is a compulsory attribute for any fields
        if attr == "units" and isinstance(hdf_node, h5py.Dataset):
            req_str = "<<REQUIRED>>"
            _, act_elem, attr_inheritance_chain, _, attr = try_find_units(
                logger, act_elem, attr_inheritance_chain, False, attr
            )
        # units for attributes can be given as ATTRIBUTENAME_units
        elif attr.endswith("_units"):
            _, act_elem, attr_inheritance_chain, _, attr, req_str = (
                check_attr_name_nxdl(
                    (_logger, act_elem, attr_inheritance_chain, False, attr, req_str)
                )
            )
        # default is allowed for groups
        elif attr == "default" and not isinstance(hdf_node, h5py.Dataset):
            req_str = "<<RECOMMENDED>>"
            # try to find if default is defined as a child of the NXDL element
            act_elem = get_nxdl_child(
                act_elem, attr, nexus_type="attribute", go_base=False
            )
            _, act_elem, attr_inheritance_chain, _, attr = try_find_default(
                logger, act_elem1, act_elem, attr_inheritance_chain, False, attr
            )
        else:  # other attributes
            act_elem = get_nxdl_child(
                act_elem, attr, nexus_type="attribute", go_base=False
            )
            if act_elem is not None:
                _, act_elem, attr_inheritance_chain, _, attr = other_attrs(
                    logger, act_elem1, act_elem, attr_inheritance_chain, False, attr
                )
        if act_elem is not None and req_str is None:
            req_str = get_required_string(act_elem)  # check for being required

    # Add the lowest child element to the nxdl_path
    if attr_inheritance_chain:
        nxdl_path.append(attr_inheritance_chain[0])
    return (req_str, get_nxdl_entry(hdf_info), nxdl_path)


def get_nxdl_doc(hdf_info, doc=False, attr=False, logger: logging.Logger | None = None):
    """Get the requiredness, application definition and NXDL path of an HDF5 node.

    With ``attr``, the lookup applies to the attribute of that name.
    The ``doc`` argument is ignored.

    .. deprecated::
        Uses the legacy XML-element traversal approach.  This function exists
        solely to support the NOMAD parser callback in
        :class:`~.annotation.Annotator`; that call-site is tagged TODO for
        migration to :class:`~.nexus_tree.NexusNode`.
    """
    logger = logger or _logger

    hdf_node = hdf_info["hdf_node"]
    (class_path, nxdl_path, elem_list) = _get_inherited_hdf_nodes(
        nx_name=get_nxdl_entry(hdf_info),
        hdf_node=hdf_node,
        hdf_path=hdf_info["hdf_path"] if "hdf_path" in hdf_info else None,
        hdf_root=hdf_info["hdf_root"] if "hdf_root" in hdf_info else None,
    )
    # Copy the nxdl_path, otherwise the cached object is altered
    nxdl_path = nxdl_path.copy()
    elem = elem_list[0] if class_path and elem_list else None
    if elem is None:
        return ("None", None, None)
    if attr:
        return _get_nxdl_attr_doc(
            elem_list, attr, hdf_node, nxdl_path, None, hdf_info, logger
        )
    return (get_required_string(elem), get_nxdl_entry(hdf_info), nxdl_path)


def _helper_get_inherited_nodes(hdf_info2, elem_list, path_index, attr):
    """Find the best fitting name in all children.

    .. deprecated:: Will be removed with the rest of this module when NomadVisitor uses NexusNode.
    """
    hdf_path, hdf_node, hdf_class_path = hdf_info2
    hdf_name = hdf_path[path_index]
    hdf_class_name = hdf_class_path[path_index]
    if path_index < len(hdf_path) - (2 if attr else 1):
        act_nexus_type = "group"
    elif path_index == len(hdf_path) - 1 and attr:
        act_nexus_type = "attribute"
    else:
        act_nexus_type = "field" if isinstance(hdf_node, h5py.Dataset) else "group"
    # find the best fitting name in all children
    best_fit = -1
    html_name = None
    for ind in range(len(elem_list) - 1, -1, -1):
        new_elem, fit = get_best_child(
            elem_list[ind], hdf_node, hdf_name, hdf_class_name, act_nexus_type
        )
        if fit >= best_fit and new_elem is not None:
            best_fit = fit
            html_name = get_node_name(new_elem)
    return hdf_path, hdf_node, hdf_class_path, elem_list, path_index, attr, html_name


def _get_hdf_path(hdf_info):
    """Get the hdf_path from an hdf_info

    .. deprecated:: Will be removed with the rest of this module when NomadVisitor uses NexusNode.
    """
    if "hdf_path" in hdf_info:
        return hdf_info["hdf_path"].split("/")[1:]
    return hdf_info["hdf_node"].name.split("/")[1:]


@cache
def _get_inherited_hdf_nodes(
    nx_name: str = None,
    elem: ET._Element = None,
    hdf_node=None,
    hdf_path=None,
    hdf_root=None,
    attr=False,
):
    """Returns a list of ET._Element for the given path.

    .. deprecated:: Will be removed with the rest of this module when NomadVisitor uses NexusNode.
    """
    # let us start with the given definition file
    if hdf_node is None:
        raise ValueError("hdf_node must not be None")
    if nx_name == "NO NXentry found":
        return (None, [], [])
    elem_list = []  # type: ignore[var-annotated]
    add_base_classes(elem_list, nx_name, elem)
    nxdl_elem_path = [elem_list[0]]

    class_path = []  # type: ignore[var-annotated]
    hdf_info = {"hdf_node": hdf_node}
    if hdf_path:
        hdf_info["hdf_path"] = hdf_path
    if hdf_root:
        hdf_root["hdf_root"] = hdf_root
    hdf_node = hdf_info["hdf_node"]
    hdf_path = _get_hdf_path(hdf_info)
    hdf_class_path = get_nx_class_path(hdf_info).split("/")[1:]
    if attr:
        hdf_path.append(attr)
        hdf_class_path.append(attr)
    path = hdf_path

    for path_index in range(len(path)):
        if len(path) == 1 and path[0] == "":
            return ([""], ["/"], elem_list)
        hdf_info2 = [hdf_path, hdf_node, hdf_class_path]
        [
            hdf_path,
            hdf_node,
            hdf_class_path,
            elem_list,
            path_index,
            attr,
            html_name,
        ] = _helper_get_inherited_nodes(hdf_info2, elem_list, path_index, attr)
        if html_name is None:  # return if NOT IN SCHEMA
            return (class_path, nxdl_elem_path, None)
        elem_list, html_name = walk_elist(elem_list, html_name)
        if elem_list:
            class_path.append(get_nx_class(elem_list[0]))
            nxdl_elem_path.append(elem_list[0])
    return (class_path, nxdl_elem_path, elem_list)
