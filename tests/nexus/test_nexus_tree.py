# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

from typing import Any, get_args

import pytest
from anytree import Resolver

from pynxtools.definitions.dev_tools.utils.nxdl_utils import (
    get_app_defs_names,
    get_nx_attribute_type,
    get_nx_units,
)
from pynxtools.nexus.nexus_tree import (
    NexusNode,
    NexusType,
    NexusUnitCategory,
    generate_tree_from,
)


def test_parsing_of_all_appdefs():
    """All appdefs are parsed to a tree without raising an error"""
    appdefs = get_app_defs_names()
    for appdef in appdefs:
        generate_tree_from(appdef)


def test_if_all_units_are_present():
    reference_units = get_nx_units()
    pydantic_literal_values = get_args(NexusUnitCategory)

    assert set(reference_units) == set(pydantic_literal_values)


def test_if_all_types_are_present():
    reference_types = get_nx_attribute_type()
    pydantic_literal_values = get_args(NexusType)

    assert set(reference_types) == set(pydantic_literal_values)


def test_correct_extension_of_tree():
    nxtest = generate_tree_from("NXtest")
    nxtest_extended = generate_tree_from("NXtest_extended")

    def get_node_fields(tree: NexusNode) -> list[tuple[str, Any]]:
        return list(
            filter(
                lambda x: (
                    not x[0].startswith("_")
                    and x[0] not in ("inheritance", "is_a", "parent_of", "nxdl_base")
                ),
                tree.__dict__.items(),
            )
        )

    def left_tree_in_right_tree(left_tree, right_tree):
        for left_child in left_tree.children:
            if left_child.name not in map(lambda x: x.name, right_tree.children):
                return False
            right_child = list(
                filter(lambda x: x.name == left_child.name, right_tree.children)
            )[0]
            if left_child.name == "definition":
                # Definition should be overwritten
                if not left_child.items == ["NXTEST", "NXtest"]:
                    return False
                if not right_child.items == ["NXtest_extended"]:
                    return False
                continue
            for field in get_node_fields(left_child):
                if field not in get_node_fields(right_child):
                    return False
            if not left_tree_in_right_tree(left_child, right_child):
                return False
        return True

    assert left_tree_in_right_tree(nxtest, nxtest_extended)

    resolver = Resolver("name", relax=True)
    extended_field = resolver.get(nxtest_extended, "ENTRY/extended_field")
    assert extended_field is not None
    assert extended_field.unit == "NX_ENERGY"
    assert extended_field.dtype == "NX_FLOAT"
    assert extended_field.optionality == "required"

    nxtest_field = resolver.get(nxtest, "ENTRY/extended_field")
    assert nxtest_field is None


def test_best_child_for_is_cached_per_node(monkeypatch):
    """Repeated lookups return the cached result without a second search."""
    entry = generate_tree_from("NXtest").best_child_for(
        "my_entry", node_type="group", nx_class="NXentry"
    )
    assert entry is not None

    calls: list[tuple] = []
    find = NexusNode._find_best_child

    def _counting(self, *args):
        calls.append(args)
        return find(self, *args)

    monkeypatch.setattr(NexusNode, "_find_best_child", _counting)

    first = entry.best_child_for("definition", node_type="field")
    second = entry.best_child_for("definition", node_type="field")
    missing = entry.best_child_for("not_in_schema", node_type="field")
    missing_again = entry.best_child_for("not_in_schema", node_type="field")

    assert first is not None and first is second
    assert missing is None and missing_again is None
    assert calls == [
        ("definition", "field", None, None),
        ("not_in_schema", "field", None, None),
    ]


@pytest.mark.parametrize(
    "nxdl, path, expected",
    [
        pytest.param("NXdata", ("AXISNAME",), True, id="char-or-number"),
        pytest.param(
            "NXparameters", ("PARAMETER",), False, id="char-or-number-with-category"
        ),
        pytest.param(
            "NXtest", ("ENTRY", "optional_parent", "required_child"), True, id="int"
        ),
        pytest.param("NXtest", ("ENTRY", "program_name"), False, id="char"),
        pytest.param(
            "NXtest_extended",
            ("ENTRY", "extended_field"),
            False,
            id="with-unit-category",
        ),
    ],
)
def test_allows_any_unit(nxdl, path, expected):
    node = generate_tree_from(nxdl)
    for name in path:
        node = node.search_add_child_for(name)
    assert node.allows_any_unit is expected


@pytest.mark.parametrize(
    "nxdl, path, expected",
    [
        pytest.param("NXdata", ("title",), "NX_CHAR", id="named-field-without-type"),
        pytest.param(
            "NXdata", ("AXISNAME",), "NX_CHAR_OR_NUMBER", id="concept-with-type"
        ),
        pytest.param(
            "NXtest", ("ENTRY", "NXODD_name", "type"), "NX_CHAR", id="narrows-axisname"
        ),
    ],
)
def test_dtype_of_field(nxdl, path, expected):
    """A field without a type is NX_CHAR, also if it matches a concept with a type."""
    node = generate_tree_from(nxdl)
    for name in path:
        node = node.search_add_child_for(name)
    assert node.dtype == expected


def test_inheritance_needs_a_compatible_type():
    """``title`` inherits from ``AXISNAME``, but not from the numeric ``DATA``."""
    title = generate_tree_from("NXdata").search_add_child_for("title")
    names = [elem.attrib["name"] for elem in title.inheritance]

    assert "AXISNAME" in names
    assert "DATA" not in names


@pytest.mark.parametrize(
    "nxdl, path, expected",
    [
        pytest.param(
            "NXparameters", ("PARAMETER",), "NX_CHAR_OR_NUMBER", id="declared-with-type"
        ),
    ],
)
def test_inherited_concept_does_not_set_dtype(nxdl, path, expected):
    """The type comes from the declaration of the concept, not from its inheritance."""
    node = generate_tree_from(nxdl)
    for name in path:
        node = node.search_add_child_for(name)
    assert node.dtype == expected


@pytest.mark.parametrize(
    "nxdl, path, expected",
    [
        pytest.param("NXparameters", ("PARAMETER",), "NX_ANY", id="own-unit"),
        pytest.param(
            "NXapm",
            (
                "ENTRY",
                "measurement",
                "eventID",
                "instrument",
                "control",
                "evaporation_control",
            ),
            None,
            id="char-does-not-inherit-unit",
        ),
    ],
)
def test_unit_inheritance_needs_numeric_type(nxdl, path, expected):
    """A unit from an inherited concept applies only to a numeric field."""
    node = generate_tree_from(nxdl)
    for name in path:
        node = node.search_add_child_for(name)
    assert node.unit == expected
