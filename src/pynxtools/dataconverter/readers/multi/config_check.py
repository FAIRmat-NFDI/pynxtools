# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""
Check a config file of the MultiFormatReader against a NeXus definition.

The check only looks at the config file itself, no data file is read:

- Every key must start with "/" and must be a path that exists in the
  NeXus definition, e.g. "/ENTRY/INSTRUMENT[instrument]/name" in NXraman.
  Names are matched in the same way as in a conversion, so
  "INSTRUMENT[instrument]" is the group INSTRUMENT with the name instrument.
- Every value that starts with "@" must use a known prefix, e.g. "@attrs:".
- With a reader, e.g. "xps", the reader must support the NeXus definition.
- Every link must point to a key in the config file. Links to another
  file (e.g. "@link:other.nxs:/entry/data") are not checked, because the
  other file is only there during the conversion.

Example::

    problems = check_config("config.json", "NXraman")
    # e.g. ['Unknown prefix "@attr" in /ENTRY/title. Known prefixes: ...']
"""

import logging
import re
from pathlib import Path
from typing import Any

from pynxtools.dataconverter.convert import get_reader, supports_nxdl
from pynxtools.dataconverter.helpers import ValidationProblem, collector
from pynxtools.dataconverter.readers.multi.reader import (
    ParseJsonCallbacks,
    split_config_value,
)
from pynxtools.dataconverter.readers.utils import flatten_json, parse_flatten_json
from pynxtools.dataconverter.validation import validate_dict_against

logger = logging.getLogger("pynxtools")

#: The prefixes the MultiFormatReader knows, e.g. "@attrs" and "@data".
KNOWN_PREFIXES = tuple(sorted(ParseJsonCallbacks().special_key_map))

#: The name used for every entry, e.g. "/ENTRY/title" is checked as
#: "/ENTRY[entry]/title". Links in config files also use it ("/entry/...").
ENTRY_NAME = "entry"

#: The validation problems that are about keys, e.g. a key that is not in
#: the NeXus definition. Only these are reported. Problems about values,
#: e.g. a wrong type, are skipped: a config file has no real values yet,
#: because they come from the data file.
KEY_PROBLEMS = {
    ValidationProblem.AttributeForNonExistingConcept,
    ValidationProblem.BrokenLink,
    ValidationProblem.DifferentVariadicNodesWithTheSameName,
    ValidationProblem.ExpectedField,
    ValidationProblem.ExpectedGroup,
    ValidationProblem.FailedNamefitting,
    ValidationProblem.InvalidConceptForNonVariadic,
    ValidationProblem.InvalidNexusTypeForNamedConcept,
    ValidationProblem.KeysWithAndWithoutConcept,
    ValidationProblem.MissingDocumentation,
    ValidationProblem.ReservedPrefixInWrongContext,
    ValidationProblem.ReservedSuffixWithoutField,
    ValidationProblem.UnitWithoutField,
}


class _MessageList(logging.Handler):
    """
    Keeps the text of each warning and error that is logged.

    The validation's Collector decides what is reported and logs it, but it
    builds each text only while logging it and keeps just the path. Also,
    check_config logs some problems itself, e.g. an unknown prefix. So this
    handler catches all texts in one place, in the order they are logged.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        # Another handler may already have put "WARNING: " in front.
        text = record.getMessage()
        self.messages.append(text.removeprefix(f"{record.levelname}: "))


def _as_template(config: dict[str, Any]) -> dict[str, Any]:
    """
    Turn the config file into a template with placeholder values.

    "/ENTRY/" becomes "/ENTRY[entry]/" and "*" becomes "x", as the reader
    would do with real names. A link stays a link, and an empty value
    (null) stays empty, as the reader writes nothing for it. Every other
    value becomes "x", because only the keys are checked.
    """
    template: dict[str, Any] = {}
    # A "*" key gets its real names from the data, e.g. "AXISNAME[*]" can
    # become "AXISNAME[energy]". Remember which names it can match.
    wildcards = [
        re.compile(re.escape(key).replace(r"\*", "[^/]+"))
        for key in config
        if "*" in key
    ]
    for key in config:
        if "*" in key:
            continue
        # e.g. "AXISNAME[energy]/@type" needs the field "AXISNAME[energy]".
        parent = key.rsplit("/", 1)[0]
        if parent not in config and any(w.fullmatch(parent) for w in wildcards):
            name = parent.replace("/ENTRY/", f"/ENTRY[{ENTRY_NAME}]/")
            template[name] = "x"

    for key, value in config.items():
        key = key.replace("/ENTRY/", f"/ENTRY[{ENTRY_NAME}]/").replace("*", "x")
        if value is None:
            template[key] = None
        elif isinstance(value, str) and value.lstrip("!").startswith("@link:"):
            target = value.lstrip("!")[len("@link:") :].replace("*", "x")
            # A link to another file ("other.nxs:/entry/data") can't be
            # checked, because the other file is only there during the
            # conversion. Only links inside the config file are checked.
            template[key] = "x" if ":" in target else {"link": target}
        else:
            template[key] = "x"
    return template


def known_prefixes(reader: str | None = None) -> tuple[str, ...]:
    """
    Find the prefixes that a reader knows, e.g. ("@attrs", "@data", ...).

    Without a reader, these are the prefixes of the MultiFormatReader. A
    reader can add its own prefixes to ``self.callbacks.special_key_map``,
    so with a reader name, e.g. "xps", its own prefixes are used.

    Raises:
        ValueError: If there is no reader with this name, or if the reader
            does not read config files like the MultiFormatReader.
    """
    if reader is None:
        return KNOWN_PREFIXES
    # get_reader gives the class of the reader, not an instance.
    reader_class: Any = get_reader(reader)
    callbacks = getattr(reader_class(), "callbacks", None)
    special_key_map = getattr(callbacks, "special_key_map", None)
    if not isinstance(special_key_map, dict):
        raise ValueError(
            f"The reader {reader} does not read config files "
            "like the MultiFormatReader."
        )
    return tuple(sorted(special_key_map))


def check_config(
    config: str | Path | dict[str, Any],
    nxdl: str,
    ignore_undocumented: bool = False,
    reader: str | None = None,
) -> list[str]:
    """
    Check a config file against a NeXus definition, e.g. "NXraman".

    Args:
        config: The path of the config file, or its content as a dict.
        nxdl: The name of the NeXus application definition.
        ignore_undocumented: If True, keys that are not in the definition
            are not reported.
        reader: The name of the reader that uses the config file, e.g.
            "xps". If given, the prefixes of this reader are allowed, and
            the reader must support the NeXus definition.

    Returns:
        One message for each problem. An empty list means no problems.
    """
    prefixes = known_prefixes(reader)
    if isinstance(config, dict):
        config = flatten_json(config, create_link_dict=False)
    else:
        config = parse_flatten_json(config, create_link_dict=False)

    # Each problem is logged as a warning, and also kept in this list.
    found = _MessageList()
    logger.addHandler(found)
    try:
        for key in list(config):
            if not key.startswith("/"):
                logger.warning(f'The key {key} must start with "/".')
                del config[key]

        if reader is not None and not supports_nxdl(get_reader(reader), nxdl):
            logger.warning(f"The reader {reader} does not support {nxdl}.")

        for key, value in config.items():
            if not isinstance(value, str) or "@" not in value:
                continue
            # The same split as in the reader: only a value that starts
            # with "@" is a lookup, e.g. "me@lab.de" is a text.
            for prefix, _ in split_config_value(value):
                if prefix and prefix not in prefixes:
                    logger.warning(
                        f'Unknown prefix "{prefix}" in {key}. '
                        f"Known prefixes: {', '.join(prefixes)}."
                    )

        # Run the normal validation, but keep only the problems with the keys.
        collector.problems_to_report = KEY_PROBLEMS
        validate_dict_against(
            nxdl, _as_template(config), ignore_undocumented=ignore_undocumented
        )
    finally:
        collector.problems_to_report = None
        collector.clear()
        logger.removeHandler(found)

    return found.messages
