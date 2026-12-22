# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""MultiFormatReader: base class for file-format-dispatching NeXus readers."""

import ast
import datetime
import logging
import os
import re
import sys
import warnings
from collections.abc import Callable
from importlib.resources import as_file
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, ClassVar, Union

import yaml

from pynxtools.dataconverter.formula import (
    FORMULA_REFERENCE,
    MAX_CHAIN,
    FormulaError,
    add_unit,
    can_have_unit,
    evaluate_formula,
)
from pynxtools.dataconverter.helpers import get_pynxtools_version
from pynxtools.dataconverter.readers.base.reader import BaseReader
from pynxtools.dataconverter.readers.parsers.file_parser import FileParser, did_you_mean
from pynxtools.dataconverter.readers.parsers.parsed_data import ParsedData
from pynxtools.dataconverter.readers.parsers.probe import (
    FileProbe,
    longest_matching_suffix,
)
from pynxtools.dataconverter.readers.parsers.registry import (
    ParserRegistry,
    UnsupportedFileError,
)
from pynxtools.dataconverter.readers.utils import (
    FlattenSettings,
    flatten_and_replace,
    is_boolean,
    is_integer,
    is_number,
    parse_flatten_json,
    to_bool,
)
from pynxtools.dataconverter.template import Template

logger = logging.getLogger("pynxtools")


def fill_wildcard_data_indices(config_file_dict, key, value, dims):
    """
    Replaces the wildcard data indices (*) with the respective dimension entries.
    """

    def get_vals_on_same_level(key):
        key = key.rsplit("/", 1)[0]
        for k, v in config_file_dict.items():
            if k.startswith(key):
                yield v

    dim_dict = {}
    for dim in dims:
        new_key = key.replace("*", dim)
        if isinstance(value, str) and "@formula:" in value:
            # In a formula, "*" also means "times". So only replace it
            # inside ${...}: "${@data:*.values} * 2" becomes
            # "${@data:energy.values} * 2".
            new_val = FORMULA_REFERENCE.sub(
                lambda match: match[0].replace("*", dim),
                value,
            )
        elif isinstance(value, str):
            new_val = value.replace("*", dim)
        elif isinstance(value, list):
            new_val = [val.replace("*", dim) for val in value]
        else:
            new_val = value

        if new_key not in config_file_dict and new_val not in get_vals_on_same_level(
            new_key
        ):
            dim_dict[new_key] = new_val

    return dim_dict


class ParseJsonCallbacks:
    """
    Callbacks for dealing with special keys in the json file.

    These callbacks are used to fill the template with (meta)data
    from different sources, defined in the special_key_map:
        "@attrs": instrument metadata from the experiment file
        "@link": used for linking (meta)data
        "@data": measurement data
        "@eln": ELN data not provided within the experiment file
        "@formula": a value calculated from other values

    Args:
        attrs_callback (Callable[[str], Any]):
            The callback to retrieve attributes under the specified key.
        data_callback (Callable[[str], Any]):
            The callback to retrieve the data under the specified key.
        link_callback (Callable[[str], Any]):
            The callback to retrieve links under the specified key.
        eln_callback (Callable[[str], Any]):
            The callback to retrieve eln values under the specified key.
        dims (list[str]):
            The dimension labels of the data. Defaults to None.
        entry_name (str):
            The current entry name to use.
    """

    special_key_map: dict[str, Callable[[str, str], Any]]
    entry_name: str
    dims: Callable[[str, str], list[str]]
    #: The values that are filled so far. Formulas can use them.
    filled: dict[str, Any]

    def __init__(
        self,
        attrs_callback: Callable[[str, str], Any] | None = None,
        data_callback: Callable[[str, str], Any] | None = None,
        link_callback: Callable[[str, str], Any] | None = None,
        eln_callback: Callable[[str, str], Any] | None = None,
        dims: Callable[[str, str], list[str]] | None = None,
        entry_name: str = "entry",
    ):
        self.special_key_map = {
            "@attrs": attrs_callback if attrs_callback is not None else self.identity,
            "@link": link_callback if link_callback is not None else self.link_callback,
            "@data": data_callback if data_callback is not None else self.identity,
            "@eln": eln_callback if eln_callback is not None else self.identity,
            "@formula": self.formula_callback,
        }

        self.dims = dims if dims is not None else lambda *_, **__: []
        self.entry_name = entry_name
        self.filled = {}
        # Calculates the formula of a key now, if it is not calculated yet.
        # fill_from_config sets it, so a formula can use any other formula.
        self.fill_formula: Callable[[str], None] = lambda key: None

    def link_callback(self, key: str, value: str) -> dict[str, Any]:
        """
        Modify links to dictionaries with the correct entry name.
        """
        return {"link": value.replace("/entry/", f"/{self.entry_name}/")}

    def formula_callback(self, key: str, value: str) -> Any:
        """
        Calculate the value of ``@formula:<formula>``.

        Each ``${...}`` in the formula is either a lookup, e.g.
        ``${@attrs:laser/power}``, or a NeXus path that is already filled,
        e.g. ``${/ENTRY/INSTRUMENT[instrument]/energy}``. If that path has a
        formula that is not calculated yet, it is calculated first.

        The formula can only be evaluated if all referenced values are
        available. If any value is missing, no result is returned.
        Unsupported expressions or errors during formula evaluation are
        reported as warnings, and no result is returned.
        """
        try:
            return evaluate_formula(
                value, lambda reference: self._resolve(key, reference)
            )
        except FormulaError as exc:
            logger.warning(f"The formula for {key} ({value}) gives no value. {exc}")
            return None

    def _resolve(self, key: str, reference: str) -> Any:
        """
        Return the value of one ``${...}`` in a formula, or None.

        Example: while ``entry_1`` is filled, ``${/ENTRY/title}`` gives the
        value of ``/ENTRY[entry_1]/title``.

        If the value has a unit in ``<path>/@units``, the value gets this
        unit, e.g. ``${@data:size}`` is 3 mm if ``@data:size/@units`` is mm.
        """
        if reference.startswith("@"):
            prefix, _, path = reference.partition(":")
            if prefix not in ("@attrs", "@data", "@eln"):
                raise FormulaError(
                    f"{prefix} cannot be used in a formula. "
                    "Use @attrs, @data, @eln or a NeXus path."
                )
            value = self.apply_special_key(prefix, key, path)
            unit_path = f"{prefix}:{path}/@units"
        else:
            name = f"/ENTRY[{self.entry_name}]/"
            path = reference.replace("/ENTRY/", name, 1)
            path = path.replace("/ENTRY[entry]/", name, 1)
            value = self.filled.get(path)
            if value is None:
                # The value may come from a formula that is not calculated
                # yet, e.g. one further down in the config file.
                self.fill_formula(path)
                value = self.filled.get(path)
            unit_path = f"{path}/@units"
        # Numbers in files are often text, e.g. "3.5". Use them as numbers.
        if isinstance(value, str) and not is_boolean(value):
            if is_integer(value):
                try:
                    value = int(value)
                except ValueError as exc:
                    # Python reads whole numbers with at most 4300 digits.
                    raise FormulaError(
                        f"The number in {reference} has too many digits."
                    ) from exc
            elif is_number(value):
                value = float(value)
        if not can_have_unit(value):
            return value
        unit = self._resolve_unit(key, unit_path)
        try:
            return add_unit(value, unit)
        except FormulaError as exc:
            # Formulas worked without such units before, so they still do.
            logger.warning(f"{key}: {exc} {reference} is used without a unit.")
            return value

    def _resolve_unit(self, key: str, unit_path: str) -> Any:
        """
        Return the unit of a value in a formula, or None.

        ``unit_path`` is a lookup, e.g. ``@data:size/@units``, or a NeXus
        path that is already filled, e.g. ``/ENTRY[entry]/size/@units``.
        """
        if not unit_path.startswith("@"):
            return self.filled.get(unit_path)
        prefix, _, path = unit_path.partition(":")
        try:
            return self.apply_special_key(prefix, key, path)
        # A reader's own lookup may fail for a key that is not there.
        except Exception:
            return None

    def identity(self, _: str, value: str) -> str:
        """
        Returns the input value unchanged.

        This method serves as an identity function in case no callback is set.
        """
        return value

    def apply_special_key(self, precursor, key, value):
        """
        Apply the special key to the value.
        """
        return self.special_key_map.get(precursor, self.identity)(key, value)


def split_config_value(value: str) -> list[tuple[str, str]]:
    """
    Split a config value into its prefixes and paths.

    Examples: "@attrs:power" gives [("@attrs", "power")]. A list of
    choices, e.g. "['@eln:power', '@attrs:power']", gives one pair for each
    choice. Only a value that starts with "@" (or "!@") is a lookup; spaces
    before the "@" are allowed. Any other value gives [("", value)], also
    if it has an "@" inside, e.g. the email "me@lab.de".
    """

    def split_one(value: str) -> tuple[str, str]:
        found = re.fullmatch(r"\s*!?\s*(@\w+)(?::(.*))?", value, flags=re.DOTALL)
        if found is None:
            return ("", value)
        return (found.group(1), found.group(2) or "")

    try:
        # A list of choices, e.g. "['@eln:power', '@attrs:power']".
        choices = ast.literal_eval(value.lstrip().lstrip("!"))
    except (SyntaxError, ValueError):
        return [split_one(value)]
    if not isinstance(choices, list):
        return [split_one(value)]
    return [split_one(choice) for choice in choices]


def resolve_special_keys(
    new_entry_dict: dict[str, Any],
    key: str,
    value: Any,
    optional_groups_to_remove: list[str],
    callbacks: ParseJsonCallbacks,
    suppress_warning: bool = False,
    missing_keys: list[str] | None = None,
) -> None:
    """
    Resolves the special keys (denoted by "@") through the callbacks.

    Also takes care of the "!" notation, i.e., removes optional groups
    if a required sub-element cannot be filled.

    A key that finds no value is added to ``missing_keys``, if it is given.
    Its message is only logged if ``suppress_warning`` is False.
    """

    def try_convert(value: str) -> str | float | int | bool:
        """
        Try to convert the value to float, int or bool.
        If not convertible returns the str itself.
        """

        if is_integer(value):
            return int(value)
        if is_number(value):
            return float(value)
        if is_boolean(value):
            return to_bool(value)

        return value

    # Handle non-keyword values
    if not isinstance(value, str) or "@" not in str(value):
        new_entry_dict[key] = value
        return

    # One (prefix, path) pair for each lookup, e.g. [("@attrs", "power")].
    lookups = split_config_value(value)

    for prefix, path in lookups:
        if not prefix.startswith("@"):
            new_entry_dict[key] = try_convert(path)
            break
        new_entry_dict[key] = callbacks.apply_special_key(prefix, key, path)

        # We found a match. Stop resolving other prefixes.
        if new_entry_dict[key] is not None:
            break

    if value.lstrip().startswith("!") and new_entry_dict[key] is None:
        group_to_delete = key.rsplit("/", 1)[0]
        logger.info(
            f"Main element {key} not provided. "
            f"Removing the parent group {group_to_delete}."
        )
        optional_groups_to_remove.append(group_to_delete)
        return

    if lookups and new_entry_dict[key] is None:
        del new_entry_dict[key]
        if missing_keys is not None:
            missing_keys.append(key)
        if not suppress_warning:
            logger.info(
                f"Could not find value for key {key} with value {value}.\n"
                f"Tried lookups: {lookups}."
            )

    # after filling, resolve links again:
    if isinstance(new_entry_dict.get(key), str) and new_entry_dict[key].startswith(
        "@link:"
    ):
        new_entry_dict[key] = {"link": new_entry_dict[key][6:]}


def filled_entry_names(template: Template, entry_names: list[str]) -> list[str]:
    """
    Find the entries that contain at least one value, in one pass over the template.

    Example: if the template has ``/ENTRY[entry_1]/title = "A title"`` and
    only None values for ``entry_2``, this returns ``["entry_1"]`` for
    ``["entry_1", "entry_2"]``.
    """
    # The entries that have no value yet.
    remaining = set(entry_names)
    if not remaining:
        return []
    prefix = "/ENTRY["
    # Look in each part of the template directly, so that the search
    # can stop as soon as every entry has a value.
    for part in ("optional", "recommended", "required", "undocumented"):
        for key, value in template.get_optionality(part).items():
            if value is None or not key.startswith(prefix):
                continue
            # Example: "/ENTRY[entry_1]/title" belongs to the entry "entry_1".
            name = key[len(prefix) : key.find("]", len(prefix))]
            remaining.discard(name)
            if not remaining:
                return list(entry_names)
    return [name for name in entry_names if name not in remaining]


def for_each_entry(values: dict[str, Any], entry_names: list[str]) -> dict[str, Any]:
    """
    Write each key that starts with ``/ENTRY/`` once for every entry.

    Example: for the entries ``scan_1`` and ``scan_2``, the key
    ``/ENTRY/title`` becomes ``/ENTRY[scan_1]/title`` and
    ``/ENTRY[scan_2]/title``. A key with an entry name, e.g.
    ``/ENTRY[scan_1]/title``, stays as it is.
    """
    result: dict[str, Any] = {}
    for key, value in values.items():
        if not key.startswith("/ENTRY/"):
            result[key] = value
            continue
        for name in entry_names:
            result[key.replace("/ENTRY/", f"/ENTRY[{name}]/", 1)] = value
    return result


def fill_from_config(
    config_dict: dict[str, Any],
    entry_names: list[str],
    callbacks: ParseJsonCallbacks | None = None,
    suppress_warning: bool = False,
    missing_keys: list[str] | None = None,
) -> dict:
    """
    Parses a config dictionary and returns the data as a dictionary.

    Each config key that finds no value is added to ``missing_keys``, if it
    is given, e.g. ``/ENTRY[entry_1]/title``.
    """

    def has_missing_main(key: str) -> bool:
        """
        Checks if a key starts with a name of a group that has
        to be removed because a required child is missing.
        """
        for optional_group in optional_groups_to_remove:
            if key == optional_group or key.startswith(f"{optional_group}/"):
                return True
        return False

    def dict_sort_key(keyval: tuple[str, Any]) -> int:
        """
        The function to sort the dict by.

        Evaluates values prefixed with ``!`` first, followed by regular values
        and then formulas. This makes referenced values available before
        formula evaluation. Python's ``sorted`` preserves the relative order
        within each group.
        """
        value = keyval[1]
        if not isinstance(value, str):
            return 1
        if "@formula:" in value:
            return 2
        return 0 if value.startswith("!") else 1

    if callbacks is None:
        # Use default callbacks if none are explicitly provided
        callbacks = ParseJsonCallbacks()

    optional_groups_to_remove: list[str] = []
    new_entry_dict: dict[str, Any] = {}
    # Formulas can use the values that are filled so far.
    callbacks.filled = new_entry_dict

    # The formulas of the current entry that are not calculated yet, e.g.
    # {"/ENTRY[entry_1]/energy": "@formula:${@attrs:energy} * 1000"}.
    pending_formulas: dict[str, str] = {}
    # The formulas that are being calculated right now.
    formulas_in_progress: set[str] = set()

    def fill_formula(key: str) -> None:
        """
        Calculate the formula for ``key`` now, if it is not calculated yet.

        A formula that needs another formula calls this, so the order of the
        formulas in the config file does not matter. Raises FormulaError if
        formulas need each other in a loop, e.g. "a" needs "b" and "b" needs
        "a", because they would never finish. Also raises FormulaError if more
        than MAX_CHAIN formulas wait for each other.
        """
        if key in formulas_in_progress:
            raise FormulaError(
                f"The formulas for {key} and the formulas it uses "
                "need each other in a loop."
            )
        if len(formulas_in_progress) >= MAX_CHAIN:
            raise FormulaError(
                f"More than {MAX_CHAIN} formulas wait for each other in a chain."
            )
        if key not in pending_formulas:
            return
        value = pending_formulas.pop(key)
        formulas_in_progress.add(key)
        try:
            resolve_special_keys(
                new_entry_dict,
                key,
                value,
                optional_groups_to_remove,
                callbacks,
                suppress_warning,
                missing_keys,
            )
        finally:
            formulas_in_progress.discard(key)

    callbacks.fill_formula = fill_formula
    # Process '!...' keys first. The order is the same for every entry,
    # so sort only once.
    sorted_keys = dict(sorted(config_dict.items(), key=dict_sort_key))
    for entry_name in entry_names:
        callbacks.entry_name = entry_name
        # Keys with "*" are left out: they stand for several keys.
        pending_formulas.clear()
        pending_formulas.update(
            {
                key.replace("/ENTRY/", f"/ENTRY[{entry_name}]/"): value
                for key, value in sorted_keys.items()
                if "*" not in key and isinstance(value, str) and "@formula:" in value
            }
        )
        for key in sorted_keys:
            value = config_dict[key]
            key = key.replace("/ENTRY/", f"/ENTRY[{entry_name}]/")

            if has_missing_main(key):
                continue

            if "*" in key:
                dims = callbacks.dims(key, value)
                dim_data = fill_wildcard_data_indices(config_dict, key, value, dims)

                for k, v in dim_data.copy().items():
                    resolve_special_keys(
                        dim_data,
                        k,
                        v,
                        optional_groups_to_remove,
                        callbacks,
                        suppress_warning,
                        missing_keys,
                    )
                new_entry_dict.update(dim_data)
                continue

            if key in pending_formulas:
                fill_formula(key)
                continue

            resolve_special_keys(
                new_entry_dict,
                key,
                value,
                optional_groups_to_remove,
                callbacks,
                suppress_warning,
                missing_keys,
            )

    # A formula with "!" in front, e.g. "!@formula:${@attrs:power} / 2",
    # removes its group if it gives no value. Formulas are calculated last,
    # so other keys of that group may already be filled. Remove them here.
    for key in [key for key in new_entry_dict if has_missing_main(key)]:
        del new_entry_dict[key]
    return new_entry_dict


def _instance_names(key: str) -> tuple[str | None, tuple[str, ...]]:
    """
    Get the entry name and the instance names from a template key.

    If a part of the key has a name in brackets, only that name is kept,
    e.g. "INSTRUMENT[instrument]" gives "instrument". Other parts stay as
    they are, e.g. "wavelength". A key that starts with "/ENTRY/" is for
    all entries, so its entry name is None.

    Example:
        "/ENTRY[entry_1]/INSTRUMENT[instrument]/BEAM[beam_incident]/incident_wavelength"
        gives ("entry_1", ("instrument", "beam_incident", "incident_wavelength")).
    """
    first, *rest = key.strip("/").split("/")
    entry = re.fullmatch(r"ENTRY\[([^\]]+)\]", first)
    names = []
    for part in rest:
        in_brackets = re.fullmatch(r"[^\[]*\[([^\]]+)\]", part)
        names.append(in_brackets.group(1) if in_brackets else part)
    return (entry.group(1) if entry else None), tuple(names)


class MultiFormatReader(BaseReader):
    """
    Base class for readers that dispatch input files by extension and populate
    a NeXus template from the read data, optionally guided by a JSON config file.

    Pipeline executed by ``read()`` in order:

    1. **objects** — ``handle_objects(objects)`` is called first so in-memory
       data is available to all subsequent steps.
    2. **files** — all input files are sorted by ``processing_order`` (if
       set). Each file goes to the handler in ``self.extensions`` for its
       longest matching suffix. A file without a handler is read by one of
       the ``file_parsers`` (see ``parse_file``).
    3. **static data** — ``setup_template()`` returns a dict/Template of entries
       that do not originate from input files (reader metadata, hard-coded values).
    4. **config file** — if ``self.config_file`` is set, it is parsed into
       ``self.config_dict``.
    5. **post-processing** — ``post_process()`` may modify ``self.config_dict``
       or other instance attributes (like ``self.eln_data`` or ``self.data``) or
       may returns a dict/Template of entries to update the template.
    6. **config fill** — ``fill_from_config()`` resolves ``@attrs``/``@data``/
       ``@eln``/``@link`` tokens in ``self.config_dict`` via callbacks and
       updates the template.

    Subclasses must set ``supported_nxdls`` and define ``self.extensions`` in
    ``__init__``.  All other hook methods are optional.

    ``self.extensions`` and ``file_parsers`` work side by side while the
    plugins move to file parsers. ``self.extensions`` keeps the handlers for
    ELN files, config files and older readers. ``file_parsers`` read the data
    files. Later, ``self.extensions`` is only needed for ELN and config files.

    Built-in handlers (register in ``self.extensions`` to activate):

    * ``handle_eln_file`` — parses ELN YAML files into ``self.eln_data``;
      respects ``CONVERT_DICT``, ``REPLACE_NESTED`` and ``ELN_IGNORE_KEYS``.
    * ``set_config_file`` — stores the path of a JSON config file.

    Built-in callbacks (override to customize):

    * ``get_attr(key, path)`` — retrieve instrument metadata.
    * ``get_data(key, path)`` — retrieve measurement data.
    * ``get_eln_data(key, path)`` — reads from ``self.eln_data`` populated by
      ``handle_eln_file``; override if a different ELN source is needed.
    * ``get_data_dims(key, path)`` — return axis names for wildcard expansion.
    """

    # Whitelist for the NXDLs that the reader supports and can process
    supported_nxdls: list[str] = []
    # File parsers for the files that have no handler in self.extensions.
    file_parsers: ClassVar[list[type[FileParser]]] = []
    # Type annotation only — each instance gets its own dict in __init__.
    extensions: dict[str, Callable[[Any], dict]]
    # The config file to use if the user gives none and no file parser has one.
    default_config: ClassVar[Traversable | None] = None
    # The default config for the files of each file parser, e.g.
    # {VamasParser: files("pynxtools_xps") / "config" / "config_vms.json"}.
    parser_configs: ClassVar[dict[type[FileParser], Traversable]] = {}
    # The name of the NXprocess group in each entry that says how the file
    # was made, e.g. /ENTRY[entry]/PROCESS[conversion]. None writes no group.
    provenance_group_name: ClassVar[str | None] = "conversion"
    kwargs: dict[str, Any] | None = None
    overwrite_keys: bool = True
    config_file: str | Path | Traversable | None = None

    # Override in subclasses to control how handle_eln_file maps keys.
    CONVERT_DICT: dict[str, str] = {}
    REPLACE_NESTED: dict[str, str] = {}
    # Keys in the ELN file that are not NeXus data, e.g. options for a file parser.
    ELN_IGNORE_KEYS: ClassVar[list[str]] = []

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """
        Check ``parser_configs`` when a reader class is defined.

        Raises:
            TypeError: If a parser in ``parser_configs``

                - is not in ``file_parsers``, and is not a parent class of
                  one of them;
                - is a metadata parser. Metadata files only add values to
                  the main files, and the config of the main files maps
                  them too.
        """
        super().__init_subclass__(**kwargs)
        for parser in cls.parser_configs:
            if not any(issubclass(listed, parser) for listed in cls.file_parsers):
                raise TypeError(
                    f"{parser.__name__} is in parser_configs of {cls.__name__}, "
                    "but not in its file_parsers."
                )
            if parser.role == "metadata":
                raise TypeError(
                    f"{parser.__name__} is a metadata parser, so it cannot have a "
                    "config in parser_configs. The config of the main files "
                    "maps the metadata too."
                )

    def __init__(self, config_file: str | None = None):
        self.callbacks = ParseJsonCallbacks(
            attrs_callback=self.get_attr,
            data_callback=self.get_data,
            eln_callback=self.get_eln_data,
            dims=self.get_data_dims,
        )
        self.config_file = config_file
        # The config files the user gave, with -c or as .json input files.
        self.user_config_files: list[str | Path] = []
        self.config_dict: dict[str, Any] = {}
        self.eln_data: dict[str, Any] = {}
        # The ELN files as they are, by file path, e.g. for file parser options.
        self.eln_raw: dict[str, dict[str, Any]] = {}
        # Which ELN file gave each key, to name the files in error messages.
        self.eln_files_by_key: dict[str, str] = {}
        self.parsed: dict[str, ParsedData] = {}
        # Options for the file parsers, e.g. {"remove_align": False}.
        self.parser_options: dict[str, Any] = {}
        # All entries by name, before entries with the same name are combined.
        self.entries_by_name: dict[str, list[ParsedData]] = {}
        # The input files, and the files that the file parsers read.
        self.input_files: list[str] = []
        self.parsed_files: list[tuple[FileParser, FileProbe]] = []
        # Instance-level dict — avoids shared mutable class attribute.
        # Subclasses override this in their own __init__.
        self.extensions: dict[str, Callable[[Any], dict]] = {}
        self.processing_order: list[str] | None = None

    # Extensions are compared in lower case. These are properties and not set in
    # __init__, because subclasses fill extensions and processing_order after
    # super().__init__() and may still add entries afterwards.

    @property
    def lower_case_extensions(self) -> dict[str, Callable[[Any], dict]]:
        """``self.extensions`` with lower-case keys."""
        return {ext.lower(): handler for ext, handler in self.extensions.items()}

    @property
    def lower_case_processing_order(self) -> list[str]:
        """``self.processing_order`` in lower case (empty list if not set)."""
        return [ext.lower() for ext in self.processing_order or []]

    # ------------------------------------------------------------------
    # Built-in file handlers — register in self.extensions to activate.
    # ------------------------------------------------------------------

    def handle_eln_file(self, file_path: str) -> dict[str, Any]:
        """
        Read an ELN file into ``self.eln_data``.

        The values apply to every entry: a key ``title`` in the file
        becomes ``/ENTRY/title``. A section ``ENTRY[my_entry]:`` in the file
        gives values for that one entry only, e.g. ``/ENTRY[my_entry]/title``.

        Dates become text, e.g. ``2024-05-01T10:00:00+00:00``. Keys in
        ``ELN_IGNORE_KEYS`` are skipped. ``CONVERT_DICT`` and ``REPLACE_NESTED``
        rename keys.

        Several ELN files are merged. If two files give different values for
        the same key, a ValueError is raised.
        """
        # An empty ELN file gives None, so use an empty dict instead.
        with open(file_path, encoding="utf-8") as file:
            raw = yaml.safe_load(file) or {}
        self.eln_raw[file_path] = raw
        # An empty ELN file has no values to add.
        if not raw:
            return {}

        # Turn the nested yaml into flat keys, e.g. {"sample": {"name": "Si"}}
        # becomes {"/ENTRY/sample/name": "Si"}. "unit" becomes "@units".
        flat = flatten_and_replace(
            FlattenSettings(
                dic=raw,
                convert_dict={**self.CONVERT_DICT, "unit": "@units"},
                replace_nested=dict(self.REPLACE_NESTED),
                parent_key="/ENTRY",
                ignore_keys=list(self.ELN_IGNORE_KEYS),
            )
        )
        for key, value in flat.items():
            # "/ENTRY/ENTRY[my_entry]/title" becomes "/ENTRY[my_entry]/title".
            key = re.sub(r"^/ENTRY/(ENTRY\[[^\]]+\])", r"/\1", key)
            # A date (or date and time) becomes text, e.g. "2024-05-01".
            if isinstance(value, datetime.date):
                value = value.isoformat()
            # The same key from an earlier ELN file must have the same value.
            if key in self.eln_data and self.eln_data[key] != value:
                raise ValueError(
                    f"The ELN files {self.eln_files_by_key[key]} and {file_path} "
                    f"give different values for {key}."
                )
            self.eln_data[key] = value
            self.eln_files_by_key[key] = file_path
        return {}

    def set_config_file(self, file_path: str) -> dict[str, Any]:
        """
        Register a config file that the user gave as an input file.

        Readers use this method to read ``.json`` input files, for example
        ``self.extensions = {".json": self.set_config_file}``. Which config
        file is used in the end is decided later, in ``choose_config_file``.
        """
        self.user_config_files.append(file_path)
        self.config_file = file_path
        return {}

    def choose_config_file(
        self, parsed_files: list[tuple[FileParser, FileProbe]]
    ) -> None:
        """
        Choose the config file, after all files are read.

        The first of these wins:

        1. the config file provided by the user (``-c`` or a ``.json`` input file);
        2. the config for the parser that read the main files, from
           ``config_for_parser``;
        3. the ``default_config`` of the reader.

        Example: an XPS reader reads a ``.vms`` file, and the user gives no
        config file. Then the config of the VMS parser in ``parser_configs``
        is used.

        If the reader has no config for its parsers and no ``default_config``,
        ``self.config_file`` stays as it is. So readers that choose the config
        file themselves, as all plugins do today, work as before.

        Raises:
            ValueError: The user gave two config files, or the main files
                need different configs.
            FileNotFoundError: The chosen config file does not exist.
        """
        # The config files of the user. The same file given twice is fine,
        # also if it is written differently, e.g. "c.json" and "./c.json".
        user_configs = list(
            dict.fromkeys(os.path.realpath(f) for f in self.user_config_files)
        )
        if len(user_configs) > 1:
            raise ValueError(
                f"More than one config file was given: {', '.join(user_configs)}. "
                "Please give only one."
            )

        # The default configs of the parsers that read the main files, each
        # with the files that need it. Example: {"vms.json": ["a.vms", "b.vms"]}
        files_per_config: dict[str, list[str]] = {}
        # The first default config found, with the name of its parser.
        parser_config: tuple[Traversable, str] | None = None
        for parser, probe in parsed_files:
            # Metadata files use the config of their main files.
            if type(parser).role != "primary":
                continue
            default = self.config_for_parser(parser)
            if default is None:
                continue
            files_per_config.setdefault(str(default), []).append(str(probe.path))
            if parser_config is None:
                parser_config = (default, type(parser).__name__)
        if not user_configs and len(files_per_config) > 1:
            details = "; ".join(
                f"{config} for {', '.join(files)}"
                for config, files in files_per_config.items()
            )
            raise ValueError(
                f"The files need different config files: {details}. "
                "One conversion can use only one config file. Convert these "
                "files separately, or give one config file for all of them with -c."
            )

        # Without any default config, keep self.config_file as it is. Then
        # readers that choose the config file themselves work as before.
        reader_config = type(self).default_config
        if parser_config is None and reader_config is None:
            return

        config: str | Traversable
        if user_configs:
            config, owner = user_configs[0], "the user"
        elif parser_config is not None:
            config, owner = parser_config
        else:
            assert reader_config is not None
            config, owner = reader_config, type(self).__name__
        # A user config is a path string, a default config is a Traversable.
        # Both can tell if the file exists.
        if not (Path(config) if isinstance(config, str) else config).is_file():
            raise FileNotFoundError(
                f"The config file {config} of {owner} does not exist."
            )
        logger.info(f"Using the config file {config} of {owner}.")
        self.config_file = config

    def config_for_parser(self, parser: FileParser) -> Traversable | None:
        """
        Return the default config for the files that ``parser`` read.

        By default, it looks up the class of ``parser`` in ``parser_configs``.
        A subclass uses the config of its parent class, unless it has its own.
        Returns None if there is no config for this parser.

        Override this method if the parser alone is not enough to choose the config.
        Example: the same parser reads STM and AFM files, and only the ELN
        file says which one it is.
        """
        mro = type(parser).__mro__
        matches = [cls for cls in self.parser_configs if isinstance(parser, cls)]
        if not matches:
            return None
        # The closest class wins, e.g. the subclass before its parent class.
        return self.parser_configs[min(matches, key=mro.index)]

    # ------------------------------------------------------------------
    # Hook methods — override in subclasses as needed.
    # ------------------------------------------------------------------

    def setup_template(self) -> dict[str, Any]:
        """
        Return static, hard-coded entries to add to the template.

        Called after all input files have been dispatched but before any
        config-file processing.  Use this for entries whose values are
        known at class-definition time — reader metadata, fixed units,
        constant calibration values, etc.

        **Contract**: this method must NOT access the NXDL template structure
        (there is no reference to it) and must NOT access data read from input
        files (``self.data`` or equivalent).  Any logic that depends on either
        belongs in ``read()`` or ``post_process()``.
        """
        return {}

    def handle_objects(self, objects: tuple[Any]) -> dict[str, Any]:  # pylint: disable=unused-argument
        """
        Handle in-memory Python objects passed alongside input files.

        Called *before* file dispatch so that object data is available to
        extension handlers.  Return a dict to add entries to the template,
        or an empty dict if data is stored on ``self`` for later use.
        """
        return {}

    def current_parsed_entry(self) -> ParsedData | None:
        """
        Return the parsed entry for the NeXus entry that is being filled.

        A parsed entry is one ``ParsedData``: what the file parsers read for
        one NeXus entry. ``self.parsed`` maps NeXus entry names to them, e.g.
        ``{"entry_1": ParsedData(...)}``. While the template is filled,
        ``self.callbacks.entry_name`` names the NeXus entry, e.g. ``entry_1``.
        Returns None if no file parser read anything for this NeXus entry.
        """
        return self.parsed.get(self.callbacks.entry_name)

    def get_attr(self, key: str, path: str) -> Any:
        """
        Return the metadata value for an ``@attrs:<path>`` token.

        By default, it looks in the parsed entry of this NeXus entry, see
        ``ParsedData.get_metadata``: first the exact key, then a key that ends
        with ``/<path>``. For example, ``@attrs:energy/@units`` also finds
        ``instrument/analyser/energy/@units``. Empty values give None.

        Readers without file parsers override this method. To add your own
        lookup instead, call ``super().get_attr(key, path)`` first and use
        your own code only if it returns None.
        """
        parsed_entry = self.current_parsed_entry()
        return parsed_entry.get_metadata(path) if parsed_entry is not None else None

    def get_data(self, key: str, path: str) -> Any:
        """
        Return the data for an ``@data:<path>`` token.

        By default, it returns the array that the file parsers stored under
        ``path`` in the parsed entry of this NeXus entry, see
        ``ParsedData.get_data``. An ``xarray.DataArray`` is returned as a
        plain numpy array, because the validation only checks and converts
        numpy arrays. Returns None if there is none.

        Readers without file parsers override this method. To add your own
        lookup instead, call ``super().get_data(key, path)`` first and use
        your own code only if it returns None.
        """
        parsed_entry = self.current_parsed_entry()
        value = parsed_entry.get_data(path) if parsed_entry is not None else None
        # A value can only be an xarray.DataArray if the code that made it
        # has already loaded xarray, for example a parser or the reader
        # itself. So xarray is looked up here instead of imported.
        # Example: xr.DataArray([1, 2]) becomes np.array([1, 2]).
        xarray = sys.modules.get("xarray")
        if xarray is not None and isinstance(value, xarray.DataArray):
            return value.values
        return value

    def get_eln_data(self, key: str, path: str) -> Any:
        """
        Return the ELN value for an ``@eln`` token in the config file.

        Looks up ``path`` (from ``@eln:path``), or ``key`` if there is no path.
        First it tries the value for this entry, then the value for all entries.
        For example, ``/ENTRY[entry_1]/title`` first looks for
        ``/ENTRY[entry_1]/title`` and then for ``/ENTRY/title``.

        Returns None if the ELN files have no value for it.
        """
        if not self.eln_data:
            return None
        lookup = path or key
        if lookup in self.eln_data:
            return self.eln_data[lookup]
        # The value for all entries: "/ENTRY[entry_1]/title" -> "/ENTRY/title".
        for_all_entries = re.sub(r"^/ENTRY\[[^\]]+\]", "/ENTRY", lookup)
        if for_all_entries in self.eln_data:
            return self.eln_data[for_all_entries]
        # A path from "@eln:path" is used as it is, without guessing.
        if path:
            return None
        return self.find_eln_by_instance_names(key)

    def find_eln_by_instance_names(self, key: str) -> Any:
        """
        Find the ELN value whose key has the same instance names as ``key``.

        In the ELN file, users write only instance names, e.g.
        ``instrument: {beam_incident: {incident_wavelength: 532}}``. This gives
        the key ``/ENTRY/instrument/beam_incident/incident_wavelength``. The config
        key ``/ENTRY[entry]/INSTRUMENT[instrument]/BEAM[beam_incident]/incident_wavelength``
        has the same instance names, so it finds this value.

        This only works if the ELN file uses the same instance names as the
        config file. If the reader creates instances while reading the data,
        e.g. ``beam_1`` and ``beam_2``, the ELN file must use these names.

        The value for this entry comes first, then the value for all entries.
        Returns None if no key matches.

        Raises:
            ValueError: More than one ELN key matches.
        """
        entry, names = _instance_names(key)
        # First the keys for this entry, then the keys for all entries (None).
        for wanted_entry in (entry, None):
            matches = [
                eln_key
                for eln_key in self.eln_data
                if _instance_names(eln_key) == (wanted_entry, names)
            ]
            if len(matches) > 1:
                raise ValueError(
                    f"More than one ELN value fits {key}: {', '.join(matches)}. "
                    "Use @eln:<path> in the config file to choose one."
                )
            if matches:
                return self.eln_data[matches[0]]
        return None

    def get_data_dims(self, key: str, path: str) -> list[str]:
        """
        Find the names that replace ``*`` in a config key.

        Example: the config key ``"/ENTRY/data/AXISNAME[*]"`` with the value
        ``"@data:*.values"`` should write one axis for each data key that ends
        with ``.values``. If the parsed entry has the data keys
        ``energy.values`` and ``angle.values``, this returns
        ``["energy", "angle"]``, and the config key becomes
        ``AXISNAME[energy]`` and ``AXISNAME[angle]``.

        ``path`` is the config value, e.g. ``"@data:*.values"``. ``@data:``
        searches the data keys, ``@attrs:`` the metadata keys. As in
        ``get_attr``, a metadata key may have more parts in front, so
        ``@attrs:lens/*/voltage`` also finds ``instrument/lens/A/voltage``.
        ``*`` stands for one part of a key, without ``/``. In a list of
        options, the first option with a ``*`` is used. Returns ``[]`` if
        nothing fits.
        """
        parsed_entry = self.current_parsed_entry()
        if parsed_entry is None:
            return []
        values: list[Any] = path if isinstance(path, list) else [path]
        if isinstance(path, str):
            # A list of options is written as a string,
            # e.g. "['@data:*.values', 'none']". Read it as a list.
            try:
                options = ast.literal_eval(path.lstrip("!"))
            except (SyntaxError, ValueError):
                options = None
            if isinstance(options, list):
                values = options
        # In a formula, look for "*" in the values inside ${...}, e.g.
        # "@data:*.values" in "@formula:${@data:*.values} * 2".
        values = [
            reference
            for value in values
            for reference in (
                FORMULA_REFERENCE.findall(value)
                if isinstance(value, str) and "@formula:" in value
                else [value]
            )
        ]
        for value in values:
            if not isinstance(value, str) or "*" not in value:
                continue
            # A "!" in front marks a required value, e.g. "!@data:*.values".
            prefix, _, pattern = value.lstrip("!").partition(":")
            if prefix == "@data":
                keys, front = list(parsed_entry.data), ""
            elif prefix == "@attrs":
                keys, front = list(parsed_entry.metadata), "(?:.*/)?"
            else:
                continue
            # "lens/*/voltage" becomes the pattern "lens/([^/]+)/voltage".
            before, _, after = pattern.partition("*")
            regex = re.compile(front + re.escape(before) + "([^/]+)" + re.escape(after))
            names = [match[1] for k in keys if (match := regex.fullmatch(k))]
            # dict.fromkeys drops repeated names and keeps the order.
            return list(dict.fromkeys(names))
        return []

    def get_entry_names(self) -> list[str]:
        """
        Return the names of the NeXus entries to write.

        Each name replaces ``/ENTRY/`` in the config file with
        ``/ENTRY[<name>]/``. By default, these are the names of the parsed
        entries (the keys of ``self.parsed``), e.g. ``["entry_1", "entry_2"]``.
        If no file parser returned anything, it is ``["entry"]``.
        """
        return list(self.parsed) or ["entry"]

    def post_process(self) -> dict[str, Any] | None:
        """
        Post-process after files are read and the config file is parsed.

        May modify ``self.config_dict`` (or other instance attributes like
        ``self.eln_data`` or ``self.data``) in-place (e.g. to add dynamic entries
        for multi-detector setups) and/or return a dict of template entries to
        add before ``fill_from_config`` runs.  Return ``None`` or ``{}`` if
        no additional entries are needed.
        """
        return None

    def check_eln_entry_names(self, entry_names: list[str]) -> None:
        """
        Warn if the ELN file has a section for an entry that does not exist.

        A section ``ENTRY[scan_2]:`` in the ELN file gives values for the
        entry ``scan_2`` only. If no entry has that name, e.g. because of a
        typo like ``ENTRY[scan_22]:``, these values are never used. The
        warning tells the user about it.
        """
        # Example: the key "/ENTRY[scan_2]/title" gives the name "scan_2".
        eln_names = {
            match.group(1)
            for key in self.eln_data
            if (match := re.match(r"^/ENTRY\[([^\]]+)\]/", key))
        }
        for name in sorted(eln_names - set(entry_names)):
            logger.warning(
                f"The ELN file has values for the entry {name}, but there is "
                f"no such entry. The entries are: {', '.join(entry_names)}."
            )

    def verbose_messages(self) -> bool:
        """
        Check if the user asked for all messages, with the ``verbose`` option.

        The old ``suppress_warning`` option has no effect any more. It only
        gives a DeprecationWarning, because ``verbose`` is off by default.
        """
        if "suppress_warning" in self.kwargs:
            warnings.warn(
                "The suppress_warning option is deprecated and has no effect. "
                "Messages about config keys without a value are now summed up "
                "in one line. Use the verbose option to list them.",
                DeprecationWarning,
                stacklevel=3,
            )
        return bool(self.kwargs.get("verbose", False))

    def report_messages(
        self, entry_names: list[str], missing_keys: list[str], verbose: bool
    ) -> None:
        """
        Report what the config file did not use, after the template is filled.

        Without ``verbose``: one line that counts the config keys that found
        no value, e.g. "12 config keys found no value. Use --verbose to list
        them." With ``verbose``: these keys were already listed one by one,
        and one line per NeXus entry lists the metadata that the file parsers
        read but no config key used.
        """
        if not verbose:
            if missing_keys:
                count = len(missing_keys)
                keys = "config key" if count == 1 else "config keys"
                logger.info(
                    f"{count} {keys} found no value. Use --verbose to list them."
                )
            return
        for name in entry_names:
            parsed_entry = self.parsed.get(name)
            if parsed_entry is None or not parsed_entry.unused_metadata:
                continue
            logger.info(
                f"Metadata that no config key used, for the NeXus entry {name}: "
                f"{', '.join(sorted(parsed_entry.unused_metadata))}."
            )

    def default_entry(self, entry_names: list[str]) -> str | None:
        """
        Choose the entry that viewers open first.

        ``finalize`` writes this name to ``/@default``. By default it is the
        first entry, e.g. ``"entry_1"`` for ``["entry_1", "entry_2"]``. A
        reader can override this to choose another entry, e.g. the first
        entry with a fit. Returns None if there is no entry.
        """
        return entry_names[0] if entry_names else None

    def finalize(self, template: Template) -> None:
        """
        Do the last steps after the template is filled from the config file.

        By default, it does two things for the entries that contain values:

        1. It adds a group that says how the file was made (see
           ``add_provenance``).
        2. It sets ``/@default`` to the entry from ``default_entry``, if
           nothing set ``/@default`` yet (e.g. the config file).

        A reader can override this method to change the filled template,
        instead of overriding ``read``. Call ``super().finalize(template)``
        at the end to keep the default steps.
        """
        # Some readers give the names as dict keys, so make a list first.
        entry_names = list(self.get_entry_names())
        filled = filled_entry_names(template, entry_names)
        self.add_provenance(template, filled)

        # Keep a /@default that the config file or the reader set.
        if template.get("/@default") is not None:
            return
        name = self.default_entry(entry_names)
        if name in filled:
            template["/@default"] = name

    def add_provenance(self, template: Template, entry_names: list[str]) -> None:
        """
        Write how the file was made into an NXprocess group of each entry.

        The group ``/ENTRY[<name>]/PROCESS[conversion]`` gets the plugin name
        and version, the pynxtools version, the config file and one note for
        each input file. Example for an entry ``entry``::

            /ENTRY[entry]/PROCESS[conversion]/program = "pynxtools-xps"
            /ENTRY[entry]/PROCESS[conversion]/version = "0.6.0"
            .../PARAMETERS[parameters]/PARAMETER[pynxtools_version] = "0.17.0"
            .../PARAMETERS[parameters]/PARAMETER[config_file] = "config_vms.json"
            .../NOTE[input_file_1]/file_name = "region.vms"
            .../NOTE[input_file_1]/description = "Read with VamasParser (file version 4)."

        Nothing is written if ``provenance_group_name`` is None, or for an entry
        that already has a program in this group (e.g. from the config file).
        """
        if self.provenance_group_name is None:
            return
        program, program_version = self.program()
        # How each file was read, e.g. "Read with VamasParser (file version 4)."
        read_with = {}
        for parser, probe in self.parsed_files:
            text = f"Read with {type(parser).__name__}"
            version = type(parser).detect_version(probe)
            if isinstance(version, tuple):
                version = ".".join(str(part) for part in version)
            if version is not None:
                text += f" (file version {version})"
            read_with[str(probe.path)] = text + "."
        pynxtools_version = get_pynxtools_version()
        for name in entry_names:
            group = f"/ENTRY[{name}]/PROCESS[{self.provenance_group_name}]"
            # Skip the entry if the config file already gave the program.
            if template.get(f"{group}/program") is not None:
                continue
            template[f"{group}/program"] = program
            if program_version is not None:
                template[f"{group}/version"] = program_version
            parameters = f"{group}/PARAMETERS[parameters]"
            template[f"{parameters}/PARAMETER[pynxtools_version]"] = pynxtools_version
            config = self.config_file
            if config is not None:
                # Only the file name, e.g. "config_vms.json".
                config_name = (
                    Path(config).name if isinstance(config, str) else config.name
                )
                template[f"{parameters}/PARAMETER[config_file]"] = config_name
            # One note for each input file, numbered from 1.
            for number, path in enumerate(self.input_files, start=1):
                note = f"{group}/NOTE[input_file_{number}]"
                template[f"{note}/file_name"] = Path(path).name
                if str(Path(path)) in read_with:
                    template[f"{note}/description"] = read_with[str(Path(path))]

    def check_parser_options(self, options: dict[str, Any] | None) -> dict[str, Any]:
        """
        Check that a file parser of this reader knows each option.

        Example: ``{"remove_align": False}`` is fine if one of the
        ``file_parsers`` has ``remove_align`` in its ``options_schema``. Each
        parser later gets only the options it knows, see ``parse_file``.

        Raises:
            ValueError: If no file parser of this reader knows an option.
        """
        options = dict(options or {})
        known = sorted(
            {name for parser in self.file_parsers for name in parser.option_names()}
        )
        unknown = sorted(set(options) - set(known))
        if unknown:
            raise ValueError(
                f"No file parser of {type(self).__name__} knows the parser "
                f"option(s) {', '.join(unknown)}.{did_you_mean(unknown, known)} "
                f"Known options: {', '.join(known) or '<none>'}."
            )
        return options

    def top_level_parser_options(self) -> dict[str, Any]:
        """
        Find the parser options that are given at the top level.

        Old params files put parser options directly under ``dataconverter``,
        next to ``reader`` and ``nxdl``::

            dataconverter:
              reader: xps
              remove_align: true

        New params files put them in a ``parser-options`` section. A
        top-level key is used as a parser option only if a file parser of
        this reader knows it. So ``remove_align`` is one, but ``output`` is
        not. Keywords given to ``convert`` in Python work the same way.

        This way is deprecated. It will be removed in a future release after the
        migration of the FAIRmat plugins is done.
        """
        known = {name for parser in self.file_parsers for name in parser.option_names()}
        options = {key: value for key, value in self.kwargs.items() if key in known}
        for key in options:
            warnings.warn(
                f"Giving the parser option {key} at the top level is deprecated. "
                "Put it under parser-options in the params file, or use "
                "--parser-option on the command line.",
                FutureWarning,
                stacklevel=2,
            )
        return options

    def parse_file(
        self,
        registry: ParserRegistry,
        file_path: str,
        skip_unsupported: bool = False,
    ) -> tuple[FileParser, FileProbe] | None:
        """
        Read one file with the right parser and keep its entries.

        The registry finds the parser that can read the file. The parser reads
        it, and each entry it finds is stored in ``self.entries_by_name``.
        Files that only hold metadata make no entries. ``add_metadata`` adds
        them to their main files later.

        If no parser can read the file, or the path is a folder or does not
        exist, an error is raised. With ``skip_unsupported=True`` the file is
        skipped with a warning instead. If two parsers can read the same file,
        that is always an error, because the plugin has to decide.

        Returns:
            The parser with the file it read, or ``None`` if the file was
            skipped.

        Raises:
            UnsupportedFileError: No parser can read the file.
            AmbiguousFormatError: Two or more parsers can read the file.
            OSError: The file does not exist or is a folder.
        """
        # Find the parser. A missing file or a folder fails here, too.
        try:
            probe = FileProbe.from_path(file_path)
            parser_class = registry.identify(probe)
        except (UnsupportedFileError, OSError) as error:
            if not skip_unsupported:
                raise
            logger.warning(f"{error} Ignoring file {file_path}.")
            return None
        # Read the file. If it fails, add the file name to the error.
        parser = parser_class()
        # Give the parser only the options it knows.
        names = parser_class.option_names()
        options = {k: v for k, v in self.parser_options.items() if k in names}
        try:
            parser.parse(probe, **options)
        except Exception as error:
            error.add_note(f"{parser_class.__name__} failed to read {file_path}.")
            raise

        # Metadata files make no entries of their own.
        if parser_class.role == "metadata":
            return parser, probe
        # Keep the entries. Entries with the same name are combined later.
        for name, entry in parser.data.items():
            self.entries_by_name.setdefault(name, []).append(entry)
        return parser, probe

    def add_metadata(
        self, files: list[tuple[FileParser, FileProbe]], skip_unsupported: bool = False
    ) -> None:
        """
        Add each metadata file to every main file it matches.

        Example: a results file matches the spectrum files, so its metadata is
        added to the entries of every spectrum file.

        This runs after all files are read, so the order of the input files
        does not matter. A main file can add metadata, too, if its parser
        names other parsers in ``compatible_primary``.

        A metadata file that matches no main file raises an error. With
        ``skip_unsupported=True`` it is skipped with a warning instead.

        Raises:
            UnsupportedFileError: A metadata file matches no main file.
            ValueError: Two files set the same metadata key in one entry.
        """
        main_files = [(p, probe) for p, probe in files if p.role == "primary"]
        sources = [(p, probe) for p, probe in files if p.compatible_primary]
        # Which file set which key, to catch two files setting the same key.
        set_by: dict[tuple[str, str], Path] = {}

        for source, source_probe in sources:
            # Find the main files this file matches, and why the others don't.
            matching_main_files = []
            reasons = {}
            for main, main_probe in main_files:
                if main is source:
                    continue
                version = type(main).detect_version(main_probe)
                result = source.accepts_primary(type(main), version)
                if result:
                    matching_main_files.append(main)
                else:
                    reasons[type(main).__name__] = result.reason
            # A main file is fine on its own. A metadata file needs a main file.
            if not matching_main_files and source.role == "metadata":
                if not reasons:
                    expected = ", ".join(
                        parser.__name__ for parser in source.compatible_primary
                    )
                    reasons[type(source).__name__] = (
                        "There is no main file to add metadata to. "
                        f"Compatible primary parsers: {expected}."
                    )
                error = UnsupportedFileError(source_probe.path, reasons)
                if not skip_unsupported:
                    raise error
                logger.warning(f"{error} Ignoring file {source_probe.path}.")
                continue
            # Add the metadata, and check that no other file set the same key.
            for main in matching_main_files:
                before = {name: dict(e.metadata) for name, e in main.data.items()}
                source.add_metadata_to(main.data)
                for name, entry in main.data.items():
                    for key, value in entry.metadata.items():
                        if key in before[name] and before[name][key] is value:
                            continue
                        earlier = set_by.setdefault((name, key), source_probe.path)
                        if earlier != source_probe.path:
                            raise ValueError(
                                f"The metadata key {key!r} of entry {name!r} is "
                                f"already set by {earlier}, so "
                                f"{source_probe.path} cannot set it again."
                            )

    def combine_entries(self, name: str, entries: list[ParsedData]) -> ParsedData:
        """
        Combine entries with the same name that come from different files.

        By default this is an error, because only the reader knows how to
        combine them. A reader can override this method, for example to put
        the scans of several files into one entry.

        Example: a.txt and b.txt both give an entry "entry_1". The default
        raises a ValueError that names both files.

        Raises:
            ValueError: Always, unless a reader overrides this method.
        """
        files = ", ".join(str(entry.source) for entry in entries)
        raise ValueError(
            f"The entry name {name!r} is given by more than one file: {files}. "
            "The reader has to override combine_entries to combine them."
        )

    def read(
        self,
        template: dict = None,
        file_paths: tuple[str] = None,
        objects: tuple[Any] | None = None,
        **kwargs,
    ) -> dict:
        """
        Execute the MultiFormatReader pipeline and return a filled Template.

        See the class docstring for the full pipeline description.
        """
        self.kwargs = kwargs
        self.config_file = self.kwargs.get("config_file", self.config_file)
        # A config given with -c is a config file of the user, too.
        self.user_config_files = []
        if self.kwargs.get("config_file") is not None:
            self.user_config_files.append(self.kwargs["config_file"])
        self.overwrite_keys = self.kwargs.get("overwrite_keys", self.overwrite_keys)

        template = Template(template=template, overwrite_keys=self.overwrite_keys)

        # 1. Objects — before file dispatch so handlers can build on them.
        if objects is not None:
            template.update(self.handle_objects(objects))

        # 2. Files — dispatch each input file to its registered handler.
        handlers = self.lower_case_extensions
        processing_order = self.lower_case_processing_order

        def get_processing_order(path: str) -> tuple[int, str | int]:
            suffix = longest_matching_suffix(path, processing_order)
            if suffix is None:
                return (1, os.path.splitext(path)[1].lower())
            return (0, processing_order.index(suffix))

        # Readers that declare file_parsers get a registry to find them.
        registry = ParserRegistry(self.file_parsers) if self.file_parsers else None
        skip_unsupported = self.kwargs.get("skip_unsupported", False)
        # Options in parser-options win over the same options at the top level.
        self.parser_options = {
            **self.top_level_parser_options(),
            **self.check_parser_options(self.kwargs.get("parser_options")),
        }
        self.parsed = {}
        self.entries_by_name = {}
        self.eln_data = {}
        self.eln_raw = {}
        self.eln_files_by_key = {}
        parsed_files: list[tuple[FileParser, FileProbe]] = []
        self.parsed_files = parsed_files
        self.input_files = list(file_paths or [])

        for file_path in sorted(file_paths or [], key=get_processing_order):
            # A handler in self.extensions comes first, as before.
            suffix = longest_matching_suffix(file_path, list(handlers))
            # No handler: let the parsers read the file.
            if suffix is None and registry is not None:
                parsed_file = self.parse_file(registry, file_path, skip_unsupported)
                if parsed_file is not None:
                    parsed_files.append(parsed_file)
                continue
            if suffix is None:
                logger.warning(
                    f"File {file_path} has an unsupported extension, ignoring file."
                )
                continue
            if not os.path.exists(file_path):
                logger.warning(f"File {file_path} does not exist, ignoring entry.")
                continue
            template.update(handlers[suffix](file_path))

        # When all files are read, add the metadata files to their main files.
        self.add_metadata(parsed_files, skip_unsupported)

        # Entries with the same name from different files are combined.
        for name, entries in self.entries_by_name.items():
            if len(entries) == 1:
                self.parsed[name] = entries[0]
            else:
                self.parsed[name] = self.combine_entries(name, entries)

        # Choose the config file, now that we know which parsers read the files.
        self.choose_config_file(parsed_files)

        # 3. Static data not derived from input files. They are added to the
        # template after post_process, when all entry names are known.
        setup_values = self.setup_template()

        # 4. Config file.
        if self.config_file is not None:
            config = self.config_file
            # as_file gives a real path, also for a config inside a package.
            with as_file(Path(config) if isinstance(config, str) else config) as path:
                self.config_dict = parse_flatten_json(path, create_link_dict=False)

        # 5. Post-processing.
        post_result = self.post_process()

        # Some readers, e.g. igor, know their entry names only after
        # post_process. So get the names now, and write each "/ENTRY/..." key
        # for every entry.
        entry_names = list(self.get_entry_names())
        template.update(for_each_entry(setup_values, entry_names))
        if post_result:
            template.update(for_each_entry(post_result, entry_names))
        # Tell the user about ELN sections for entries that do not exist.
        self.check_eln_entry_names(entry_names)

        # 6. Fill the template from the config file. Values such as
        # "@attrs:title" are looked up in the data that was read.
        # With verbose, each config key without a value gets its own message.
        # Without it, they are counted and reported in one line at the end.
        verbose = self.verbose_messages()
        missing_keys: list[str] = []
        if self.config_dict:
            template.update(
                fill_from_config(
                    self.config_dict,
                    entry_names,
                    self.callbacks,
                    suppress_warning=not verbose,
                    missing_keys=missing_keys,
                )
            )
        self.report_messages(entry_names, missing_keys, verbose)

        # 7. Last steps on the filled template.
        self.finalize(template)
        template.remove_none_values()

        return template


READER = MultiFormatReader
