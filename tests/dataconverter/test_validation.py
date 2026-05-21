# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

import logging
import os
import tracemalloc
from collections.abc import Mapping

import h5py
import numpy as np
import pytest
from click.testing import CliRunner

from pynxtools.dataconverter.cli import validate as validate_cmd
from pynxtools.dataconverter.helpers import get_nxdl_root_and_path
from pynxtools.dataconverter.template import Template
from pynxtools.dataconverter.validate_file import validate
from pynxtools.dataconverter.validation import (
    validate_dict_against,
    validate_hdf_group_against,
)
from pynxtools.dataconverter.writer import Writer

from .test_helpers import alter_dict  # pylint: disable=unused-import

# import h5py.h5p as h5p


# Workaround for different str representation of np.bool
if np.lib.NumpyVersion(np.__version__) >= "2.0.0":
    np_bool = "numpy.bool"
else:
    np_bool = "numpy.bool_"

VALIDATION_TEST_DATA_DIR = os.path.join(
    os.path.dirname(__file__), "..", "data", "validation"
)


def set_to_none_in_dict(data_dict: Template | None, key: str, optionality: str):
    """Helper function to forcefully set path to 'None'"""
    if data_dict is None:
        return None

    internal_dict = Template(data_dict)
    internal_dict[optionality][key] = None
    return internal_dict


def set_whole_group_to_none(
    data_dict: Template | None, key: str, optionality: str
) -> Template | None:
    """Set a whole path to None in the dict"""
    if data_dict is None:
        return None

    internal_dict = Template(data_dict)
    for path in data_dict[optionality]:
        if path.startswith(key):
            internal_dict[optionality][path] = None
    return internal_dict


def compress_paths_in_dict(data_dict: Template, paths=list[str]):
    """For each path, compress the value in data_dict using a strength of 3."""
    types = {
        "int": np.int64,
        "float": np.float32,
    }
    if data_dict is not None:
        internal_dict = Template(data_dict)
        for path in paths:
            if (value := internal_dict.get(path)) is not None:
                if np_type := types.get(type(value).__name__):
                    value = np_type(value)
                internal_dict[path] = {"compress": value, "strength": 3}
        return internal_dict

    return None


def remove_from_dict(data_dict: Template, key: str, optionality: str = "optional"):
    """Helper function to remove a key from dict"""
    if data_dict is not None and key in data_dict[optionality]:
        internal_dict = Template(data_dict)
        del internal_dict[optionality][key]
        return internal_dict

    return None


def listify_template(data_dict: Template):
    """Helper function to turn most values in the Template into lists"""
    listified_template = Template()
    for optionality in ("optional", "recommended", "required", "undocumented"):
        for path in data_dict[optionality]:
            if path[path.rindex("/") + 1 :] in (
                "@units",
                "type",
                "definition",
                "date_value",
                "@signal",
            ) or isinstance(data_dict[optionality][path], list):
                listified_template[optionality][path] = data_dict[optionality][path]
            else:
                listified_template[optionality][path] = [data_dict[optionality][path]]
    return listified_template


def alter_nxodd_group(values: dict, remove: tuple[str, ...] = ()) -> Template:
    """Helper function to set and remove entries of the nxodd_name group"""
    group = "/ENTRY[my_entry]/NXODD_name[nxodd_name]"
    internal_dict = Template(TEMPLATE)
    for name, value in values.items():
        internal_dict[f"{group}/{name}"] = value
    for name in remove:
        internal_dict = remove_from_dict(internal_dict, f"{group}/{name}", "required")
    return internal_dict


def link_to_posint_value(*shape) -> dict:
    """Helper function to create a link entry, with a "shape" if one is given"""
    link = {"link": "/my_entry/nxodd_name/posint_value"}
    return {**link, "shape": shape} if shape else link


WL_AXIS = {
    "@axes": ["wl"],
    "@AXISNAME_indices[@wl_indices]": np.uint32(0),
}

TEMPLATE = Template()
TEMPLATE["required"]["/ENTRY[my_entry]/definition"] = "NXtest"  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/definition/@version"] = "2.4.6"  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/program_name"] = "Testing program"  # pylint: disable=E1126

TEMPLATE["required"]["/ENTRY[my_entry]/OPTIONAL_group[my_group]/required_field"] = 1
TEMPLATE["optional"]["/ENTRY[my_entry]/OPTIONAL_group[my_group]/optional_field"] = 1

TEMPLATE["required"][
    "/ENTRY[my_entry]/specified_group_with_no_name_type/specified_field_with_no_name_type"
] = 1.0
TEMPLATE["required"][
    "/ENTRY[my_entry]/specified_group_with_no_name_type/specified_field_with_no_name_type/@units"
] = "eV"
TEMPLATE["required"][
    "/ENTRY[my_entry]/specified_group_with_no_name_type/specified_field_with_no_name_type/@specified_attr_in_field_with_no_name_type"
] = "data"
TEMPLATE["required"][
    "/ENTRY[my_entry]/specified_group_with_no_name_type/@specified_attr_with_no_name_type"
] = "attr"

TEMPLATE["optional"]["/ENTRY[my_entry]/specified_group/specified_field"] = 1.0
TEMPLATE["optional"]["/ENTRY[my_entry]/specified_group/specified_field/@units"] = "cm"
TEMPLATE["required"][
    "/ENTRY[my_entry]/specified_group/specified_field/@specified_attr_in_field"
] = "attr"
TEMPLATE["required"]["/ENTRY[my_entry]/specified_group/@specified_attr"] = "attr"


TEMPLATE["required"][
    "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/any_fieldFIELD[any_fieldFIELD]"
] = 1.0
TEMPLATE["required"][
    "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/any_fieldFIELD[any_fieldFIELD]/@units"
] = "pixel"
TEMPLATE["required"][
    "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/any_fieldFIELD[any_fieldFIELD]/@any_attrATTR_in_field[@any_attrATTR_in_field]"
] = "attr"
TEMPLATE["required"][
    "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/@any_attrATTR[@any_attrATTR]"
] = "attr"

TEMPLATE["optional"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/anamethatRENAMES[anamethatichangetothis]"
] = 2
TEMPLATE["optional"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value"] = 2.0  # pylint: disable=E1126
TEMPLATE["optional"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units"] = (
    "eV"  # pylint: disable=E1126
)
TEMPLATE["optional"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[float_value_no_attr]"
] = (2.0,)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value"] = 2
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value/@units"] = (
    "eV"
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value"] = True  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value/@units"] = ""
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value"] = 2  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value/@units"] = "nm"  # pylint: disable=E1126

TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value"] = np.array(
    [1, 2, 3],  # pylint: disable=E1126
    dtype=np.int8,
)  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value/@units"] = (
    "mm"  # pylint: disable=E1126
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value"] = (
    "just chars"  # pylint: disable=E1126
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value/@units"] = ""
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/@group_attribute"] = (
    "data"  # pylint: disable=E1126
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value"] = (
    "2022-01-22T12:14:12.05018+00:00"  # pylint: disable=E1126
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value/@units"] = ""
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/type"] = "2nd type"  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array"] = [0, 1, 2]
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/@signal"] = "data"
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]"] = 1  # pylint: disable=E1126
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@AXISNAME_indices[@axis_a_indices]"
] = np.array([0], dtype=np.uint32)

TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/bool_value"] = True  # pylint: disable=E1126
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/bool_value/@units"
] = ""
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/anamethatRENAMES[anamethatichangetothis]"
] = 2  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/int_value"] = 2  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/int_value/@units"] = (
    "m"  # pylint: disable=E1126
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value"] = (
    np.array(
        [1, 2, 3],  # pylint: disable=E1126
        dtype=np.int8,
    )
)  # pylint: disable=E1126
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value/@units"
] = "cm"  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/char_value"] = (
    "just chars"  # pylint: disable=E1126
)
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/char_value/@units"
] = ""
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/type"] = "2nd type"  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/type/@array"] = [
    0,
    1,
    2,
]
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/date_value"] = (
    "2022-01-22T12:14:12.05018+00:00"  # pylint: disable=E1126
)
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/date_value/@units"
] = ""
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/@group_attribute"] = (
    "data"  # pylint: disable=E1126
)
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/@signal"] = "data"
TEMPLATE["required"]["/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/DATA[data]"] = 1  # pylint: disable=E1126
TEMPLATE["required"][
    "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/@AXISNAME_indices[@axis_a_indices]"
] = np.array([0], dtype=np.uint32)

TEMPLATE["optional"]["/ENTRY[my_entry]/required_group/description"] = (
    "An example description"
)
TEMPLATE["optional"]["/ENTRY[my_entry]/required_group2/description"] = (
    "An example description"
)

TEMPLATE["required"]["/ENTRY[my_entry]/optional_parent/required_child"] = 1  # pylint: disable=E1126
TEMPLATE["optional"]["/ENTRY[my_entry]/optional_parent/optional_child"] = 1  # pylint: disable=E1126
TEMPLATE["required"][
    "/ENTRY[my_entry]/optional_parent/req_group_in_opt_group/DATA[data]"
] = 1
TEMPLATE["lone_groups"] = [
    "/ENTRY[entry]/required_group",
    "/ENTRY[entry]/required_group2",
    "/ENTRY[entry]/optional_parent/req_group_in_opt_group",
]
TEMPLATE["optional"]["/@default"] = "Some NXroot attribute"
# symbol_group: two fields sharing NXDL symbol "n" — consistent sizes by default
TEMPLATE["optional"]["/ENTRY[my_entry]/symbol_group/field_a"] = np.zeros(10)
TEMPLATE["optional"]["/ENTRY[my_entry]/symbol_group/field_b"] = np.ones(10)
# keys not registered in appdef
TEMPLATE["required"]["/ENTRY[my_entry]/duration"] = 1  # pylint: disable=E1126
TEMPLATE["required"]["/ENTRY[my_entry]/duration/@units"] = "s"  # pylint: disable=E1126
TEMPLATE["required"][
    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type"
] = "Ion Source"  # pylint: disable=E1126


def format_error_message(msg: str) -> str:
    for prefix in ("ERROR:", "WARNING:"):
        if msg.startswith(prefix):
            return msg[len(prefix) :].lstrip()
    return msg


@pytest.mark.parametrize(
    "data_dict,error_messages",
    [
        pytest.param(TEMPLATE, "", id="valid-data-dict"),
        pytest.param(listify_template(TEMPLATE), "", id="lists"),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NOTE[required_group2]/description",
                "an additional description",
            ),
            [
                "The key '/ENTRY[my_entry]/NOTE[required_group2]/description' uses the valid concept name 'NOTE', "
                "but there is another valid key /ENTRY[my_entry]/required_group2/description that uses the non-variadic "
                "name of the node.'",
                "The key /ENTRY[my_entry]/NOTE[required_group2]/description will not be written.",
            ],
            id="same-concept-with-and-without-concept-name",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/SAMPLE[some_name]/name",
                                "A sample name",
                            ),
                            "/ENTRY[my_entry]/SAMPLE[some_name]/description",
                            "A sample description",
                        ),
                        "/ENTRY[my_entry]/USER[some_name]/name",
                        "A user name",
                    ),
                    "/ENTRY[my_entry]/MONITOR[some_name]/name",
                    "A monitor name",
                ),
                "/ENTRY[my_entry]/MONITOR[some_name]/description",
                "A monitor description",
            ),
            [
                "Instance name 'some_name' used for multiple different concepts: MONITOR, SAMPLE, USER. "
                "The following keys are affected: /ENTRY[my_entry]/MONITOR[some_name]/description, "
                "/ENTRY[my_entry]/MONITOR[some_name]/name, /ENTRY[my_entry]/SAMPLE[some_name]/description, "
                "/ENTRY[my_entry]/SAMPLE[some_name]/name, /ENTRY[my_entry]/USER[some_name]/name.",
                "The key /ENTRY[my_entry]/MONITOR[some_name]/description will not be written.",
                "The key /ENTRY[my_entry]/MONITOR[some_name]/name will not be written.",
                "The key /ENTRY[my_entry]/SAMPLE[some_name]/description will not be written.",
                "The key /ENTRY[my_entry]/SAMPLE[some_name]/name will not be written.",
                "The key /ENTRY[my_entry]/USER[some_name]/name will not be written.",
            ],
            id="variadic-groups-of-the-same-name",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/INSTRUMENT[instrument]/APERTURE[another_name]/name",
                        "An aperture within an instrument",
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[instrument]/DETECTOR[another_name]/name",
                    "A detector within an instrument",
                ),
                "/ENTRY[my_entry]/INSTRUMENT[instrument]/SOURCE[my_source]/APERTURE[another_name]/name",
                "An aperture within a source inside an instrument",
            ),
            [
                "Instance name 'another_name' used for multiple different concepts: APERTURE, DETECTOR. "
                "The following keys are affected: /ENTRY[my_entry]/INSTRUMENT[instrument]/APERTURE[another_name]/name, "
                "/ENTRY[my_entry]/INSTRUMENT[instrument]/DETECTOR[another_name]/name.",
                "The key /ENTRY[my_entry]/INSTRUMENT[instrument]/APERTURE[another_name]/name will not be written.",
                "The key /ENTRY[my_entry]/INSTRUMENT[instrument]/DETECTOR[another_name]/name will not be written.",
            ],
            id="variadic-groups-of-the-same-name-but-at-different-levels",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    TEMPLATE,
                                    "/ENTRY[my_entry]/USER[user]/name",
                                    "A user name",
                                ),
                                "/ENTRY[my_entry]/USER[user]/role",
                                "A user role",
                            ),
                            "/ENTRY[my_entry]/USER[user]/affiliation",
                            "A user affiliation",
                        ),
                        "/ENTRY[my_entry]/ILLEGAL[user]/name",
                        "An illegal user name",
                    ),
                    "/ENTRY[my_entry]/ILLEGAL[user]/role",
                    "An illegal user role",
                ),
                "/ENTRY[my_entry]/ILLEGAL[user]/affiliation",
                "An illegal user affiliation",
            ),
            [
                "Instance name 'user' used for multiple different concepts: ILLEGAL, USER. "
                "The following keys are affected: /ENTRY[my_entry]/ILLEGAL[user]/affiliation, /ENTRY[my_entry]/ILLEGAL[user]/name, "
                "/ENTRY[my_entry]/ILLEGAL[user]/role, /ENTRY[my_entry]/USER[user]/affiliation, /ENTRY[my_entry]/USER[user]/name, "
                "/ENTRY[my_entry]/USER[user]/role.",
                "The key /ENTRY[my_entry]/ILLEGAL[user]/affiliation will not be written.",
                "The key /ENTRY[my_entry]/ILLEGAL[user]/name will not be written.",
                "The key /ENTRY[my_entry]/ILLEGAL[user]/role will not be written.",
            ],
            id="variadic-groups-of-the-same-name-illegal-concept-multiple-fields",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/USER[user]/name",
                        "A user name",
                    ),
                    "/ENTRY[my_entry]/USERS[user]/name",
                    "An invalid group of the same name",
                ),
                "/ENTRY[my_entry]/SAMPLE[user]/name",
                "A sample group called user with a name",
            ),
            [
                "Instance name 'user' used for multiple different concepts: SAMPLE, USER, USERS. "
                "The following keys are affected: /ENTRY[my_entry]/SAMPLE[user]/name, "
                "/ENTRY[my_entry]/USERS[user]/name, /ENTRY[my_entry]/USER[user]/name.",
                "The key /ENTRY[my_entry]/USERS[user]/name will not be written.",
                "The key /ENTRY[my_entry]/SAMPLE[user]/name will not be written.",
                "The key /ENTRY[my_entry]/USER[user]/name will not be written.",
            ],
            id="variadic-groups-of-the-same-name-mix-of-valid-and-illegal-concepts",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        remove_from_dict(
                            remove_from_dict(
                                remove_from_dict(
                                    remove_from_dict(
                                        TEMPLATE,
                                        "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/any_fieldFIELD[any_fieldFIELD]",
                                        "required",
                                    ),
                                    "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/any_fieldFIELD[any_fieldFIELD]/@units",
                                    "required",
                                ),
                                "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/any_fieldFIELD[any_fieldFIELD]/@any_attrATTR_in_field[@any_attrATTR_in_field]",
                                "required",
                            ),
                            "/ENTRY[my_entry]/any_groupGROUP[any_groupGROUP]/@any_attrATTR[@any_attrATTR]",
                            "required",
                        ),
                        "/ENTRY[my_entry]/any_groupGROUP[some_group_name]/any_fieldFIELD[some_field_name]",
                        1.0,
                    ),
                    "/ENTRY[my_entry]/any_groupGROUP[some_group_name]/any_fieldFIELD[some_field_name]/@any_attrATTR_in_field[@some_attr_name]",
                    "new attr",
                ),
                "/ENTRY[my_entry]/any_groupGROUP[some_group_name]/@any_attrATTR[@some_attr_name]",
                "new attr",
            ),
            [],
            id="name-type-any",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/anamethatRENAMES[anamethatichangetothis]",
                "not_a_num",
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/anamethatRENAMES[anamethatichangetothis]"
                " should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in "
                "the NXDL as NX_INT."
            ],
            id="variadic-field-str-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                "not_a_num",
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/in"
                "t_value should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in "
                "the NXDL as NX_INT."
            ],
            id="string-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                "NOT_TRUE_OR_FALSE",
            ),
            [
                f"The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value should be one of the following Python types: (<class 'bool'>, <class '{np_bool}'>), as defined in the NXDL as NX_BOOLEAN."
            ],
            id="string-instead-of-bool",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                ["1", "2", "3"],
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value should"
                " be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="list-of-int-str-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                np.array([2.0, 3.0, 4.0], dtype=np.float32),
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value should be"
                " one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="array-of-float-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                [2, 3, 4],
            ),
            [],
            id="list-of-int-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                np.array([2, 3, 4], dtype=np.int32),
            ),
            [],
            id="array-of-int32-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018-00:00",
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value"
                " = 2022-01-22T12:14:12.05018-00:00 should be a timezone aware"
                " ISO8601 formatted str. For example, 2022-01-22T12:14:12.05018Z or 2022-01-22"
                "T12:14:12.05018+00:00."
            ],
            id="int-instead-of-date",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                0,
            ),
            [],
            id="int-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.complex128(0),
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT."
            ],
            id="complex-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value",
                "0",
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>, <class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_NUMBER."
            ],
            id="str-instead-of-number",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                np.array([0.0, 2]),
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value should be one"
                " of the following Python types: (<class 'str'>, <class 'numpy.character'>), as"
                " defined in the NXDL as NX_CHAR."
            ],
            id="wrong-type-ndarray-instead-of-char",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                np.array(["x", "2"]),
            ),
            [],
            id="valid-ndarray-instead-of-char",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"link": "/a-link"},
            ),
            [
                "Broken link at /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value to /a-link.",
                "The key /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value will not be written.",
                "The required field /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value hasn't been supplied.",
            ],
            id="link-dict-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value", -1
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value "
                "should be a positive int, but is -1."
            ],
            id="negative-posint",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                [-1, 2],
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value "
                "should be a positive int, but is [-1, 2]."
            ],
            id="negative-posint-list",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                np.array([-1, 2], dtype=np.int8),
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value should"
                " be a positive int, but is [-1  2]."
            ],
            id="negative-posint-array",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                [1, 2],
            ),
            [],
            id="positive-posint-list",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                np.array([1, 2], dtype=np.int8),
            ),
            [],
            id="positive-posint-array",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value", 3
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value should be one of the following Python types:"
                " (<class 'str'>, <class 'numpy.character'>),"
                " as defined in the NXDL as NX_CHAR."
            ],
            id="int-instead-of-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                np.array(["1", "2", "3"], dtype=np.str_),
            ),
            [],
            id="array-of-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                np.array(["1", "2", "3"], dtype=np.bytes_),
            ),
            [],
            id="array-of-bytes-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                ["list", "of", "chars"],
            ),
            [],
            id="list-of-string-instead-of-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value", None
            ),
            [],
            id="empty-optional-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.array([2.0, 3.0, 4.0], dtype=np.float32),
            ),
            [],
            id="array-of-float-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.array(["2.0", "3.0"], dtype=np.str_),
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value should be "
                "one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL "
                "as NX_FLOAT."
            ],
            id="array-of-str-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                [2],  # pylint: disable=E1126
            ),
            [],
            id="list-of-int-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.array([2]),  # pylint: disable=E1126
            ),
            [],
            id="array-of-int-instead-of-float",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                "required",
            ),
            [
                "The required field /ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value hasn't been supplied.",
                "There were attributes set for the field /ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value, but the field does not exist.",
            ],
            id="empty-required-field0",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/bool_value",
                "required",
            ),
            [
                "The required field /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/bool_value hasn't been supplied.",
                "There were attributes set for the field /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/bool_value, but the field does not exist.",
            ],
            id="empty-required-field1",
        ),
        pytest.param(
            remove_from_dict(
                remove_from_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/specified_group/specified_field",
                    "optional",
                ),
                "/ENTRY[my_entry]/specified_group/specified_field/@units",
                "optional",
            ),
            [
                "There were attributes set for the field /ENTRY[my_entry]/specified_group/specified_field, "
                "but the field does not exist.",
                "The attribute /ENTRY[my_entry]/specified_group/specified_field/@specified_attr_in_field "
                "will not be written.",
            ],
            id="removed-optional-value-with-attribute-remaining",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                "optional",
            ),
            [
                "Unit /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units in dataset without its field /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value.",
                "The attribute /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units will not be written.",
            ],
            id="removed-optional-value-with-unit-remaining",
        ),
        pytest.param(
            remove_from_dict(
                remove_from_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                    "required",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value/@units",
                "required",
            ),
            [
                "The required field /ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value hasn't been supplied."
            ],
            id="missing-required-value",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@group_attribute",
                "required",
            ),
            [
                "The required attribute /ENTRY[my_entry]/NXODD_name[nxodd_name]/@group_attribute hasn't been supplied."
            ],
            id="missing-required-group-attribute",
        ),
        pytest.param(
            set_whole_group_to_none(
                set_whole_group_to_none(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name",
                    "required",
                ),
                "/ENTRY[my_entry]/NXODD_name",
                "optional",
            ),
            ["The required group /ENTRY[my_entry]/NXODD_name hasn't been supplied."],
            id="all-required-fields-set-to-none",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018+00:00",
            ),
            [],
            id="UTC-with-+00:00",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018Z",
            ),
            [],
            id="UTC-with-Z",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                np.bytes_("2022-01-22T12:14:12.05018Z"),
            ),
            [],
            id="fixed-length-string-date",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018-00:00",
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value"
                " = 2022-01-22T12:14:12.05018-00:00 should be a timezone aware"
                " ISO8601 formatted str. For example, 2022-01-22T12:14:12.05018Z or 2022-01-22"
                "T12:14:12.05018+00:00."
            ],
            id="UTC-with--00:00",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type", "Wrong option"
            ),
            [
                "The value 'Wrong option' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type "
                "should be one of the following: "
                "['1st type', '2nd type', '3rd type', '4th type']."
            ],
            id="wrong-enum-choice",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                            "a very different type",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@custom",
                        True,
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum",
                    "3rd option",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum_custom",
                True,
            ),
            [
                "The value 'a very different type' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2 does not match "
                "with the enumerated items from the open enumeration: ['1st type open', '2nd type open'].",
                "The value '3rd option' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum "
                "does not match with the enumerated items from the open enumeration: ['1st option', '2nd option'].",
            ],
            id="open-enum-with-new-item",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                            {"compress": "a very different type", "strength": 2},
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@custom",
                        True,
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum",
                    {"compress": "3rd option", "strength": 4},
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum_custom",
                True,
            ),
            [
                "The value 'a very different type' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2 does not match "
                "with the enumerated items from the open enumeration: ['1st type open', '2nd type open'].",
                "The value '3rd option' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum "
                "does not match with the enumerated items from the open enumeration: ['1st option', '2nd option'].",
            ],
            id="open-enum-with-new-item-compressed",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                            "a very different type",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@custom",
                        False,
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum",
                    "3rd option",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum_custom",
                False,
            ),
            [
                "The value 'a very different type' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2 does not match "
                "with the enumerated items from the open enumeration: ['1st type open', '2nd type open']. "
                "When a different value is used, the boolean 'custom' attribute cannot be False.",
                "The value '3rd option' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum "
                "does not match with the enumerated items from the open enumeration: ['1st option', '2nd option']. "
                "When a different value is used, the boolean 'custom' attribute cannot be False.",
            ],
            id="open-enum-with-new-item-custom-false",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                    "a very different type",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum",
                "3rd option",
            ),
            [
                "The value 'a very different type' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2 does not match "
                "with the enumerated items from the open enumeration: ['1st type open', '2nd type open']. "
                "When a different value is used, a boolean 'custom=True' attribute must be added. "
                "It was added here automatically.",
                "The value '3rd option' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum "
                "does not match with the enumerated items from the open enumeration: ['1st option', '2nd option']. "
                "When a different value is used, a boolean 'custom=True' attribute must be added. "
                "It was added here automatically.",
            ],
            id="open-enum-with-new-item-custom-missing",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE, "/ENTRY[my_entry]/optional_parent/required_child", "required"
            ),
            [
                "The required field /ENTRY[my_entry]/optional_parent/required_child hasn't been supplied."
            ],
            id="atleast-one-required-child-not-provided-optional-parent",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/required_field",
                "required",
            ),
            [
                "The required field /ENTRY[my_entry]/OPTIONAL_group[my_group]/required_field hasn't been supplied."
            ],
            id="required-field-not-provided-in-variadic-optional-group",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/optional_field",
                "required",
            ),
            [],
            id="required-field-provided-in-variadic-optional-group",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE, "/ENTRY[my_entry]/optional_parent/required_child", None
                ),
                "/ENTRY[my_entry]/optional_parent/optional_child",
                None,
            ),
            [],
            id="no-child-provided-optional-parent",
        ),
        pytest.param(
            alter_dict(
                remove_from_dict(
                    remove_from_dict(
                        remove_from_dict(
                            remove_from_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/specified_group/specified_field",
                                "optional",
                            ),
                            "/ENTRY[my_entry]/specified_group/specified_field/@units",
                            "optional",
                        ),
                        "/ENTRY[my_entry]/specified_group/specified_field/@specified_attr_in_field",
                        "required",
                    ),
                    "/ENTRY[my_entry]/specified_group/@specified_attr",
                    "required",
                ),
                "/ENTRY[my_entry]/SAMPLE[specified_group]/specified_field",
                1.0,
            ),
            [
                "The required group /ENTRY[my_entry]/specified_group hasn't been supplied.",
                "Given group name 'SAMPLE' conflicts with the non-variadic name 'specified_group (req)', "
                "which should be of type NXdata.",
                "Field /ENTRY[my_entry]/SAMPLE[specified_group]/specified_field has no documentation.",
            ],
            id="illegal-concept-name-for-nonvariadic-group",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    remove_from_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/optional_parent/required_child",
                        "required",
                    ),
                    "/ENTRY[my_entry]/optional_parent/AXISNAME[required_child]",
                    1,
                ),
                "/ENTRY[my_entry]/optional_parent/AXISNAME[optional_child]",
                1,
            ),
            [],
            id="concept-name-given-for-nonvariadic-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/optional_parent/@AXISNAME_indices[@required_child_indices]",
                0,
            ),
            [],
            id="concept-name-given-for-optional-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/identified_calibration/identifier_1/some_field",
                "123",
            ),
            [
                "The type ('group') of '/ENTRY[my_entry]/identified_calibration/identifier_1' conflicts with the "
                "concept /ENTRY/identified_calibration/identifier_1, which is of type 'field'.",
                "Expected a field at /ENTRY[my_entry]/identified_calibration/identifier_1, but found a group.",
                "The group /ENTRY[my_entry]/identified_calibration/identifier_1 will not be written.",
                "The required field /ENTRY[my_entry]/identified_calibration/identifier_1 hasn't been supplied.",
                "The field /ENTRY[my_entry]/identified_calibration/identifier_1/some_field will not be written.",
            ],
            id="group-instead-of-named-field",
        ),
        pytest.param(
            alter_dict(
                remove_from_dict(
                    TEMPLATE, "/ENTRY[my_entry]/required_group/description", "optional"
                ),
                "/ENTRY[my_entry]/required_group",
                "123",
            ),
            [
                "The type ('field') of '/ENTRY[my_entry]/required_group' conflicts with the "
                "concept /ENTRY/required_group, which is of type 'group'.",
                "Expected a group at /ENTRY[my_entry]/required_group, but found a field or attribute.",
                "The field /ENTRY[my_entry]/required_group will not be written.",
                "The required group /ENTRY[my_entry]/required_group hasn't been supplied.",
            ],
            id="field-instead-of-named-group",
        ),
        # Internal links tests
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            remove_from_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/required_group/description",
                                "optional",
                            ),
                            "/ENTRY[my_entry]/required_group",
                            {"link": "/my_entry/required_group2"},
                        ),
                        "/ENTRY[my_entry]/required_group/@target",
                        "/my_entry/required_group2",
                    ),
                    "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                    {"link": "/my_entry/required_group2/description"},
                ),
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1/@target",
                "/my_entry/required_group2/description",
            ),
            [],
            id="internal-link-with-target",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    remove_from_dict(
                                        TEMPLATE,
                                        "/ENTRY[my_entry]/required_group/description",
                                    ),
                                    "/ENTRY[my_entry]/USER[user]/name",
                                    "A user name",
                                ),
                                "/ENTRY[my_entry]/required_group",
                                {"link": "/my_entry/user"},
                            ),
                            "/ENTRY[my_entry]/required_group/@target",
                            "/my_entry/user",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value/@long_name",
                        "my long name",
                    ),
                    "/ENTRY[my_entry]/identified_calibration/identifier_1",
                    {"link": "/my_entry/nxodd_name/char_value"},
                ),
                "/ENTRY[my_entry]/identified_calibration/identifier_1/@target",
                "/my_entry/nxodd_name/char_value",
            ),
            [],
            id="internal-links-with-additional-sub-objects",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    remove_from_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/required_group/description",
                        "optional",
                    ),
                    "/ENTRY[my_entry]/required_group",
                    {"link": "/my_entry/required_group2"},
                ),
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                {"link": "/my_entry/required_group2/description"},
            ),
            [],
            id="internal-link-missing-target",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                    {"link": "/my_entry/required_group2/description"},
                ),
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1/@target",
                "/another_entry/required_group2/description",
            ),
            [
                "A link was used for /ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1, but its @target attribute "
                "'/another_entry/required_group2/description' does not match with the link's "
                "target '/my_entry/required_group2/description'."
            ],
            id="internal-link-wrong-target",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    remove_from_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/required_group/description",
                        "optional",
                    ),
                    "/ENTRY[my_entry]/required_group",
                    {"link": "/my_entry/required_group2"},
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field",
                {"link": "/my_entry/specified_group/specified_field"},
            ),
            [
                "The value at /ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field "
                "should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), "
                "as defined in the NXDL as NX_INT."
            ],
            id="appdef-links-with-matching-nexus-types-wrong-dtype",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/USER[my_user]",
                    {"link": "/my_entry/my_group/required_field"},
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field",
                {"link": "/my_entry/specified_group"},
            ),
            [
                "The type ('group') of '/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field' "
                "conflicts with the concept /ENTRY/OPTIONAL_group/required_field, which is of type 'field'.",
                "Expected a field at /ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field, but found a group.",
                "The group /ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field will not be written.",
                "The required field /ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field hasn't been supplied.",
                "The attribute /ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field/@target will not be written.",
                "The type ('field') of '/ENTRY[my_entry]/USER[my_user]' conflicts with the concept "
                "/ENTRY/USER, which is of type 'group'.",
                "Expected a group at /ENTRY[my_entry]/USER[my_user], but found a field or attribute.",
                "The field /ENTRY[my_entry]/USER[my_user] will not be written.",
                "The attribute /ENTRY[my_entry]/USER[my_user]/@target will not be written.",
            ],
            id="appdef-links-with-wrong-nexus-types",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/identified_calibration",
                    {"link": "/my_entry/some_group"},
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"link": "/my_entry/specified_group/some_field"},
            ),
            [
                "Broken link at /ENTRY[my_entry]/identified_calibration to /my_entry/some_group.",
                "The key /ENTRY[my_entry]/identified_calibration will not be written.",
                "Broken link at /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value to /my_entry/specified_group/some_field.",
                "The key /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value will not be written.",
            ],
            id="appdef-broken-links",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/DATA[my_data]",
                    {"link": "/my_entry/my_group"},
                ),
                "/ENTRY[my_entry]/SAMPLE[my_sample]/name",
                {"link": "/my_entry/nxodd_name/char_value"},
            ),
            [],
            id="baseclass-links-with-matching-nexus-types",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/DATA[my_data]",
                    {"link": "/my_entry/my_group/required_field"},
                ),
                "/ENTRY[my_entry]/SAMPLE[my_sample]/name",
                {"link": "/my_entry/my_group"},
            ),
            [
                "The type ('field') of '/ENTRY[my_entry]/DATA[my_data]' conflicts with the concept "
                "/ENTRY/DATA, which is of type 'group'.",
                "Expected a group at /ENTRY[my_entry]/DATA[my_data], but found a field or attribute.",
                "The field /ENTRY[my_entry]/DATA[my_data] will not be written.",
                "The attribute /ENTRY[my_entry]/DATA[my_data]/@target will not be written.",
                "Expected a field at /ENTRY[my_entry]/SAMPLE[my_sample]/name, but found a group.",
                "The field /ENTRY[my_entry]/SAMPLE[my_sample]/name will not be written.",
            ],
            id="baseclass-links-with-wrong-nexus-types",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/SAMPLE[my_sample]",
                    {"link": "/my_entry/some_group"},
                ),
                "/ENTRY[my_entry]/SAMPLE[my_sample2]/name",
                {"link": "/my_entry/specified_group/some_field223"},
            ),
            [
                "Broken link at /ENTRY[my_entry]/SAMPLE[my_sample] to /my_entry/some_group.",
                "The key /ENTRY[my_entry]/SAMPLE[my_sample] will not be written.",
                "Broken link at /ENTRY[my_entry]/SAMPLE[my_sample2]/name to /my_entry/specified_group/some_field223.",
                "The key /ENTRY[my_entry]/SAMPLE[my_sample2]/name will not be written.",
            ],
            id="baseclass-broken-links",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/my_link",
                {
                    "link": "/my_entry/specified_group_with_no_name_type/specified_field_with_no_name_type"
                },
            ),
            [],
            id="valid-nxlink-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/my_link",
                {"link": "my_entry/required_group/non_existent_field"},
            ),
            [
                "Broken link at /ENTRY[my_entry]/my_link to my_entry/required_group/non_existent_field.",
                "The key /ENTRY[my_entry]/my_link will not be written.",
            ],
            id="invalid-nxlink-type",
        ),
        # External links tests
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value",
                {
                    "link": f"{VALIDATION_TEST_DATA_DIR}/NXtest_file.nxs:/my_entry/nxodd_two_name/posint_value"
                },
            ),
            [],
            id="external_link-valid-external-link",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value",
                {
                    "link": f"{VALIDATION_TEST_DATA_DIR}/NXtest_invalid_file.nxs:/my_entry/nxodd_two_name/posint_value"
                },
            ),
            [
                (
                    f"Linked external file '{VALIDATION_TEST_DATA_DIR}/NXtest_invalid_file.nxs' "
                    "for /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value was not found."
                ),
                (
                    "Broken link at /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value "
                    f"to {VALIDATION_TEST_DATA_DIR}/NXtest_invalid_file.nxs:/my_entry/nxodd_two_name/posint_value."
                ),
                "The key /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value will not be written.",
                "The required field /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value hasn't been supplied.",
            ],
            id="external_link-invalid-file-link",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value",
                {
                    "link": f"{VALIDATION_TEST_DATA_DIR}/NXtest_file.nxs:/my_entry/nxodd_two_name/non_existent_field"
                },
            ),
            [
                (
                    "Broken link at /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value "
                    f"to {VALIDATION_TEST_DATA_DIR}/NXtest_file.nxs:/my_entry/nxodd_two_name/non_existent_field."
                ),
                "The key /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value will not be written.",
                "The required field /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value hasn't been supplied.",
            ],
            id="external_link-non-existent-target-link",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value",
                {
                    "link": f"{VALIDATION_TEST_DATA_DIR}/NXtest_file.nxs:/my_entry/nxodd_two_name/bool_value"
                },
            ),
            [
                (
                    "The value at /ENTRY[my_entry]/NXODD_name[nxodd_two_name]/posint_value should be one of the following Python types: "
                    "(<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_POSINT."
                ),
            ],
            id="external_link-invalid-data-type-nxdata",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/duration",
                {
                    "link": f"{VALIDATION_TEST_DATA_DIR}/NXtest_file.nxs:/my_entry/my_instrument/my_source/type",
                },
            ),
            [
                "The value at /ENTRY[my_entry]/duration should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="external_link-invalid-data-type-field",
        ),
        pytest.param(
            alter_dict(
                remove_from_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/optional_parent/optional_child",
                    "optional",
                ),
                "/ENTRY[my_entry]/optional_parent/AXISNAME[optional_child]",
                "test value",
            ),
            [
                "The value at /ENTRY[my_entry]/optional_parent/AXISNAME[optional_child] should be "
                "one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as "
                "defined in the NXDL as NX_INT."
            ],
            id="concept-name-given-for-nonvariadic-field-wrong-type",
        ),
        pytest.param(
            remove_from_dict(TEMPLATE, "/ENTRY[my_entry]/required_group/description"),
            [
                "The required group /ENTRY[my_entry]/required_group hasn't been supplied."
            ],
            id="missing-empty-yet-required-group1",
        ),
        pytest.param(
            remove_from_dict(TEMPLATE, "/ENTRY[my_entry]/required_group2/description"),
            [
                "The required group /ENTRY[my_entry]/required_group2 hasn't been supplied."
            ],
            id="missing-empty-yet-required-group2",
        ),
        pytest.param(
            alter_dict(
                remove_from_dict(
                    TEMPLATE, "/ENTRY[my_entry]/required_group/description"
                ),
                "/ENTRY[entry]/required_group",
                None,
            ),
            [
                "The required group /ENTRY[my_entry]/required_group hasn't been supplied."
            ],
            id="allow-required-and-empty-group",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/optional_parent/req_group_in_opt_group/DATA[data]",
                "required",
            ),
            [
                "The required group /ENTRY[my_entry]/optional_parent/req_group_in_opt_group "
                "hasn't been supplied."
            ],
            id="req-group-in-opt-parent-removed",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array",
                ["0", 1, 2],
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT.",
                "The value '['0', 1, 2]' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array should be one of the following: [[0, 1, 2], [2, 3, 4]].",
            ],
            id="wrong-type-array-in-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array", [1, 2]
            ),
            [
                "The value '[1, 2]' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array should be one of the following: [[0, 1, 2], [2, 3, 4]]."
            ],
            id="wrong-value-array-in-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units",
                "m",
            ),
            [
                "The unit 'm' at /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units does not match with the unit category NX_ENERGY of 'float_value'."
            ],
            id="appdef-invalid-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/duration",
                    2,
                ),
                "/ENTRY[my_entry]/duration/@units",
                "kg",
            ),
            [
                "The unit 'kg' at /ENTRY[my_entry]/duration/@units does not match with the unit category NX_TIME of 'duration'."
            ],
            id="baseclass-invalid-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/MONOCHROMATOR[monochromator]/energy_dispersion",
                    0.5,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/MONOCHROMATOR[monochromator]/energy_dispersion/@units",
                "J/mm",
            ),
            [],
            id="baseclass-valid-unit-example",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                        1,
                    ),
                    "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position/@units",
                    "mm",
                ),
                "/ENTRY[my_entry]/SAMPLE[sample2]]/changer_position",
                1,
            ),
            [
                "The unit 'mm' at /ENTRY[my_entry]/SAMPLE[sample1]]/changer_position/@units does not match with the unit category NX_UNITLESS of 'changer_position'."
            ],
            id="baseclass-unitless-field",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    alter_dict(
                                        alter_dict(
                                            TEMPLATE,
                                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation]",
                                            1.0,
                                        ),
                                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation]/@transformation_type",
                                        "translation",
                                    ),
                                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation]/@units",
                                    "m",
                                ),
                                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]",
                                1.0,
                            ),
                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]/@transformation_type",
                            "rotation",
                        ),
                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]/@units",
                        "m",
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation_no_units]",
                    1.0,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation_no_units]/@transformation_type",
                "translation",
            ),
            [
                "The unit 'm' at /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]/@units "
                "does not match with the unit category NX_TRANSFORMATION of 'AXISNAME'. Based on the 'transformation_type' of the field "
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation], "
                "it should match with 'NX_ANGLE'.",
                "Field /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation_no_units] requires a unit "
                "in the unit category NX_TRANSFORMATION.",
            ],
            id="nxtransformations-translation-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    alter_dict(
                                        alter_dict(
                                            TEMPLATE,
                                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation]",
                                            1.0,
                                        ),
                                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation]/@transformation_type",
                                        "rotation",
                                    ),
                                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation]/@units",
                                    "degree",
                                ),
                                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]",
                                1.0,
                            ),
                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]/@transformation_type",
                            "translation",
                        ),
                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]/@units",
                        "degree",
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation_no_units]",
                    1.0,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation_no_units]/@transformation_type",
                "rotation",
            ),
            [
                "The unit 'degree' at /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]/@units "
                "does not match with the unit category NX_TRANSFORMATION of 'AXISNAME'. Based on the 'transformation_type' of the field "
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation], "
                "it should match with 'NX_LENGTH'.",
                "Field /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation_no_units] requires a unit "
                "in the unit category NX_TRANSFORMATION.",
            ],
            id="nxtransformations-rotation-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction]",
                        1.0,
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction_with_unit]",
                    1.0,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction_with_unit]/@units",
                "m",
            ),
            [
                "The unit 'm' at /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction_with_unit]/@units "
                "does not match with the unit category NX_TRANSFORMATION of 'AXISNAME'. Based on the 'transformation_type' of the field "
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction_with_unit], "
                "it should match with 'NX_UNITLESS'.",
            ],
            id="nxtransformations-direction-units",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value/@units",
                "required",
            ),
            [
                "Field /ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value requires a unit in the unit category NX_ENERGY."
            ],
            id="missing-unit",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value",
                "required",
            ),
            [
                "Unit /ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value/@units in dataset without its field /ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value.",
                "The attribute /ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value/@units will not be written.",
            ],
            id="unit-missing-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/required_group/illegal_name",
                1,
            ),
            [
                "Field /ENTRY[my_entry]/required_group/illegal_name has no documentation."
            ],
            id="add-undocumented-field",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/required_group/author",
                    "author",
                ),
                "/ENTRY[my_entry]/required_group/author/@illegal",
                "illegal_attribute",
            ),
            [
                "Attribute /ENTRY[my_entry]/required_group/author/@illegal has no documentation."
            ],
            id="add-undocumented-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEAM[my_beam]/@default",
                "unknown",
            ),
            [],
            id="group-with-only-attributes",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEAM[my_beam]/@illegal",
                "unknown",
            ),
            [
                "Attribute /ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEAM[my_beam]/@illegal has no documentation."
            ],
            id="group-with-illegal-attributes",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/optional_parent/required_child/@units",
                "s",
            ),
            [
                "The unit /ENTRY[my_entry]/optional_parent/required_child/@units = s has no documentation."
            ],
            id="field-with-illegal-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/ILLEGAL[my_source2]/type",
                "some type",
            ),
            [
                "Field /ENTRY[my_entry]/INSTRUMENT[my_instrument]/ILLEGAL[my_source2]/type has no documentation."
            ],
            id="bad-namefitting",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/data/test",
                1,
            ),
            ["Field /ENTRY[my_entry]/data/test has no documentation."],
            id="namefitting-of-illegal-named-group",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/USE[user]/name",
                "Some name",
            ),
            ["Field /ENTRY[my_entry]/USE[user]/name has no documentation."],
            id="namefitting-of-group-with-typo",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/USE[user]/test",
                "Some name",
            ),
            ["Field /ENTRY[my_entry]/USE[user]/test has no documentation."],
            id="namefitting-of-group-with-typo-and-new-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/duration",
                np.array([2.0, 3.0, 4.0], dtype=np.float32),
            ),
            [
                "The value at /ENTRY[my_entry]/duration should be"
                " one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="baseclass-wrong-dtype",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/duration/@units",
                "required",
            ),
            [
                "Field /ENTRY[my_entry]/duration requires a unit in the unit category NX_TIME."
            ],
            id="baseclass-missing-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEA[my_beam]/@illegal",
                "unknown",
            ),
            [
                "There were attributes set for the group or field /ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEA[my_beam], but the group or field does not exist.",
                "The attribute /ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEA[my_beam]/@illegal will not be written.",
            ],
            id="baseclass-attribute-missing-group",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/collection_time/@illegal",
                "s",
            ),
            [
                "There were attributes set for the field /ENTRY[my_entry]/collection_time, but the field does not exist.",
                "The attribute /ENTRY[my_entry]/collection_time/@illegal will not be written.",
            ],
            id="baseclass-attribute-missing-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/target_material",
                "Cu",
            ),
            [
                "The value 'Cu' at /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/target_material "
                "should be one of the following: ['Ta', 'W', 'depleted_U', 'enriched_U', 'Hg', 'Pb', 'C']."
            ],
            id="baseclass-wrong-enum",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type",
                    "Wrong source type",
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type/@custom",
                True,
            ),
            [
                "The value 'Wrong source type' at /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type does not match with the enumerated "
                "items from the open enumeration: ['Spallation Neutron Source', 'Pulsed Reactor Neutron Source', 'Reactor Neutron Source', "
                "'Synchrotron X-ray Source', 'Pulsed Muon Source', 'Rotating Anode X-ray', 'Fixed Tube X-ray', 'UV Laser', 'Free-Electron Laser', "
                "'Optical Laser', 'Ion Source', 'UV Plasma Source', 'Metal Jet X-ray', 'Laser', 'Dye Laser', 'Broadband Tunable Light Source', "
                "'Halogen Lamp', 'LED', 'Mercury Cadmium Telluride Lamp', 'Deuterium Lamp', 'Xenon Lamp', 'Globar']."
            ],
            id="baseclass-open-enum-with-new-item",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal_name",
                1,
            ),
            [
                "Field /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal_name has no documentation."
            ],
            id="baseclass-add-undocumented-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type/@illegal",
                "illegal_attribute",
            ),
            [
                "Attribute /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type/@illegal has no documentation."
            ],
            id="baseclass-add-undocumented-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal/@units",
                "illegal_attribute",
            ),
            [
                "Unit /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal/@units "
                "in dataset without its field /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal.",
                "The attribute /ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal/@units will not be written.",
            ],
            id="baseclass-add-unit-of-missing-undocumented-field",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/required_group/author",
                    "author",
                ),
                "/ENTRY[my_entry]/required_group/author/@units",
                "s",
            ),
            [
                "The unit /ENTRY[my_entry]/required_group/author/@units = s has no documentation."
            ],
            id="baseclass-field-with-illegal-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/identified_calibration/identifier_1",
                "123",
            ),
            [],
            id="specified-identifier-without-type",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/identified_calibration/identifier_1",
                    "123",
                ),
                "/ENTRY[my_entry]/identified_calibration/identifier_1/@type",
                "ORCID",
            ),
            [],
            id="specified-identifier-with-type",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/identifierNAME[identifier_id]",
                    "123",
                ),
                "/ENTRY[my_entry]/identifierNAME[identifier_id]/@type",
                "ORCID",
            ),
            [],
            id="name-fitted-identifier-with-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                "123",
            ),
            [],
            id="group-with-correct-concept",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                    "123",
                ),
                "/ENTRY[my_entry]/identified_calibration/identifier_2",
                "456",
            ),
            [
                "The required field /ENTRY[my_entry]/identified_calibration/identifier_1 hasn't been supplied."
            ],
            id="group-with-correct-concept-and-non-concept-sibling",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/COLLECTION[collection]/some_field",
                            0.5,
                        ),
                        "/ENTRY[my_entry]/COLLECTION[collection]/DATA[data]/some_field",
                        0.5,
                    ),
                    "/ENTRY[my_entry]/COLLECTION[collection]/DATA[data]/some_field/@units",
                    "mm",
                ),
                "/ENTRY[my_entry]/COLLECTION[collection]/@some_attr",
                0.5,
            ),
            [],
            id="variadic-nxcollection",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/named_collection/some_field",
                            0.5,
                        ),
                        "/ENTRY[my_entry]/named_collection/DATA[data]/some_field",
                        0.5,
                    ),
                    "/ENTRY[my_entry]/named_collection/DATA[data]/some_field/@units",
                    "mm",
                ),
                "/ENTRY[my_entry]/named_collection/@some_attr",
                0.5,
            ),
            [],
            id="nonvariadic-nxcollection",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/OPTIONAL_group[my_group]/required_field_set",
                    1,
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/some_field_set",
                1,
            ),
            [
                "Reserved suffix '_set' was used in /ENTRY[my_entry]/OPTIONAL_group[my_group]/some_field_set, "
                "but there is no associated field some_field."
            ],
            id="reserved-suffix-from-appdef",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/OPTIONAL_group[my_group]/FIELDNAME_weights[required_field_weights]",
                    0.1,
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/FIELDNAME_weights[some_random_field_weights]",
                0.1,
            ),
            [
                "Reserved suffix '_weights' was used in /ENTRY[my_entry]/OPTIONAL_group[my_group]/FIELDNAME_weights[some_random_field_weights], but there is no associated field some_random_field.",
            ],
            id="reserved-suffix-from-baseclass",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/OPTIONAL_group[my_group]/@BLUESKY_attr",
                            1.0,
                        ),
                        "/ENTRY[my_entry]/OPTIONAL_group[my_group]/@DECTRIS_attr",
                        1.0,
                    ),
                    "/ENTRY[my_entry]/OPTIONAL_group[my_group]/DECTRIS_field",
                    1,
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/@NX_attr",
                1.0,
            ),
            [
                "Reserved prefix @BLUESKY_ was used in /ENTRY[my_entry]/OPTIONAL_group[my_group]/@BLUESKY_attr, but is not valid in NXtest.",
                "Attribute /ENTRY[my_entry]/OPTIONAL_group[my_group]/@BLUESKY_attr has no documentation.",
                "Reserved prefix @DECTRIS_ was used in /ENTRY[my_entry]/OPTIONAL_group[my_group]/@DECTRIS_attr, but is not valid in NXtest. "
                "It is only valid in the context of NXmx.",
                "Attribute /ENTRY[my_entry]/OPTIONAL_group[my_group]/@DECTRIS_attr has no documentation.",
                "Reserved prefix DECTRIS_ was used in /ENTRY[my_entry]/OPTIONAL_group[my_group]/DECTRIS_field, but is not valid in NXtest. "
                "It is only valid in the context of NXmx.",
                "Field /ENTRY[my_entry]/OPTIONAL_group[my_group]/DECTRIS_field has no documentation.",
                "Attribute /ENTRY[my_entry]/OPTIONAL_group[my_group]/@NX_attr has no documentation.",
            ],
            id="reserved-prefix",
        ),
        pytest.param(
            compress_paths_in_dict(
                TEMPLATE,
                [
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value"
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value",
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type",
                ],
            ),
            [],
            id="appdef-compressed",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                    {"compress": np.int64(2.0), "strength": 1},
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": np.float32(2.0), "strength": 1},
            ),
            [
                "The value at /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value "
                "should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), as defined in the "
                "NXDL as NX_INT."
            ],
            id="appdef-compressed-wrong-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": 2, "strength": 10},
            ),
            [
                "Compression strength for /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value = "
                "{'compress': 2, 'strength': 10} should be an integer between 0 and 9.",
            ],
            id="appdef-compressed-strength-invalid-upper",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": 2, "strength": -1},
            ),
            [
                "Compression strength for /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value = "
                "{'compress': 2, 'strength': -1} should be an integer between 0 and 9.",
            ],
            id="appdef-compressed-strength-invalid-lower",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": 2, "strength": 5.0},
            ),
            [
                "Compression strength for /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value = "
                "{'compress': 2, 'strength': 5.0} should be an integer between 0 and 9.",
            ],
            id="appdef-compressed-strength-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": 2, "strength": "5"},
            ),
            [
                "Compression strength for /ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value = "
                "{'compress': 2, 'strength': '5'} should be an integer between 0 and 9.",
            ],
            id="appdef-compressed-strength-string",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": 2, "strength": np.int64(5)},
            ),
            [],
            id="appdef-compressed-strength-numpy-integer",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"compress": np.float32(2.0), "strength": 0},
            ),
            [
                "Compression strength for /ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value "
                "is 0. The value '2.0' will be written effectively uncompressed.",
            ],
            id="appdef-compressed-strength-0",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"compress": np.float32(2.0)},
            ),
            [],
            id="appdef-compressed-strength-not-a-keyword",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": np.int64(2), "strength": 1},
            ),
            [],
            id="baseclass-compressed",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": np.float32(2.0), "strength": 3},
            ),
            [
                "The value at /ENTRY[my_entry]/SAMPLE[sample1]]/changer_position "
                "should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), as defined in the "
                "NXDL as NX_INT."
            ],
            id="baseclass-compressed-wrong-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": 2, "filter": "gzip", "strength": 3},
            ),
            [],
            id="baseclass-compressed-filter-supported-true-gzip",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": 2, "filter": "blosc", "strength": 3},
            ),
            [],
            id="baseclass-compressed-filter-supported-true-blosc",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": 2, "filter": "zstd", "strength": 3},
            ),
            [
                "Compression filter for /ENTRY[my_entry]/SAMPLE[sample1]]/"
                "changer_position is not any of ['gzip', 'blosc']."
            ],
            id="baseclass-compressed-filter-supported-false",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/symbol_group/field_b",
                np.ones(8),  # field_a has 10, field_b has 8 — symbol "n" mismatch
            ),
            [
                "Inconsistent dimensions for NXDL symbol 'n' in group "
                "'/ENTRY[my_entry]/symbol_group': "
                "'field_a': size 10, 'field_b': size 8."
            ],
            id="symbol-size-mismatch",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@AXISNAME_indices[@axis_a_indices]",
                "required",
            ),
            [
                "The required attribute /ENTRY[my_entry]/NXODD_name[nxodd_name]/@AXISNAME_indices hasn't been supplied."
            ],
            id="missing-required-variadic-axisname-indices-attribute",
        ),
        # NXdata structural violation tests (dict/template path)
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                "required",
            ),
            [
                "NXdata /ENTRY[my_entry]/NXODD_name[nxodd_name]/data:"
                " @signal='data' but no data found in the NXdata group."
            ],
            id="nxdata-missing-signal-data",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                            np.ones(5),
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                        ["q", "r"],
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                    np.arange(5, dtype=float),
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[r]",
                np.arange(5, dtype=float),
            ),
            [
                "NXdata /ENTRY[my_entry]/NXODD_name[nxodd_name]@axes:"
                " @axes has 2 entries but signal 'data' has rank 1."
            ],
            id="nxdata-axes-rank-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                    np.ones(5),
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                "q",
            ),
            [
                "NXdata /ENTRY[my_entry]/NXODD_name[nxodd_name]/q:"
                " @axes references axis 'q' which has no data."
            ],
            id="nxdata-missing-axis",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                        np.ones(5),
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                    "q",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                np.ones(3),
            ),
            [
                "NXdata /ENTRY[my_entry]/NXODD_name[nxodd_name]/q:"
                " 'q'.shape[0]=3 does not match signal dimension 0"
                " (expected 5 or 6)."
            ],
            id="nxdata-axis-shape-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                                np.ones(5),
                            ),
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                            "q",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                        np.arange(5, dtype=float),
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@auxiliary_signals",
                    "aux",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[aux]",
                np.ones(3),
            ),
            [
                "NXdata /ENTRY[my_entry]/NXODD_name[nxodd_name]/aux:"
                " Auxiliary signal 'aux' has shape (3,) but signal 'data'"
                " has shape (5,); they must be equal."
            ],
            id="nxdata-aux-signal-shape-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                            np.ones(5),
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                        "q",
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                    np.arange(5, dtype=float),
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/data_errors",
                np.ones(3),
            ),
            [
                "NXdata /ENTRY[my_entry]/NXODD_name[nxodd_name]/data_errors:"
                " 'data_errors' has shape (3,) but 'data' has shape (5,);"
                " errors must match field shape.",
                "Field /ENTRY[my_entry]/NXODD_name[nxodd_name]/data_errors"
                " has no documentation.",
            ],
            id="nxdata-errors-shape-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                        np.ones(5),
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                    "q",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                np.arange(5, dtype=float),
            ),
            [],
            id="nxdata-valid-with-axis",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                {
                    "link": "/my_entry/nxodd_name/posint_value",
                    "shape": (slice(0, 2),),
                },
            ),
            "",
            id="nxdata-signal-link-with-shape-not-mutated",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                {"link": ["file1.h5:/data", "file2.h5:/data"]},
            ),
            "",
            id="list-form-vds-link-not-misclassified",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    **WL_AXIS,
                    "DATA[data]": link_to_posint_value(slice(0, 2)),
                    "AXISNAME[wl]": link_to_posint_value(slice(1, 3)),
                }
            ),
            "",
            id="nxdata-signal-and-axis-link-with-shape",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    **WL_AXIS,
                    "DATA[data]": np.array([1, 2]),
                    "AXISNAME[wl]": link_to_posint_value(slice(0, 2)),
                }
            ),
            "",
            id="nxdata-axis-link-with-shape",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    **WL_AXIS,
                    "DATA[data]": np.array([1]),
                    "AXISNAME[wl]": link_to_posint_value(2),
                }
            ),
            "",
            id="nxdata-axis-link-with-scalar-shape",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    **WL_AXIS,
                    "DATA[data]": np.array([1, 2, 3]),
                    "AXISNAME[wl]": link_to_posint_value(slice(0, 2)),
                }
            ),
            [
                "Length of axis /ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[wl] does not match to "
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/data in dimension 0"
            ],
            id="nxdata-axis-link-with-mismatching-shape",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    **WL_AXIS,
                    "DATA[data]": np.array([1, 2]),
                    "AXISNAME[wl]": {"link": ["file1.h5:/data", "file2.h5:/data"]},
                }
            ),
            "",
            id="nxdata-axis-list-form-vds-link",
        ),
        pytest.param(
            alter_nxodd_group({"DATA[data]": link_to_posint_value(slice(0, 2), 0)}),
            [
                "The shape (slice(0, 2, None), 0) of the link at /ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data] "
                "does not fit the linked field /my_entry/nxodd_name/posint_value.",
                "The key /ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data] will not be written.",
                "Missing data for signal in /ENTRY[my_entry]/NXODD_name[nxodd_name]/data.",
            ],
            id="nxdata-signal-link-with-invalid-shape",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    "@auxiliary_signals": ["aux"],
                    "DATA[aux]": link_to_posint_value(slice(0, 2)),
                    "FIELDNAME_errors[data_errors]": link_to_posint_value(slice(0, 2)),
                    "number_value": link_to_posint_value(slice(0, 2)),
                }
            ),
            "",
            id="nxdata-non-signal-link-with-shape-not-mutated",
        ),
        pytest.param(
            alter_nxodd_group(
                {**WL_AXIS, "AXISNAME[wl]": np.array([1])}, remove=("@signal",)
            ),
            [
                "The required attribute /ENTRY[my_entry]/NXODD_name[nxodd_name]/@signal hasn't been supplied."
            ],
            id="nxdata-missing-required-signal-attribute",
        ),
    ],
)
def test_validate_data_dict(data_dict, error_messages, caplog, request):
    """Unit test for the data validation routine on the template."""

    if not error_messages:
        original_links = {
            path: dict(value)
            for path, value in data_dict.items()
            if path.startswith("/ENTRY[my_entry]/NXODD_name[nxodd_name]/")
            and isinstance(value, Mapping)
            and "link" in value
        }
        with caplog.at_level(logging.WARNING):
            assert validate_dict_against("NXtest", data_dict)
        assert caplog.text == ""
        # A {"link": ...} entry (and any VDS "shape" slice) must survive
        # validation unchanged.
        for path, original_link in original_links.items():
            assert data_dict[path] == original_link
    else:
        if request.node.callspec.id in (
            "field-with-illegal-unit",
            "baseclass-field-with-illegal-unit",
            "open-enum-with-new-item",
            "open-enum-with-new-item-compressed",
            "open-enum-with-new-item-custom-missing",
            "baseclass-open-enum-with-new-item",
            "appdef-compressed-strength-0",
        ):
            with caplog.at_level(logging.INFO):
                assert validate_dict_against("NXtest", data_dict)
                for expected_message, rec in zip(error_messages, caplog.records):
                    assert expected_message == format_error_message(rec.message)
        else:
            with caplog.at_level(logging.WARNING):
                assert not validate_dict_against("NXtest", data_dict)
            assert len(caplog.records) == len(error_messages)
            for expected_message, rec in zip(error_messages, caplog.records):
                assert expected_message == format_error_message(rec.message)


def test_validation_does_not_copy_large_arrays():
    """Validation must not copy the arrays of the template."""
    data = np.zeros(2_000_000)  # 16 MB
    data_dict = Template(TEMPLATE)
    data_dict["optional"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value"] = data

    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        start = tracemalloc.get_traced_memory()[0]
        assert validate_dict_against("NXtest", data_dict)
        peak = tracemalloc.get_traced_memory()[1] - start
    finally:
        if not was_tracing:
            tracemalloc.stop()

    assert peak < data.nbytes / 2
    assert (
        data_dict["optional"]["/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value"]
        is data
    )


def test_missing_required_indices_of_named_axis(caplog):
    """A required @<axis>_indices attribute is checked if the axis is in @axes."""
    data_group = "/ENTRY[entry]/DATA[data]"
    template = Template()
    template["/ENTRY[entry]/definition"] = "NXxps"
    template[f"{data_group}/@signal"] = "data"
    template[f"{data_group}/@axes"] = ["energy"]
    template[f"{data_group}/DATA[data]"] = np.arange(3.0)
    template[f"{data_group}/energy"] = np.arange(3.0)
    template[f"{data_group}/energy/@units"] = "eV"

    with caplog.at_level(logging.WARNING):
        assert not validate_dict_against("NXxps", template)
    assert (
        f"The required attribute {data_group}/@energy_indices hasn't been supplied."
        in caplog.text
    )


@pytest.mark.parametrize(
    "data_dict,error_messages",
    [
        pytest.param(TEMPLATE, "", id="valid-data-dict"),
        pytest.param(listify_template(TEMPLATE), "", id="lists"),
        pytest.param(
            alter_dict(TEMPLATE, "/@default", "my_entry"),
            "",
            id="root-level-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/anamethatRENAMES[anamethatichangetothis]",
                "not_a_num",
            ),
            [
                "The value at /my_entry/nxodd_name/anamethatichangetothis should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="variadic-field-str-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                "not_a_num",
            ),
            [
                "The value at /my_entry/nxodd_name/int_value should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in "
                "the NXDL as NX_INT."
            ],
            id="string-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                "NOT_TRUE_OR_FALSE",
            ),
            [
                "The value at /my_entry/nxodd_name/bool_value should be one of the following Python types: "
                f"(<class 'bool'>, <class '{np_bool}'>), as defined in the NXDL as NX_BOOLEAN."
            ],
            id="string-instead-of-bool",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                ["1", "2", "3"],
            ),
            [
                "The value at /my_entry/nxodd_name/int_value should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="list-of-int-str-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                np.array([2.0, 3.0, 4.0], dtype=np.float32),
            ),
            [
                "The value at /my_entry/nxodd_name/int_value should be"
                " one of the following Python types: (<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="array-of-float-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                [2, 3, 4],
            ),
            [],
            id="list-of-int-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                np.array([2, 3, 4], dtype=np.int32),
            ),
            [],
            id="array-of-int32-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018-00:00",
            ),
            [
                "The value at /my_entry/nxodd_name/date_value"
                " = 2022-01-22T12:14:12.05018-00:00 should be a timezone aware"
                " ISO8601 formatted str. For example, 2022-01-22T12:14:12.05018Z or 2022-01-22"
                "T12:14:12.05018+00:00."
            ],
            id="int-instead-of-date",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                0,
            ),
            [
                "The value at /my_entry/nxodd_name/float_value should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
            ],
            id="int-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.complex128(0),
            ),
            [
                "The value at /my_entry/nxodd_name/float_value should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT."
            ],
            id="complex-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value",
                "0",
            ),
            [
                "The value at /my_entry/nxodd_name/number_value should be one of the following Python types: (<class 'int'>, <class 'numpy.integer'>, <class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_NUMBER."
            ],
            id="str-instead-of-number",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                np.array([0.0, 2]),
            ),
            [
                "The value at /my_entry/nxodd_name/char_value should be one"
                " of the following Python types: (<class 'str'>, <class 'numpy.character'>), as"
                " defined in the NXDL as NX_CHAR."
            ],
            id="wrong-type-ndarray-instead-of-char",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"link": "/a-link"},
            ),
            [
                "No path '/a-link' available to be linked.",
                "The required field /my_entry/nxodd_name/int_value hasn't been supplied.",
            ],
            id="link-dict-instead-of-int",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value", -1
            ),
            [
                "The value at /my_entry/nxodd_name/posint_value "
                "should be a positive int, but is -1."
            ],
            id="negative-posint",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                [-1, 2],
            ),
            [
                "The value at /my_entry/nxodd_name/posint_value "
                "should be a positive int, but is -1."
            ],
            id="negative-posint-list",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                np.array([-1, 2], dtype=np.int8),
            ),
            [
                "The value at /my_entry/nxodd_name/posint_value "
                "should be a positive int, but is -1."
            ],
            id="negative-posint-array",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                [1, 2],
            ),
            [],
            id="positive-posint-list",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value",
                np.array([1, 2], dtype=np.int8),
            ),
            [],
            id="positive-posint-array",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value", 3
            ),
            [
                "The value at /my_entry/nxodd_name/char_value should be one of the following "
                "Python types: (<class 'str'>, <class 'numpy.character'>), "
                "as defined in the NXDL as NX_CHAR."
            ],
            id="int-instead-of-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                np.array(["1", "2", "3"], dtype=np.bytes_),
            ),
            [],
            id="array-of-bytes-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value",
                ["list", "of", "chars"],
            ),
            [],
            id="list-of-string-instead-of-chars",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value", None
            ),
            [],
            id="empty-optional-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.array([2.0, 3.0, 4.0], dtype=np.float32),
            ),
            [],
            id="array-of-float-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                [2],  # pylint: disable=E1126
            ),
            [
                "The value at /my_entry/nxodd_name/float_value should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
            ],
            id="list-of-int-instead-of-float",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                np.array([2]),  # pylint: disable=E1126
            ),
            [
                "The value at /my_entry/nxodd_name/float_value should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT."
            ],
            id="array-of-int-instead-of-float",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                "required",
            ),
            [
                "The required field /my_entry/nxodd_name/bool_value hasn't been supplied.",
            ],
            id="empty-required-field0",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_two_name]/bool_value",
                "required",
            ),
            [
                "The required field /my_entry/nxodd_two_name/bool_value hasn't been supplied.",
            ],
            id="empty-required-field1",
        ),
        pytest.param(
            remove_from_dict(
                remove_from_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value",
                    "required",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value/@units",
                "required",
            ),
            [
                "The required field /my_entry/nxodd_name/bool_value hasn't been supplied."
            ],
            id="missing-required-value",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@group_attribute",
                "required",
            ),
            [
                "The required attribute /my_entry/nxodd_name/@group_attribute hasn't been supplied."
            ],
            id="missing-required-group-attribute",
        ),
        pytest.param(
            set_whole_group_to_none(
                set_whole_group_to_none(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name",
                    "required",
                ),
                "/ENTRY[my_entry]/NXODD_name",
                "optional",
            ),
            ["The required group /my_entry/NXODD_name hasn't been supplied."],
            id="all-required-fields-set-to-none",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018+00:00",
            ),
            [],
            id="UTC-with-+00:00",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018Z",
            ),
            [],
            id="UTC-with-Z",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                np.bytes_("2022-01-22T12:14:12.05018Z"),
            ),
            [],
            id="fixed-length-string-date",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value",
                "2022-01-22T12:14:12.05018-00:00",
            ),
            [
                "The value at /my_entry/nxodd_name/date_value = 2022-01-22T12:14:12.05018-00:00 "
                "should be a timezone aware ISO8601 formatted str. For example, "
                "2022-01-22T12:14:12.05018Z or 2022-01-22T12:14:12.05018+00:00."
            ],
            id="UTC-with--00:00",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type", "Wrong option"
            ),
            [
                "The value 'Wrong option' at /my_entry/nxodd_name/type should "
                "be one of the following: "
                "['1st type', '2nd type', '3rd type', '4th type']."
            ],
            id="wrong-enum-choice",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                "a very different type",
            ),
            [
                "The value 'a very different type' at /my_entry/nxodd_name/type2 does not match with the "
                "enumerated items from the open enumeration: ['1st type open', '2nd type open']. When a "
                "different value is used, a boolean 'custom=True' attribute must be added."
            ],
            id="open-enum-with-new-item",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                            "a very different type",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@custom",
                        False,
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum",
                    "3rd option",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum_custom",
                False,
            ),
            [
                "The value 'a very different type' at /my_entry/nxodd_name/type2 does not match "
                "with the enumerated items from the open enumeration: ['1st type open', '2nd type open']. "
                "When a different value is used, the boolean 'custom' attribute cannot be False.",
                "The value '3rd option' at /my_entry/nxodd_name/type2/@attribute_with_open_enum "
                "does not match with the enumerated items from the open enumeration: ['1st option', '2nd option']. "
                "When a different value is used, the boolean 'custom' attribute cannot be False.",
            ],
            id="open-enum-with-new-item-custom-false",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2",
                    "a very different type",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type2/@attribute_with_open_enum",
                "3rd option",
            ),
            [
                "The value 'a very different type' at /my_entry/nxodd_name/type2 does not match "
                "with the enumerated items from the open enumeration: ['1st type open', '2nd type open']. "
                "When a different value is used, a boolean 'custom=True' attribute must be added.",
                "The value '3rd option' at /my_entry/nxodd_name/type2/@attribute_with_open_enum "
                "does not match with the enumerated items from the open enumeration: ['1st option', '2nd option']. "
                "When a different value is used, a boolean 'custom=True' attribute must be added.",
            ],
            id="open-enum-with-new-item-custom-missing",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE, "/ENTRY[my_entry]/optional_parent/required_child", "required"
            ),
            [
                "The required field /my_entry/optional_parent/required_child hasn't been supplied."
            ],
            id="atleast-one-required-child-not-provided-optional-parent",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/required_field",
                "required",
            ),
            [
                "The required field /my_entry/my_group/required_field hasn't been supplied."
            ],
            id="required-field-not-provided-in-variadic-optional-group",
        ),
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/optional_field",
                "required",
            ),
            [],
            id="required-field-provided-in-variadic-optional-group",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE, "/ENTRY[my_entry]/optional_parent/required_child", None
                ),
                "/ENTRY[my_entry]/optional_parent/optional_child",
                None,
            ),
            [],
            id="no-child-provided-optional-parent",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/identified_calibration/identifier_1/some_field",
                "123",
            ),
            [
                # Does not get checked because of the caplog
                # "Group '/my_entry/identified_calibration/identifier_1' does not have an NX_class "
                # "attribute and will therefore not be validated.",
                "The required field /my_entry/identified_calibration/identifier_1 hasn't been supplied.",
            ],
            id="group-instead-of-named-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/identified_calibration",
                "123",
            ),
            [
                "The type ('field') of 'identified_calibration' conflicts with the "
                "concept /ENTRY/identified_calibration, which is of type 'group'."
            ],
            id="field-instead-of-named-group",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            remove_from_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/required_group/description",
                                "optional",
                            ),
                            "/ENTRY[my_entry]/required_group",
                            {"link": "/my_entry/required_group2"},
                        ),
                        "/ENTRY[my_entry]/required_group/@target",
                        "/my_entry/required_group2",
                    ),
                    "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                    {"link": "/my_entry/required_group2/description"},
                ),
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1/@target",
                "/my_entry/required_group2/description",
            ),
            [],
            id="internal-link-with-target",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    remove_from_dict(
                                        TEMPLATE,
                                        "/ENTRY[my_entry]/required_group/description",
                                    ),
                                    "/ENTRY[my_entry]/USER[user]/name",
                                    "A user name",
                                ),
                                "/ENTRY[my_entry]/required_group",
                                {"link": "/my_entry/user"},
                            ),
                            "/ENTRY[my_entry]/required_group/@target",
                            "/my_entry/user",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value/@long_name",
                        "my long name",
                    ),
                    "/ENTRY[my_entry]/identified_calibration/identifier_1",
                    {"link": "/my_entry/nxodd_name/char_value"},
                ),
                "/ENTRY[my_entry]/identified_calibration/identifier_1/@target",
                "/my_entry/nxodd_name/char_value",
            ),
            [],
            id="internal-links-with-additional-sub-objects",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    remove_from_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/required_group/description",
                        "optional",
                    ),
                    "/ENTRY[my_entry]/required_group",
                    {"link": "/my_entry/required_group2"},
                ),
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                {"link": "/my_entry/required_group2/description"},
            ),
            [
                "A link was used for /my_entry/identified_calibration/identifier_1, "
                "but no '@target' attribute was found.",
                "A link was used for /my_entry/required_group, but no '@target' "
                "attribute was found.",
            ],
            id="internal-link-missing-target",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                    {"link": "/my_entry/required_group2/description"},
                ),
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1/@target",
                "/another_entry/required_group2/description",
            ),
            [
                "A link was used for /my_entry/identified_calibration/identifier_1, but its @target attribute "
                "'/another_entry/required_group2/description' does not match with the link's "
                "target '/my_entry/required_group2/description'."
            ],
            id="internal-link-wrong-target",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            remove_from_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/required_group/description",
                                "optional",
                            ),
                            "/ENTRY[my_entry]/required_group",
                            {"link": "/my_entry/required_group2"},
                        ),
                        "/ENTRY[my_entry]/required_group/@target",
                        "/my_entry/required_group2",
                    ),
                    "/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field",
                    {"link": "/my_entry/specified_group/specified_field"},
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field/@target",
                "/my_entry/specified_group/specified_field",
            ),
            [
                "The value at /my_entry/some_group/required_field should be one of the following "
                "Python types: (<class 'int'>, <class 'numpy.integer'>), "
                "as defined in the NXDL as NX_INT."
            ],
            id="appdef-links-with-matching-nexus-types-wrong-dtype",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/USER[my_user]",
                            {"link": "/my_entry/my_group/required_field"},
                        ),
                        "/ENTRY[my_entry]/USER[my_user]/@target",
                        "/my_entry/my_group/required_field",
                    ),
                    "/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field",
                    {"link": "/my_entry/specified_group"},
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[some_group]/required_field/@target",
                "/my_entry/specified_group",
            ),
            [
                # "Expected a group at /my_entry/my_user, but found a field or attribute.",
                "Expected a field at /my_entry/some_group/required_field, but found a group.",
                "The required field /my_entry/some_group/required_field hasn't been supplied.",
            ],
            id="appdef-links-with-wrong-nexus-types",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/identified_calibration",
                    {"link": "/my_entry/some_group"},
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"link": "/my_entry/specified_group/some_field"},
            ),
            [
                "No path '/my_entry/specified_group/some_field' available to be linked.",
                "No path '/my_entry/some_group' available to be linked.",
            ],
            id="appdef-broken-links",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/MONITOR[my_monitor]",
                            {"link": "/my_entry/required_group"},
                        ),
                        "/ENTRY[my_entry]/MONITOR[my_monitor]/@target",
                        "/my_entry/required_group",
                    ),
                    "/ENTRY[my_entry]/SAMPLE[my_sample]/name",
                    {"link": "/my_entry/nxodd_name/char_value"},
                ),
                "/ENTRY[my_entry]/SAMPLE[my_sample]/name/@target",
                "/my_entry/nxodd_name/char_value",
            ),
            [],
            id="baseclass-links-with-matching-nexus-types",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/MONITOR[my_monitor]",
                            {"link": "/my_entry/my_group/required_field"},
                        ),
                        "/ENTRY[my_entry]/MONITOR[my_monitor]/@target",
                        "/my_entry/my_group/required_field",
                    ),
                    "/ENTRY[my_entry]/SAMPLE[my_sample]/name",
                    {"link": "/my_entry/required_group"},
                ),
                "/ENTRY[my_entry]/SAMPLE[my_sample]/name/@target",
                "/my_entry/required_group",
            ),
            [
                # This produces valid groups/fields, we can't guard against this.
            ],
            id="baseclass-links-with-wrong-nexus-types",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/SAMPLE[my_sample]",
                    {"link": "/my_entry/some_group"},
                ),
                "/ENTRY[my_entry]/SAMPLE[my_sample2]/name",
                {"link": "/my_entry/specified_group/some_field223"},
            ),
            [
                "No path '/my_entry/specified_group/some_field223' available to be linked.",
                "No path '/my_entry/some_group' available to be linked.",
            ],
            id="baseclass-broken-links",
        ),
        pytest.param(
            remove_from_dict(TEMPLATE, "/ENTRY[my_entry]/required_group/description"),
            ["The required group /my_entry/required_group hasn't been supplied."],
            id="missing-empty-yet-required-group1",
        ),
        pytest.param(
            remove_from_dict(TEMPLATE, "/ENTRY[my_entry]/required_group2/description"),
            ["The required group /my_entry/required_group2 hasn't been supplied."],
            id="missing-empty-yet-required-group2",
        ),
        pytest.param(
            alter_dict(
                remove_from_dict(
                    TEMPLATE, "/ENTRY[my_entry]/required_group/description"
                ),
                "/ENTRY[entry]/required_group",
                None,
            ),
            ["The required group /my_entry/required_group hasn't been supplied."],
            id="allow-required-and-empty-group",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/optional_parent/req_group_in_opt_group/DATA[data]",
                "required",
            ),
            [
                "The required group /my_entry/optional_parent/req_group_in_opt_group "
                "hasn't been supplied."
            ],
            id="req-group-in-opt-parent-removed",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE, "/ENTRY[my_entry]/NXODD_name[nxodd_name]/type/@array", [1, 2]
            ),
            [
                "The value '[1 2]' at /my_entry/nxodd_name/type/@array should be one of the following: "
                "[[0, 1, 2], [2, 3, 4]]."
            ],
            id="wrong-value-array-in-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units",
                "m",
            ),
            [
                "The unit 'm' at /my_entry/nxodd_name/float_value/@units does not match with the unit category NX_ENERGY of 'float_value'."
            ],
            id="appdef-invalid-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/duration",
                    2,
                ),
                "/ENTRY[my_entry]/duration/@units",
                "kg",
            ),
            [
                "The unit 'kg' at /my_entry/duration/@units does not match with the unit category NX_TIME of 'duration'."
            ],
            id="baseclass-invalid-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/MONOCHROMATOR[monochromator]/energy_dispersion",
                    0.5,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/MONOCHROMATOR[monochromator]/energy_dispersion/@units",
                "J/mm",
            ),
            [],
            id="baseclass-valid-unit-example",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                        1,
                    ),
                    "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position/@units",
                    "mm",
                ),
                "/ENTRY[my_entry]/SAMPLE[sample2]]/changer_position",
                1,
            ),
            [
                "The unit 'mm' at /my_entry/sample1/changer_position/@units does not match with the unit category NX_UNITLESS of 'changer_position'."
            ],
            id="baseclass-unitless-field",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    alter_dict(
                                        alter_dict(
                                            TEMPLATE,
                                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation]",
                                            1.0,
                                        ),
                                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation]/@transformation_type",
                                        "translation",
                                    ),
                                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation]/@units",
                                    "m",
                                ),
                                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]",
                                1.0,
                            ),
                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]/@transformation_type",
                            "rotation",
                        ),
                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_translation]/@units",
                        "m",
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation_no_units]",
                    1.0,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[translation_no_units]/@transformation_type",
                "translation",
            ),
            [
                "Field /my_entry/my_instrument/source/transformations/translation_no_units requires a unit in the unit category NX_TRANSFORMATION.",
                "The unit 'm' at /my_entry/my_instrument/source/transformations/wrong_translation/@units does not match with the unit category NX_TRANSFORMATION of 'AXISNAME'. "
                "Based on the 'transformation_type' of the field /my_entry/my_instrument/source/transformations/wrong_translation, it should match with 'NX_ANGLE'.",
            ],
            id="nxtransformations-translation-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                alter_dict(
                                    alter_dict(
                                        alter_dict(
                                            TEMPLATE,
                                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation]",
                                            1.0,
                                        ),
                                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation]/@transformation_type",
                                        "rotation",
                                    ),
                                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation]/@units",
                                    "degree",
                                ),
                                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]",
                                1.0,
                            ),
                            "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]/@transformation_type",
                            "translation",
                        ),
                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[wrong_rotation]/@units",
                        "degree",
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation_no_units]",
                    1.0,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[rotation_no_units]/@transformation_type",
                "rotation",
            ),
            [
                "Field /my_entry/my_instrument/source/transformations/rotation_no_units requires a unit in the unit category NX_TRANSFORMATION.",
                "The unit 'degree' at /my_entry/my_instrument/source/transformations/wrong_rotation/@units does not match with the unit category NX_TRANSFORMATION of 'AXISNAME'. "
                "Based on the 'transformation_type' of the field /my_entry/my_instrument/source/transformations/wrong_rotation, it should match with 'NX_LENGTH'.",
            ],
            id="nxtransformations-rotation-units",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction]",
                        1.0,
                    ),
                    "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction_with_unit]",
                    1.0,
                ),
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[source]/TRANSFORMATIONS[transformations]/AXISNAME[direction_with_unit]/@units",
                "m",
            ),
            [
                "Field /my_entry/my_instrument/source/transformations/direction requires a unit in the unit category NX_TRANSFORMATION.",
                "The unit 'm' at /my_entry/my_instrument/source/transformations/direction_with_unit/@units does not match with the unit category NX_TRANSFORMATION of 'AXISNAME'. "
                "Based on the 'transformation_type' of the field /my_entry/my_instrument/source/transformations/direction_with_unit, it should match with 'NX_UNITLESS'.",
            ],
            id="nxtransformations-direction-units",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value/@units",
                "required",
            ),
            [
                "Field /my_entry/nxodd_name/number_value requires a unit in the unit category NX_ENERGY."
            ],
            id="missing-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/required_group/illegal_name",
                1,
            ),
            ["Field /my_entry/required_group/illegal_name has no documentation."],
            id="add-undocumented-field",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/required_group/author",
                    "author",
                ),
                "/ENTRY[my_entry]/required_group/author/@illegal",
                "illegal_attribute",
            ),
            [
                "Attribute /my_entry/required_group/author/@illegal has no documentation."
            ],
            id="add-undocumented-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEAM[my_beam]/@default",
                "unknown",
            ),
            [],
            id="group-with-only-attributes",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEAM[my_beam]/@illegal",
                "unknown",
            ),
            [
                "Attribute /my_entry/my_instrument/my_beam/@illegal has no documentation."
            ],
            id="group-with-illegal-attributes",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/optional_parent/required_child/@units",
                "s",
            ),
            [
                "The unit /my_entry/optional_parent/required_child/@units = s has no documentation."
            ],
            id="field-with-illegal-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/ILLEGAL[my_source2]/type",
                "some type",
            ),
            [
                "Group '/my_entry/my_instrument/my_source2' does not have an NX_class "
                "attribute and will therefore not be validated."
            ],
            id="bad-namefitting",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/data/test",
                1,
            ),
            [
                "Group '/my_entry/data' does not have an NX_class "
                "attribute and will therefore not be validated."
            ],
            id="namefitting-of-illegal-named-group",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/USE[user]/name",
                "Some name",
            ),
            [
                "Group '/my_entry/user' does not have an NX_class "
                "attribute and will therefore not be validated."
            ],
            id="namefitting-of-group-with-typo",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/USE[user]/test",
                "Some name",
            ),
            [
                "Group '/my_entry/user' does not have an NX_class "
                "attribute and will therefore not be validated.",
            ],
            id="namefitting-of-group-with-typo-and-new-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/duration",
                np.array([2.0, 3.0, 4.0], dtype=np.float32),
            ),
            [
                "The value at /my_entry/duration should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), as defined in the NXDL as NX_INT."
            ],
            id="baseclass-wrong-dtype",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/duration/@units",
                "required",
            ),
            ["Field /my_entry/duration requires a unit in the unit category NX_TIME."],
            id="baseclass-missing-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/BEA[test]/@illegal",
                "unknown",
            ),
            [
                "Group '/my_entry/my_instrument/test' does not have an NX_class "
                "attribute and will therefore not be validated."
            ],
            id="baseclass-attribute-missing-group",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/target_material",
                "Cu",
            ),
            [
                "The value 'Cu' at /my_entry/my_instrument/my_source/target_material should be one of the following: "
                "['Ta', 'W', 'depleted_U', 'enriched_U', 'Hg', 'Pb', 'C']."
            ],
            id="baseclass-wrong-enum",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type",
                "Wrong source type",
            ),
            [
                "The value 'Wrong source type' at /my_entry/my_instrument/my_source/type does not match with the enumerated "
                "items from the open enumeration: ['Spallation Neutron Source', 'Pulsed Reactor Neutron Source', 'Reactor Neutron Source', "
                "'Synchrotron X-ray Source', 'Pulsed Muon Source', 'Rotating Anode X-ray', 'Fixed Tube X-ray', 'UV Laser', 'Free-Electron Laser', "
                "'Optical Laser', 'Ion Source', 'UV Plasma Source', 'Metal Jet X-ray', 'Laser', 'Dye Laser', 'Broadband Tunable Light Source', "
                "'Halogen Lamp', 'LED', 'Mercury Cadmium Telluride Lamp', 'Deuterium Lamp', 'Xenon Lamp', 'Globar']. "
                "When a different value is used, a boolean 'custom=True' attribute must be added."
            ],
            id="baseclass-open-enum-with-new-item",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal_name",
                1,
            ),
            [
                "Field /my_entry/my_instrument/my_source/illegal_name has no documentation."
            ],
            id="baseclass-add-undocumented-field",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/type/@illegal",
                "illegal_attribute",
            ),
            [
                "Attribute /my_entry/my_instrument/my_source/type/@illegal has no documentation."
            ],
            id="baseclass-add-undocumented-attribute",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/INSTRUMENT[my_instrument]/SOURCE[my_source]/illegal/@units",
                "illegal_attribute",
            ),
            [],
            id="baseclass-add-unit-of-missing-undocumented-field",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/required_group/author",
                    "author",
                ),
                "/ENTRY[my_entry]/required_group/author/@units",
                "s",
            ),
            [
                "The unit /my_entry/required_group/author/@units = s has no documentation."
            ],
            id="baseclass-field-with-illegal-unit",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/identified_calibration/identifier_1",
                "123",
            ),
            [],
            id="specified-identifier-without-type",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/identified_calibration/identifier_1",
                    "123",
                ),
                "/ENTRY[my_entry]/identified_calibration/identifier_1/@type",
                "ORCID",
            ),
            [],
            id="specified-identifier-with-type",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/identifierNAME[identifier_id]",
                    "123",
                ),
                "/ENTRY[my_entry]/identifierNAME[identifier_id]/@type",
                "ORCID",
            ),
            [],
            id="name-fitted-identifier-with-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                "123",
            ),
            [],
            id="group-with-correct-concept",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/CALIBRATION[identified_calibration]/identifier_1",
                    "123",
                ),
                "/ENTRY[my_entry]/identified_calibration/identifier_2",
                "456",
            ),
            [],
            id="group-with-correct-concept-and-non-concept-sibling",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/COLLECTION[collection]/@some_field",
                            0.5,
                        ),
                        "/ENTRY[my_entry]/COLLECTION[collection]/DATA[data]/some_field",
                        0.5,
                    ),
                    "/ENTRY[my_entry]/COLLECTION[collection]/DATA[data]/some_field/@units",
                    "mm",
                ),
                "/ENTRY[my_entry]/COLLECTION[collection]/@some_attr",
                0.5,
            ),
            [],
            id="variadic-nxcollection",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/named_collection/some_field",
                            0.5,
                        ),
                        "/ENTRY[my_entry]/named_collection/DATA[data]/some_field",
                        0.5,
                    ),
                    "/ENTRY[my_entry]/named_collection/DATA[data]/some_field/@units",
                    "mm",
                ),
                "/ENTRY[my_entry]/named_collection/@some_attr",
                0.5,
            ),
            [],
            id="nonvariadic-nxcollection",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/OPTIONAL_group[my_group]/required_field_set",
                    1,
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/some_field_set",
                1,
            ),
            [
                "Reserved suffix '_set' was used in /my_entry/my_group/some_field_set, "
                "but there is no associated field some_field."
            ],
            id="reserved-suffix-from-appdef",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/OPTIONAL_group[my_group]/FIELDNAME_weights[required_field_weights]",
                    0.1,
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/FIELDNAME_weights[some_random_field_weights]",
                0.1,
            ),
            [
                "Reserved suffix '_weights' was used in /my_entry/my_group/some_random_field_weights, but there is no associated field some_random_field.",
            ],
            id="reserved-suffix-from-baseclass",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/OPTIONAL_group[my_group]/@BLUESKY_attr",
                            1.0,
                        ),
                        "/ENTRY[my_entry]/OPTIONAL_group[my_group]/@DECTRIS_attr",
                        1.0,
                    ),
                    "/ENTRY[my_entry]/OPTIONAL_group[my_group]/DECTRIS_field",
                    1,
                ),
                "/ENTRY[my_entry]/OPTIONAL_group[my_group]/@NX_attr",
                1.0,
            ),
            [
                "Reserved prefix @BLUESKY_ was used in /my_entry/my_group/@BLUESKY_attr, but is not valid in NXtest.",
                "Attribute /my_entry/my_group/@BLUESKY_attr has no documentation.",
                "Reserved prefix @DECTRIS_ was used in /my_entry/my_group/@DECTRIS_attr, but is not valid in NXtest. "
                "It is only valid in the context of NXmx.",
                "Attribute /my_entry/my_group/@DECTRIS_attr has no documentation.",
                "Attribute /my_entry/my_group/@NX_attr has no documentation.",
                "Reserved prefix DECTRIS_ was used in /my_entry/my_group/DECTRIS_field, but is not valid in NXtest. "
                "It is only valid in the context of NXmx.",
            ],
            id="reserved-prefix",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"compress": np.float32(2.0), "strength": 4},
            ),
            [],
            id="appdef-compressed",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"compress": np.bool_(True), "strength": 3},
            ),
            [
                "The value at /my_entry/nxodd_name/float_value "
                "should be one of the following Python types: "
                "(<class 'float'>, <class 'numpy.floating'>), as defined in the "
                "NXDL as NX_FLOAT."
            ],
            id="appdef-compressed-wrong-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value",
                {"compress": np.int64(2), "strength": 11},
            ),
            [
                # This does not produce a warning since we use the maximum
                # compression strength of 9 in such cases in the writer.
            ],
            id="appdef-compressed-invalid-strength",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value",
                {"compress": np.float32(2.0), "strength": 0},
            ),
            [],
            id="appdef-compressed-strength-0",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": np.int64(2), "strength": 2},
            ),
            [],
            id="baseclass-compressed",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/SAMPLE[sample1]]/changer_position",
                {"compress": np.float32(2.0), "strength": 3},
            ),
            [
                "The value at /my_entry/sample1/changer_position "
                "should be one of the following Python types: "
                "(<class 'int'>, <class 'numpy.integer'>), as defined in the "
                "NXDL as NX_INT."
            ],
            id="baseclass-compressed-wrong-type",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/symbol_group/field_b",
                np.ones(8),  # field_a has 10, field_b has 8 — symbol "n" mismatch
            ),
            [
                "Inconsistent dimensions for NXDL symbol 'n' in group '/my_entry/symbol_group': "
                "'field_a': size 10, 'field_b': size 8."
            ],
            id="symbol-size-mismatch",
        ),
        pytest.param(
            remove_from_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@AXISNAME_indices[@axis_a_indices]",
                "required",
            ),
            [
                "The required attribute /my_entry/nxodd_name/@AXISNAME_indices hasn't been supplied."
            ],
            id="missing-required-variadic-axisname-indices-attribute",
        ),
        # NXdata structural violation tests (HDF5/file path)
        pytest.param(
            set_to_none_in_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                "required",
            ),
            [
                "NXdata /my_entry/nxodd_name/data:"
                " @signal='data' but no dataset 'data' exists in the group."
            ],
            id="nxdata-missing-signal-data",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                            np.ones(5),
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                        ["q", "r"],
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                    np.arange(5, dtype=float),
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[r]",
                np.arange(5, dtype=float),
            ),
            [
                "NXdata /my_entry/nxodd_name@axes:"
                " @axes has 2 entries but signal 'data' has rank 1."
            ],
            id="nxdata-axes-rank-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    TEMPLATE,
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                    np.ones(5),
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                "q",
            ),
            [
                "NXdata /my_entry/nxodd_name/q:"
                " @axes[0] references axis 'q' which does not exist in the group."
            ],
            id="nxdata-missing-axis",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                        np.ones(5),
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                    "q",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                np.ones(3),
            ),
            [
                "NXdata /my_entry/nxodd_name/q:"
                " 'q' at @axes[0] has length 3 but signal dimension 0"
                " has size 5 (or 6 for bin edges)."
            ],
            id="nxdata-axis-shape-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            alter_dict(
                                TEMPLATE,
                                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                                np.ones(5),
                            ),
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                            "q",
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                        np.arange(5, dtype=float),
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@auxiliary_signals",
                    "aux",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[aux]",
                np.ones(3),
            ),
            [
                "NXdata /my_entry/nxodd_name/aux:"
                " Auxiliary signal 'aux' has shape (3,) but primary signal 'data'"
                " has shape (5,); they must be equal."
            ],
            id="nxdata-aux-signal-shape-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        alter_dict(
                            TEMPLATE,
                            "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                            np.ones(5),
                        ),
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                        "q",
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                    np.arange(5, dtype=float),
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/data_errors",
                np.ones(3),
            ),
            [
                "NXdata /my_entry/nxodd_name/data_errors:"
                " 'data_errors' has shape (3,) but 'data' has shape (5,);"
                " errors must have the same shape as their field."
            ],
            id="nxdata-errors-shape-mismatch",
        ),
        pytest.param(
            alter_dict(
                alter_dict(
                    alter_dict(
                        TEMPLATE,
                        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                        np.ones(5),
                    ),
                    "/ENTRY[my_entry]/NXODD_name[nxodd_name]/@axes",
                    "q",
                ),
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/AXISNAME[q]",
                np.arange(5, dtype=float),
            ),
            [],
            id="nxdata-valid-with-axis",
        ),
        pytest.param(
            alter_dict(
                TEMPLATE,
                "/ENTRY[my_entry]/NXODD_name[nxodd_name]/DATA[data]",
                {
                    "link": "/my_entry/nxodd_name/posint_value",
                    "shape": (slice(0, 2),),
                },
            ),
            "",
            id="nxdata-signal-link-with-shape-written-as-real-vds",
        ),
        pytest.param(
            alter_nxodd_group(
                {
                    **WL_AXIS,
                    "DATA[data]": link_to_posint_value(slice(0, 2)),
                    "AXISNAME[wl]": link_to_posint_value(slice(1, 3)),
                }
            ),
            "",
            id="nxdata-signal-and-axis-link-with-shape-written-as-real-vds",
        ),
    ],
)
def test_validate_nexus_file(data_dict, error_messages, caplog, tmp_path, request):
    """Unit test for the data validation routine for a NeXus HDf5 file."""
    template = Template()

    for key, val in data_dict.items():
        template[key] = val

    nxdl_name = "NXtest"
    _, nxdl_path = get_nxdl_root_and_path(nxdl=nxdl_name)
    hdf_file_path = tmp_path / f"hdf5_validator_test_{request.node.callspec.id}.nxs"
    Writer(data=template, nxdl_f_path=nxdl_path, output_path=hdf_file_path).write()

    expected_vds = {
        "nxdata-signal-link-with-shape-written-as-real-vds": ("data",),
        "nxdata-signal-and-axis-link-with-shape-written-as-real-vds": ("data", "wl"),
    }
    for name in expected_vds.get(request.node.callspec.id, ()):
        with h5py.File(hdf_file_path, "r") as hdf_file:
            dataset = hdf_file[f"/my_entry/nxodd_name/{name}"]
            assert dataset.is_virtual
            assert dataset.shape == (2,)

    if not error_messages:
        with caplog.at_level(logging.WARNING):
            _ = validate(str(hdf_file_path))
        assert caplog.text == ""
    else:
        if request.node.callspec.id in (
            "field-with-illegal-unit",
            "baseclass-field-with-illegal-unit",
            "open-enum-with-new-item",
            "open-enum-with-new-item-custom-missing",
            "baseclass-open-enum-with-new-item",
            "namefitting-of-group-with-typo-and-new-field",
            "bad-namefitting",
            "namefitting-of-illegal-named-group",
            "namefitting-of-group-with-typo",
            "baseclass-attribute-missing-group",
        ):
            with caplog.at_level(logging.INFO):
                _ = validate(str(hdf_file_path))
                for expected_message, rec in zip(error_messages, caplog.records):
                    assert expected_message == format_error_message(rec.message)
        else:
            with caplog.at_level(logging.WARNING):
                _ = validate(str(hdf_file_path))

            # We ignore the message that the entry is invalid
            caplog_records = [
                rec
                for rec in caplog.records
                if not rec.message.startswith(
                    "WARNING: Invalid: The entry `my_entry` in file"
                )
            ]
            assert len(caplog_records) == len(error_messages)
            for expected_message, rec in zip(error_messages, caplog_records):
                assert expected_message == format_error_message(rec.message)

    os.remove(hdf_file_path)


@pytest.mark.parametrize(
    "cli_inputs,error_messages",
    [
        pytest.param(
            ["tests/data/validation/NXtest_file.nxs"],
            [
                "The entry `my_entry` in file `tests/data/validation/NXtest_file.nxs` is valid according to the `NXtest` application definition."
            ],
            id="nxtest-compliant-file",
        ),
        pytest.param(
            ["src/pynxtools/data/201805_WSe2_arpes.nxs"],
            [
                "The value at /entry/collection_time should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The unit /entry/data/data/@units = counts has no documentation.",
                "The unit /entry/data/angles/@units = 1/Å has no documentation.",
                "The unit /entry/data/energies/@units = eV has no documentation.",
                "The unit /entry/data/delays/@units = fs has no documentation.",
                "Field /entry/instrument/analyser/amplifier_type has no documentation.",
                "The unit '1/Å' at /entry/instrument/analyser/angles/@units does not match with the unit category NX_ANGLE of 'angles'.",
                "Field /entry/instrument/analyser/contrast_aperture has no documentation.",
                "Field /entry/instrument/analyser/delays has no documentation.",
                "Field /entry/instrument/analyser/detector_type has no documentation.",
                "Field /entry/instrument/analyser/dispersion_scheme has no documentation.",
                "Field /entry/instrument/analyser/extractor_voltage has no documentation.",
                "Field /entry/instrument/analyser/field_aperture_x has no documentation.",
                "Field /entry/instrument/analyser/field_aperture_y has no documentation.",
                "Field /entry/instrument/analyser/magnification has no documentation.",
                "Field /entry/instrument/analyser/projection has no documentation.",
                "Field /entry/instrument/analyser/sensor_count has no documentation.",
                "Field /entry/instrument/analyser/working_distance has no documentation.",
                "The value at /entry/instrument/beam_probe_0/distance should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "Field /entry/instrument/beam_probe_0/photon_energy has no documentation.",
                "Field /entry/instrument/beam_probe_0/polarization_angle has no documentation.",
                "Field /entry/instrument/beam_probe_0/polarization_ellipticity has no documentation.",
                "The value at /entry/instrument/beam_probe_0/pulse_duration should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "Field /entry/instrument/beam_probe_0/size_x has no documentation.",
                "Field /entry/instrument/beam_probe_0/size_y has no documentation.",
                "Field /entry/instrument/beam_pump_0/center_wavelength has no documentation.",
                "The value at /entry/instrument/beam_pump_0/distance should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value at /entry/instrument/beam_pump_0/fluence should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "Field /entry/instrument/beam_pump_0/photon_energy has no documentation.",
                "Field /entry/instrument/beam_pump_0/polarization_angle has no documentation.",
                "Field /entry/instrument/beam_pump_0/polarization_ellipticity has no documentation.",
                "The value at /entry/instrument/beam_pump_0/pulse_duration should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "Field /entry/instrument/beam_pump_0/size_x has no documentation.",
                "Field /entry/instrument/beam_pump_0/size_y has no documentation.",
                "Field /entry/instrument/energy_resolution has no documentation.",
                "Field /entry/instrument/manipulator/pos_x1 has no documentation.",
                "Field /entry/instrument/manipulator/pos_x2 has no documentation.",
                "Field /entry/instrument/manipulator/pos_y has no documentation.",
                "Field /entry/instrument/manipulator/pos_z1 has no documentation.",
                "Field /entry/instrument/manipulator/pos_z2 has no documentation.",
                "Field /entry/instrument/manipulator/pos_z3 has no documentation.",
                "Field /entry/instrument/manipulator/sample_bias has no documentation.",
                "Field /entry/instrument/manipulator/sample_temperature has no documentation.",
                "Field /entry/instrument/manipulator/type has no documentation.",
                "Field /entry/instrument/monochromator/slit has no documentation.",
                "Field /entry/instrument/monochromator/slit/y_gap has no documentation.",
                "The value at /entry/instrument/source/bunch_distance should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value at /entry/instrument/source/bunch_length should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "Field /entry/instrument/source/burst_distance has no documentation.",
                "Field /entry/instrument/source/burst_length has no documentation.",
                "Field /entry/instrument/source/burst_number_end has no documentation.",
                "Reserved suffix '_end' was used in /entry/instrument/source/burst_number_end, but there is no associated field burst_number.",
                "Field /entry/instrument/source/burst_number_start has no documentation.",
                "The value at /entry/instrument/source/current should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value at /entry/instrument/source/energy should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value at /entry/instrument/source/frequency should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value 'Burst' at /entry/instrument/source/mode does not match with the enumerated items from the open enumeration: ['Single Bunch', 'Multi Bunch']. When a different value is used, a boolean 'custom=True' attribute must be added.",
                "Field /entry/instrument/source/number_of_bursts has no documentation.",
                "The value 'Free Electron Laser' at /entry/instrument/source/type does not match with the enumerated items from the open enumeration: ['Spallation Neutron Source', 'Pulsed Reactor Neutron Source', 'Reactor Neutron Source', 'Synchrotron X-ray Source', 'Pulsed Muon Source', 'Rotating Anode X-ray', 'Fixed Tube X-ray', 'UV Laser', 'Free-Electron Laser', 'Optical Laser', 'Ion Source', 'UV Plasma Source', 'Metal Jet X-ray', 'Laser', 'Dye Laser', 'Broadband Tunable Light Source', 'Halogen Lamp', 'LED', 'Mercury Cadmium Telluride Lamp', 'Deuterium Lamp', 'Xenon Lamp', 'Globar']. When a different value is used, a boolean 'custom=True' attribute must be added.",
                "The value at /entry/instrument/source_pump/bunch_distance should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value at /entry/instrument/source_pump/bunch_length should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "Field /entry/instrument/source_pump/burst_distance has no documentation.",
                "Field /entry/instrument/source_pump/burst_length has no documentation.",
                "The value at /entry/instrument/source_pump/frequency should be one of the following Python types: (<class 'float'>, <class 'numpy.floating'>), as defined in the NXDL as NX_FLOAT.",
                "The value 'Burst' at /entry/instrument/source_pump/mode does not match with the enumerated items from the open enumeration: ['Single Bunch', 'Multi Bunch']. When a different value is used, a boolean 'custom=True' attribute must be added.",
                "Field /entry/instrument/source_pump/number_of_bursts has no documentation.",
                "The value 'NIR' at /entry/instrument/source_pump/probe should be one of the following: ['x-ray'].",
                "Field /entry/instrument/source_pump/rms_jitter has no documentation.",
                "The value 'OPCPA' at /entry/instrument/source_pump/type does not match with the enumerated items from the open enumeration: ['Spallation Neutron Source', 'Pulsed Reactor Neutron Source', 'Reactor Neutron Source', 'Synchrotron X-ray Source', 'Pulsed Muon Source', 'Rotating Anode X-ray', 'Fixed Tube X-ray', 'UV Laser', 'Free-Electron Laser', 'Optical Laser', 'Ion Source', 'UV Plasma Source', 'Metal Jet X-ray', 'Laser', 'Dye Laser', 'Broadband Tunable Light Source', 'Halogen Lamp', 'LED', 'Mercury Cadmium Telluride Lamp', 'Deuterium Lamp', 'Xenon Lamp', 'Globar']. When a different value is used, a boolean 'custom=True' attribute must be added.",
                "Field /entry/instrument/spatial_resolution has no documentation.",
                "Field /entry/instrument/temporal_resolution has no documentation.",
                "Field /entry/sample/bias has no documentation.",
                "Field /entry/sample/chem_id_cas has no documentation.",
                "Field /entry/sample/chemical_name has no documentation.",
                "Field /entry/sample/growth_method has no documentation.",
                "Field /entry/sample/layer has no documentation.",
                "Field /entry/sample/preparation_method has no documentation.",
                "Field /entry/sample/purity has no documentation.",
                "Field /entry/sample/state has no documentation.",
                "Field /entry/sample/surface_orientation has no documentation.",
                "Field /entry/sample/vendor has no documentation.",
                "Invalid: The entry `entry` in file `src/pynxtools/data/201805_WSe2_arpes.nxs` is NOT valid according to the `NXarpes` application definition.",
            ],
            id="nxarpes-file",
        ),
    ],
)
def test_validate(caplog, cli_inputs, error_messages):
    """Unit test for the HDF5 validation CLI."""
    runner = CliRunner()

    if not error_messages:
        with caplog.at_level(logging.INFO):
            result = runner.invoke(validate_cmd, cli_inputs)
        assert result.exit_code == 0
        assert caplog.text == ""
    else:
        with caplog.at_level(logging.INFO):
            result = runner.invoke(validate_cmd, cli_inputs)
        assert len(caplog.records) == len(error_messages)
        for expected_message, rec in zip(error_messages, caplog.records):
            assert expected_message == format_error_message(rec.message)


warnings_storage_layouts_alternative = [
    "WARNING: The value at /entry1/measurement/event1/image1/stack_2d/@axis_i_indices should be one of the following Python types: (<class 'numpy.unsignedinteger'>,), as defined in the NXDL as NX_UINT.",
    "WARNING: The value at /entry1/measurement/event1/image1/stack_2d/@axis_j_indices should be one of the following Python types: (<class 'numpy.unsignedinteger'>,), as defined in the NXDL as NX_UINT.",
    "WARNING: The value at /entry1/measurement/event1/image1/stack_2d/@indices_image_indices should be one of the following Python types: (<class 'numpy.unsignedinteger'>,), as defined in the NXDL as NX_UINT.",
    "WARNING: The required group /entry1/measurement/instrument hasn't been supplied.",
    "WARNING: The required group /entry1/sampleID hasn't been supplied.",
    "WARNING: The required field /entry1/start_time hasn't been supplied.",
]


warnings_storage_layouts_legacy = [
    "WARNING: The required group /entry1/measurement/instrument hasn't been supplied.",
    "WARNING: The required group /entry1/sampleID hasn't been supplied.",
    "WARNING: The required field /entry1/start_time hasn't been supplied.",
]


@pytest.mark.parametrize(
    "storage_layout, expected_warnings",
    [
        pytest.param(
            "chunked_uncompressed",
            [warnings_storage_layouts_legacy, warnings_storage_layouts_alternative],
            id="chunked-uncompressed",
        ),
        pytest.param(
            "chunked_compressed",
            [warnings_storage_layouts_legacy, warnings_storage_layouts_alternative],
            id="chunked-compressed",
        ),
        pytest.param(
            "contiguous",
            [warnings_storage_layouts_legacy, warnings_storage_layouts_alternative],
            id="contiguous",
        ),
    ],
)
def test_validate_file_storage_layouts(
    storage_layout, tmp_path, caplog, expected_warnings
):
    """Test validation of a NeXus/HDF5 with the same content but different storage layout."""
    file_path = tmp_path / f"{storage_layout}.nxs"
    # prng = np.random.default_rng(seed=42)  # deterministic seeding
    n_values = 100 * 50**2
    with h5py.File(file_path, "w", track_order=True) as h5w:
        gcpl = h5w.id.get_create_plist()
        flags = gcpl.get_link_creation_order()
        # bool(flags & h5p.CRT_ORDER_TRACKED)
        # bool(flags & h5p.CRT_ORDER_INDEXED)

        trg = "/entry1/measurement/event1/image1/stack_2d"
        for idx, class_name in enumerate(
            ["ENTRY", "EM_MEASUREMENT", "EM_EVENT_DATA", "IMAGE"]
        ):
            grp = h5w.create_group(f"{'/'.join(trg.split('/')[0 : idx + 2])}")
            grp.attrs["NX_class"] = f"NX{class_name.lower()}"
        grp = h5w.create_group(f"{trg}")

        chunking = (10, 50, 50)
        axes = ["indices_image", "axis_j", "axis_i"]
        # real = np.asarray(prng.random(size=n_values), np.float32).reshape(-1, 50, 50)
        real = np.ones((n_values // 50**2, 50, 50), np.float32)
        grp.attrs["NX_class"] = "NXdata"
        grp.attrs["axes"] = axes
        grp.attrs["signal"] = "real"
        for idx, axis in enumerate(axes):
            grp.attrs[f"{axis}_indices"] = np.int32(idx)  # should be NX_UINT
        if storage_layout == "chunked_uncompressed":
            dst = h5w.create_dataset(f"{trg}/real", data=real, chunks=chunking)
        elif storage_layout == "chunked_compressed":
            dst = h5w.create_dataset(
                f"{trg}/real",
                data=real,
                chunks=chunking,
                compression="gzip",
                compression_opts=1,
            )
        else:  # contiguous
            dst = h5w.create_dataset(f"{trg}/real", data=real)
        dst.attrs["long_name"] = "real"
        for idx, axis in enumerate(axes):
            dst = h5w.create_dataset(
                f"{trg}/{axis}",
                data=np.asarray(np.arange(np.shape(real)[idx]), np.int32),
            )
            dst.attrs["long_name"] = axis
        dst = h5w.create_dataset("/entry1/definition", data="NXem")

    assert os.path.isfile(file_path)

    validate(file_path)

    # this test instantiates NeXus concepts of NXem where the best namefitting algorithm
    # yields multiple solutions each with the same highest best_score
    # the test was observed to run non-deterministically with so far always one of two
    # possible validation results returned (see expected_warnings argument)
    # PR #768 was used to pinpoint that execution path differences originated when
    # exiting the best name fitting function depending on which of the best fitting concepts
    # that algorithm return
    with caplog.at_level(logging.INFO):
        observed_warnings = [
            rec.message
            for rec in caplog.records
            if rec.levelno == logging.WARNING
            and not rec.message.startswith(
                "WARNING: Invalid: The entry `entry1` in file"
            )
        ]

        is_known_case: bool = False
        for case in expected_warnings:
            if observed_warnings == case:
                is_known_case = True
                break
        assert is_known_case

    os.remove(file_path)


positive_false_long = [
    "WARNING: The value at /entry/instrument/electronanalyzer/electron_detector/raw_data/pixel_y should be a positive int, but is -512.",
    "WARNING: The value at /entry/instrument/electronanalyzer/electron_detector/raw_data/pixel_x should be a positive int, but is -512.",
    "WARNING: The required group /entry/instrument/beam_probe hasn't been supplied.",
    "WARNING: The required attribute /entry/definition/@version hasn't been supplied.",
    "WARNING: The required field /entry/start_time hasn't been supplied.",
    "WARNING: The required field /entry/title hasn't been supplied.",
]

positive_true_long = [
    "WARNING: The value at /entry/instrument/electronanalyzer/electron_detector/raw_data/pixel_y should be a positive int, but is 0.",
    "WARNING: The value at /entry/instrument/electronanalyzer/electron_detector/raw_data/pixel_x should be a positive int, but is 0.",
    "WARNING: The required group /entry/instrument/beam_probe hasn't been supplied.",
    "WARNING: The required attribute /entry/definition/@version hasn't been supplied.",
    "WARNING: The required field /entry/start_time hasn't been supplied.",
    "WARNING: The required field /entry/title hasn't been supplied.",
]


@pytest.mark.parametrize(
    "storage_layout, positive, data_type, expected_warnings",
    [
        pytest.param(
            "chunked_uncompressed",
            False,
            np.int64,
            positive_false_long,
            id="chunked-uncompressed-false-int64",
        ),
        pytest.param(
            "chunked_uncompressed",
            True,
            np.int64,
            positive_true_long,
            id="chunked-uncompressed-true-int64",
        ),
        pytest.param(
            "chunked_compressed",
            False,
            np.int64,
            positive_false_long,
            id="chunked-compressed-false-int64",
        ),
        pytest.param(
            "chunked_compressed",
            True,
            np.int64,
            positive_true_long,
            id="chunked-compressed-true-int64",
        ),
        pytest.param(
            "contiguous",
            False,
            np.int64,
            positive_false_long,
            id="contiguous-false-int64",
        ),
        pytest.param(
            "contiguous",
            True,
            np.int64,
            positive_true_long,
            id="contiguous-true-int64",
        ),
    ],
)
def test_validate_file_positive_int(
    storage_layout, tmp_path, positive, data_type, caplog, expected_warnings
):
    file_path = tmp_path / f"{storage_layout}.nxs"
    # FIX
    with h5py.File(file_path, "w", track_order=True) as h5w:
        trg = "/entry/instrument/electronanalyzer/electron_detector/raw_data"
        for idx, class_name in enumerate(
            ["ENTRY", "INSTRUMENT", "ELECTRONANALYZER", "ELECTRON_DETECTOR"]
        ):
            grp = h5w.create_group(f"{'/'.join(trg.split('/')[0 : idx + 2])}")
            grp.attrs["NX_class"] = f"NX{class_name.lower()}"

        axes = ["pixel_y", "pixel_x"]
        grp = h5w.create_group(f"{trg}")
        grp.attrs["NX_class"] = "NXdata"
        grp.attrs["axes"] = axes
        grp.attrs["signal"] = "raw"
        for idx, axis in enumerate(axes):
            grp.attrs[f"{axis}_indices"] = np.int32(idx)  # should be NX_UINT
        dst = h5w.create_dataset(f"{trg}/raw", data=np.zeros((1024, 1024), np.float32))
        for idx, axis in enumerate(axes):
            if positive:
                pixel = np.linspace(
                    0, 1024 - 1, num=1024, endpoint=True, dtype=data_type
                )
            else:
                pixel = np.linspace(
                    -512, 1024 - 1 - 512, num=1024, endpoint=True, dtype=data_type
                )
            if storage_layout == "chunked_uncompressed":
                dst = h5w.create_dataset(f"{trg}/{axis}", data=pixel, chunks=(128,))
            elif storage_layout == "chunked_compressed":
                dst = h5w.create_dataset(
                    f"{trg}/{axis}",
                    data=pixel,
                    chunks=(128,),
                    compression="gzip",
                    compression_opts=1,
                )
            else:  # contiguous
                dst = h5w.create_dataset(f"{trg}/{axis}", data=pixel)
        dst = h5w.create_dataset("/entry/definition", data="NXmpes")

    assert os.path.isfile(file_path)

    validate(file_path)

    with caplog.at_level(logging.INFO):
        observed_warnings = [
            rec.message
            for rec in caplog.records
            if rec.levelno == logging.WARNING
            and not rec.message.startswith(
                "WARNING: Invalid: The entry `entry` in file"
            )
        ]
        assert observed_warnings == expected_warnings

    os.remove(file_path)


# ---------------------------------------------------------------------------
# Link validation tests
# ---------------------------------------------------------------------------


def _minimal_entry(h5w: h5py.File) -> None:
    """Write a bare-minimum NXentry to *h5w* so validate_hdf_group_against has an entry."""
    entry = h5w.create_group("entry")
    entry.attrs["NX_class"] = "NXentry"


def test_validate_broken_soft_link(tmp_path, caplog):
    """A broken soft link inside the entry is reported as a BrokenLink problem."""
    fpath = tmp_path / "broken_soft.nxs"
    with h5py.File(fpath, "w") as h5w:
        _minimal_entry(h5w)
        h5w["entry/missing"] = h5py.SoftLink("/nonexistent")

    with caplog.at_level(logging.WARNING):
        with h5py.File(fpath, "r") as h5f:
            validate_hdf_group_against(
                "NXmpes", h5f["/entry"], str(fpath), ignore_undocumented=True
            )

    broken_msgs = [r.message for r in caplog.records if "Broken link" in r.message]
    assert len(broken_msgs) == 1
    assert "/entry/missing" in broken_msgs[0]
    assert "/nonexistent" in broken_msgs[0]


def test_validate_broken_external_link_missing_file(tmp_path, caplog):
    """A broken external link (file missing) is reported as a BrokenLink problem."""
    fpath = tmp_path / "main.nxs"
    with h5py.File(fpath, "w") as h5w:
        _minimal_entry(h5w)
        h5w["entry/ext"] = h5py.ExternalLink("nonexistent_file.h5", "/data")

    with caplog.at_level(logging.WARNING):
        with h5py.File(fpath, "r") as h5f:
            validate_hdf_group_against(
                "NXmpes", h5f["/entry"], str(fpath), ignore_undocumented=True
            )

    broken_msgs = [r.message for r in caplog.records if "Broken link" in r.message]
    assert len(broken_msgs) == 1
    assert "/entry/ext" in broken_msgs[0]


def test_validate_broken_external_link_missing_path(tmp_path, caplog):
    """A broken external link (file exists, path absent) is reported as a BrokenLink problem."""
    ext_file = tmp_path / "ext.h5"
    with h5py.File(ext_file, "w") as h5w:
        h5w.create_dataset("existing", data=1.0)

    fpath = tmp_path / "main.nxs"
    with h5py.File(fpath, "w") as h5w:
        _minimal_entry(h5w)
        h5w["entry/ext"] = h5py.ExternalLink(str(ext_file), "/nonexistent_path")

    with caplog.at_level(logging.WARNING):
        with h5py.File(fpath, "r") as h5f:
            validate_hdf_group_against(
                "NXmpes", h5f["/entry"], str(fpath), ignore_undocumented=True
            )

    broken_msgs = [r.message for r in caplog.records if "Broken link" in r.message]
    assert len(broken_msgs) == 1
    assert "/entry/ext" in broken_msgs[0]


def test_validate_valid_external_link(tmp_path, caplog):
    """A resolvable external link produces no BrokenLink warning."""
    ext_file = tmp_path / "ext.h5"
    with h5py.File(ext_file, "w") as h5w:
        h5w.create_dataset("value", data=42.0)

    fpath = tmp_path / "main.nxs"
    with h5py.File(fpath, "w") as h5w:
        _minimal_entry(h5w)
        h5w["entry/ext"] = h5py.ExternalLink(str(ext_file), "/value")

    with caplog.at_level(logging.WARNING):
        with h5py.File(fpath, "r") as h5f:
            validate_hdf_group_against(
                "NXmpes", h5f["/entry"], str(fpath), ignore_undocumented=True
            )

    broken_msgs = [r.message for r in caplog.records if "Broken link" in r.message]
    assert broken_msgs == []


# ---------------------------------------------------------------------------
# Entries with no governing application definition (base classes composed
# freely, only restricted by what each base class itself declares)
# ---------------------------------------------------------------------------


def _entry_with_freely_composed_instrument(h5w: h5py.File) -> None:
    """Prepare a file composed of freely chosen base classes.

    Write an NXentry with no ``definition`` field, holding an NXinstrument
    composed of NXsource + NXaperture — both legal children of NXinstrument's own
    NXDL, with no application definition governing the file.

    Includes real subfields on each group (not just bare NX_class groups) and a
    deeper subtree (aperture/notes, a legal NXnote child of NXaperture) to
    exercise more than a two-level, field-free tree.
    """
    entry = h5w.create_group("entry")
    entry.attrs["NX_class"] = "NXentry"
    instrument = entry.create_group("instrument")
    instrument.attrs["NX_class"] = "NXinstrument"

    source = instrument.create_group("source")
    source.attrs["NX_class"] = "NXsource"
    source.create_dataset("name", data="Beam line")
    source.create_dataset("type", data="Synchrotron X-ray Source")
    source.create_dataset("probe", data="x-ray")
    distance = source.create_dataset("distance", data=40.0)
    distance.attrs["units"] = "m"

    aperture = instrument.create_group("aperture")
    aperture.attrs["NX_class"] = "NXaperture"
    aperture.create_dataset("material", data="Tantalum")
    aperture.create_dataset("description", data="Beam-defining slit")

    notes = aperture.create_group("notes")
    notes.attrs["NX_class"] = "NXnote"
    notes.create_dataset("description", data="Aligned during beam time setup")


def test_validate_hdf_group_against_nxroot_fallback(tmp_path):
    """Test that ``validate_hdf_group_against("NXroot", ...)`` validates a
    definition-less entry without an application definition, resolving nested
    groups (and their subfields, several levels deep) by their own base class."""
    fpath = tmp_path / "no_definition.nxs"
    with h5py.File(fpath, "w") as h5w:
        _entry_with_freely_composed_instrument(h5w)

    with h5py.File(fpath, "r") as h5f:
        is_valid = validate_hdf_group_against("NXroot", h5f["/entry"], str(fpath))

    assert is_valid


def test_validate_no_definition_entry(tmp_path, caplog):
    """Test that ``validate()`` (the file-level validator) validates an
    NXentry with no ``definition`` field against the base class tree."""
    fpath = tmp_path / "no_definition.nxs"
    with h5py.File(fpath, "w") as h5w:
        _entry_with_freely_composed_instrument(h5w)

    with caplog.at_level(logging.INFO):
        validate(str(fpath))

    assert "Could not find any valid entry" not in caplog.text
    assert "is valid according to no application definition" in caplog.text


# ---------------------------------------------------------------------------
# Type narrowing via a base class's own `extends` chain
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "shape_value, expect_type_problem",
    [
        pytest.param(np.array([1], dtype=np.int64), False, id="int-accepted"),
        pytest.param(np.array([1.5], dtype=np.float64), True, id="float-rejected"),
    ],
)
def test_validate_narrowed_type_in_appdef(
    tmp_path, caplog, shape_value, expect_type_problem
):
    """Check NXcg_polygon/shape against its narrowed type in an appdef.

    NXcg_polygon extends NXcg_primitive and narrows ``shape`` from
    ``NX_NUMBER`` to ``NX_INT``. NXmicrostructure_kanapy_results reaches
    NXcg_polygon through NXmicrostructure. A float satisfies the ancestor type
    but not the narrowed one, so only the float is reported. The appdef has
    other required concepts, so the test checks the type problem for
    ``shape``, not the overall result.
    """
    fpath = tmp_path / "polygon_shape.nxs"
    with h5py.File(fpath, "w") as h5w:
        entry = h5w.create_group("entry")
        entry.attrs["NX_class"] = "NXentry"
        entry.create_dataset("definition", data="NXmicrostructure_kanapy_results")
        microstructure = entry.create_group("microstructure1")
        microstructure.attrs["NX_class"] = "NXmicrostructure"
        polygon = microstructure.create_group("polygon")
        polygon.attrs["NX_class"] = "NXcg_polygon"
        polygon.create_dataset("shape", data=shape_value)

    with caplog.at_level(logging.WARNING):
        with h5py.File(fpath, "r") as h5f:
            validate_hdf_group_against(
                "NXmicrostructure_kanapy_results",
                h5f["/entry"],
                str(fpath),
                ignore_undocumented=True,
            )

    has_type_problem = any(
        "/entry/microstructure1/polygon/shape" in r.message and "NX_INT" in r.message
        for r in caplog.records
    )
    assert has_type_problem is expect_type_problem
