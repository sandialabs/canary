# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary run`` subcommand for discovering and executing test suites."""

import argparse
import re
import typing
from typing import TYPE_CHECKING
from typing import Any

from ..plugins.hookspec import hookimpl
from ..util.rich import bold
from ..util.time import time_in_seconds
from ..workspace.view import ViewMode
from ..workspace.view import ViewOnly
from ..workspace.view import ViewWhen
from .add import add_generation_arguments
from .base import CanarySubcommand
from .select import add_selection_arguments

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Run())


class Run(CanarySubcommand):
    """Find tests from a path specification, create a workspace if needed, and execute them.

    Its arguments are :class:`~_canary.app.run.RunOptions`'.  Plugin commands that run
    tests (``canary hpc run``, ...) add the same arguments with :meth:`setup_parser` and
    run with :func:`_canary.app.run.run`.
    """

    name = "run"
    group = "execution"
    description = "Find and run tests from a pathspec"
    epilog = "See canary help --pathspec for help on the path specification"

    def setup_parser(self, parser: "Parser") -> None:
        parser.set_defaults(banner_default=True)
        add_run_arguments(parser)
        parser.add_argument(
            "pathspec",
            action=PathspecAndScriptArgs,
            nargs=argparse.REMAINDER,
            metavar="pathspec [--] [user args...]",
            help="Test file[s] or directories to search, a tag or an expression of tags (TAG, 'TAG1 or TAG2 and not TAG3'), or test ids "
            "[default: the workspace's tests that have not passed]. "
            "See 'canary help --pathspec' for help on the path specification",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from .options import from_namespace

        return app.run(from_namespace(app.RunOptions, args))


RESOURCES = "resource control"


def add_run_arguments(parser: "Parser") -> None:
    """Add the arguments of :class:`~_canary.app.run.RunOptions`' fields but ``pathspec``
    and ``script_args``, which :class:`Run` adds as one positional."""
    from ..app.options import description
    from ..app.run import RunOptions
    from ..app.run import StrategyType
    from ..workspace.view import ViewSettings
    from .options import Merge
    from .options import add_removed_option
    from .options import argument_type
    from .options import deprecated_action

    add_generation_arguments(parser)
    add_selection_arguments(parser)
    add_removed_option(parser, "--tag", replacement="canary tag NAME PATH", nargs=1)
    parser.add_argument(
        "--only",
        dest="only",
        choices=typing.get_args(StrategyType),
        help=description(RunOptions, "only"),
    )
    parser.add_argument(
        "--include-downstream",
        dest="include_downstream",
        action="store_true",
        default=False,
        help=description(RunOptions, "include_downstream"),
    )
    parser.add_argument(
        "--fail-fast",
        dest="fail_fast",
        action="store_true",
        default=False,
        help=description(RunOptions, "fail_fast"),
    )
    parser.add_argument(
        "--empty-ok",
        dest="empty_ok",
        action="store_true",
        default=False,
        help=description(RunOptions, "empty_ok"),
    )
    parser.add_argument(
        "--copy-all-resources",
        dest="copy_all_resources",
        action="store_true",
        default=False,
        help=description(RunOptions, "copy_all_resources"),
    )
    parser.add_argument(
        "--view",
        dest="view",
        action=Merge,
        start=ViewSettings,
        type=argument_type(parse_view),
        metavar="key=value",
        help=description(RunOptions, "view"),
    )
    resources = parser.get_group(RESOURCES)
    resources.add_argument(
        "--workers", dest="workers", type=int, metavar="N", help=description(RunOptions, "workers")
    )
    resources.add_argument(
        "--timeout",
        dest="timeout",
        action=Merge,
        start=dict,
        type=argument_type(parse_timeout),
        metavar="type=T",
        help=description(RunOptions, "timeout"),
    )
    style: dict[str, Any] = dict(
        dest="console_style", start=dict, type=argument_type(parse_style), metavar="key=value"
    )
    parser.add_argument(
        "--style", action=Merge, help=description(RunOptions, "console_style"), **style
    )
    parser.add_argument(
        "-s",
        action=deprecated_action(Merge, "use --style"),
        help=argparse.SUPPRESS,
        default=argparse.SUPPRESS,
        **style,
    )
    parser.add_argument(
        "-w", dest="wipe", action="store_true", default=False, help=description(RunOptions, "wipe")
    )
    parser.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=False,
        help=description(RunOptions, "dry_run"),
    )


def parse_timeout(value: str) -> dict[str, float]:
    """``type=T`` (``T`` a duration such as ``40s`` or ``1h20m``) as ``{type: seconds}``."""
    if match := re.search(r"^(\*|[\w-]+)[:=](.*)$", value):
        key = match.group(1).lower().replace("-", "_")
        return {"all" if key == "*" else key: time_in_seconds(match.group(2))}
    raise ValueError(f"Incorrect timeout spec: {value}, expected 'type=value'")


def _choices(value: str, choices: dict[str, tuple[str, ...] | None]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in value.split(","):
        if not item.strip():
            continue
        key, sep, arg = item.partition("=")
        if not sep or not arg:
            raise ValueError(f"expected key=value, got {item!r}")
        if key not in choices:
            raise ValueError(f"unknown key {key!r}; choose from {', '.join(choices)}")
        allowed = choices[key]
        if allowed is not None and arg not in allowed:
            raise ValueError(f"unknown {key} {arg!r}; choose from {', '.join(allowed)}")
        out[key] = arg
    return out


def parse_view(value: str) -> dict[str, str]:
    """``key=value,...`` settings of the results view (see :class:`~_canary.workspace.view.ViewSettings`)."""
    return _choices(
        value,
        {
            "mode": typing.get_args(ViewMode),
            "only": typing.get_args(ViewOnly),
            "when": typing.get_args(ViewWhen),
            "name": None,
        },
    )


def parse_style(value: str) -> dict[str, Any]:
    """``key=value`` console style: ``live={yes,no}``, ``name={short,long}``."""
    style: dict[str, Any] = _choices(value, {"live": ("yes", "no"), "name": ("short", "long")})
    if "live" in style:
        style["live"] = style["live"] == "yes"
    return style


class PathspecAndScriptArgs(argparse.Action):
    """Store the pathspec, reading job IDs from stdin for ``-``, and the script arguments after
    ``--``."""

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        from .scope import expand_stdin

        values = list(values or [])  # ty: ignore[invalid-argument-type]
        end = values.index("--") if "--" in values else len(values)
        pathspec = values[:end]
        if option := next((v for v in pathspec if v.startswith("-") and v != "-"), None):
            parser.error(f"{option}: options go before the paths")
        if "-" in pathspec:
            try:
                pathspec = expand_stdin(pathspec, "-")
            except ValueError as e:
                parser.error(str(e))
        setattr(namespace, self.dest, pathspec)
        namespace.script_args = values[end + 1 :]


def pathspec_help() -> str:
    """The help text of the pathspec (``canary help --pathspec``)."""
    pathspec_help = """\
pathspec syntax:

  pathspec [-- ...]

  new test sessions:
%(path)s                                   scan path recursively for test generators
%(file)s                                   use this test generator
%(file)s::%(case)s                             run only test case(s) %(case)s generated by file
%(glob)s                                   expand a filesystem glob, then scan each match
%(git)s@path                               find tests under git version control at path

  examples:
canary run path                        scan path for tests to run
canary run 'tests/**/foo'              expand to matching directories, then scan them recursively
canary run 'tests/**/foo/*.pyt'        expand to matching files using file_root before the first glob
canary run f.pyt::f.np=4.n=8           run only test case f.np=4.n=8 generated by f.pyt
canary run f.pyt::f.np=4               run the cases of family f that have np=4
canary run root:sub/f.pyt::f.np=4      same, with root as the file_root
canary run 7yral9i                     rerun test job with hash 7yral9i
canary run base                        rerun the job base
canary run -                           rerun the jobs whose IDs are on stdin, one per line
canary run ./base                      scan the path base, if a tag or job has that name too
canary run smoke                       run the tests tagged smoke (canary tag ... smoke)
canary run smoke or gpu and not long   run the tests tagged smoke, and those tagged gpu but not long
canary run FAILED or STALE             run the jobs whose latest result is that

  glob semantics:
Wildcarded filesystem pathspecs use Python glob semantics (%(stars)s, %(qmark)s, %(brackets)s,
%(starstar)s). The file_root is the literal directory prefix before the first globbed component.

  test case selectors:
%(case)s is family[.p1=v1[.p2=v2...]]: a case matches when its family matches and each
given parameter equals the case's value.  Parameter order does not matter; omitted
parameters match any value.  Upstream dependencies of selected cases are also run.
If the file is also given without a selector (or via a parent directory), all of its
cases run.  Selectors are also accepted in testpaths files (see 'canary help --pathfile').

  script arguments:
Any argument following the %(sep)s separator is passed directly to each test script's command line.
""" % {
        "file": bold("file"),
        "glob": bold("glob/pattern"),
        "path": bold("path"),
        "git": bold("git"),
        "stars": bold("*"),
        "qmark": bold("?"),
        "brackets": bold("[]"),
        "starstar": bold("**"),
        "sep": bold("--"),
        "case": bold("case"),
    }
    return pathspec_help


def pathfile_help() -> str:
    """Return the help text for the ``-f`` pathspec-file option."""
    text = """\
pathspec file schema syntax:

  {
"description": str,   (optional; e.g. how the list was derived)
"testpaths": [
  {
    "root": str,
    "paths": [str]        (optional)
  }
]
  }

  root is resolved relative to the file's directory; paths are files,
  directories, or glob patterns under root.  Omit paths (or set it to
  null or []) to scan all of root.  A file path may end in a test case
  selector, file::family.p1=v1.p2=v2, to run only the named case(s); see
  'canary help --pathspec'.  Every root and path must exist:
  canary reports all missing entries and stops before running."""
    return text
