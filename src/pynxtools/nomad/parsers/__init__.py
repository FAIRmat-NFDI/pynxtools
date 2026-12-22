# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

try:
    from nomad.config.models.plugins import ParserEntryPoint
except ImportError as exc:
    raise ImportError(
        "Could not import nomad package. Please install the package 'nomad-lab'."
    ) from exc


class NexusParserEntryPoint(ParserEntryPoint):
    def load(self):
        from pynxtools.nomad.parsers.parser import NexusParser

        return NexusParser(**self.dict())


# Both parsers match the same files. NOMAD tries the lowest order first.
# TODO: Change the order of the parsers once the new parser is stable and
# the old one is deprecated.


nexus_parser = NexusParserEntryPoint(
    name="pynxtools parser",
    description="A parser for nexus files.",
    mainfile_name_re=r".*\.nxs",
    mainfile_mime_re="application/x-hdf*",
    aliases=[
        "pynxtools.nomad.entrypoints:nexus_parser",
    ],
    matching_order=0,
)


class NexusParserV2EntryPoint(ParserEntryPoint):
    def load(self):
        from pynxtools.nomad.parsers.parser_v2 import NexusParserV2

        return NexusParserV2(**self.dict())


nexus_parser_v2 = NexusParserV2EntryPoint(
    name="pynxtools parser v2",
    description=(
        "Annotation-based NeXus parser using generated Python metainfo. "
        "Produces archives with new schema structure (no __field suffix, lowercase paths)."
    ),
    mainfile_name_re=r".*\.nxs",
    mainfile_mime_re="application/x-hdf*",
    matching_order=1,
)
