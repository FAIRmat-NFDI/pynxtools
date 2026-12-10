# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests that importing the MultiFormatReader does not load packages it doesn't need."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module",
    [
        pytest.param(
            "pynxtools.dataconverter.readers.multi.reader", id="multi-format-reader"
        ),
        pytest.param(
            "pynxtools.dataconverter.readers.parsers.parsed_data", id="parsed-data"
        ),
    ],
)
def test_import_does_not_load_xarray(module):
    """
    Importing the module does not load xarray.

    Loading xarray takes about 0.4 s and 40 MB. Readers that use xarray
    import it themselves. The test starts a new Python process, because
    other tests may already have loaded xarray in this one.
    """
    code = f"import sys, {module}; print('xarray' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "False"
