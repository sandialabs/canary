# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import os
from typing import TYPE_CHECKING
from typing import Any

import canary
from _canary.cli.run import Run

if TYPE_CHECKING:
    from .batchexec import HPCConnectDistRunner

logger = canary.get_logger(__name__)


def parse_tags(value: str) -> list[str]:
    return [tag.strip() for tag in value.split(",") if tag.strip()]


def add_server_argument(parser: Any) -> None:
    """Add the argument of :class:`~canary_dist.app.DistServerOptions`' field."""
    from _canary.app.options import description

    from .app import DistServerOptions

    parser.add_argument(
        "--server-url",
        dest="dist_server_url",
        metavar="URL",
        default=os.getenv("CANARY_DIST_SERVER_URL"),
        help=description(DistServerOptions, "dist_server_url"),
    )


def add_dist_arguments(parser: Any) -> None:
    """Add the arguments of :class:`~canary_dist.app.DistOptions`' fields."""
    from _canary.app.options import description
    from _canary.cli.options import Merge
    from _canary.cli.options import argument_type

    from .app import DistOptions
    from .conductor import export_splitter

    add_server_argument(parser)
    parser.add_argument(
        "--tags",
        dest="dist_tags",
        action=Merge,
        start=list,
        type=argument_type(parse_tags),
        metavar="TAGS",
        help=description(DistOptions, "dist_tags"),
    )
    parser.add_argument(
        "--batch-width",
        dest="dist_batch_width",
        type=int,
        default=8,
        metavar="N",
        help=description(DistOptions, "dist_batch_width"),
    )
    parser.add_argument(
        "--batch-count",
        dest="dist_batch_count",
        type=int,
        metavar="N",
        help=description(DistOptions, "dist_batch_count"),
    )
    parser.add_argument(
        "--batch-duration",
        dest="dist_batch_duration",
        type=argument_type(canary.time.time_in_seconds),
        metavar="T",
        help=description(DistOptions, "dist_batch_duration"),
    )
    parser.add_argument(
        "--batch-exact-estimate",
        dest="dist_batch_exact_estimate",
        action="store_true",
        default=False,
        help=description(DistOptions, "dist_batch_exact_estimate"),
    )
    parser.add_argument(
        "-E",
        "--export",
        dest="dist_export",
        action=Merge,
        start=dict,
        type=argument_type(export_splitter),
        metavar="<variables>|ALL",
        help=description(DistOptions, "dist_export"),
    )


class Distributed(canary.CanarySubcommand):
    name = "dist"
    group = "schedulers"
    description = "Manage testing across a distributed pool of machines"

    def setup_parser(self, parser: "canary.Parser") -> None:
        subparsers = parser.add_subparsers(
            metavar="COMMAND", dest="dist_cmd", required=True, title="subcommands"
        )

        p = subparsers.add_parser("status", help="Show the status of machines in pool")
        add_server_argument(p)

        p = subparsers.add_parser(
            "run",
            help="Run test cases across the distributed pool",
            description="Batch jobs and run batches remotely across a distributed pool of "
            "machines.",
        )
        Run().setup_parser(p)
        add_dist_arguments(p.add_argument_group("distributed pool execution"))

    def execute(self, args):
        from _canary.cli.options import from_namespace

        from . import app
        from .conductor import DistributedPoolConductor
        from .status import print_resource_pool_status

        if args.dist_cmd == "status":
            server = from_namespace(app.DistServerOptions, args).server_url()
            state = DistributedPoolConductor(server_url=server).pool_state()
            print_resource_pool_status(state["database"])
            return 0
        elif args.dist_cmd == "run":
            return app.run(from_namespace(app.DistRunOptions, args))
        return 0


@canary.hookimpl
def canary_capabilities() -> dict[str, Any] | None:
    from _canary.util.query_data import load_query_data

    return load_query_data("canary_dist.data", "capabilities.json")


@canary.hookimpl
def canary_skills() -> dict[str, Any] | None:
    from _canary.util.query_data import load_query_data

    return load_query_data("canary_dist.data", "skills.json")


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--dist-server-url",
        dest="dist_server_url",
        metavar="URL",
        default=os.getenv("CANARY_DIST_SERVER_URL"),
        help="Distributed pool server location (URL). "
        "Defaults to CANARY_DIST_SERVER_URL environment variable, if defined.",
    )
    parser.add_argument(
        "--dist-batch-name",
        dest="dist_batch_name",
        metavar="TEMPLATE",
        default="canary.{batch_short_id}",
        help=(
            "Template for the scheduler-visible distributed batch job name. "
            "Expanded with batch fields such as {batch_short_id}."
        ),
    )


@canary.hookimpl
def canary_addcommand(parser: "canary.Parser") -> None:
    parser.add_command(Distributed())


@canary.hookimpl(tryfirst=True)
def canary_hpc_batch_runner(batch, backend) -> "HPCConnectDistRunner | None":
    from .batchexec import HPCConnectDistRunner
    from .conductor import PREFIX

    return HPCConnectDistRunner(backend) if batch.id.startswith(f"{PREFIX}-") else None


@canary.hookimpl(tryfirst=True)
def canary_resource_pool_fill(config: canary.Config) -> dict[str, Any] | None:
    server = config.getoption("dist_server_url")
    if server is None:
        return None
    return fill_dist_resource_pool(server)


def fill_dist_resource_pool(server_url: str) -> dict[str, Any]:
    from .adapter import DistributedResourcePoolAdapter

    dpool = DistributedResourcePoolAdapter(server_url=server_url)
    return dpool.to_resource_pool()
