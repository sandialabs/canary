# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Imported by a session's fork server: loads the configuration and plugins its jobs inherit."""

import os
import pickle  # nosec B403
from pathlib import Path

import psutil  # noqa: F401 - slow to import, and every job uses it

from .. import config
from . import queue_executor
from . import runtest  # noqa: F401

#: Path of the pickled configuration snapshot.
SNAPSHOT_ENV = "CANARY_FORKSERVER_SNAPSHOT"

if file := os.environ.pop(SNAPSHOT_ENV, None):
    snapshot = pickle.loads(Path(file).read_bytes())  # nosec B301
    os.unlink(file)
    config.load_snapshot(snapshot)
    queue_executor._LOADED_SNAPSHOT = snapshot
