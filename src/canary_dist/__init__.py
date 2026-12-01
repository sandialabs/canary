# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import canary
from _canary.cli.run import Run

if TYPE_CHECKING:
    from .batchexec import HPCConnectDistRunner

logger = canary.get_logger(__name__)


class Distributed(canary.CanarySubcommand):
    name = "dist"
    group = "schedulers"
    description = "Manage testing across a distributed pool of machines"

    def setup_parser(self, parser: "canary.Parser") -> None:
        from _canary.app.options import add_arguments

        from . import app
        from .executor import DistributedPoolExecutor

        subparsers = parser.add_subparsers(metavar="", dest="dist_cmd", title="subcommands")

        p = subparsers.add_parser("status", help="Show the status of machines in pool")
        add_arguments(p, app.DistServerOptions)

        p = subparsers.add_parser(
            "run",
            help="Run test cases across the distributed pool",
            description="Batch jobs and run batches remotely across a distributed pool of "
            "machines.",
        )
        Run().setup_parser(p)
        add_arguments(p.add_argument_group("distributed pool execution"), app.DistOptions)

        p = subparsers.add_parser("exec", help="Execute batch on remote machine")
        DistributedPoolExecutor.setup_parser(p)

    def execute(self, args):
        from _canary.app.options import from_namespace

        from . import app
        from .conductor import DistributedPoolConductor
        from .executor import DistributedPoolExecutor
        from .status import print_resource_pool_status

        if args.dist_cmd == "status":
            server = from_namespace(app.DistServerOptions, args).server_url()
            state = DistributedPoolConductor(server_url=server).pool_state()
            print_resource_pool_status(state["database"])
            return 0
        elif args.dist_cmd == "run":
            return app.run(from_namespace(app.DistRunOptions, args))
        elif args.dist_cmd == "exec":
            executor = DistributedPoolExecutor(workspace=args.dist_workspace)
            return executor.run(args)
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

    if hasattr(batch, "hostname") and backend.name == "remote_subprocess":
        return HPCConnectDistRunner(backend)
    return None


@canary.hookimpl(tryfirst=True)
def canary_resource_pool_fill(config: canary.Config) -> dict[str, Any] | None:
    command = config.getoption("dist_cmd")
    if command == "exec":
        workspace = Path(config.getoption("dist_workspace"))
        if not workspace.exists():
            raise ValueError(f"Workspace {workspace} does not exist")
        return fill_local_resource_pool(workspace)
    server = config.getoption("dist_server_url")
    if server is None:
        return None
    return fill_dist_resource_pool(server)


def fill_local_resource_pool(workspace: Path) -> dict[str, Any]:
    """Load the batch-local topology-aware resource pool."""
    f = workspace / "resource_pool.json"
    if not f.exists():
        raise FileNotFoundError(f"Missing batch resource pool file: {f}")
    fd = json.loads(f.read_text())
    return fd["resource_pool"]


def fill_dist_resource_pool(server_url: str) -> dict[str, Any]:
    from .adapter import DistributedResourcePoolAdapter

    dpool = DistributedResourcePoolAdapter(server_url=server_url)
    return dpool.to_resource_pool()
