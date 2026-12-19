# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``builtin.history``: the ``history`` configuration section and ``--history-mode``.

``history:mode`` says whether runs read and write the job history (``none``, ``r``,
``w`` or ``rw``, the default).  It comes from a configuration file, ``-c history:mode:M``,
the ``CANARY_HISTORY_MODE`` (or ``CANARY_DISABLE_HISTORY``) environment variable, or
``--history-mode`` for one run; :meth:`.store.HistoryMode.get` reads it.
"""

from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.schema import boolean
from .store import MODES

if TYPE_CHECKING:
    from ..cli.argparsing import Parser
    from ..config.config import Config

logger = logging.get_logger(__name__)


def mode_from_env(raw: str) -> str:
    """``CANARY_HISTORY_MODE``: an invalid value warns and reads and writes the history."""
    if raw in MODES:
        return raw
    logger.warning(f"Invalid history mode: {raw}")
    return "rw"


def mode_from_disable_env(raw: str) -> str:
    """``CANARY_DISABLE_HISTORY``: true turns the history off."""
    return "none" if boolean(raw) else "rw"


@hookimpl
def canary_addconfig(config: "Config") -> None:
    schema = {
        "type": "object",
        "properties": {"mode": {"enum": list(MODES)}},
        "additionalProperties": False,
    }
    # CANARY_HISTORY_MODE is last, so it wins over CANARY_DISABLE_HISTORY.
    env = {
        "CANARY_DISABLE_HISTORY": ("history:mode", mode_from_disable_env),
        "CANARY_HISTORY_MODE": ("history:mode", mode_from_env),
    }
    config.add_section("history", schema, env=env)


@hookimpl
def canary_addoption(parser: "Parser") -> None:
    parser.add_argument(
        "--history-mode",
        choices=MODES,
        command="run",
        config="history:mode",
        help="Whether this run reads and writes the timing history the scheduler uses to "
        "order and size jobs (past durations): none=no access, r=read only, w=write only, "
        "rw=read/write [default: rw].  Not canary log --history, which lists a job's runs",
    )
