# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse

import canary


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(Slowest())


class Slowest(canary.CanarySubcommand):
    name = "slowest"
    description = "List the slowest jobs of the latest results"
    group = "results"

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_argument("-n", type=int, default=5, help="number of jobs to list")

    def execute(self, args: argparse.Namespace) -> int:
        jobs = canary.Workspace.load().load_jobs()
        jobs.sort(key=lambda job: job.timekeeper.total(), reverse=True)
        for job in jobs[: args.n]:
            print(f"{job.timekeeper.total():8.2f} s  {job.name}")
        return 0
