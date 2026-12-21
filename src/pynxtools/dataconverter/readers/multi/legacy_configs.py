# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Turn config files in older formats into config files of the MultiFormatReader.

Some readers (e.g. pynxtools-spm) still use their own config format. The
functions here turn such a config into a normal MultiFormatReader config.
They also return notes: one sentence for each part that could not be
turned into config keys, because the reader fills it in Python. A person
should read the notes and check the new config before using it.
"""

import re
from collections.abc import Callable
from typing import Any

from pynxtools.dataconverter.helpers import convert_data_dict_path_to_hdf5_path

#: The text before a fixed value in a nested config, e.g. "@default:mesh".
FIXED_VALUE = "@default:"

#: The text before a link in a nested config.
LINK = "@default_link:"

#: The prefixes that can be put before a place in the read data.
PREFIXES = ("@attrs", "@data", "@eln")


def convert_nested_config(
    nested: dict[str, Any],
    prefix: str = "@attrs",
    item_name: Callable[[str, str], str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Turn a nested config (as used by pynxtools-spm) into a flat config.

    In a nested config, each group is a dict inside its parent group.
    A field is a dict with these keys:

    - ``"raw_path"``: where the value is in the read data, or a list of
      such places (the first one that has a value is used), or
      ``"@default:value"`` for a fixed value.
    - ``"@units"``: the unit, written in the same way as ``raw_path``.
    - any other key: an attribute of the field, with a fixed value.

    A text that starts with ``"@default_link:"`` is a link to another
    group or field.

    ``prefix`` is put before each place in the read data, e.g. ``"@attrs"``
    gives ``"@attrs:/Scan/Angle"``.

    ``item_name`` names the fields of a list such as
    ``"stepping_N[stepping_n]": [{"x": {...}}, {"y": {...}}]``. It gets the
    key and the name of the item (e.g. ``"x"``) and returns the new key.
    Without it, lists are left out and listed in the notes.

    Returns the flat config and the notes. Raises ValueError for a prefix
    that is not ``"@attrs"``, ``"@data"`` or ``"@eln"``.
    """
    if prefix not in PREFIXES:
        raise ValueError(f"The prefix must be one of {PREFIXES}, not {prefix!r}.")
    config: dict[str, Any] = {}
    notes: list[str] = []
    links: list[tuple[str, str]] = []

    def add_field(path: str, field: dict[str, Any]) -> None:
        if "#note" in field:
            notes.append(f"{path} is left out: it is filled in Python.")
            return
        value = convert_place(field.get("raw_path"), prefix, path, notes)
        if value is None:
            return
        config[path] = value
        unit_path = f"{path}/@units"
        unit = convert_place(field.get("@units"), prefix, unit_path, notes)
        if unit is not None:
            config[unit_path] = unit
        for key, attribute in field.items():
            if key not in ("raw_path", "@units") and attribute not in ("", None):
                config[f"{path}/@{key}"] = attribute

    def add_list(path: str, key: str, items: list[Any]) -> None:
        for item in items:
            if not isinstance(item, dict) or not item:
                notes.append(f"{path}/{key} is left out: it is not a field.")
            elif is_nxdata(item):
                notes.append(
                    f"{path}/{key} ({item.get('grp_name', '')}) is left out: "
                    "it is an NXdata group, which is filled in Python."
                )
            elif item_name is None:
                notes.append(
                    f"{path}/{key} is left out: lists need item_name to name the fields."
                )
            else:
                # Like the old readers, only the first field of an item is used.
                part, field = next(iter(item.items()))
                if len(item) > 1:
                    notes.append(
                        f"{path}/{key}: only the first of {list(item)} is used."
                    )
                if isinstance(field, dict):
                    add_field(f"{path}/{item_name(key, part)}", field)
                else:
                    notes.append(
                        f"{path}/{key} ({part}) is left out: it is not a field."
                    )

    def walk(group: dict[str, Any], path: str) -> None:
        if "#note" in group:
            notes.append(f"{path} is left out: it is filled in Python.")
            return
        for key, value in group.items():
            # A key such as "/ENTRY[entry]" at the top must not give "//ENTRY".
            key = key.lstrip("/")
            if value in ("", None):
                continue
            if isinstance(value, str):
                if value.startswith(LINK):
                    links.append((f"{path}/{key}", value.removeprefix(LINK)))
                else:
                    notes.append(f"{path}/{key} is left out: it is only a text.")
            elif isinstance(value, dict) and "raw_path" in value:
                add_field(f"{path}/{key}", value)
            elif isinstance(value, dict) and is_nxdata(value):
                notes.append(
                    f"{path}/{key} is left out: it is an NXdata group, "
                    "which is filled in Python."
                )
            elif isinstance(value, dict):
                walk(value, f"{path}/{key}")
            elif isinstance(value, list):
                add_list(path, key, value)
            else:
                notes.append(f"{path}/{key} is left out: {value!r} is not understood.")

    walk(nested, "")

    for path, target in links:
        found = find_link_target(target, config)
        if found is None:
            notes.append(
                f"{path} is left out: the link target {target} is not in the config "
                "(it may be filled in Python)."
            )
        else:
            config[path] = f"@link:{convert_data_dict_path_to_hdf5_path(found)}"
    return config, notes


def convert_place(place: Any, prefix: str, path: str, notes: list[str]) -> Any:
    """Turn a ``raw_path`` or ``@units`` value into a config value.

    ``path`` is the config key it is for, and problems are added to
    ``notes``. Returns None if there is nothing to read.
    """
    if place in ("", None):
        return None
    if isinstance(place, list):
        choices = []
        for choice in place:
            if isinstance(choice, str) and choice.startswith(FIXED_VALUE):
                # The old readers looked for this text in the data, so it
                # never gave a value.
                notes.append(f"{path}: {choice} in a list is left out.")
            else:
                choices.append(convert_place(choice, prefix, path, notes))
        choices = [choice for choice in choices if choice is not None]
        if not choices:
            return None
        if len(choices) == 1:
            return choices[0]
        return str(choices)
    if not isinstance(place, str):
        notes.append(f"{path} is left out: {place!r} is not understood.")
        return None
    if not place.startswith(FIXED_VALUE):
        return f"{prefix}:{place}"
    value = place.removeprefix(FIXED_VALUE)
    if not value:
        return None
    # The MultiFormatReader reads a value that starts with "@" as a lookup,
    # and one that starts with "!" as required. An "@" inside, e.g. in an
    # email, is fine.
    if value.startswith(("@", "!")):
        notes.append(
            f"{path}: check the fixed value {value!r}, because the "
            "MultiFormatReader reads a value that starts with @ or ! in its own way."
        )
    return value


def is_nxdata(group: dict[str, Any]) -> bool:
    """Return True for the description of an NXdata group in a nested config."""
    return ("title" in group or "grp_name" in group) and "data" in group


def find_link_target(target: str, config: dict[str, Any]) -> str | None:
    """Find the config key that a link points to.

    A part of the target may be a class only, e.g. ``INSTRUMENT``. Then it
    matches any name of that class, e.g. ``INSTRUMENT[instrument]``. The
    target can also be a group: then the start of the key is returned.
    """
    pattern = ""
    for part in target.strip("/").split("/"):
        if "[" in part:
            pattern += "/" + re.escape(part)
        else:
            pattern += rf"/{re.escape(part)}(\[\w+\])?"
    for key in config:
        if match := re.match(rf"{pattern}(?=/|$)", key):
            return match.group()
    return None
