# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import types

import pytest

import _canary.config
import _canary.util.multiprocessing as mp

mp.initialize()

_CONFIG_MODULE_NAMES = frozenset(_canary.config.__dict__)


@pytest.fixture(scope="function", autouse=True)
def config(request):
    env_copy = os.environ.copy()
    try:
        os.environ.pop("CONFIG_ENV_FILENAME", None)
        os.environ.pop("CANARYCFG64", None)
        os.environ["CANARY_DISABLE_KB"] = "1"
        # ``_canary.config`` serves attributes (get, set, invocation_dir, ...) via a
        # module __getattr__ proxy that forwards to the live Config singleton.
        # Tests that monkeypatch these names leave real module attributes behind
        # (monkeypatch restores them as real attributes bound to a now-stale
        # Config), which would shadow the proxy for later tests.  Clear any such
        # leaked attributes before installing a fresh singleton; submodules bound
        # by later imports stay.
        for name, value in list(_canary.config.__dict__.items()):
            if name not in _CONFIG_MODULE_NAMES and not isinstance(value, types.ModuleType):
                del _canary.config.__dict__[name]
        _canary.config._config = _canary.config.config.Config()
        yield
    finally:
        os.environ.clear()
        os.environ.update(env_copy)
