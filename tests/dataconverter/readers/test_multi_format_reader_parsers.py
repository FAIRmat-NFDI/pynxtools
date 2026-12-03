# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for MultiFormatReader picking parsers through the ParserRegistry."""

import logging
import os
from typing import ClassVar, Literal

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
    """
    Reads ``RESULTS`` files, which only add metadata to spectrum files.

    The third line of the file is the metadata, as ``key=value``. For
    example, ``quantification=C 50%`` adds that key and value to the entries
    of the spectrum files.
    """

    # The full type lets ExportParser below change the role to "primary".
    role: ClassVar[Literal["primary", "metadata"]] = "metadata"
    compatible_primary = (SpectrumParser,)
    header = "RESULTS"

    def _parse(self, probe, **options):
        """Give one entry that holds the metadata to add."""
        _, entry_name, pair = probe.head.decode().split("\n")[:3]
        key, value = pair.split("=")
        return {entry_name: ParsedData(metadata={key: value})}


class ExportParser(ResultsParser):
    """
    Reads ``EXPORT`` files, which are main files that also add metadata.

    Each file makes its own entry, like a spectrum file. It also adds its
    metadata to the spectrum files, like a results file. A real example is
    the CasaXPS text export of a VAMAS file: it holds its own spectra, and
    it can add metadata to the matching ``.vms`` file.
    """

    role = "primary"
    header = "EXPORT"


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


# The files for the metadata tests. RESULTS only adds metadata to spectrum
# files. EXPORT makes its own entry and also adds metadata to spectrum files.
SPECTRUM_1 = ("a.txt", ["SPECTRUM", "entry_1"])
SPECTRUM_2 = ("b.txt", ["SPECTRUM", "entry_2"])
IMAGE = ("c.txt", ["IMAGE", "entry_3"])
RESULTS = ("results.txt", ["RESULTS", "results", "quantification=C 50%"])
EXPORT = ("export.txt", ["EXPORT", "export", "quantification=C 50%"])


@pytest.mark.parametrize(
    "files, expected",
    [
        pytest.param(
            [SPECTRUM_1, RESULTS],
            {"entry_1": "C 50%"},
            id="metadata-file-last",
        ),
        pytest.param(
            [RESULTS, SPECTRUM_1],
            {"entry_1": "C 50%"},
            id="metadata-file-first",
        ),
        pytest.param(
            [SPECTRUM_1, SPECTRUM_2, RESULTS],
            {"entry_1": "C 50%", "entry_2": "C 50%"},
            id="several-main-files-metadata-last",
        ),
        pytest.param(
            [RESULTS, SPECTRUM_1, SPECTRUM_2],
            {"entry_1": "C 50%", "entry_2": "C 50%"},
            id="several-main-files-metadata-first",
        ),
        pytest.param(
            [SPECTRUM_1, IMAGE, RESULTS],
            {"entry_1": "C 50%", "entry_3": None},
            id="only-matching-main-files",
        ),
        pytest.param(
            [EXPORT, SPECTRUM_1],
            {"entry_1": "C 50%", "export": "C 50%"},
            id="main-file-that-also-adds-metadata",
        ),
        pytest.param(
            [EXPORT],
            {"export": "C 50%"},
            id="main-file-that-adds-metadata-alone",
        ),
    ],
)
def test_metadata_file_is_added_to_its_main_files(tmp_path, files, expected):
    """
    A metadata file adds its metadata to every main file it matches, whatever
    the order of the input files.

    Metadata files make no entries of their own. ``None`` means the entry
    did not get the metadata.
    """
    paths = make_files(tmp_path, files)

    reader = reader_with(SpectrumParser, ImageParser, ResultsParser, ExportParser)
    reader.read(template=Template(), file_paths=paths)

    quantification = {
        name: entry.metadata.get("quantification")
        for name, entry in reader.parsed.items()
    }
    assert quantification == expected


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
            [("results.txt", ["RESULTS", "results", "quantification=C 50%"])],
            False,
            UnsupportedFileError,
            "SpectrumParser",
            id="metadata-without-main-file",
        ),
        pytest.param(
            [SpectrumParser, ImageParser, ResultsParser],
            [
                ("b.txt", ["IMAGE", "entry_1"]),
                ("results.txt", ["RESULTS", "results", "quantification=C 50%"]),
            ],
            False,
            UnsupportedFileError,
            "SpectrumParser",
            id="metadata-without-matching-main-file",
        ),
        pytest.param(
            [SpectrumParser, ResultsParser],
            [
                ("a.txt", ["SPECTRUM", "entry_1"]),
                ("r1.txt", ["RESULTS", "results_1", "quantification=C 50%"]),
                ("r2.txt", ["RESULTS", "results_2", "quantification=C 40%"]),
            ],
            False,
            ValueError,
            "quantification.*already set by .*r1.txt",
            id="two-metadata-files-set-same-key",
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
        pytest.param(
            [("results.txt", ["RESULTS", "results", "quantification=C 50%"])],
            id="metadata-without-main-file",
        ),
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

    reader = reader_with(SpectrumParser, ImageParser, ResultsParser)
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


# Config file


def config_reader(*parsers, parser_configs=None, reader_config=None):
    """
    Make a test reader that uses the given parsers.

    ``parser_configs`` gives the default config for each parser, e.g.
    ``{SpectrumParser: "spectrum.json"}``. ``reader_config`` is the default
    config of the reader. A ``.json`` input file is taken as a config file
    from the user.
    """
    reader = reader_with(*parsers)
    type(reader).parser_configs = parser_configs or {}
    type(reader).default_config = reader_config
    reader.extensions = {".json": reader.set_config_file}
    return reader


@pytest.mark.parametrize(
    "user_config, parser_has_config, reader_has_config, expected",
    [
        pytest.param("-c", True, True, "user.json", id="user-config-with-c"),
        pytest.param("input", True, True, "user.json", id="user-config-as-input"),
        pytest.param(None, True, True, "parser.json", id="parser-default"),
        pytest.param(None, False, True, "reader.json", id="reader-default"),
        pytest.param("twice", True, True, "user.json", id="same-user-config-twice"),
    ],
)
def test_config_file_is_chosen_in_order(
    tmp_path, pynx_caplog, user_config, parser_has_config, reader_has_config, expected
):
    """
    The reader picks the config file in this order:

    1. the config file of the user, given with --config or as an input file;
    2. the default config of the parser that read the main file;
    3. the default config of the reader.
    """
    for name in ("user.json", "parser.json", "reader.json"):
        (tmp_path / name).write_text("{}")
    parser_configs = {}
    if parser_has_config:
        parser_configs = {SpectrumParser: tmp_path / "parser.json"}
    reader_config = tmp_path / "reader.json" if reader_has_config else None
    reader = config_reader(
        SpectrumParser, parser_configs=parser_configs, reader_config=reader_config
    )
    # Two main files read by the same parser need the same default config.
    paths = make_files(
        tmp_path,
        [("a.txt", ["SPECTRUM", "entry_1"]), ("b.txt", ["SPECTRUM", "entry_2"])],
    )
    options = {}
    if user_config in ("-c", "twice"):
        options["config_file"] = str(tmp_path / "user.json")
    if user_config == "input":
        paths += (str(tmp_path / "user.json"),)
    if user_config == "twice":
        # The same file, written differently, as an input file.
        paths += (str(tmp_path / "." / "user.json"),)
    reader.read(template=Template(), file_paths=paths, **options)

    assert os.path.basename(str(reader.config_file)) == expected
    assert f"Using the config file {tmp_path / expected}" in pynx_caplog.text


@pytest.mark.parametrize(
    "user_config, expected",
    [
        pytest.param(None, None, id="no-config"),
        pytest.param("-c", "user.json", id="config-with-c"),
        pytest.param("input", "user.json", id="config-as-input"),
    ],
)
def test_reader_without_default_configs_works_as_before(
    tmp_path, user_config, expected
):
    """
    A reader whose parsers have no default config keeps its config file, as
    before. All plugins work like this today.

    Example: the user gives ``user.json`` with -c. The reader uses it, and
    without it the reader has no config file.
    """
    (tmp_path / "user.json").write_text("{}")
    reader = config_reader(SpectrumParser)
    paths = make_files(tmp_path, [("a.txt", ["SPECTRUM", "entry_1"])])
    options = {}
    if user_config == "-c":
        options["config_file"] = str(tmp_path / "user.json")
    if user_config == "input":
        paths += (str(tmp_path / "user.json"),)
    reader.read(template=Template(), file_paths=paths, **options)

    if expected is None:
        assert reader.config_file is None
    else:
        assert os.path.basename(str(reader.config_file)) == expected


@pytest.mark.parametrize(
    "case, error, message",
    [
        pytest.param(
            "two-user-configs",
            ValueError,
            "More than one config file was given: .*user.json, .*other.json",
            id="two-user-configs",
        ),
        pytest.param(
            "different-parser-defaults",
            ValueError,
            "need different config files: .*spectrum.json for .*a.txt; "
            ".*image.json for .*b.txt",
            id="different-parser-defaults",
        ),
        pytest.param(
            "missing-default",
            FileNotFoundError,
            "missing.json of SpectrumParser does not exist",
            id="missing-default",
        ),
    ],
)
def test_config_file_that_cannot_be_chosen_raises(tmp_path, case, error, message):
    """
    If the reader cannot choose a config file, it stops with an error that
    names the files. This happens when:

    - the user gives two config files;
    - two main files need different default configs, and the user gives none;
    - the default config does not exist.
    """
    for name in ("user.json", "other.json", "spectrum.json", "image.json"):
        (tmp_path / name).write_text("{}")
    spectrum_config = "missing.json" if case == "missing-default" else "spectrum.json"
    reader = config_reader(
        SpectrumParser,
        ImageParser,
        parser_configs={
            SpectrumParser: tmp_path / spectrum_config,
            ImageParser: tmp_path / "image.json",
        },
    )
    files = [("a.txt", ["SPECTRUM", "entry_1"])]
    if case == "different-parser-defaults":
        files.append(("b.txt", ["IMAGE", "entry_2"]))
    paths = make_files(tmp_path, files)
    options = {}
    if case == "two-user-configs":
        options["config_file"] = str(tmp_path / "user.json")
        paths += (str(tmp_path / "other.json"),)

    with pytest.raises(error, match=message):
        reader.read(template=Template(), file_paths=paths, **options)


@pytest.mark.parametrize(
    "parser_configs, parser, expected",
    [
        pytest.param(
            {SpectrumParser: "spectrum.json"},
            SpectrumParser,
            "spectrum.json",
            id="parser-in-mapping",
        ),
        pytest.param(
            {HeaderParser: "header.json"},
            SpectrumParser,
            "header.json",
            id="subclass-uses-config-of-parent",
        ),
        pytest.param(
            {HeaderParser: "header.json", SpectrumParser: "spectrum.json"},
            SpectrumParser,
            "spectrum.json",
            id="own-config-before-config-of-parent",
        ),
        pytest.param(
            {SpectrumParser: "spectrum.json"},
            ImageParser,
            None,
            id="parser-not-in-mapping",
        ),
    ],
)
def test_config_for_parser_looks_up_the_parser(parser_configs, parser, expected):
    """
    The reader finds the config of a parser in ``parser_configs``.

    Example: with ``{HeaderParser: "header.json"}``, a ``SpectrumParser``
    uses ``header.json``, because ``SpectrumParser`` is a ``HeaderParser``.
    """
    reader = config_reader(SpectrumParser, ImageParser, parser_configs=parser_configs)

    assert reader.config_for_parser(parser()) == expected


def test_config_for_parser_can_be_overridden(tmp_path):
    """
    A reader can override ``config_for_parser`` to choose the config itself.

    Example: the same parser reads STM and AFM files, and only the ELN file
    says which one it is. Here, the reader knows the technique and picks
    ``afm.json``.
    """
    (tmp_path / "afm.json").write_text("{}")

    class TechniqueReader(MultiFormatReader):
        supported_nxdls = ["NXtest"]
        file_parsers = [SpectrumParser]
        technique = "afm"

        def config_for_parser(self, parser):
            return tmp_path / f"{self.technique}.json"

    reader = TechniqueReader()
    paths = make_files(tmp_path, [("a.txt", ["SPECTRUM", "entry_1"])])
    reader.read(template=Template(), file_paths=paths)

    assert os.path.basename(str(reader.config_file)) == "afm.json"


@pytest.mark.parametrize(
    "parser_configs, message",
    [
        pytest.param(
            {ImageParser: "image.json"},
            "ImageParser is in parser_configs of BadReader, but not in its "
            "file_parsers",
            id="parser-not-in-file-parsers",
        ),
        pytest.param(
            {ResultsParser: "results.json"},
            "ResultsParser is a metadata parser",
            id="metadata-parser",
        ),
    ],
)
def test_parser_configs_must_fit_the_file_parsers(parser_configs, message):
    """
    A wrong ``parser_configs`` raises a TypeError when the reader is defined.

    - Each parser in it must be in ``file_parsers``, or be a parent class of
      one, e.g. ``HeaderParser`` for ``SpectrumParser``.
    - Metadata parsers cannot have a config, because the config of the main
      files maps the metadata too.
    """
    with pytest.raises(TypeError, match=message):
        type(
            "BadReader",
            (MultiFormatReader,),
            {
                "file_parsers": [SpectrumParser, ResultsParser],
                "parser_configs": parser_configs,
            },
        )
