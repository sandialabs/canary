# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary docs`` subcommand for opening or building Canary documentation."""

import argparse
import os
import shutil
import sys
import webbrowser
from pathlib import Path

from ..plugins.hookspec import hookimpl
from ..util import logging
from .argparsing import Parser
from .base import CanarySubcommand

logger = logging.get_logger(__name__)


def source_docs_dir() -> Path:
    root = Path(__file__).resolve().parents[3]
    docs = root / "docs" / "source"
    if (docs / "conf.py").is_file():
        return docs
    raise FileNotFoundError(
        "Local documentation sources were not found. Use 'canary docs open' for the published documentation."
    )


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Docs())


class Docs(CanarySubcommand):
    """Open the hosted Canary documentation in a browser, or build it locally with Sphinx."""

    name = "docs"
    group = "help & configuration"
    description = "Open canary documentation in a web browser"

    def setup_parser(self, parser: "Parser") -> None:
        """Register ``open`` (default) and ``build`` subcommands with optional wipe/cache flags."""
        parser.set_defaults(docs_action="open")
        sp = parser.add_subparsers(dest="docs_action")
        sp.add_parser("open")
        p = sp.add_parser("build")
        p.add_argument(
            "-w",
            "--wipe",
            action="store_true",
            help="Remove existing build directory and generated sources before building",
        )
        p.add_argument("--no-cache", action="store_true", help="Remove docs cache before building")
        p.add_argument("-d", "--dest", help="Build docs in this directory [default: ./build]")
        p.add_argument("what", nargs="?", help="What to build [default: html]")

    def execute(self, args: "argparse.Namespace") -> int:
        """Open documentation in a browser or exec Sphinx to build HTML docs locally."""
        if args.docs_action == "build":
            what = args.what or "html"
            docs = source_docs_dir()
            dest = Path(args.dest or "docs/build")
            if args.wipe:
                if dest.exists():
                    logger.info(f"Removing {dest}")
                    shutil.rmtree(dest)
                for p in ("api-docs", "reference/commands", "reference/directives"):
                    if (docs / p).exists():
                        logger.info(f"Removing {docs / p}")
                        shutil.rmtree(docs / p)
            if args.no_cache:
                os.environ["DOCRUN_REFRESH_CACHE"] = "1"
            argv = [
                sys.executable,
                "-m",
                "sphinx",
                "-b",
                what,
                "--keep-going",
                "-v",
                "-d",
                str(dest / "doctrees"),
                str(docs),
                str(dest / what),
            ]
            os.execvp(sys.executable, argv)  # nosec B606
        elif args.docs_action == "open":
            webbrowser.open("https://canary-wm.readthedocs.io/en/production/")
        return 0
