# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: add notes to a job, a session or an epic, or list them."""

import argparse
import os
import sys
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..stop import UsageError
from ..util.returncode import NOT_FOUND
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..core.note import Mention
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

  canary annotate rod.n=10 'accepted for review'        add a note to the job's latest run
  canary annotate 3f1c9a2 -s 2026-12-26T08 'bad mesh'   add a note to its run in that session
  canary annotate e-91c04aa 'It diverges at any step'   add a note to an epic
  canary annotate 2026-12-26T08-55 'after the rebuild'  add a note to a session
  canary annotate e-91c04aa -                           add the text on stdin
  canary annotate e-91c04aa                             list the notes, oldest first
  canary annotate 'refined the mesh at the fillet'      inside a job: add a note to its run
  canary annotate                                       inside a job: list its run's notes

An OBJECT is a job, named as canary run names one (its name, a prefix of its ID, or its file), a
session's name or an epic's ID (e-HEX); job:, session: or epic: before it says which.  A unique
prefix of an ID or a session's name is enough.  Inside a job, a lone argument is the note unless
it is a session's name, an epic's ID or job: and a job.  The notes on a job include those on its
runs.  canary measurement stores a value.

A note refers to a job by a prefix of its ID (3f1c9a2, 7 hex digits at least), to an epic by its
ID (e-91c04aa), to a session by its name to the minute (2026-12-26T08-54), and to a note on any of
them with # and a prefix of the note's ID (3f1c9a2#9f3e2a1).  Text in backticks refers to
nothing.  A listed note begins with a prefix of its ID, and the listing of an object ends with
the notes elsewhere that refer to it, each after the reference that cites it."""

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
        parser.add_argument(
            "-s",
            "--session",
            help="With a job, the session of the run the note is on (a name, a prefix or LATEST) "
            "[default: the job's latest finished run, or the job if it has none]",
        )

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
                mentions = []
                if object is None:
                    notes = annotate.list_notes_on_this_run()
                else:
                    workspace = Workspace.load()
                    on, on_id = annotate.resolve_object(workspace, object)
                    notes = workspace.db.notes(on, on_id)
                    mentions = workspace.db.mentions(on, on_id)
                if args.author or args.session:
                    raise UsageError(f"--{'author' if args.author else 'session'} needs a TEXT")
                print_notes(notes)
                print_mentions(mentions)
                return 0
            if text == "-":
                text = sys.stdin.read()
            if object is None:
                if args.session:
                    raise UsageError("--session needs a job")
                annotate.add_note_to_this_run(text, args.author)
            else:
                workspace = Workspace.load()
                on, on_id = annotate.resolve_object(workspace, object)
                if on == "job":
                    annotate.add_note_to_job(workspace, on_id, text, args.session, args.author)
                elif args.session:
                    raise UsageError("--session needs a job")
                else:
                    annotate.add_note(workspace, on, on_id, text, args.author)
        except UsageError:
            raise
        except (ValueError, LookupError, FileNotFoundError) as e:
            sys.stderr.write(f"canary annotate: {e}\n")
            return NOT_FOUND
        return 0


#: Characters printed of a note canary wrote, which can name thousands of jobs.
CUT = 200


def print_mentions(mentions: list["Mention"]) -> None:
    """Print the notes elsewhere that refer to the object, under ``Mentioned in``, each after
    the reference that cites it (``job 3f1c9a2#9f3e2a1``)."""
    from rich.console import Console
    from rich.text import Text

    from ..core.jobspec import short_id
    from ..core.note import CANARY
    from ..core.note import REF_MIN
    from .info import when

    if not mentions:
        return
    console = Console()
    console.print(Text("Mentioned in", style="bold"))
    for mention in mentions:
        note = mention["note"]
        text, style = note["text"].rstrip("\n"), "dim" if note["author"] == CANARY else ""
        if len(text) > CUT:
            text = text[:CUT] + "..."
        owner = short_id(note["on_id"]) if note["on"] == "job" else note["on_id"]
        where = f"{note['on']} {owner}#{note['id'][:REF_MIN]}"
        also = "  (ambiguous: also begins another job's ID)" if mention["ambiguous"] else ""
        line = f"  {where}  {when(note['date'])}  {note['author']}{also}  {text}"
        console.print(Text(line, style=style), soft_wrap=True)


def print_notes(notes: list["Note"]) -> None:
    """Print *notes*, each after a prefix of its ID, those canary wrote dim and cut short."""
    from rich.console import Console
    from rich.text import Text

    from ..core.note import CANARY
    from ..core.note import REF_MIN
    from .info import when

    console = Console()
    for note in notes:
        text, style = note["text"].rstrip("\n"), ""
        if note["author"] == CANARY:
            style = "dim"
            if len(text) > CUT:
                text = text[:CUT] + "..."
        run = f"  (session {note['session']})" if note["session"] else ""
        line = f"{note['id'][:REF_MIN]}  {when(note['date'])}  {note['author']}{run}  {text}"
        console.print(Text(line, style=style), soft_wrap=True)
