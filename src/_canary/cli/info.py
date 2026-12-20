# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""canary info: the workspace, a tag, a session or a job.

.. code-block:: text

   canary info                   The workspace (its root, specs, test roots and tags) and its
                                 sessions, those a batch launched under their own
   canary info -t TAG            The tag and the specs in it
   canary info -s SESSION        The session and the tree of its jobs: a job that ran others
                                 in sessions of its own (an HPC batch) has them under it
   canary info -j JOB            The job (its file, keywords, parameters, timeout and
                                 dependencies, with their outcomes; when it was blocked,
                                 the failures upstream) and each of its runs, with the job
                                 that launched it; a batch's runs have its jobs under them
   canary info -j JOB -s S       The job and its run in session S

Both list the staged inputs whose source is gone now.  ``--json`` prints the same as JSON.
"""

import argparse
import io
import json
import sys
from typing import TYPE_CHECKING
from typing import Any

from ..core.jobspec import short_id
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util import yaml_helper as yaml
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..workspace.workspace import Workspace
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Info())


class Info(CanarySubcommand):
    """Print the workspace, a tag (``-t``), a session (``-s``) or a job (``-j``)."""

    name = "info"
    group = "results"
    description = "Show the workspace, a tag, a session and its jobs, or a job and its runs"
    epilog = (
        "Examples:\n\n"
        "[pad]canary info\n\n"
        "[pad]canary info -s latest\n\n"
        "[pad]canary info -j abc1234\n\n"
        "[pad]canary info -j abc1234 -s 2026-11-11T16-21-16 --json"
    )

    def setup_parser(self, parser: "Parser") -> None:
        """Register ``-j/-s`` (:func:`.scope.add_scope_arguments`), ``-t/--tag`` and
        ``--json``."""
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Show JOB (an ID prefix, a name, or a glob pattern) and its runs; repeatable; - reads IDs "
            "from stdin, one per line",
            session_help="With -j, the jobs' runs in SESSION only; alone, SESSION and the tree "
            'of its jobs (a name, a unique prefix, or "latest")',
            positional=False,
        )
        parser.add_argument("-t", "--tag", help="Show the tag TAG and the specs in it")
        parser.add_argument(
            "--json",
            dest="output_json",
            action="store_true",
            default=False,
            help="Print the same as JSON",
        )

    def execute(self, args: argparse.Namespace) -> int:
        """Print what *args* names and return the exit code."""
        from ..app.scope import JobScope
        from ..workspace.workspace import Workspace
        from .scope import scope_from_namespace

        try:
            scope = scope_from_namespace(args, command="info")
        except ValueError as e:
            logger.error(str(e))
            return 2
        if scope is not None and args.tag:
            logger.error("canary info: -t TAG cannot be combined with -j or -s")
            return 2
        if scope is None:
            if args.tag:
                if args.output_json:
                    self.print_tag_info_json(args.tag)
                else:
                    self.print_tag_info(args.tag)
            elif args.output_json:
                self.print_workspace_info_json()
            else:
                self.print_workspace_info()
            return 0
        workspace = Workspace.load()
        if isinstance(scope, JobScope):
            return print_jobs(workspace, list(scope.jobs), scope.session, json_=args.output_json)
        return print_session(workspace, scope.session, json_=args.output_json)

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
        """Emit JSON with root, version, spec count, test roots, tags, and the sessions
        (:func:`~_canary.app.info.workspace_sessions`) to stdout."""
        from ..app.info import workspace_sessions
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()
        info = workspace.info()
        out = {
            "root": info["root"],
            "version": info["version"],
            "spec_count": info["spec_count"],
            "test_roots": info["test_roots"],
            "session_count": info["session_count"],
            "latest_session": info["latest_session"],
            "tags": info["tags"],
            "sessions": workspace_sessions(workspace),
        }
        json.dump(out, sys.stdout, indent=2)
        sys.stdout.write("\n")

    def print_workspace_info(self) -> None:
        """Print a rich summary table of the current workspace, then a row for each of its
        sessions, a session a job launched (an HPC batch's) indented under its own."""
        import rich.table

        from ..app.info import workspace_sessions
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()
        info = workspace.info()
        table = rich.table.Table(show_header=False)
        table.add_row("Workspace", info["root"])
        table.add_row("Version", info["version"])
        table.add_row("Specs", str(info["spec_count"]))
        table.add_row("Test roots", ", ".join(info["test_roots"]))
        table.add_row("Sessions", str(info["session_count"]))
        table.add_row("Latest", info["latest_session"])
        table.add_row("Tags", ", ".join(info["tags"]))
        rich.print(table)
        if sessions := workspace_sessions(workspace):
            print()
            print_sessions(sessions, str(workspace.root.parent))


def print_sessions(sessions: list[dict[str, Any]], workspace_dir: str) -> None:
    """A row for each of *sessions*, those a job launched under the session of that job;
    commands name the workspace's directory, *workspace_dir*, ``<workspace>``."""
    from .log import format_command

    children: dict[str, list[dict[str, Any]]] = {}
    for session in sessions:
        if parent := session["parent"]:
            children.setdefault(parent["session"], []).append(session)
    known = {session["name"] for session in sessions}
    rows: list[tuple[str, ...]] = [
        ("SESSION", "STARTED", "STATE", "RC", "JOBS", "OUTCOMES", "COMMAND")
    ]

    def add(session: dict[str, Any], indent: str) -> None:
        outcomes = ", ".join(f"{n} {o}" for o, n in sorted(session["outcomes"].items()))
        rc = session["returncode"]
        rows.append(
            (
                indent + session["name"],
                when(session["started_on"]),
                session["state"],
                "-" if rc is None else str(rc),
                str(session["job_count"]),
                outcomes or "-",
                format_command(session["argv"] or [], workspace_dir),
            )
        )
        for child in children.get(session["name"], []):
            add(child, indent + "  ")

    for session in sessions:
        if not session["parent"] or session["parent"]["session"] not in known:
            add(session, "")
    print_table(rows, cut=(6, 5))


def print_session(workspace: "Workspace", session: str, *, json_: bool) -> int:
    """``canary info -s SESSION``: the session, then a row for each of its jobs, the jobs a
    batch ran indented under it."""
    from ..app.info import session_info

    try:
        info = session_info(workspace, session)
    except (LookupError, ValueError, FileNotFoundError) as e:
        sys.stderr.write(f"canary info: {e.args[0] if e.args else e}\n")
        return 1
    if json_:
        print(json.dumps(info, indent=2, default=str))
        return 0
    from .log import format_command

    fields = [("Session", info["name"])]
    if parent := info["parent"]:
        fields.append(("Launched by", f"{short_id(parent['job'])} in {parent['session']}"))
    state = info["state"] + ("" if info["returncode"] is None else f", rc {info['returncode']}")
    fields.append(("State", state))
    fields.append(("Started", when(info["started_on"])))
    fields.append(("Finished", when(info["finished_on"])))
    root = info["root_at_creation"]
    fields.append(("Command", format_command(info["argv"] or [], root, str(workspace.root.parent))))
    if info["error"]:
        fields.append(("Error", str(info["error"]).splitlines()[0]))
    outcomes = ", ".join(f"{n} {outcome}" for outcome, n in sorted(info["outcomes"].items()))
    fields.append(("Jobs", f"{info['job_count']}" + (f": {outcomes}" if outcomes else "")))
    print_fields(fields)
    if not info["jobs"]:
        return 0
    rows = [("ID", "NAME", "OUTCOME", "DURATION", "RC", "REASON")]
    for job in info["jobs"]:
        rows.append(run_cells(job, short_id(job["id"]), job["name"]))
        for child in job.get("jobs", []):
            rows.append(run_cells(child, "  " + short_id(child["id"]), child["name"]))
    print()
    print_table(rows)
    print_missing_inputs(info["missing_inputs"])
    return 0


def print_jobs(workspace: "Workspace", jobs: list[str], session: str | None, *, json_: bool) -> int:
    """``canary info -j JOB``: each job, then a row for each of its runs (with *session*,
    its run there), the jobs a batch's run ran indented under it."""
    from ..app.info import job_info

    found: dict[str, dict[str, Any]] = {}
    rc = 0
    for job in jobs:
        try:
            found[job] = job_info(workspace, job, session)
        except (LookupError, ValueError, FileNotFoundError) as e:
            text = str(e.args[0] if e.args else e)
            sys.stderr.write(f"canary info: {text if job in text else f'{job}: {text}'}\n")
            rc = 1
    if json_:
        if found:
            value = found if len(jobs) > 1 else next(iter(found.values()))
            print(json.dumps(value, indent=2, default=str))
        return rc
    for i, info in enumerate(found.values()):
        if i:
            print()
        print(f"{info['name']} ({short_id(info['id'])})")
        parameters = ", ".join(f"{k}={v}" for k, v in info["parameters"].items())
        deps = ", ".join(
            f"{d['name']} ({short_id(d['id'])}" + (f", {d['outcome']})" if d["outcome"] else ")")
            for d in info["dependencies"]
        )
        print_fields(
            [
                ("File", info["file"]),
                ("Keywords", ", ".join(info["keywords"]) or "-"),
                ("Parameters", parameters or "-"),
                ("Timeout", "-" if info["timeout"] is None else f"{info['timeout']:g}"),
                ("Depends on", deps or "-"),
                *[
                    ("Blocked by" if j == 0 else "", blocked_line(b))
                    for j, b in enumerate(info["blocked_by"])
                ],
            ]
        )
        print()
        rows = [("SESSION", "LAUNCHED BY", "OUTCOME", "DURATION", "RC", "REASON")]
        for run in info["runs"]:
            launcher = run["launched_by"]
            by = f"{short_id(launcher['id'])} in {launcher['session']}" if launcher else "-"
            rows.append(run_cells(run, run["session"], by))
            for child in run.get("jobs", []):
                name = f"  {child['name']} ({short_id(child['id'])})"
                rows.append(run_cells(child, name, child["session"]))
        print_table(rows)
        print_missing_inputs(info["missing_inputs"])
    return rc


def blocked_line(job: dict[str, Any]) -> str:
    """A failure upstream: its name, ID and outcome, and the first line of its reason."""
    reason = (job["reason"] or "").splitlines()
    return f"{job['name']} ({short_id(job['id'])}) {job['outcome']}" + (
        f": {reason[0]}" if reason else ""
    )


def print_missing_inputs(items: list[dict[str, Any]]) -> None:
    """Each staged input whose source is gone, after a blank line; nothing if there is none."""
    if not items:
        return
    print("\nMissing inputs:")
    for item in items:
        snapshot = f"  (snapshot: {item['snapshot']})" if item["snapshot"] else ""
        print(f"  {item['name']} ({short_id(item['id'])}): {item['source']}{snapshot}")


def run_cells(run: dict[str, Any], first: str, second: str) -> tuple[str, ...]:
    """A table row of *run*: *first* and *second*, then its outcome, duration, exit code and
    the first line of its reason."""
    reason = (run["reason"] or "").splitlines()
    duration = run["duration"]
    return (
        first,
        second,
        run["outcome"],
        "-" if duration is None or duration < 0 else f"{duration:.2f}",
        "-" if run["exit_code"] is None else str(run["exit_code"]),
        reason[0] if reason else "",
    )


def print_fields(fields: list[tuple[str, str]]) -> None:
    width = max(len(name) for name, _ in fields)
    for name, value in fields:
        print(f"{name:<{width}}  {value}")


def print_table(rows: list[tuple[str, ...]], cut: tuple[int, ...] = (5, 1)) -> None:
    from .log import format_table
    from .log import terminal_width

    print(format_table(rows, width=terminal_width(), cut=cut))


def when(stamp: str | None) -> str:
    """An ISO time *stamp* to the second, or ``-``."""
    return stamp.replace("T", " ")[:19] if stamp else "-"
