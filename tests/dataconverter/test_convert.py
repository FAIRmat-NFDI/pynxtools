# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Test cases for the convert script used to access the DataConverter."""

import os
import shutil
from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import h5py
import pytest
from click.testing import CliRunner

import pynxtools.dataconverter.convert as dataconverter
from pynxtools.dataconverter.cli import convert, run
from pynxtools.dataconverter.readers.base.reader import BaseReader


def move_xarray_file_to_tmp(tmp_path):
    """Moves the xarray file, which is used to test linking into the tmp_path directory."""
    shutil.copy(
        os.path.join(
            os.getcwd(), "src", "pynxtools", "data", "xarray_saved_small_calibration.h5"
        ),
        os.path.join(tmp_path, "xarray_saved_small_calibration.h5"),
    )


def restore_xarray_file_from_tmp(tmp_path):
    """Restores the xarray file from the tmp_path directory."""
    os.remove(
        os.path.join(
            os.getcwd(), "src", "pynxtools", "data", "xarray_saved_small_calibration.h5"
        )
    )
    shutil.move(
        os.path.join(tmp_path, "xarray_saved_small_calibration.h5"),
        os.path.join(
            os.getcwd(), "src", "pynxtools", "data", "xarray_saved_small_calibration.h5"
        ),
    )


@pytest.mark.parametrize(
    "cli_inputs",
    [
        pytest.param(
            [
                "--nxdl",
                "NXcontainer",
            ],
            id="exists-in-contributed",
        ),
        pytest.param(
            [
                "--nxdl",
                "NXarchive",
            ],
            id="exists-in-applications",
        ),
        pytest.param(
            [
                "--nxdl",
                "NXdoesnotexist",
            ],
            id="does-not-exist",
        ),
    ],
)
def test_find_nxdl(cli_inputs):
    """Unit test to check if dataconverter can find NXDLs in contributed/applications folder."""
    cli_inputs.extend(["--reader", "example"])

    runner = CliRunner()
    result = runner.invoke(run, cli_inputs)
    if "NXdoesnotexist" in cli_inputs:
        assert result.exit_code == 2
        assert result.output.endswith(
            "Error: Invalid value: The nxdl file, NXdoesnotexist, was not found.\n"
        )
    else:
        assert isinstance(result.exception, Exception)
        assert "The chosen NXDL isn't supported by the selected reader." in str(
            result.exception
        )


def test_get_reader():
    """Unit test for the helper function to get a reader."""
    assert isinstance(dataconverter.get_reader("example")(), BaseReader)


def test_get_names_of_all_readers():
    """Unit test for the helper function to get all readers."""
    assert "example" in dataconverter.get_names_of_all_readers()


@pytest.mark.parametrize(
    "cli_inputs",
    [
        pytest.param(["generate-template", "NXtest"], id="generate-template"),
        pytest.param([], id="nxdl-not-provided"),
        pytest.param(
            ["--nxdl", "NXtest", "--input-file", "test_input"], id="input-file"
        ),
    ],
)
def test_cli(caplog, cli_inputs):
    """A test for the convert CLI."""
    runner = CliRunner()
    result = runner.invoke(convert, cli_inputs)
    if "generate-template" in cli_inputs:
        assert result.exit_code == 0
        assert (
            '"/ENTRY[entry]/NXODD_name[nxodd_name]/int_value": null,' in result.stdout
        )
    elif "--input-file" in cli_inputs:
        assert "test_input" in caplog.text
    elif result.exit_code == 2:
        assert "Error: Missing option '--nxdl'" in result.output


# Shared resources: xarray_saved_small_calibration.h5 and testdata.json
@pytest.mark.xdist_group(name="shared_resource")
def test_links_and_virtual_datasets(tmp_path):
    """A test for the convert CLI to check whether a Dataset object is created,

    when  the template contains links."""
    move_xarray_file_to_tmp(tmp_path)

    dirpath = os.path.join(
        os.path.dirname(__file__), "../data/dataconverter/readers/example"
    )
    runner = CliRunner()
    result = runner.invoke(
        run,
        [
            "--nxdl",
            "NXtest",
            "--reader",
            "example",
            os.path.join(dirpath, "testdata.json"),
            "--output",
            os.path.join(tmp_path, "test_output.h5"),
        ],
    )

    assert result.exit_code == 0
    with h5py.File(os.path.join(tmp_path, "test_output.h5"), "r") as test_nxs:
        assert "entry/test_link/internal_link" in test_nxs
        assert isinstance(test_nxs["entry/test_link/internal_link"], h5py.Dataset)
        assert "entry/test_link/external_link" in test_nxs
        assert isinstance(test_nxs["entry/test_link/external_link"], h5py.Dataset)
        assert "entry/test_virtual_dataset/concatenate_datasets" in test_nxs
        assert isinstance(
            test_nxs["entry/test_virtual_dataset/concatenate_datasets"], h5py.Dataset
        )
        assert "entry/test_virtual_dataset/sliced_dataset" in test_nxs
        assert isinstance(
            test_nxs["entry/test_virtual_dataset/sliced_dataset"], h5py.Dataset
        )
        # pylint: disable=no-member
        assert test_nxs["entry/test_virtual_dataset/sliced_dataset"].shape == (
            10,
            10,
            5,
        )
        assert "entry/test_virtual_dataset/sliced_dataset2" in test_nxs
        assert isinstance(
            test_nxs["entry/test_virtual_dataset/sliced_dataset2"], h5py.Dataset
        )
        assert test_nxs["entry/test_virtual_dataset/sliced_dataset2"].shape == (
            10,
            10,
            10,
        )
        assert "entry/test_virtual_dataset/sliced_dataset3" in test_nxs
        assert isinstance(
            test_nxs["entry/test_virtual_dataset/sliced_dataset3"], h5py.Dataset
        )
        assert test_nxs["entry/test_virtual_dataset/sliced_dataset3"].shape == (
            10,
            10,
            10,
            2,
        )

    restore_xarray_file_from_tmp(tmp_path)


# Shared resources: xarray_saved_small_calibration.h5 and testdata.json
@pytest.mark.xdist_group(name="shared_resource")
def test_compression(tmp_path):
    """A test for the convert CLI to check whether a Dataset object is compressed."""
    dirpath = os.path.join(
        os.path.dirname(__file__), "../data/dataconverter/readers/example"
    )

    move_xarray_file_to_tmp(tmp_path)

    dataconverter.convert(
        [os.path.join(dirpath, "testdata.json")],
        "example",
        "NXtest",
        os.path.join(tmp_path, "test_output.h5"),
    )

    test_nxs = h5py.File(os.path.join(tmp_path, "test_output.h5"), "r")
    assert "entry/test_compression/compressed_data" in test_nxs
    assert isinstance(test_nxs["/entry/test_compression/compressed_data"], h5py.Dataset)
    # pylint: disable=no-member
    assert test_nxs["/entry/test_compression/compressed_data"].compression == "gzip"
    assert test_nxs["/entry/test_compression/not_to_compress"].compression is None

    restore_xarray_file_from_tmp(tmp_path)


# Shared resources: xarray_saved_small_calibration.h5 and testdata.json
@pytest.mark.xdist_group(name="shared_resource")
def test_get_readers_cli():
    """pynx convert get-readers lists installed readers."""
    runner = CliRunner()
    result = runner.invoke(convert, ["get-readers"])
    assert result.exit_code == 0


def test_reader_info_cli():
    """pynx convert reader-info shows NXDL and extension info for a reader."""
    runner = CliRunner()
    result = runner.invoke(convert, ["reader-info", "example"])
    assert result.exit_code == 0
    assert "example" in result.output.lower()


def test_deprecation_warning_dataconverter():
    """convert command is importable and returns exit code 0 for --help."""
    from pynxtools.dataconverter.cli import convert as convert_cmd

    runner = CliRunner()
    result = runner.invoke(convert_cmd, ["--help"], catch_exceptions=False)
    assert result.exit_code == 0


def test_params_file():
    """Check if the parameters file is read correctly."""
    dirpath = Path(__file__).parent.parent / "data" / "dataconverter"
    current_workdir = os.getcwd()
    os.chdir(dirpath)
    runner = CliRunner()
    result = runner.invoke(
        run,
        ["--params-file", dirpath / "test_params.yaml"],
    )
    os.chdir(current_workdir)

    (dirpath / "testdata.nxs").unlink()

    assert result.exit_code == 0


@pytest.mark.parametrize(
    "option, expected",
    [
        pytest.param([], None, id="not-given"),
        pytest.param(["--skip-unsupported"], True, id="skip-unsupported"),
    ],
)
def test_skip_unsupported_option_is_passed_to_the_reader(monkeypatch, option, expected):
    """
    ``--skip-unsupported`` reaches the reader as ``skip_unsupported=True``.
    Without the option, nothing is passed, because not every reader accepts it.
    """
    passed = {}
    monkeypatch.setattr(
        "pynxtools.dataconverter.cli._convert",
        lambda *args, **kwargs: passed.update(kwargs),
    )

    result = CliRunner().invoke(
        run, ["--reader", "example", "--nxdl", "NXtest", *option]
    )

    assert result.exit_code == 0, result.output
    assert passed.get("skip_unsupported") == expected


@pytest.fixture
def reader_cache():
    """Empty the cache of get_reader before and after a test.

    Without this, a reader that one test loaded would still be in the cache
    in the next test.
    """
    dataconverter.get_reader.cache_clear()
    yield
    dataconverter.get_reader.cache_clear()


@pytest.fixture
def plugin_readers(monkeypatch):
    """Pretend that plugins registered two readers.

    "fake_plugin" is a new name. "example" has the name of a built-in reader
    but points to another class, to check that the built-in reader wins.
    """
    plugins = EntryPoints(
        [
            EntryPoint(
                name="fake_plugin",
                value="pynxtools.dataconverter.readers.example.reader:ExampleReader",
                group="pynxtools.reader",
            ),
            EntryPoint(
                name="example",
                value="pynxtools.dataconverter.readers.json_map.reader:JsonMapReader",
                group="pynxtools.reader",
            ),
        ]
    )
    monkeypatch.setattr(dataconverter, "entry_points", lambda group: plugins)


@pytest.mark.parametrize(
    "reader_name, class_name",
    [
        pytest.param("json_map", "JsonMapReader", id="built-in"),
        pytest.param("fake_plugin", "ExampleReader", id="plugin"),
        pytest.param("example", "ExampleReader", id="built-in-wins-over-plugin"),
    ],
)
def test_get_reader_finds_built_in_and_plugin_readers(
    reader_cache, plugin_readers, reader_name, class_name
):
    """Built-in readers are found first, then readers from plugins."""
    assert dataconverter.get_reader(reader_name).__name__ == class_name


def test_get_reader_loads_each_reader_once(reader_cache):
    """A second call returns the same class from the cache."""
    assert dataconverter.get_reader("example") is dataconverter.get_reader("example")


def test_get_reader_with_an_unknown_name_lists_the_readers(
    reader_cache, plugin_readers
):
    """An unknown name gives an error that names the available readers."""
    with pytest.raises(ValueError, match="was not found") as error_info:
        dataconverter.get_reader("no_such_reader")
    assert "json_map" in str(error_info.value)
    assert "fake_plugin" in str(error_info.value)
