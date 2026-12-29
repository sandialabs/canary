# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The CLI subcommand registry and its documentation.

All built-in subcommands are imported here and exposed via ``plugins`` for
discovery by the plugin manager.  Public symbols: ``plugins``, ``make_commands_docs``.

Note: the ``check`` / ``pre-commit`` developer subcommand is **not** listed
here.  It lives in ``dev/__init__.py`` at the repository root and is loaded
automatically by the plugin manager when running from an editable checkout.
"""

from . import add
from . import annotate
from . import archive
from . import collect
from . import config
from . import describe
from . import docs
from . import edit
from . import epic
from . import fetch
from . import find
from . import gc
from . import help
from . import info
from . import init
from . import install_skills
from . import learn
from . import location
from . import log
from . import measurement
from . import query
from . import rebaseline
from . import reindex
from . import report
from . import rm
from . import run
from . import runhook
from . import select
from . import server
from . import status
from . import tag
from . import tui
from . import verify
from . import view

plugins = [
    add,
    annotate,
    archive,
    collect,
    config,
    describe,
    docs,
    edit,
    epic,
    fetch,
    find,
    gc,
    help,
    info,
    init,
    install_skills,
    learn,
    location,
    log,
    measurement,
    query,
    rebaseline,
    reindex,
    report,
    rm,
    run,
    runhook,
    select,
    server,
    status,
    tag,
    tui,
    verify,
    view,
]


def make_commands_docs(prefix: str) -> None:
    """Write RST documentation for all registered CLI subcommands.

    Args:
        prefix: Destination directory under which a ``commands/`` sub-directory
            is created containing one RST file per subcommand.
    """
    import os

    from .. import config
    from ..third_party import argparsewriter as aw
    from ..util.rich import set_color_when
    from .argparsing import make_argument_parser

    set_color_when("never")
    dest = os.path.join(prefix, "commands")
    parser = make_argument_parser()
    config.pluginmanager.hook.canary_addcommand(parser=parser)
    config.pluginmanager.hook.canary_addoption(parser=parser)
    writer = aw.ArgparseMultiRstWriter(parser.prog, dest)
    writer.write(parser)
