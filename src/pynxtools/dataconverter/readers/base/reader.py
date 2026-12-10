# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0

"""The abstract class off of which to implement readers."""

from abc import ABC, abstractmethod
from typing import Any, ClassVar


class BaseReader(ABC):
    """
    The abstract class off of which to implement readers.

    The filename's prefix is the identifier. The '_reader.py' is snipped out.
    For this BaseReader with filename base_reader.py the ID  becomes 'base'

    For future reference:
    - Support links by setting the path in the template with the following object
       object = {"link": "/path/to/source/data"}
    """

    # pylint: disable=too-few-public-methods

    __name__ = "BaseReader"

    # Whitelist for the NXDLs that the reader supports and can process
    supported_nxdls = [""]

    # The name and version of the package that this reader comes from,
    # e.g. ("pynxtools-xps", "0.6.0"). get_reader sets it when it loads
    # the reader.
    program_info: ClassVar[tuple[str, str | None] | None] = None

    def program(self) -> tuple[str, str | None]:
        """
        Give the name and version of the package that this reader comes from.

        Example: ``("pynxtools-xps", "0.6.0")``. If the reader was not loaded
        with ``get_reader`` (e.g. a reader in a test file), the name is its
        module and the version is None.
        """
        # Only use the value set on this class, not one that a parent
        # reader got when it was loaded.
        info = type(self).__dict__.get("program_info")
        if info is not None:
            return info
        return type(self).__module__.split(".")[0], None

    @abstractmethod
    def read(
        self,
        template: dict = None,
        file_paths: tuple[str] = None,
        objects: tuple[Any] = None,
        **kwargs,
    ) -> dict:
        """
        Reads data from given file and returns a filled template dictionary.

        The converter passes extra keyword arguments to read(), for example
        config_file when `-c` is used, so subclasses should accept **kwargs too.
        """
        return template


READER = BaseReader
