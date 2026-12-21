# SPDX-FileCopyrightText: The pynxtools Authors
#
# This file is part of pynxtools.
#
# SPDX-License-Identifier: Apache-2.0
#
"""Shared fixtures for all tests."""

import logging

import pytest

from pynxtools import logger as pynx_logger


@pytest.fixture
def pynx_caplog(caplog):
    """
    Let caplog see the pynxtools messages.

    The pynxtools logger does not pass its messages on, so caplog would
    miss them otherwise.
    """
    pynx_logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger="pynxtools")
    try:
        yield caplog
    finally:
        pynx_logger.removeHandler(caplog.handler)
