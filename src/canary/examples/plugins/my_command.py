# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse

import canary


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(MyCommand())


class MyCommand(canary.CanarySubcommand):
    name = "my-command"
    description = "My custom command"

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_plugin_argument("--my-option")

    def execute(self, args: argparse.Namespace) -> int:
        print(f"I am running my command with my-option={args.my_option}")
        return 0
