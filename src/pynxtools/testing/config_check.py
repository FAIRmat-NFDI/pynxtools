# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""
Check the config files of a plugin in its tests.

Example, in a test file of a plugin::

    from pathlib import Path

    import pytest

    from pynxtools.testing.config_check import assert_valid_config

    CONFIGS = Path(__file__).parent.parent / "src" / "pynxtools_foo" / "config"


    @pytest.mark.parametrize("config", sorted(CONFIGS.glob("*.json")))
    def test_config_file(config):
        assert_valid_config(config, "NXfoo")
"""

from pathlib import Path
from typing import Any

from pynxtools.dataconverter.readers.multi.config_check import check_config


def assert_valid_config(
    config: str | Path | dict[str, Any],
    nxdl: str,
    ignore_undocumented: bool = False,
    reader: str | None = None,
) -> None:
    """
    Fail the test if the config file has a problem. All problems are listed.

    Args:
        config: The path of the config file, or its content as a dict.
        nxdl: The name of the NeXus application definition, e.g. "NXraman".
        ignore_undocumented: If True, keys that are not in the definition
            are not reported.
        reader: The name of the reader that uses the config file, e.g.
            "xps". If given, the prefixes of this reader are allowed.
    """
    problems = check_config(config, nxdl, ignore_undocumented, reader)
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        raise AssertionError(
            f"The config file {config} has {len(problems)} problem(s):\n{listed}"
        )
