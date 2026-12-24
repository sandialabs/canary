# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary meta``."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Meta())


class Meta(CanarySubcommand):
    name = "meta"
    group = "discovery"
    description = "Make a meta job, which stands for other jobs (experimental)"
    epilog = """\
examples:

  canary meta create -m 'Reproduce the prior result' baseline mesh_1 mesh_2
  canary meta create -m 'Find what forms the plug' ASB baseline
  canary meta dep add ASB heating
  canary run ASB
  canary annotate -j ASB -r note text='Softening is enough'
  canary info -j ASB
  canary meta mv ASB plug
  canary meta rm plug

A DEP is a job, meta or not (its name or ID), or a tag, which the meta job follows.
"""

    def setup_parser(self, parser: "Parser") -> None:
        sub = parser.add_subparsers(dest="subcommand", metavar="COMMAND", required=True)
        p = sub.add_parser("create", help="Create a meta job")
        p.add_argument("-m", "--message", help="Say what it is for, in a description record")
        p.add_argument("name", metavar="META")
        p.add_argument("deps", nargs="*", metavar="DEP")
        p = sub.add_parser("rm", help="Remove a meta job (not the jobs below it)")
        p.add_argument("name", metavar="META")
        p = sub.add_parser("mv", help="Rename a meta job")
        p.add_argument("name", metavar="META")
        p.add_argument("new", metavar="NEW")
        dep = sub.add_parser("dep", help="Change the jobs a meta job stands for")
        dep_sub = dep.add_subparsers(dest="action", metavar="ACTION", required=True)
        for action, help in (("add", "Add dependencies"), ("rm", "Remove dependencies")):
            p = dep_sub.add_parser(action, help=help)
            p.add_argument("name", metavar="META")
            p.add_argument("deps", nargs="+", metavar="DEP")

    def execute(self, args: argparse.Namespace) -> int:
        from ..app import meta
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()
        with workspace.operation("meta"):
            if args.subcommand == "create":
                meta.create(workspace, args.name, args.message, args.deps)
            elif args.subcommand == "rm":
                meta.delete(workspace, args.name)
            elif args.subcommand == "mv":
                meta.rename(workspace, args.name, args.new)
            elif args.action == "add":
                meta.add(workspace, args.name, args.deps)
            else:
                meta.remove(workspace, args.name, args.deps)
        return 0
