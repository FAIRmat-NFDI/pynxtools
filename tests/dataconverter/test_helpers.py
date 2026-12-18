# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Test cases for the helper functions used by the DataConverter."""

import json
import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET

import h5py
import numpy as np
import pytest
from click.testing import CliRunner

from pynxtools.cli import pynx
from pynxtools.dataconverter import helpers
from pynxtools.dataconverter.template import Template


def alter_dict(data_dict: Template, key: str, value: object):
    """Helper function to alter a single entry in dict for parametrize."""
    if data_dict is not None:
        internal_dict = Template(data_dict)
        internal_dict[key] = value
        return internal_dict

    return None


@pytest.fixture(name="template")
def fixture_template():
    """pytest fixture to use the same template in all tests"""
    nxdl_root = ET.parse("src/pynxtools/data/NXtest.nxdl.xml").getroot()

    template = Template()
    helpers.generate_template_from_nxdl(nxdl_root, template)
    return template


@pytest.fixture(name="filled_test_data")
def fixture_filled_test_data(template, tmp_path):
    """pytest fixture to setup a filled in template."""

    # Copy original measurement file to tmp dir,
    # because h5py.ExternalLink is modifying it while
    # linking the nxs file.
    shutil.copy(
        os.path.join(
            os.getcwd(), "src", "pynxtools", "data", "xarray_saved_small_calibration.h5"
        ),
        tmp_path,
    )

    template.clear()
    template[
        "/ENTRY[my_entry]/NXODD_name[nxodd_name]/anamethatRENAMES[anamethatichangetothis]"
    ] = 2
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value"] = 2.0
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/float_value/@units"] = "nm"
    template["/ENTRY[my_entry]/optional_parent/required_child"] = 1
    template["/ENTRY[my_entry]/optional_parent/optional_child"] = 1
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/bool_value"] = True
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value"] = 2
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/int_value/@units"] = "eV"
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value"] = 2
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/number_value/@units"] = "eV"
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value"] = np.array(
        [1, 2, 3], dtype=np.int8
    )
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/posint_value/@units"] = "kg"
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/char_value"] = "just chars"
    template["/ENTRY[my_entry]/definition"] = "NXtest"
    template["/ENTRY[my_entry]/definition/@version"] = "2.4.6"
    template["/ENTRY[my_entry]/program_name"] = "Testing program"
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/type"] = "2nd type"
    template["/ENTRY[my_entry]/NXODD_name[nxodd_name]/date_value"] = (
        "2022-01-22T12:14:12.05018+00:00"
    )
    template["/ENTRY[my_entry]/required_group/description"] = "An example description"
    template["/ENTRY[my_entry]/required_group2/description"] = "An example description"
    template["/ENTRY[my_entry]/does/not/exist"] = "random"
    template["/ENTRY[my_entry]/links/ext_link"] = {
        "link": f"{tmp_path}/xarray_saved_small_calibration.h5:/axes/ax3"
    }
    template["/ENTRY[my_entry]/links/ext_link2"] = {
        "link": "/xarray_saved_small_calibration.h5:/axes/ax3"
    }
    template["/ENTRY[my_entry]/links/ext_link3"] = {
        "link": "xarray_saved_small_calibration.h5:/axes/ax3"
    }
    return template


@pytest.mark.parametrize(
    "input_data, expected_output",
    [
        ("2.4E-23", 2.4e-23),
        ("28", 28),
        ("45.98", 45.98),
        ("test", "test"),
        (["59", "3.00005", "498E-36"], np.array([59.0, 3.00005, 4.98e-34])),
        ("23 34 444 5000", np.array([23.0, 34.0, 444.0, 5000.0])),
        ("xrd experiment", "xrd experiment"),
        (None, None),
    ],
)
def test_transform_to_intended_dt(input_data, expected_output):
    """Transform to possible numerical method."""
    result = helpers.transform_to_intended_dt(input_data)

    # Use pytest.approx for comparing floating-point numbers
    if isinstance(expected_output, np.ndarray):
        np.testing.assert_allclose(result, expected_output, rtol=1e-3)
    elif isinstance(expected_output, float):
        assert result == pytest.approx(expected_output, rel=1e-5)
    else:
        assert result == expected_output


@pytest.mark.parametrize(
    "nxdl_path,expected",
    [
        pytest.param(
            "/ENTRY/definition/@version",
            ["/ENTRY[entry]/definition/@version"],
            id="path-exists-in-dict",
        ),
        pytest.param("/RANDOM/does/not/@exist", [], id="path-does-not-exist-in-dict"),
    ],
)
def test_path_in_data_dict(nxdl_path, expected, template):
    """Unit test for helper function to check if an NXDL path exists in the reader dictionary."""
    assert helpers.path_in_data_dict(nxdl_path, tuple(template.keys())) == expected


def test_list_hdf5_paths(tmp_path):
    """Test the listing of hdf5 datasets.

    Empty groups are ignored, while paths for real datasets such as entries and
    child groups are included in the mapping produced by list_hdf5_paths.
    """
    filename = tmp_path / "test.nxs"
    with h5py.File(filename, "w") as f:
        f.attrs["file_description"] = "root attribute"
        f.attrs["file_name"] = "should be skipped"
        entry = f.create_group("entry")
        entry.attrs["NX_class"] = "NXentry"
        entry.attrs["description"] = "an entry"
        entry.create_dataset("data", data=[1, 2, 3])
        entry["data"].attrs["units"] = "eV"
        child = entry.create_group("child")
        child.attrs["NX_class"] = "NXgroup"
        child.attrs["description"] = "child group"
        child.create_dataset("value", data=42)
        child["value"].attrs["units"] = "counts"
        empty_child = entry.create_group("empty_child")
        empty_child.attrs["NX_class"] = "NXgroup"

    paths = helpers.list_hdf5_paths(filename)

    # only datasets and attributes are mapped, not bare groups
    assert "/ENTRY[entry]" not in paths
    assert "/ENTRY[entry]/GROUP[child]" not in paths

    assert paths["/ENTRY[entry]/data"] == "@data:entry/data"
    assert paths["/ENTRY[entry]/GROUP[child]/value"] == "@data:entry/child/value"

    # NX_class attributes are skipped, other attributes are kept
    assert "/ENTRY[entry]/@NX_class" not in paths
    assert paths["/ENTRY[entry]/@description"] == "@data:entry@description"

    # root-level attributes use the '@data:@attr' shorthand
    assert paths["/@file_description"] == "@data:@file_description"

    # writer-managed root attributes (see add_default_root_attributes) are skipped
    assert "/@file_name" not in paths

    assert "/ENTRY[entry]/data" in paths.keys()
    assert paths["/ENTRY[entry]/data"] == "@data:entry/data"
    assert "/ENTRY[entry]/data/@units" in paths.keys()
    assert paths["/ENTRY[entry]/data/@units"] == "@data:entry/data@units"
    assert "/ENTRY[entry]/GROUP[child]/value" in paths.keys()
    assert paths["/ENTRY[entry]/GROUP[child]/value"] == "@data:entry/child/value"
    assert "/ENTRY[entry]/GROUP[child]/@description" in paths.keys()
    assert (
        paths["/ENTRY[entry]/GROUP[child]/@description"]
        == "@data:entry/child@description"
    )
    assert "/ENTRY[entry]/GROUP[child]/value/@units" in paths.keys()
    assert (
        paths["/ENTRY[entry]/GROUP[child]/value/@units"]
        == "@data:entry/child/value@units"
    )
    assert "/ENTRY[entry]/GROUP[empty_child]" not in paths.keys()


def test_list_keys_cli(tmp_path):
    """List generated HDF5 keys via the top-level pynx CLI."""
    filename = tmp_path / "test.nxs"
    with h5py.File(filename, "w") as f:
        entry = f.create_group("entry")
        entry.attrs["NX_class"] = "NXentry"
        entry.create_dataset("data", data=[1, 2, 3])
        entry["data"].attrs["units"] = "eV"

    runner = CliRunner()
    result = runner.invoke(pynx, ["list-keys", str(filename)])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["/ENTRY[entry]/data"] == "@data:entry/data"
    assert payload["/ENTRY[entry]/data/@units"] == "@data:entry/data@units"


def test_list_hdf5_paths_rejects_invalid_hdf5(tmp_path):
    """Non-HDF5 files should raise a clear validation error."""
    invalid_file = tmp_path / "not_a_hdf5.txt"
    invalid_file.write_text("not a valid hdf5 file", encoding="utf-8")

    with pytest.raises(ValueError, match="valid HDF5"):
        helpers.list_hdf5_paths(invalid_file)


def test_atom_type_extractor_and_hill_conversion():
    """
    Test atom type extractor and conversion to hill
    """

    test_chemical_formula = "(C38H54S4)n(NaO2)5(CH4)NH3B"
    expected_atom_types = ["C", "H", "B", "N", "Na", "O", "S"]

    atom_list = helpers.extract_atom_types(test_chemical_formula)

    assert expected_atom_types == atom_list


def test_writing_of_root_attributes(caplog):
    """
    Tests if all root attributes are populated
    """
    template = Template()
    filename = "my_nexus_file.nxs"
    with caplog.at_level(logging.WARNING):
        helpers.add_default_root_attributes(template, filename)
        helpers.write_nexus_def_to_entry(template, "entry", "NXtest")
        helpers.write_nexus_def_to_entry(template, "entry1", "NXtest")

    assert "" == caplog.text

    keys_added = template.keys()
    assert template["/@NX_class"] == "NXroot"
    assert template["/@file_name"] == filename
    for key in [
        "/@NX_class",
        "/@file_name",
        "/@file_time",
        "/@file_update_time",
        "/@NeXus_repository",
        "/@NeXus_release",
        "/@HDF5_Version",
        "/@h5py_version",
        "/@creator",
        "/@creator_version",
        "/ENTRY[entry]/definition",
        "/ENTRY[entry]/definition/@version",
        "/ENTRY[entry1]/definition",
        "/ENTRY[entry1]/definition/@version",
    ]:
        assert key in keys_added


def test_warning_on_root_attribute_overwrite(caplog):
    """
    A warning is emitted when a root attribute is overwritten
    by pynxtools.
    """
    template = Template()
    template["/@NX_class"] = "NXwrong"
    filename = "my_nexus_file.nxs"
    with caplog.at_level(logging.WARNING):
        helpers.add_default_root_attributes(template, filename)
    error_text = (
        "The NXroot entry '/@NX_class' (value: NXwrong) should not be changed by the reader. "
        "This is overwritten by the actually used value 'NXroot'"
    )
    assert error_text in caplog.text

    assert "/@NX_class" in template.keys()
    assert template["/@NX_class"] == "NXroot"


def test_warning_on_definition_changed_by_reader(caplog):
    template = Template()
    template["/ENTRY[entry]/definition"] = "NXwrong"
    with caplog.at_level(logging.WARNING):
        helpers.write_nexus_def_to_entry(template, "entry", "NXtest")

    error_text = (
        "The entry '/ENTRY[entry]/definition' (value: NXtest) should not be changed by the reader. "
        "This is overwritten by the actually used value 'NXwrong'"
    )
    assert error_text in caplog.text

    assert "/ENTRY[entry]/definition" in template.keys()
    assert template["/ENTRY[entry]/definition"] == "NXtest"


@pytest.mark.parametrize(
    "attr,encoding,expected",
    [
        (None, "utf-8", None),  # None stays None
        ("hello", "utf-8", "hello"),  # string unchanged
        (b"hello", "utf-8", "hello"),  # UTF-8 bytes
        ("café".encode("latin-1"), "latin-1", "café"),  # custom encoding
        ("café".encode(), "utf-8", "café"),  # UTF-8 with Unicode
        ("", "utf-8", ""),  # empty string
        (b"", "utf-8", ""),  # empty bytes
        (123, "utf-8", 123),  # unexpected type int
        ([b"test"], "utf-8", ["test"]),  # unexpected type list
        ({"a": 1}, "utf-8", {"a": 1}),  # unexpected type dict
    ],
)
def test_clean_str_attr(attr, encoding, expected):
    if isinstance(attr, bytes) and encoding == "utf-8" and attr == b"\xff":
        # handled separately for UnicodeDecodeError
        with pytest.raises(UnicodeDecodeError):
            helpers.decode_if_bytes(attr, encoding)
    else:
        assert helpers.decode_if_bytes(attr, encoding) == expected


def test_clean_str_attr_invalid_encoding():
    with pytest.raises(UnicodeDecodeError):
        helpers.decode_if_bytes(b"\xff", encoding="utf-8")


def test_get_pynxtools_version():
    version = helpers.get_pynxtools_version()
    assert version != "unknown_version"
    assert re.compile(
        r"""
        ^
        (?P<major>\d+)\.
        (?P<minor>\d+)\.
        (?P<patch>\d+)
        (?:\.post(?P<post>\d+))?
        (?:\.dev(?P<dev>\d+))?
        (?:\+(?P<local>[a-zA-Z0-9\.]+))?
        $
        """,
        re.VERBOSE,
    ).match(version)


@pytest.mark.parametrize(
    "nxdl_type, is_valid",
    [
        pytest.param("NX_CHAR", True, id="char"),
        pytest.param("NX_DATE_TIME", True, id="date-time"),
        pytest.param("NX_CHAR_OR_NUMBER", True, id="char-or-number"),
        pytest.param("NX_FLOAT", False, id="float"),
        pytest.param("NX_INT", False, id="int"),
        pytest.param("NX_BOOLEAN", False, id="boolean"),
    ],
)
@pytest.mark.parametrize(
    "dataset_kwargs",
    [
        pytest.param({"data": np.bytes_("abc")}, id="scalar"),
        pytest.param(
            {"data": "abc", "dtype": h5py.string_dtype("utf-8", 3)}, id="scalar-utf8"
        ),
        pytest.param(
            {
                "data": np.array([b"abc", b"de"]),
                "chunks": (2,),
                "compression": "gzip",
            },
            id="compressed-array",
        ),
    ],
)
def test_is_valid_data_type_hdf_fixed_length_string(
    tmp_path, dataset_kwargs, nxdl_type, is_valid
):
    """Fixed-length strings are valid for text types only."""
    with h5py.File(tmp_path / "fixed_length_string.h5", "w") as h5file:
        dataset = h5file.create_dataset("value", **dataset_kwargs)
        assert dataset.dtype.kind == "S"

        accepted_types = helpers.NEXUS_TO_PYTHON_DATA_TYPES[nxdl_type]
        assert helpers.is_valid_data_type_hdf(dataset, accepted_types) is is_valid


def test_link_from_the_nxdl_is_empty_in_the_template(template):
    """
    A link that the application definition defines gets no value in the template.

    Its target in the NXDL is a path of NeXus classes, not a path in the file,
    so it can never be written as a link.
    """
    assert "/ENTRY[entry]/my_link" in template["optional"]
    assert template["optional"]["/ENTRY[entry]/my_link"] is None


@pytest.mark.parametrize(
    "value, expected",
    [
        pytest.param(5, True, id="positive-number"),
        pytest.param([1, 2, 3], True, id="positive-numbers"),
        pytest.param(0, False, id="zero"),
        pytest.param([1, -2], False, id="one-negative-number"),
        pytest.param("x", False, id="text"),
        pytest.param(["1", "2"], False, id="list-of-text"),
    ],
)
def test_is_positive_int(value, expected):
    """Text is not a positive number, and does not stop the validation."""
    assert helpers.is_positive_int(value) is expected
