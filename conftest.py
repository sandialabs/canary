# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os

import pytest

import _canary.util.multiprocessing as mp
from _canary.testing import reset_config

mp.initialize()


@pytest.fixture(scope="function", autouse=True)
def config(request):
    env_copy = os.environ.copy()
    try:
        os.environ.pop("CONFIG_ENV_FILENAME", None)
        os.environ.pop("CANARYCFG64", None)
        os.environ["CANARY_DISABLE_KB"] = "1"
        reset_config()
        yield
    finally:
        os.environ.clear()
        os.environ.update(env_copy)
