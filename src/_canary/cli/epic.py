# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary epic``."""

import argparse
import json
from argparse import SUPPRESS
from typing import TYPE_CHECKING
from typing import Any

from ..core.jobspec import short_id
from ..plugins.hookspec import hookimpl
from ..util import logging
from .annotate import parse_record
from .base import CanarySubcommand
from .scope import expand_stdin

if TYPE_CHECKING:
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(EpicCommand())


class EpicCommand(CanarySubcommand):
    name = "epic"
    group = "results"
    description = "Collect the jobs that bear on a question, or list the epics (experimental)"
    epilog = """\
examples:

  canary epic                                      list the epics and how their jobs stand
  canary epic create 'Why does it diverge?'        make one, and print its ID
  canary epic add e-5ec2e08 mesh.h=1 mesh.h=2      put jobs in it
  canary epic add e-5ec2e08 -                      put in the jobs whose IDs are on stdin
  canary epic annotate e-5ec2e08 -r verdict text='The time step is too large'
  canary epic show e-5ec2e08                       its members and comments
  canary epic jobs e-5ec2e08 | canary run --only not_pass -

An epic does not run; pipe its jobs to canary run, as above.  Its ID never changes, and a
prefix names it (e-5ec).  An ITEM is a job (its name or ID) or another epic (its ID).
"""

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument("--json", action="store_true", help="Print the list as JSON")
        sub = parser.add_subparsers(dest="subcommand", metavar="COMMAND")
        p = sub.add_parser("create", help="Create an epic and print its ID")
        p.add_argument("title", metavar="TITLE")
        p.add_argument("-m", "--message", default="", help="The description")
        p = sub.add_parser("edit", help="Change an epic's title or description")
        p.add_argument("epic", metavar="EPIC")
        p.add_argument("--title", help="The new title")
        p.add_argument("-m", "--message", help="The new description")
        p = sub.add_parser("delete", help="Delete an epic (not its jobs)")
        p.add_argument("epic", metavar="EPIC")
        for name, help in (("add", "Put items in an epic"), ("rm", "Take items out of an epic")):
            p = sub.add_parser(name, help=help)
            p.add_argument("epic", metavar="EPIC")
            p.add_argument(
                "items",
                nargs="+",
                metavar="ITEM",
                help="A job or an epic; - reads IDs from stdin, one per line",
            )
        p = sub.add_parser("annotate", help="Comment on an epic")
        p.add_argument("epic", metavar="EPIC")
        p.add_argument(
            "-r",
            "--record",
            dest="records",
            action="append",
            nargs="+",
            required=True,
            metavar="ARG",
            help="Add a comment: KIND [KEY=VALUE ... | JSON] (repeatable)",
        )
        p.add_argument("--author", help="Who comments (default: the user)")
        p = sub.add_parser("show", help="Show an epic, its members and its comments")
        p.add_argument("epic", metavar="EPIC")
        p.add_argument("--json", action="store_true", default=SUPPRESS, help="Print it as JSON")
        p = sub.add_parser("jobs", help="Print the IDs of an epic's jobs, one per line")
        p.add_argument("epic", metavar="EPIC")
        p.add_argument(
            "--json",
            action="store_true",
            default=SUPPRESS,
            help="Print each job's name and latest result as JSON",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app import epic
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()
        if args.subcommand is None:
            print_overview(epic.overview(workspace), args.json)
        elif args.subcommand == "show":
            print_epic(epic.show(workspace, args.epic), args.json)
        elif args.subcommand == "jobs":
            jobs = epic.jobs(workspace, args.epic)
            if args.json:
                print(json.dumps(jobs, indent=2))
            else:
                for job in jobs:
                    print(job["id"])
        elif args.subcommand == "create":
            print(epic.create(workspace, args.title, args.message).id)
        elif args.subcommand == "edit":
            epic.edit(workspace, args.epic, title=args.title, description=args.message)
        elif args.subcommand == "delete":
            epic.delete(workspace, args.epic)
        elif args.subcommand in ("add", "rm"):
            items = args.items
            if "-" in items:
                items = expand_stdin(items, f"canary epic {args.subcommand} -")
            change = epic.add if args.subcommand == "add" else epic.remove
            change(workspace, args.epic, items)
        else:
            records = [parse_record(arg) for arg in args.records]
            epic.annotate(workspace, args.epic, records, args.author)
        return 0


def print_overview(epics: list[dict[str, Any]], as_json: bool) -> None:
    from .info import print_table

    if as_json:
        print(json.dumps(epics, indent=2))
    elif not epics:
        logger.info("No epics (create one with 'canary epic create TITLE')")
    else:
        rows = [(epic["id"], epic["title"], *tally_cells(epic)) for epic in epics]
        print_table([("ID", "TITLE", "RUN", "STATUS"), *rows], cut=(1, 3))


def print_epic(epic: dict[str, Any], as_json: bool) -> None:
    from .info import print_table
    from .info import when

    if as_json:
        print(json.dumps(epic, indent=2))
        return
    print(f"{epic['title']} ({epic['id']})")
    print("  ".join(filter(None, tally_cells(epic))))
    if epic["description"]:
        print(f"\n{epic['description']}")
    if epic["members"]:
        print()
        print_table([("KIND", "MEMBER", "RUN", "STATUS"), *map(member_cells, epic["members"])])
    if epic["comments"]:
        print()
    for comment in epic["comments"]:
        fields = "  ".join(f"{key}={value}" for key, value in comment["record"].items())
        if comment["kind"] in ("added", "removed") and len(fields) > 200:
            fields = fields[:200] + " ..."
        by = f"{when(comment['date'])}  {comment['author']}"
        print(f"{by}  {comment['kind']}: {fields}")


def member_cells(member: dict[str, Any]) -> tuple[str, str, str, str]:
    if member["kind"] == "job":
        name = f"{member['name']} ({short_id(member['id'])})"
        flags = ["stale"] * member["stale"] + ["masked"] * (member["masked_reason"] is not None)
        status = (member["outcome"] or "").lower() + (f" ({', '.join(flags)})" if flags else "")
        return ("job", name, "yes" if member["ran"] else "no", status)
    if member["gone"]:
        return ("epic", member["id"], "", "gone")
    return ("epic", f"{member['title']} ({member['id']})", *tally_cells(member))


def tally_cells(tally: dict[str, Any]) -> tuple[str, str]:
    """``12/14`` and ``9 success, 3 failed (2 stale)``."""
    status = ", ".join(f"{n} {outcome.lower()}" for outcome, n in tally["outcomes"].items())
    flags = ", ".join(f"{tally[flag]} {flag}" for flag in ("stale", "masked") if tally[flag])
    return f"{tally['ran']}/{tally['jobs']}", status + (f" ({flags})" if flags else "")
