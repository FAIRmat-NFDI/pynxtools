# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for MultiFormatReader picking parsers through the ParserRegistry."""

import logging
import os

import pytest

from pynxtools import logger as pynx_logger
from pynxtools.dataconverter.readers.multi.reader import MultiFormatReader
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.readers.parsers.registry import (
    AmbiguousFormatError,
    UnsupportedFileError,
)
from pynxtools.dataconverter.template import Template


class HeaderParser(FileParser):
    """
    A fake parser for small test files.

    It reads ``.txt`` files whose first line is its ``header``. The second
    line of the file is used as the entry name.
    """

    supported_file_extensions = (".txt",)
    header = ""

    @classmethod
    def matches_file(cls, probe):
        """Say yes if the first line of the file is the header."""
        return probe.head.split(b"\n")[0].decode() == cls.header

    def _parse(self, probe, **options):
        """Give one entry that only stores which parser read the file."""
        entry_name = probe.head.split(b"\n")[1].decode()
        return {entry_name: ParsedData(metadata={"format": self.header})}


class SpectrumParser(HeaderParser):
    """Reads files that start with ``SPECTRUM``."""

    header = "SPECTRUM"


class ImageParser(HeaderParser):
    """Reads files that start with ``IMAGE``."""

    header = "IMAGE"


class TableParser(HeaderParser):
    """Reads ``.csv`` files that start with ``TABLE``."""

    supported_file_extensions = (".csv",)
    header = "TABLE"


class AnotherSpectrumParser(HeaderParser):
    """Also reads files that start with ``SPECTRUM``, to cause a clash."""

    header = "SPECTRUM"


class ResultsParser(HeaderParser):
    """Reads ``RESULTS`` files, which only add metadata to spectrum files."""

    role = "metadata"
    compatible_primary = (SpectrumParser,)
    header = "RESULTS"


class BrokenParser(HeaderParser):
    """Accepts ``BROKEN`` files, but always fails while reading them."""

    header = "BROKEN"

    def _parse(self, probe, **options):
        """Fail on purpose, like a parser that meets a damaged file."""
        raise ValueError("the file ends too early")


def reader_with(*parsers):
    """Make a test reader that uses the given parsers."""

    class Reader(MultiFormatReader):
        supported_nxdls = ["NXtest"]

    Reader.file_parsers = list(parsers)
    return Reader()


class ExtensionReader(MultiFormatReader):
    """
    A test reader in the old style: no file parsers, only ``self.extensions``.

    Each handler notes which file it got, so the tests can check which
    handler was used and in which order.

    Like the xps and xas readers today, it has its own list called
    ``parsers``, which must not be mistaken for ``file_parsers``.
    """

    supported_nxdls = ["NXtest"]
    parsers = ["not a FileParser"]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.handled: list[str] = []
        self.extensions = {
            ".txt": self.handle_txt,
            ".h5": self.handle_txt,
            ".mtex.h5": self.handle_mtex,
        }

    def handle_txt(self, file_path):
        """Note the file as handled by the plain handler."""
        self.handled.append(f"txt:{os.path.basename(file_path)}")
        return {}

    def handle_mtex(self, file_path):
        """Note the file as handled by the ``.mtex.h5`` handler."""
        self.handled.append(f"mtex:{os.path.basename(file_path)}")
        return {}


@pytest.fixture
def pynx_caplog(caplog):
    """
    Like ``caplog``, but it also catches the messages of the pynxtools logger.

    The pynxtools logger does not pass its messages on to the root logger,
    so the normal ``caplog`` might miss them.
    """
    pynx_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger="pynxtools")
    try:
        yield caplog
    finally:
        pynx_logger.removeHandler(caplog.handler)


# Special file contents for make_files.
FOLDER = "folder"  # create a folder instead of a file
MISSING = None  # create nothing, so the path does not exist


def make_files(tmp_path, files):
    """
    Create the test files and return their paths.

    ``files`` is a list of (name, content) pairs. The content is either the
    lines of a text file, ``FOLDER`` or ``MISSING``.
    """
    paths = []
    for name, content in files:
        path = tmp_path / name
        if content == FOLDER:
            path.mkdir()
        elif content is not MISSING:
            path.write_text("\n".join(content) + "\n")
        paths.append(str(path))
    return tuple(paths)


@pytest.mark.parametrize(
    "files, expected",
    [
        pytest.param(
            [("a.txt", ["SPECTRUM", "entry_1"]), ("b.txt", ["IMAGE", "entry_2"])],
            {"entry_1": "SPECTRUM", "entry_2": "IMAGE"},
            id="by-content-not-by-name",
        ),
        pytest.param(
            [("a.TXT", ["SPECTRUM", "entry_1"])],
            {"entry_1": "SPECTRUM"},
            id="upper-case-suffix",
        ),
    ],
)
def test_parser_is_picked_for_each_file(tmp_path, files, expected):
    """Each file is read by the parser that knows its content."""
    paths = make_files(tmp_path, files)

    reader = reader_with(SpectrumParser, ImageParser)
    reader.read(template=Template(), file_paths=paths)

    formats = {name: entry.metadata["format"] for name, entry in reader.parsed.items()}
    assert formats == expected
    assert sorted(str(entry.source) for entry in reader.parsed.values()) == sorted(
        paths
    )


@pytest.mark.parametrize(
    "processing_order, expected",
    [
        pytest.param([".txt", ".csv"], ["entry_1", "entry_2"], id="txt-first"),
        pytest.param([".csv", ".txt"], ["entry_2", "entry_1"], id="csv-first"),
    ],
)
def test_processing_order_applies_to_parser_files(tmp_path, processing_order, expected):
    """
    ``processing_order`` also sets the order of the files that file parsers
    read. The order shows in the order of the entries.
    """
    paths = make_files(
        tmp_path,
        [("b.csv", ["TABLE", "entry_2"]), ("a.txt", ["SPECTRUM", "entry_1"])],
    )

    reader = reader_with(SpectrumParser, TableParser)
    reader.processing_order = processing_order
    reader.read(template=Template(), file_paths=paths)

    assert list(reader.parsed) == expected


@pytest.mark.parametrize(
    "parsers, files, skip_unsupported, error, message",
    [
        pytest.param(
            [SpectrumParser, ImageParser],
            [("notes.txt", ["NOTES", "entry_1"])],
            False,
            UnsupportedFileError,
            "SpectrumParser",
            id="no-parser-accepts",
        ),
        pytest.param(
            [SpectrumParser, AnotherSpectrumParser],
            [("a.txt", ["SPECTRUM", "entry_1"])],
            False,
            AmbiguousFormatError,
            "AnotherSpectrumParser",
            id="two-parsers-accept",
        ),
        pytest.param(
            [SpectrumParser, AnotherSpectrumParser],
            [("a.txt", ["SPECTRUM", "entry_1"])],
            True,
            AmbiguousFormatError,
            "AnotherSpectrumParser",
            id="two-parsers-accept-skip-unsupported",
        ),
        pytest.param(
            [SpectrumParser, ImageParser],
            [("a.txt", ["SPECTRUM", "entry_1"]), ("b.txt", ["IMAGE", "entry_1"])],
            False,
            ValueError,
            "more than one file: .*a.txt, .*b.txt",
            id="same-entry-name",
        ),
        pytest.param(
            [SpectrumParser, ResultsParser],
            [("results.txt", ["RESULTS", "entry_1"])],
            False,
            NotImplementedError,
            "ResultsParser",
            id="metadata-parser",
        ),
        pytest.param(
            [SpectrumParser, ImageParser],
            [("missing.txt", MISSING)],
            False,
            FileNotFoundError,
            "missing.txt",
            id="missing-file",
        ),
        pytest.param(
            [SpectrumParser, ImageParser],
            [("folder.txt", FOLDER)],
            False,
            OSError,
            "folder.txt",
            id="directory",
        ),
        pytest.param(
            [BrokenParser],
            [("broken.txt", ["BROKEN", "entry_1"])],
            False,
            ValueError,
            "ends too early",
            id="parser-fails",
        ),
    ],
)
def test_file_that_cannot_be_read_raises_and_names_the_file(
    tmp_path, parsers, files, skip_unsupported, error, message
):
    """A file that cannot be read gives a clear error that names the file."""
    paths = make_files(tmp_path, files)

    with pytest.raises(error, match=message) as raised:
        reader_with(*parsers).read(
            template=Template(), file_paths=paths, skip_unsupported=skip_unsupported
        )

    explanation = " ".join([str(raised.value), *getattr(raised.value, "__notes__", [])])
    assert os.path.basename(paths[-1]) in explanation


@pytest.mark.parametrize(
    "files",
    [
        pytest.param([("notes.txt", ["NOTES", "entry_1"])], id="no-parser-accepts"),
        pytest.param([("missing.txt", MISSING)], id="missing-file"),
        pytest.param([("folder.txt", FOLDER)], id="directory"),
    ],
)
def test_file_that_cannot_be_read_is_skipped_with_skip_unsupported(
    tmp_path, pynx_caplog, files
):
    """
    With ``skip_unsupported=True``, a file that cannot be read is skipped with
    a warning.
    """
    paths = make_files(tmp_path, files)

    reader = reader_with(SpectrumParser, ImageParser)
    reader.read(template=Template(), file_paths=paths, skip_unsupported=True)

    assert reader.parsed == {}
    assert "Ignoring file" in pynx_caplog.text


def test_reader_can_combine_entries_with_the_same_name(tmp_path):
    """
    A reader can override ``combine_entries`` to join entries that have the
    same name, instead of getting an error.
    """
    paths = make_files(
        tmp_path,
        [("a.txt", ["SPECTRUM", "entry_1"]), ("b.txt", ["IMAGE", "entry_1"])],
    )

    class CombiningReader(MultiFormatReader):
        supported_nxdls = ["NXtest"]
        file_parsers = [SpectrumParser, ImageParser]

        def combine_entries(self, name, entries):
            """Make one entry that lists the format of every file."""
            formats = [entry.metadata["format"] for entry in entries]
            return ParsedData(metadata={"format": formats})

    reader = CombiningReader()
    reader.read(template=Template(), file_paths=paths)

    assert list(reader.parsed) == ["entry_1"]
    assert reader.parsed["entry_1"].metadata["format"] == ["SPECTRUM", "IMAGE"]


@pytest.mark.parametrize(
    "names, processing_order, expected, warns",
    [
        pytest.param(
            ["a.txt", "b.xyz"],
            None,
            ["txt:a.txt"],
            True,
            id="unknown-extension-warns",
        ),
        pytest.param(
            ["scan.mtex.h5"],
            None,
            ["mtex:scan.mtex.h5"],
            False,
            id="longest-suffix-wins",
        ),
        pytest.param(
            ["a.h5", "b.mtex.h5"],
            [".mtex.h5", ".h5"],
            ["mtex:b.mtex.h5", "txt:a.h5"],
            False,
            id="processing-order-uses-longest-suffix",
        ),
    ],
)
def test_reader_without_parsers_uses_extensions(
    tmp_path, pynx_caplog, names, processing_order, expected, warns
):
    """A reader without parsers works as before, plus longest-suffix matching."""
    paths = make_files(tmp_path, [(name, ["anything"]) for name in names])

    reader = ExtensionReader()
    reader.processing_order = processing_order
    reader.read(template=Template(), file_paths=paths)

    assert reader.handled == expected
    assert ("unsupported extension" in pynx_caplog.text) == warns
