# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Tests for MultiFormatReader pipeline contract."""

import json
import logging
import os
import tempfile
from typing import Any

import pytest
import yaml

from pynxtools.dataconverter.readers.multi.reader import (
    MultiFormatReader,
    ParseJsonCallbacks,
    fill_from_config,
    resolve_special_keys,
)
from pynxtools.dataconverter.template import Template

# ---------------------------------------------------------------------------
# Minimal concrete subclasses used only in tests
# ---------------------------------------------------------------------------


class _OrderTracker:
    """Records the order in which pipeline hooks are called."""

    events: list[str]

    def __init__(self):
        self.events = []


class _TrackedReader(MultiFormatReader):
    """
    Minimal MultiFormatReader subclass that records pipeline hook calls
    so tests can verify execution order and data flow.
    """

    supported_nxdls = ["NXtest"]

    def __init__(self, tracker: _OrderTracker, **kwargs):
        super().__init__(**kwargs)
        self._tracker = tracker
        self.extensions = {
            ".txt": self._handle_txt,
        }

    def _handle_txt(self, file_path: str) -> dict[str, Any]:
        self._tracker.events.append(f"file:{os.path.basename(file_path)}")
        return {"/ENTRY[entry]/from_file": "yes"}

    def handle_objects(self, objects: tuple[Any]) -> dict[str, Any]:
        self._tracker.events.append("objects")
        return {"/ENTRY[entry]/from_objects": objects[0]}

    def setup_template(self) -> dict[str, Any]:
        self._tracker.events.append("setup_template")
        return {"/ENTRY[entry]/from_setup": "static"}

    def post_process(self) -> dict[str, Any] | None:
        self._tracker.events.append("post_process")
        self.config_dict["/ENTRY[entry]/from_post_in_config"] = "post_in_conf"
        return {"/ENTRY[entry]/from_post": "post"}

    def get_attr(self, key: str, path: str) -> Any:
        if path == "my_attr":
            return "attr_value"
        return None

    def get_data(self, key: str, path: str) -> Any:
        if path == "my_data":
            return 42
        return None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_tmp_file(suffix: str, content: str = "") -> str:
    """Create a temporary file and return its path."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w") as fh:
        fh.write(content)
    return path


# ---------------------------------------------------------------------------
# Pipeline order tests
# ---------------------------------------------------------------------------


def test_objects_processed_before_files():
    """handle_objects must be called before any file handler."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    tmp = _make_tmp_file(".txt", "hello")
    try:
        reader.read(template=Template(), file_paths=(tmp,), objects=("obj_data",))
    finally:
        os.unlink(tmp)

    obj_idx = tracker.events.index("objects")
    file_idx = next(i for i, e in enumerate(tracker.events) if e.startswith("file:"))
    assert obj_idx < file_idx, f"Expected objects before files, got: {tracker.events}"


def test_setup_template_after_files():
    """setup_template must be called after all file handlers."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    tmp = _make_tmp_file(".txt", "hello")
    try:
        reader.read(template=Template(), file_paths=(tmp,))
    finally:
        os.unlink(tmp)

    file_idx = next(i for i, e in enumerate(tracker.events) if e.startswith("file:"))
    setup_idx = tracker.events.index("setup_template")
    assert file_idx < setup_idx, (
        f"Expected file before setup_template, got: {tracker.events}"
    )


def test_post_process_after_setup_template():
    """post_process must be called after setup_template."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    reader.read(template=Template(), file_paths=())
    setup_idx = tracker.events.index("setup_template")
    post_idx = tracker.events.index("post_process")
    assert setup_idx < post_idx, (
        f"Expected setup_template before post_process, got: {tracker.events}"
    )


# ---------------------------------------------------------------------------
# Return value aggregation
# ---------------------------------------------------------------------------


def test_objects_result_in_output():
    """Entries returned from handle_objects appear in read() result."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    result = reader.read(template=Template(), file_paths=(), objects=("my_object",))
    assert result["/ENTRY[entry]/from_objects"] == "my_object"


def test_file_handler_result_in_output():
    """Entries returned from file handlers appear in read() result."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    tmp = _make_tmp_file(".txt", "x")
    try:
        result = reader.read(template=Template(), file_paths=(tmp,))
    finally:
        os.unlink(tmp)
    assert result["/ENTRY[entry]/from_file"] == "yes"


def test_setup_template_result_in_output():
    """Entries returned from setup_template appear in read() result."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    result = reader.read(template=Template(), file_paths=())
    assert result["/ENTRY[entry]/from_setup"] == "static"


def test_post_process_result_in_output():
    """Entries returned from post_process appear in read() result."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    result = reader.read(template=Template(), file_paths=())
    assert result["/ENTRY[entry]/from_post_in_config"] == "post_in_conf"
    assert result["/ENTRY[entry]/from_post"] == "post"


def test_post_process_can_inject_config_entries():
    """post_process can add entries to self.config_dict for fill_from_config."""

    class _InjectingReader(MultiFormatReader):
        supported_nxdls = ["NXtest"]

        def __init__(self):
            super().__init__()
            self.extensions = {}

        def post_process(self) -> dict[str, Any] | None:
            self.config_dict["/ENTRY[entry]/injected"] = "from_config"
            return None

        def get_attr(self, key: str, path: str) -> Any:
            return None

    reader = _InjectingReader()
    result = reader.read(template=Template(), file_paths=())
    assert result["/ENTRY[entry]/injected"] == "from_config"


# ---------------------------------------------------------------------------
# Extension dispatch
# ---------------------------------------------------------------------------


def test_unknown_extension_logs_warning(caplog):
    """Files with unregistered extensions produce a logger warning."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    tmp = _make_tmp_file(".xyz", "data")
    try:
        with caplog.at_level(logging.WARNING, logger="pynxtools"):
            reader.read(template=Template(), file_paths=(tmp,))
    finally:
        os.unlink(tmp)
    assert any("unsupported extension" in msg.lower() for msg in caplog.messages)


def test_only_registered_extension_dispatched():
    """Only files whose extension is in self.extensions are handled."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    tmp_txt = _make_tmp_file(".txt", "data")
    tmp_xyz = _make_tmp_file(".xyz", "ignored")
    try:
        reader.read(template=Template(), file_paths=(tmp_txt, tmp_xyz))
    finally:
        os.unlink(tmp_txt)
        os.unlink(tmp_xyz)

    file_events = [e for e in tracker.events if e.startswith("file:")]
    assert len(file_events) == 1
    assert os.path.basename(tmp_txt) in file_events[0]


def test_nonexistent_file_logs_warning(caplog):
    """Files that do not exist on disk produce a logger warning."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    with caplog.at_level(logging.WARNING, logger="pynxtools"):
        reader.read(template=Template(), file_paths=("/nonexistent/path/file.txt",))
    assert any("does not exist" in msg.lower() for msg in caplog.messages)


# ---------------------------------------------------------------------------
# setup_template contract: static dict, no template or reader-data access
# ---------------------------------------------------------------------------


def test_setup_template_returns_empty_dict_by_default():
    """The base setup_template must return an empty dict with no side effects."""
    reader = MultiFormatReader()
    result = reader.setup_template()
    assert result == {}
    assert isinstance(result, dict)


# ---------------------------------------------------------------------------
# ELN data handling
# ---------------------------------------------------------------------------


def test_get_eln_data_returns_none_when_no_eln_data():
    """get_eln_data returns None when self.eln_data is empty."""
    reader = _TrackedReader(_OrderTracker())
    assert reader.get_eln_data("/ENTRY[entry]/title", "title") is None


def test_handle_eln_file_populates_eln_data(tmp_path):
    """handle_eln_file stores parsed ELN data in self.eln_data."""
    eln_file = tmp_path / "eln.yaml"
    eln_file.write_text(yaml.dump({"title": "My Sample"}))

    reader = _TrackedReader(_OrderTracker())
    reader.handle_eln_file(str(eln_file))
    assert reader.eln_data  # must be non-empty after parsing


def test_handle_eln_file_via_extension(tmp_path):
    """When handle_eln_file is registered for .yaml, ELN data is auto-loaded."""

    class _ElnReader(MultiFormatReader):
        supported_nxdls = ["*"]

        def __init__(self):
            super().__init__()
            self.extensions = {".yaml": self.handle_eln_file}

    eln_file = tmp_path / "eln.yaml"
    eln_file.write_text(yaml.dump({"title": "My Title"}))

    reader = _ElnReader()
    reader.read(template=Template(), file_paths=(str(eln_file),))
    assert reader.eln_data


# ---------------------------------------------------------------------------
# set_config_file built-in
# ---------------------------------------------------------------------------


def test_set_config_file_stores_path(tmp_path):
    """set_config_file stores the given path in self.config_file."""
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({}))

    reader = _TrackedReader(_OrderTracker())
    reader.set_config_file(str(cfg))
    assert reader.config_file == str(cfg)


# ---------------------------------------------------------------------------
# Extension dict isolation
# ---------------------------------------------------------------------------


def test_extensions_are_instance_isolated():
    """Two reader instances must have independent extension dicts."""
    reader_a = _TrackedReader(_OrderTracker())
    reader_b = _TrackedReader(_OrderTracker())

    reader_a.extensions[".extra"] = lambda p: {}

    assert ".extra" not in reader_b.extensions


@pytest.mark.parametrize(
    "literal, expected",
    [
        ("November sample", "November sample"),
        ("Offset corrected", "Offset corrected"),
        ("Notes", "Notes"),
        ("Yesterday", "Yesterday"),
        ("eV", "eV"),
        ("True", True),
        ("false", False),
        ("TRUE", True),
        ("Yes", True),
        ("no", False),
        ("On", True),
        ("off", False),
        ("  true ", True),
        ("yes!", "yes!"),
        ("No.", "No."),
        ("N/A", "N/A"),
        ("ON/OFF", "ON/OFF"),
        ("tru e", "tru e"),
        ("nö", "nö"),
        ("ＴＲＵＥ", "ＴＲＵＥ"),  # full-width letters, cspell:disable-line
        ("🦕", "🦕"),
        ("me@lab.de", "me@lab.de"),
    ],
)
def test_literal_fallback_is_kept(literal, expected):
    """A literal fallback in a config list is written as is, or as a bool if it is one."""
    callbacks = ParseJsonCallbacks(eln_callback=lambda key, path: None)
    new_entry_dict: dict[str, Any] = {}

    resolve_special_keys(
        new_entry_dict,
        "/ENTRY[entry]/value",
        f'["@eln", "{literal}"]',
        [],
        callbacks,
    )

    assert new_entry_dict == {"/ENTRY[entry]/value": expected}


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("me@lab.de", id="email"),
        pytest.param("Contact: me@lab.de", id="email-inside-a-text"),
        pytest.param("Fe@C particles", id="at-sign-in-a-sample-name"),
    ],
)
def test_text_with_at_sign_is_kept(text):
    """A text with an "@" inside is written as it is, not read as a lookup."""
    callbacks = ParseJsonCallbacks(attrs_callback=lambda key, path: "from the file")
    new_entry_dict: dict[str, Any] = {}

    resolve_special_keys(new_entry_dict, "/ENTRY[entry]/value", text, [], callbacks)

    assert new_entry_dict == {"/ENTRY[entry]/value": text}


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("@attrs:path", id="lookup"),
        pytest.param("!@attrs:path", id="required-lookup"),
        pytest.param(" @attrs:path", id="space-before-the-lookup"),
        pytest.param(" !@attrs:path", id="space-before-a-required-lookup"),
        pytest.param("['@attrs:path', 'me@lab.de']", id="lookup-before-a-text"),
    ],
)
def test_value_that_starts_with_at_sign_is_a_lookup(value):
    """A value that starts with "@" (or "!@") is still read as a lookup."""
    callbacks = ParseJsonCallbacks(attrs_callback=lambda key, path: "from the file")
    new_entry_dict: dict[str, Any] = {}

    resolve_special_keys(new_entry_dict, "/ENTRY[entry]/value", value, [], callbacks)

    assert new_entry_dict == {"/ENTRY[entry]/value": "from the file"}


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("!@attrs:path", id="required-lookup"),
        pytest.param(" !@attrs:path", id="space-before-a-required-lookup"),
    ],
)
def test_required_lookup_without_value_removes_its_group(value):
    """If a required value ("!") is not found, its group is removed."""
    callbacks = ParseJsonCallbacks(attrs_callback=lambda key, path: None)
    new_entry_dict: dict[str, Any] = {}
    groups_to_remove: list[str] = []

    resolve_special_keys(
        new_entry_dict, "/ENTRY[entry]/sample/name", value, groups_to_remove, callbacks
    )

    assert groups_to_remove == ["/ENTRY[entry]/sample"]


@pytest.mark.parametrize(
    "file_names, processing_order, expected",
    [
        pytest.param(
            ["data.DAT", "eln.YAML"],
            [".yaml", ".dat"],
            ["eln.YAML", "data.DAT"],
            id="upper-case-files",
        ),
        pytest.param(
            ["data.dat", "eln.yaml"],
            [".YAML", ".DAT"],
            ["eln.yaml", "data.dat"],
            id="upper-case-order",
        ),
        pytest.param(
            ["eln.yaml", "data.dat"],
            None,
            ["data.dat", "eln.yaml"],
            id="no-order-sorted-by-extension",
        ),
        pytest.param(
            ["eln.yaml", "data.dat"],
            [],
            ["data.dat", "eln.yaml"],
            id="empty-order-sorted-by-extension",
        ),
        pytest.param(
            ["notes.txt", "data.dat", "eln.yaml"],
            [".yaml", ".dat"],
            ["eln.yaml", "data.dat", "notes.txt"],
            id="unlisted-files-last",
        ),
        pytest.param(
            ["b.DAT", "a.dat", "eln.yaml"],
            [".yaml", ".dat"],
            ["eln.yaml", "b.DAT", "a.dat"],
            id="same-extension-different-case",
        ),
    ],
)
def test_processing_order_ignores_extension_case(
    tmp_path, file_names, processing_order, expected
):
    """processing_order is followed no matter if the extensions are upper or lower case."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    reader.extensions = {
        ".yaml": reader._handle_txt,
        ".dat": reader._handle_txt,
        ".txt": reader._handle_txt,
    }
    reader.processing_order = processing_order

    file_paths = []
    for name in file_names:
        (tmp_path / name).write_text("")
        file_paths.append(str(tmp_path / name))

    reader.read(template=Template(), file_paths=tuple(file_paths))

    file_events = [e for e in tracker.events if e.startswith("file:")]
    assert file_events == [f"file:{name}" for name in expected]


def test_upper_case_extension_keys_are_dispatched(tmp_path):
    """A handler registered as ".DAT" is used for data.dat and data.DAT."""
    tracker = _OrderTracker()
    reader = _TrackedReader(tracker)
    reader.extensions = {".DAT": reader._handle_txt}

    file_paths = []
    for name in ["data.dat", "other.DAT"]:
        (tmp_path / name).write_text("")
        file_paths.append(str(tmp_path / name))

    reader.read(template=Template(), file_paths=tuple(file_paths))

    file_events = [e for e in tracker.events if e.startswith("file:")]
    assert file_events == ["file:data.dat", "file:other.DAT"]


def test_removing_optional_group_keeps_groups_with_same_prefix():
    """If a required child is missing, only that group is removed,
    not other groups whose names start the same way."""
    config = {
        "/ENTRY/sample/name": "!@eln:sample/name",
        "/ENTRY/sample/temperature": "@eln:sample/temperature",
        "/ENTRY/sample_stage/name": "@eln:stage/name",
        "/ENTRY/sample_stage/position": 3,
    }
    eln_data = {"sample": {"temperature": 300}, "stage": {"name": "goniometer"}}

    def eln_callback(key, path):
        value = eln_data
        for part in path.split("/"):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    result = fill_from_config(
        config, ["entry"], ParseJsonCallbacks(eln_callback=eln_callback)
    )

    assert "/ENTRY[entry]/sample/temperature" not in result
    assert result["/ENTRY[entry]/sample_stage/name"] == "goniometer"
    assert result["/ENTRY[entry]/sample_stage/position"] == 3
