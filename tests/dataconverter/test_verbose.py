# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0
#
"""
Tests for the verbose option of the converter.

Without verbose, the converter keeps its output short: config keys without a
value are counted in one line, and most INFO messages of the validation are
not shown. With verbose, all these messages are shown, and also the metadata
that no config key used.
"""

import json
import logging
from pathlib import Path

import pytest
from click.testing import CliRunner

from pynxtools import logger as pynx_logger
from pynxtools.dataconverter import convert as convert_module
from pynxtools.dataconverter.cli import run
from pynxtools.dataconverter.helpers import Collector, ValidationProblem
from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.template import Template


@pytest.fixture
def pynx_caplog(caplog):
    """
    Let caplog see the pynxtools messages.

    The pynxtools logger does not pass its messages on, so caplog would
    miss them otherwise.
    """
    pynx_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger="pynxtools")
    try:
        yield caplog
    finally:
        pynx_logger.removeHandler(caplog.handler)


class SampleParser(FileParser):
    """A test parser for .sample files. It reads a title and two other values."""

    supported_file_extensions = (".sample",)

    @classmethod
    def matches_file(cls, probe):
        """Accept every .sample file."""
        return True

    def _parse(self, probe, **options):
        """Make one parsed entry with three metadata values."""
        metadata = {"title": "Si wafer", "operator": "Ada", "room": "B 2.01"}
        return {"entry": ParsedData(metadata=metadata)}


class SampleReader(MultiFormatReader):
    """A test reader that uses the SampleParser."""

    supported_nxdls = ["*"]
    file_parsers = [SampleParser]


# The config file fills the title. Two keys find no value.
CONFIG = {
    "/ENTRY/title": "@attrs:title",
    "/ENTRY/experiment_type": "@attrs:experiment_type",
    "/ENTRY/USER[user]/name": "@attrs:user_name",
}


def read_sample(tmp_path, **kwargs):
    """Write the test files, read them with the reader, and return the template."""
    sample = tmp_path / "wafer.sample"
    sample.write_text("sample")
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(CONFIG))
    return SampleReader().read(
        template=Template(),
        file_paths=(str(sample),),
        config_file=str(config_file),
        **kwargs,
    )


def info_messages(pynx_caplog):
    """Get the INFO messages of the pynxtools logger."""
    return [
        record.getMessage()
        for record in pynx_caplog.records
        if record.levelno == logging.INFO
    ]


@pytest.mark.parametrize(
    "verbose, shown, not_shown",
    [
        pytest.param(
            False,
            ["2 config keys found no value. Use --verbose to list them."],
            ["Could not find value for key", "Metadata that no config key used"],
            id="short-output-by-default",
        ),
        pytest.param(
            True,
            [
                "Could not find value for key /ENTRY[entry]/experiment_type",
                "Could not find value for key /ENTRY[entry]/USER[user]/name",
                "Metadata that no config key used, for the NeXus entry entry: "
                "operator, room.",
            ],
            ["config keys found no value"],
            id="all-messages-with-verbose",
        ),
    ],
)
def test_messages_of_the_reader(tmp_path, pynx_caplog, verbose, shown, not_shown):
    """
    Without verbose, one line counts the config keys without a value. With
    verbose, each of these keys and the unused metadata are listed.
    """
    template = read_sample(tmp_path, verbose=verbose)

    assert template["/ENTRY[entry]/title"] == "Si wafer"
    messages = "\n".join(info_messages(pynx_caplog))
    for text in shown:
        assert text in messages
    for text in not_shown:
        assert text not in messages


def test_suppress_warning_is_deprecated(tmp_path, pynx_caplog):
    """
    The old suppress_warning option gives a DeprecationWarning. It no longer
    hides anything: the summary line is still shown.
    """
    with pytest.warns(DeprecationWarning, match="suppress_warning"):
        read_sample(tmp_path, suppress_warning=True)

    assert "2 config keys found no value." in "\n".join(info_messages(pynx_caplog))


@pytest.mark.parametrize(
    "problem, args, verbose, logged",
    [
        pytest.param(
            ValidationProblem.OpenEnumWithCustom,
            ("my_value",),
            False,
            False,
            id="custom-set-by-user-hidden",
        ),
        pytest.param(
            ValidationProblem.OpenEnumWithCustom,
            ("my_value",),
            True,
            True,
            id="custom-set-by-user-verbose",
        ),
        pytest.param(
            ValidationProblem.OpenEnumWithMissingCustom,
            ("my_value", True),
            False,
            True,
            id="custom-missing-shown",
        ),
        pytest.param(
            ValidationProblem.UnitWithoutDocumentation,
            (),
            False,
            True,
            id="unit-without-documentation-shown",
        ),
    ],
)
def test_info_messages_of_the_validation(pynx_caplog, problem, args, verbose, logged):
    """
    The validation shows its INFO messages, also without verbose. Only one is
    hidden without verbose: a value outside an open enumeration that the user
    marked with custom=True on purpose.
    """
    collector = Collector()
    collector.verbose = verbose

    collector.collect_and_log("/entry/data/mode", problem, ["a", "b"], *args)

    assert bool(info_messages(pynx_caplog)) == logged


def test_verbose_reaches_the_validation(monkeypatch):
    """The converter gives its verbose option to the validation, too."""
    passed = {}

    def fake_validation(nxdl_name, data, **kwargs):
        passed.update(kwargs)
        return True

    monkeypatch.setattr(convert_module, "validate_dict_against", fake_validation)

    example = Path(__file__).parent.parent / "data/dataconverter/readers/example"
    convert_module.transfer_data_into_template(
        input_file=(str(example / "testdata.json"),),
        reader="example",
        nxdl_name="NXtest",
        verbose=True,
    )

    assert passed["verbose"] is True


@pytest.mark.parametrize(
    "option, expected",
    [
        pytest.param([], None, id="not-given"),
        pytest.param(["--verbose"], True, id="verbose"),
    ],
)
def test_verbose_option_is_passed_to_the_converter(monkeypatch, option, expected):
    """``--verbose`` reaches the converter as ``verbose=True``."""
    passed = {}
    monkeypatch.setattr(
        "pynxtools.dataconverter.cli._convert",
        lambda *args, **kwargs: passed.update(kwargs),
    )

    result = CliRunner().invoke(
        run, ["--reader", "example", "--nxdl", "NXtest", *option]
    )

    assert result.exit_code == 0, result.output
    assert passed.get("verbose") == expected
