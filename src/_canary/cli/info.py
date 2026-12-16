# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary info`` subcommand for printing workspace or tag summary information."""

import argparse
import io
import json
import sys
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import yaml_helper as yaml
from ..util.string import tag_name
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Info())


class Info(CanarySubcommand):
    """Print a summary of the current workspace or of a named tag, with optional JSON output."""

    name = "info"
    group = "results"
    description = "Print information about test session"

    def setup_parser(self, parser: "Parser") -> None:
        """Register ``-t/--tag`` and ``--json`` arguments."""
        parser.add_argument("-t", "--tag", type=tag_name, help="Show information about this tag")
        parser.add_argument(
            "--json",
            dest="output_json",
            action="store_true",
            default=False,
            help="Emit workspace information as JSON",
        )

    def execute(self, args: argparse.Namespace) -> int:
        """Dispatch to tag or workspace info printing (plain or JSON) and return 0."""
        if args.tag:
            if args.output_json:
                self.print_tag_info_json(args.tag)
            else:
                self.print_tag_info(args.tag)
        else:
            if args.output_json:
                self.print_workspace_info_json()
            else:
                self.print_workspace_info()
        return 0

    def print_tag_info_json(self, tag: str) -> None:
        """Emit JSON with spec count, creation date, and metadata for *tag* to stdout."""
        from ..workspace.workspace import Workspace

        info = Workspace.load().tag_info(tag)
        specs = info["specs"]
        out = {
            "tag": tag,
            "created_on": info["created_on"],
            "metadata": info["metadata"],
            "spec_count": len(specs),
            "specs": [{"id": spec.id, "name": spec.display_name(resolve=True)} for spec in specs],
        }
        json.dump(out, sys.stdout, indent=2)
        sys.stdout.write("\n")

    def print_tag_info(self, tag: str) -> None:
        """Print a rich table of tag metadata and the specs it contains."""
        import rich.table

        from ..workspace.workspace import Workspace

        info = Workspace.load().tag_info(tag)
        specs = info["specs"]
        selection = dict(info["metadata"])
        fh = io.StringIO()
        fh.write(f"Tag: {tag}\n")
        fh.write(f"Created on: {info['created_on']}\n")
        for key in list(selection.keys()):
            value = selection.pop(key)
            if value is not None:
                selection[key.replace("_", " ").title()] = value
        yaml.dump(selection, fh, default_flow_style=False)
        fh.write(f"Test specs ({len(specs)}):")
        table = rich.table.Table("No.", "ID", "Name")
        for i, spec in enumerate(specs):
            table.add_row(str(i), spec.short_id, spec.display_name(resolve=True, style="rich"))
        console = rich.console.Console()
        groups = rich.console.Group(fh.getvalue(), table)
        from .. import config
        from ..util.pager import page_rich

        page_rich(console, groups, len(specs), no_pager=config.get("no_pager"))

    def print_workspace_info_json(self) -> None:
        """Emit JSON with root, version, spec count, test roots, sessions, and tags to stdout."""
        from ..workspace.workspace import Workspace

        info = Workspace.load().info()
        out = {
            "root": info["root"],
            "version": info["version"],
            "spec_count": info["spec_count"],
            "test_roots": info["test_roots"],
            "session_count": info["session_count"],
            "latest_session": info["latest_session"],
            "tags": info["tags"],
        }
        json.dump(out, sys.stdout, indent=2)
        sys.stdout.write("\n")

    def print_workspace_info(self) -> None:
        """Print a rich summary table of the current workspace."""
        import rich.table

        from ..workspace.workspace import Workspace

        info = Workspace.load().info()
        table = rich.table.Table(show_header=False)
        table.add_row("Workspace", info["root"])
        table.add_row("Version", info["version"])
        table.add_row("Specs", str(info["spec_count"]))
        table.add_row("Test roots", ", ".join(info["test_roots"]))
        table.add_row("Sessions", str(info["session_count"]))
        table.add_row("Latest", info["latest_session"])
        table.add_row("Tags", ", ".join(info["tags"]))
        rich.print(table)
