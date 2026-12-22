# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

from pydantic import Field

try:
    from nomad.config.models.plugins import ParserEntryPoint
except ImportError as exc:
    raise ImportError(
        "Could not import nomad package. Please install the package 'nomad-lab'."
    ) from exc


class NexusParserEntryPoint(ParserEntryPoint):
    legacy_parser: bool = Field(
        # TODO: Change the default of ``legacy_parser`` to False once the
        # new parser is stable.
        True,
        description=(
            "If true, the legacy parser reads the file and fills the legacy schema. "
            "If false, the annotation-based parser fills the generated schema."
        ),
    )

    def load(self):
        parser_kwargs = self.dict(exclude={"legacy_parser"})
        if self.legacy_parser:
            from pynxtools.nomad.parsers.parser import NexusParser

            return NexusParser(**parser_kwargs)

        from pynxtools.nomad.parsers.parser_v2 import NexusParserV2

        return NexusParserV2(**parser_kwargs)


nexus_parser = NexusParserEntryPoint(
    name="pynxtools parser",
    description=(
        "A parser for NeXus files. The option ``legacy_parser`` selects the "
        "legacy or the annotation-based parser."
    ),
    mainfile_name_re=r".*\.nxs",
    mainfile_mime_re="application/x-hdf*",
    aliases=[
        "pynxtools.nomad.entrypoints:nexus_parser",
    ],
)
