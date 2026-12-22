# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""Turn config files in older formats into config files of the MultiFormatReader.

Some readers (e.g. pynxtools-spm and pynxtools-em) still use their own config format. The
functions here turn such a config into a normal MultiFormatReader config.
They also return notes: one sentence for each part that could not be
turned into config keys, because the reader fills it in Python. A person
should read the notes and check the new config before using it.

.. deprecated::
    This module is only there to move pynxtools-spm and pynxtools-em to the
    MultiFormatReader. Once both use it, this module and its tests
    (``test_legacy_configs.py``, ``test_legacy_functor_configs.py``) are
    removed. No other pynxtools code depends on it.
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

#: The units that pynxtools-em uses to say that no unit is written.
NO_UNIT = ("nx_unitless", "nx_dimensionless", "nx_any")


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


def convert_functor_configs(
    configs: list[dict[str, Any]], prefix: str = "@attrs"
) -> tuple[dict[str, Any], list[str]]:
    """Turn the config dicts of pynxtools-em into one flat config.

    Each dict has these keys:

    - ``"prefix_trg"``: the start of each key, e.g. ``"/ENTRY[entry*]/measurement"``.
    - ``"prefix_src"``: the start of each place in the read data, or a list
      of such starts (the last one that has a value is used).
    - ``"use"``: fixed values, e.g. ``("fabrication/vendor", "FEI")``.
    - ``"unix_to_iso8601"``: unix times, e.g. ``("start_time", "Time")``,
      which become ``parse_datetime`` formulas.
    - ``"map"`` and ``"map_to_<type>"``, e.g. ``"map_to_f8"``: values from
      the read data. The type is left out, because the validation converts
      each value to the type of the NeXus definition. An entry is one of:

      - ``"name"``: the same name in the key and in the read data.
      - ``("name", "place")`` or ``("name", ["place 1", "place 2"])``.
      - ``("name", unit, "place")``: the value is written in ``unit``.
      - ``("name", unit, "place", unit of the place)``: the value is
        converted from the unit of the place to ``unit``.
      - ``("name", unit, "place", "place of the unit")``: the same, but the
        unit of the place is read from the data, too.

    ``ENTRY[entry*]`` becomes ``ENTRY``, so the MultiFormatReader fills one
    key for each entry. One more ``*`` in a key, e.g. ``eventID[event*]``,
    stays: the reader then fills one key for each name it finds, and the
    name is put before the place, e.g. ``"@attrs:*/EBeam/WD"``. A key with
    two more ``*`` is left out.

    Returns the flat config and the notes. Raises ValueError for a prefix
    that is not ``"@attrs"``, ``"@data"`` or ``"@eln"``, or for a dict
    without ``"prefix_trg"`` or ``"prefix_src"``.
    """
    if prefix not in PREFIXES:
        raise ValueError(f"The prefix must be one of {PREFIXES}, not {prefix!r}.")
    # The values for each key, in the order in which pynxtools-em sets them.
    found: dict[str, list[Any]] = {}
    notes: list[str] = []

    def add(key: str, value: Any, unit: str | None = None) -> None:
        found.setdefault(key, []).append(value)
        if unit is not None:
            found.setdefault(f"{key}/@units", []).append(unit)

    for old in configs:
        target = old.get("prefix_trg")
        sources = old.get("prefix_src")
        if isinstance(sources, str):
            sources = [sources]
        if not isinstance(target, str) or not (
            isinstance(sources, list) and all(isinstance(s, str) for s in sources)
        ):
            raise ValueError(
                "Each config needs a text for prefix_trg and a text or a list "
                f"of texts for prefix_src, not {old!r}."
            )
        # pynxtools-em goes through all lists once for each source.
        for number, source in enumerate(sources):
            # Notes only once, not again for each source.
            note = notes.append if number == 0 else lambda text: None
            for functor, entries in old.items():
                if functor in ("prefix_trg", "prefix_src"):
                    continue
                if functor == "use":
                    for entry in entries:
                        convert_use(entry, target, add, note)
                elif functor in ("map", "unix_to_iso8601") or functor.startswith(
                    "map_to_"
                ):
                    for entry in entries:
                        convert_map(entry, functor, target, source, prefix, add, note)
                else:
                    where = target.replace("/ENTRY[entry*]", "/ENTRY", 1)
                    note(f"{where}: {functor} is left out: it is filled in Python.")

    config: dict[str, Any] = {}
    for key, values in found.items():
        value = last_found_first(values, key, notes)
        if value is not None:
            config[key] = value
    return config, notes


def functor_key(target: str, name: str, note: Callable[[str], None]) -> str | None:
    """Make the config key for ``name``, or None if it has too many ``*``."""
    key = f"{target}/{name}"
    if key.startswith("/ENTRY[entry*]/"):
        key = "/ENTRY/" + key.removeprefix("/ENTRY[entry*]/")
    if key.count("*") > 1:
        note(f"{key} is left out: it has more than one * besides the entry.")
        return None
    return key


def unit_text(unit: Any) -> str | None:
    """Write a unit as text, e.g. "meter", or None if no unit is written."""
    text = str(unit)
    return None if text in NO_UNIT else text


def convert_use(
    entry: Any,
    target: str,
    add: Callable[..., None],
    note: Callable[[str], None],
) -> None:
    """Turn an entry of ``"use"``, e.g. ``("fabrication/vendor", "FEI")``."""
    if not (isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[0], str)):
        note(f"{target}: {entry!r} in use is left out: it is not understood.")
        return
    key = functor_key(target, entry[0], note)
    value = entry[1]
    if key is None or value is None or (isinstance(value, str) and not value):
        return
    if isinstance(value, (str, bool, int, float)):
        if isinstance(value, str) and value.startswith(("@", "!")):
            note(
                f"{key}: check the fixed value {value!r}, because the "
                "MultiFormatReader reads a value that starts with @ or ! in its own way."
            )
        add(key, value)
    elif hasattr(value, "magnitude") and hasattr(value, "units"):
        # A fixed value with a unit, e.g. 1 meter.
        add(key, value.magnitude, unit_text(value.units))
    else:
        note(f"{key} is left out: the fixed value {value!r} is not understood.")


def convert_map(
    entry: Any,
    functor: str,
    target: str,
    source: str,
    prefix: str,
    add: Callable[..., None],
    note: Callable[[str], None],
) -> None:
    """Turn an entry of ``"map"``, ``"map_to_<type>"`` or ``"unix_to_iso8601"``."""
    if isinstance(entry, str):
        entry = (entry, entry)
    if not (isinstance(entry, tuple) and isinstance(entry[0], str)):
        note(f"{target}: {entry!r} is left out: it is not understood.")
        return
    key = functor_key(target, entry[0], note)
    if key is None:
        return
    # With a "*" in the key, its name is put before the place.
    star = "*/" if "*" in key else ""
    places = [
        place
        for part in entry[1:]
        for place in (part if isinstance(part, list) else [part])
        if isinstance(place, str)
    ]
    if star and any("*" in f"{source}{place}" for place in places):
        # The reader would put the name in place of this "*", too.
        note(f"{key} is left out: the place in the data has a * as well.")
        return

    def lookup(place: str) -> str:
        return f"{prefix}:{star}{source}{place}"

    def values(places: str | list[str]) -> str:
        # The places as they are used in a formula, e.g. ${@attrs:x}.
        if isinstance(places, str):
            return f"${{{lookup(places)}}}"
        return "[" + ", ".join(f"${{{lookup(place)}}}" for place in places) + "]"

    def is_places(part: Any) -> bool:
        return isinstance(part, str) or (
            isinstance(part, list)
            and bool(part)
            and all(isinstance(p, str) for p in part)
        )

    if functor == "unix_to_iso8601":
        # A unix time, e.g. ("start_time", "Time") or with a time zone,
        # e.g. ("start_time", "Time", "Europe/Berlin"). pynxtools-em uses UTC
        # if no time zone is given.
        if len(entry) in (2, 3) and all(isinstance(part, str) for part in entry):
            timezone = entry[2] if len(entry) == 3 else "UTC"
            formula = f"parse_datetime({values(entry[1])}, 'unix', '{timezone}')"
            add(key, f"@formula:{formula}")
        else:
            note(f"{key} is left out: {entry!r} is not understood.")
    elif len(entry) == 2 and isinstance(entry[1], str):
        add(key, lookup(entry[1]))
    elif len(entry) == 2 and is_places(entry[1]) and functor in ("map", "map_to_str"):
        # pynxtools-em joins texts with ", ", which a formula cannot do.
        note(f"{key} is left out: it joins the values of {entry[1]} in Python.")
    elif len(entry) == 2 and is_places(entry[1]):
        add(key, f"@formula:{values(entry[1])}")
    elif len(entry) == 3 and is_places(entry[2]) and not isinstance(entry[1], str):
        place = entry[2]
        add(
            key,
            lookup(place) if isinstance(place, str) else f"@formula:{values(place)}",
            unit_text(entry[1]),
        )
    elif len(entry) == 4 and is_places(entry[2]) and not isinstance(entry[1], str):
        unit, place, place_unit = unit_text(entry[1]), entry[2], entry[3]
        if isinstance(place_unit, str):
            # The unit of the place is in the read data, too.
            if not isinstance(place, str) or unit is None:
                note(f"{key} is left out: {entry!r} is not understood.")
                return
            formula = f"convert_units({values(place)}, {values(place_unit)}, '{unit}')"
            add(key, f"@formula:{formula}", unit)
        elif unit_text(place_unit) == unit:
            add(
                key,
                lookup(place)
                if isinstance(place, str)
                else f"@formula:{values(place)}",
                unit,
            )
        elif unit is None or unit_text(place_unit) is None:
            note(f"{key} is left out: {entry!r} converts to or from no unit.")
        else:
            formula = f"convert_units({values(place)}, '{place_unit}', '{unit}')"
            add(key, f"@formula:{formula}", unit)
    else:
        note(f"{key} is left out: {entry!r} is not understood.")


def last_found_first(values: list[Any], key: str, notes: list[str]) -> Any:
    """Turn the values that pynxtools-em sets for a key into one config value.

    pynxtools-em sets a key again whenever it finds another value, so the
    last value that is found wins. The MultiFormatReader uses the first
    value it finds in a list, so the order is turned around. A fixed value
    is always set, so the values before it never count.
    """
    choices: list[Any] = []
    for value in reversed(values):
        if not (isinstance(value, str) and value in choices):
            choices.append(value)
        if not (isinstance(value, str) and value.startswith("@")):
            break
    if len(choices) == 1:
        return choices[0]
    if key.endswith("/@units"):
        notes.append(f"{key}: the units {choices} differ, so it is left out.")
        return None
    if not all(isinstance(choice, str) for choice in choices):
        notes.append(f"{key}: the fixed value {choices[-1]!r} is written as text.")
    return str([str(choice) for choice in choices])
