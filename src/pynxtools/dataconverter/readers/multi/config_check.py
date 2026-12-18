# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""
Check a config file of the MultiFormatReader against a NeXus definition.

The check only looks at the config file itself, no data file is read:

- Every key must start with "/" and fit the NeXus definition,
  e.g. "/ENTRY/INSTRUMENT[instrument]/name".
- Every value that starts with "@" must use a known prefix, e.g. "@attrs:".
- Every link must point to a key in the config file.

Example::

    problems = check_config("config.json", "NXraman")
    # e.g. ['Unknown prefix "@attr" in /ENTRY/title. Known prefixes: ...']
"""

import logging
import re
from pathlib import Path
from typing import Any

from pynxtools.dataconverter.helpers import ValidationProblem, collector
from pynxtools.dataconverter.readers.utils import flatten_json, parse_flatten_json
from pynxtools.dataconverter.validation import validate_dict_against

logger = logging.getLogger("pynxtools")

#: The prefixes a config value can start with.
KNOWN_PREFIXES = ("@attrs", "@data", "@eln", "@link")

#: The name used for every entry, e.g. "/ENTRY/title" is checked as
#: "/ENTRY[entry]/title". Links in config files also use it ("/entry/...").
ENTRY_NAME = "entry"

#: The problems that are about the keys. All other problems are about the
#: values, which are only known once a data file is read, so they are skipped.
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
    """Keeps the text of each warning and error that is logged."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        # Another handler may already have put "WARNING: " in front.
        text = record.getMessage()
        self.messages.append(text.removeprefix(f"{record.levelname}: "))


def _prefixes_in(value: str) -> list[str]:
    """
    Find the prefixes in a config value.

    Example: "@attrs:power" gives ["@attrs"]. A list of choices, e.g.
    "['@eln:power', '@attrs:power']", gives ["@eln", "@attrs"].
    """
    value = value.lstrip("!")
    if value.startswith("[") and value.endswith("]"):
        choices = [choice.strip(" '\"") for choice in value[1:-1].split(",")]
    else:
        choices = [value]
    prefixes = []
    for choice in choices:
        found = re.match(r"(@\w+)", choice)
        if found:
            prefixes.append(found.group(1))
    return prefixes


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
            template[key] = {"link": target}
        else:
            template[key] = "x"
    return template


def check_config(
    config: str | Path | dict[str, Any],
    nxdl: str,
    ignore_undocumented: bool = False,
) -> list[str]:
    """
    Check a config file against a NeXus definition, e.g. "NXraman".

    Args:
        config: The path of the config file, or its content as a dict.
        nxdl: The name of the NeXus application definition.
        ignore_undocumented: If True, keys that are not in the definition
            are not reported.

    Returns:
        One message for each problem. An empty list means no problems.
    """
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

        for key, value in config.items():
            if not isinstance(value, str):
                continue
            for prefix in _prefixes_in(value):
                if prefix not in KNOWN_PREFIXES:
                    logger.warning(
                        f'Unknown prefix "{prefix}" in {key}. '
                        f"Known prefixes: {', '.join(KNOWN_PREFIXES)}."
                    )

        # Run the normal validation, but keep only the problems with the keys.
        collector.only = KEY_PROBLEMS
        validate_dict_against(
            nxdl, _as_template(config), ignore_undocumented=ignore_undocumented
        )
    finally:
        collector.only = None
        collector.clear()
        logger.removeHandler(found)

    return found.messages
