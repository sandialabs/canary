# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: add notes to a job, a session or an epic, or list them."""

import argparse
import os
import sys
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..core.note import Note
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Annotate())


class Annotate(CanarySubcommand):
    name = "annotate"
    group = "results"
    description = "Add a note to a job, a session or an epic, or list its notes"
    epilog = """\
examples:

  canary annotate job:3f1c9a2 'accepted for review'     add a note to a job
  canary annotate e-91c04aa 'It diverges at any step'   add a note to an epic
  canary annotate 2026-12-26T08-55 'after the rebuild'  add a note to a session
  canary annotate e-91c04aa -                           add the text on stdin
  canary annotate e-91c04aa                             list the notes, oldest first
  canary annotate 'refined the mesh at the fillet'      inside a job: add a note to its run
  canary annotate                                       inside a job: list its run's notes

An OBJECT is job:ID, a session's name (session: may come before it) or an epic's ID (epic: may
come before it).  A unique prefix of the ID or name is enough.  The notes on a job include those
on its runs.  canary measurement stores a number."""

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument(
            "object",
            nargs="?",
            metavar="OBJECT",
            help="What the note is on [default: the run of the job this is inside]",
        )
        parser.add_argument(
            "text",
            nargs="?",
            metavar="TEXT",
            help="The note, one argument; - reads it from stdin [default: list the notes]",
        )
        parser.add_argument("--author", help="The person who writes the note [default: the user]")

    def execute(self, args: argparse.Namespace) -> int:
        from ..app import annotate
        from ..core.job import JOB_ID_ENV
        from ..core.note import parse_object
        from ..workspace.workspace import Workspace

        object, text = args.object, args.text
        inside_job = JOB_ID_ENV in os.environ
        if inside_job and object is not None and text is None and parse_object(object) is None:
            object, text = None, object
        try:
            if text is None:
                if object is None:
                    notes = annotate.list_notes_on_this_run()
                else:
                    workspace = Workspace.load()
                    notes = workspace.db.notes(*annotate.resolve_object(workspace, object))
                if args.author:
                    raise ValueError("--author needs a TEXT")
                print_notes(notes)
                return 0
            if text == "-":
                text = sys.stdin.read()
            if object is None:
                annotate.add_note_to_this_run(text, args.author)
            else:
                workspace = Workspace.load()
                on, on_id = annotate.resolve_object(workspace, object)
                annotate.add_note(workspace, on, on_id, text, args.author)
        except (ValueError, FileNotFoundError) as e:
            sys.stderr.write(f"canary annotate: {e}\n")
            return 1
        return 0


#: Characters printed of a note canary wrote, which can name thousands of jobs.
CUT = 200


def print_notes(notes: list["Note"]) -> None:
    """Print *notes*, those canary wrote dim and cut short."""
    from rich.console import Console
    from rich.text import Text

    from ..core.note import CANARY
    from .info import when

    console = Console()
    for note in notes:
        text, style = note["text"].rstrip("\n"), ""
        if note["author"] == CANARY:
            style = "dim"
            if len(text) > CUT:
                text = text[:CUT] + "..."
        run = f"  (session {note['session']})" if note["session"] else ""
        line = f"{when(note['date'])}  {note['author']}{run}  {text}"
        console.print(Text(line, style=style), soft_wrap=True)
