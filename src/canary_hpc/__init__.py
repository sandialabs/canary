# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os
from typing import TYPE_CHECKING
from typing import Any

import canary
from _canary.cli.run import Run
from _canary.plugins.user_execspace import add_exec_prefix_option
from _canary.resource_pool.hooks import add_oversubscribe_option
from _canary.stop import UsageError
from _canary.util.rich import bold

from .argparsing import CANARY_HPC_ALLOW_HYPERTHREADING_ENV
from .argparsing import CanaryHPCBatchSpec
from .argparsing import env_flag

if TYPE_CHECKING:
    import hpc_connect

    from _canary.execution.launcher import Launcher

    from .batchexec import HPCConnectRunner
    from .batchspec import BatchJob


__all__ = ["CanaryHPCBatchSpec", "CanaryHPCConductor"]


def __getattr__(name: str) -> Any:
    # Imported on first use: loading the plugin (as every worker does) need not import them.
    if name == "CanaryHPCConductor":
        from .conductor import CanaryHPCConductor

        return CanaryHPCConductor
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


logger = canary.get_logger(__name__)


def allow_hyperthreading() -> bool:
    """Whether the slurm backend should count hardware threads as CPUs.

    Reads canary config (set by ``--allow-hyperthreading`` / ``-b
    allow_hyperthreading``), falling back to ``$CANARY_HPC_ALLOW_HYPERTHREADING``.
    """
    if canary.config.getoption("hpc_allow_hyperthreading", False):
        return True
    return env_flag(CANARY_HPC_ALLOW_HYPERTHREADING_ENV)


def backend_options() -> dict[str, Any]:
    """Backend options forwarded to ``hpc_connect.get_backend``."""
    options: dict[str, Any] = {}
    if allow_hyperthreading():
        options["allow_hyperthreading"] = True
    return options


@canary.hookimpl
def canary_cmdline_modifyargs(parser: "canary.Parser", args: argparse.Namespace) -> None:
    """Do post-parse HPC argument normalization."""
    backend = getattr(args, "hpc_backend", None)

    if backend is not None and args.command == "run":
        # Run with the HPC conductor.
        args.command, args.hpc_cmd = "hpc", "run"


@canary.hookimpl
def canary_addconfig(config: "canary.Config") -> None:
    # hpc run keeps exec_prefix here, for its batches rather than itself.
    schema = {
        "type": "object",
        "properties": {"exec_prefix": {"type": ["string", "null"]}},
        "additionalProperties": False,
    }
    config.add_section("hpc", schema)


@canary.hookimpl
def canary_addoption(parser: "canary.Parser") -> None:
    from _canary.cli.options import deprecated_action

    from .conductor import RunBatchArguments

    parser.add_argument(
        "--hpc-batch-name",
        dest="hpc_batch_name",
        action=deprecated_action(
            argparse._StoreAction,
            "use -b name=TEMPLATE with canary run, or --batch-name with canary hpc run",
        ),
        help=argparse.SUPPRESS,
    )
    add_hpc_arguments(RunBatchArguments(parser))
    # ``canary hpc run`` builds its own parser, so core run options added by
    # plugins are not inherited; offer the execution prefix explicitly.  The batch's
    # configuration keeps it for the jobs, which run in the batch (canary_hpc.exec).
    add_exec_prefix_option(parser, command="hpc::run")
    add_oversubscribe_option(parser, command="hpc::run")
    # Supplement (do not replace) the base `canary run --timeout` help with the HPC
    # queue type.  `-b queue_timeout=T` remains accepted for backward compatibility
    # but is intentionally NOT advertised as its own option; point users at --timeout.
    try:
        run_parser = parser.get_subparser("run")
    except KeyError:
        run_parser = None
    if run_parser is not None:
        try:
            run_parser.update_argument(
                "--timeout",
                help=f"""%(orig)s\n\n\n
HPC timeout types:\n\n
• type={bold("queue")}, maximum time to wait in the scheduler queue for a batch to
      start before treating it as timed out.  (The deprecated {bold("-b queue_timeout=T")}
      is accepted as an alias for {bold("--timeout queue=T")}.)
""",
            )
        except ValueError:
            # --timeout may not be present in every parser context; best-effort.
            pass


def add_hpc_arguments(parser: Any) -> None:
    """Add the arguments of :class:`~canary_hpc.app.HPCOptions`' fields to *parser* (a
    parser, an argument group, or :class:`.conductor.RunBatchArguments`)."""
    from _canary.app.options import description
    from _canary.cli.options import Merge
    from _canary.cli.options import argument_type

    from .app import HPCOptions
    from .argparsing import CanaryHPCSchedulerArgs
    from .argparsing import _allow_hyperthreading_default

    parser.add_argument(
        "--backend",
        "--scheduler",
        dest="hpc_backend",
        metavar="BACKEND",
        default=os.getenv("CANARY_HPC_BACKEND"),
        help=description(HPCOptions, "hpc_backend"),
    )
    parser.add_argument(
        "--submit-arg",
        "--scheduler-args",
        dest="hpc_submit_args",
        action=Merge,
        start=CanaryHPCSchedulerArgs.defaults,
        type=argument_type(CanaryHPCSchedulerArgs.parse),
        metavar="ARGS",
        help=description(HPCOptions, "hpc_submit_args"),
    )
    parser.add_argument(
        "--batch-spec",
        dest="hpc_batchspec",
        action=Merge,
        start=CanaryHPCBatchSpec.defaults,
        type=argument_type(CanaryHPCBatchSpec.parse),
        metavar="SPEC",
        help=description(HPCOptions, "hpc_batchspec"),
    )
    parser.add_argument(
        "--batch-name",
        dest="hpc_batch_name",
        metavar="TEMPLATE",
        default=argparse.SUPPRESS,
        help=description(HPCOptions, "hpc_batch_name"),
    )
    parser.add_argument(
        "--batch-workers",
        dest="hpc_batch_workers",
        type=int,
        metavar="WORKERS",
        help=description(HPCOptions, "hpc_batch_workers"),
    )
    parser.add_argument(
        "--allow-hyperthreading",
        dest="hpc_allow_hyperthreading",
        action="store_true",
        default=_allow_hyperthreading_default(),
        help=description(HPCOptions, "hpc_allow_hyperthreading"),
    )
    parser.add_argument(
        "--batch-exact-estimate",
        dest="hpc_batch_exact_estimate",
        action="store_true",
        default=False,
        help=description(HPCOptions, "hpc_batch_exact_estimate"),
    )


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(HPC())


@canary.hookimpl
def canary_capabilities() -> dict[str, Any] | None:
    from _canary.util.query_data import load_query_data

    return load_query_data("canary_hpc.data", "capabilities.json")


@canary.hookimpl
def canary_skills() -> dict[str, Any] | None:
    from _canary.util.query_data import load_query_data

    return load_query_data("canary_hpc.data", "skills.json")


class HPC(canary.CanarySubcommand):
    name = "hpc"
    group = "schedulers"
    aliases = ["batch"]
    description = "Manage and run job batches on an HPC scheduler"

    def setup_parser(self, parser: canary.Parser):
        subparsers = parser.add_subparsers(
            dest="hpc_cmd", title="subcommands", metavar="COMMAND", required=True
        )

        p = subparsers.add_parser("run", help="Batch jobs and submit to HPC scheduler")
        Run().setup_parser(p)
        p.update_argument(
            "--timeout",
            help=f"""\n
Slurm timeout types:\n\n
• type={bold("queue")}, maximum time to wait in the slurm queue before treating it as timed out.
""",
        )
        add_hpc_arguments(p.add_argument_group(title="Batched execution options"))

        p = subparsers.add_parser("info", help="Show an HPC backend and its resource pool")
        p.add_argument(
            "--backend",
            dest="hpc_backend",
            metavar="BACKEND",
            default=os.getenv("CANARY_HPC_BACKEND"),
            help="Show this backend [default: $CANARY_HPC_BACKEND]",
        )
        p.add_argument("info_backend", nargs="?", metavar="backend", help="The same as --backend")

        p = subparsers.add_parser("help", help="Additional canary_hpc help topics")
        p.add_argument(
            "--spec",
            default=False,
            action="store_true",
            help="Help on the batch specification syntax",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from _canary.cli.options import from_namespace

        from . import app

        if args.hpc_cmd == "run":
            return app.run(from_namespace(app.HPCRunOptions, args))
        elif args.hpc_cmd == "info":
            name = args.info_backend or args.hpc_backend
            if name is None:
                raise UsageError("canary hpc info: name a backend with --backend")
            print(describe_backend(name))
            return 0
        elif args.hpc_cmd == "help":
            self.extra_help(args)
        return 0

    def extra_help(self, args: argparse.Namespace) -> None:
        if args.spec:
            print(CanaryHPCBatchSpec.helppage())
        return


@canary.hookimpl
def canary_resource_pool_fill(config: canary.Config) -> dict[str, Any] | None:
    """The backend's pool.

    Not ``tryfirst``: a pool another source fills first (``-r``, a configured pool) is
    not the backend's, and ``canary hpc run`` refuses it (:class:`CanaryHPCConductor`).
    A batch (:mod:`canary_hpc.exec`) builds no pool: it runs on the one its configuration
    holds.
    """
    backend = config.getoption("hpc_backend")
    if backend is None:
        return None
    return fill_hpc_resource_pool(backend)


def describe_backend(name: str) -> str:
    """The description of the backend *name* and a summary of the resource pool it gives."""
    import hpc_connect

    backend: hpc_connect.Backend = hpc_connect.get_backend(name, **backend_options())
    lines = [backend.describe().rstrip(), "", "Resource pool:"]
    for node in fill_hpc_resource_pool(name)["nodes"]:
        count = len(node["id"]) if isinstance(node["id"], list) else 1
        counts = []
        for rtype, specs in sorted(node["resources"].items()):
            slots = sum(spec.get("slots", 1) for spec in specs)
            counts.append(
                f"{rtype}={len(specs)}" + (f" ({slots} slots)" if slots != len(specs) else "")
            )
        lines.append(f"  {count} node{'s' if count != 1 else ''}, each with {', '.join(counts)}")
    return "\n".join(lines)


def fill_hpc_resource_pool(b: str) -> dict[str, Any]:
    """Create a topology-aware resource pool representing the HPC backend.

    Node IDs are virtual/backend-local bookkeeping IDs. Canary core does not
    need to know where the scheduler will physically place the job.
    """

    import hpc_connect  # only an HPC run needs it; loading the plugin must stay cheap

    backend: hpc_connect.Backend = hpc_connect.get_backend(b, **backend_options())

    def _canonical_resource_type(rtype: str) -> str:
        return rtype if rtype.endswith("s") else f"{rtype}s"

    def _singular_resource_type(rtype: str) -> str:
        return rtype[:-1] if rtype.endswith("s") else rtype

    def _resource_specs(count: int, *, rtype: str) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        for j in range(count):
            spec: dict[str, Any] = {"id": str(j), "slots": 1}
            if rtype == "gpus":
                spec["properties"] = {"vendor": "UNKNOWN"}
            specs.append(spec)
        return specs

    def _count_per_node(arg: str) -> int:
        nonlocal backend
        try:
            return backend.count_per_node(arg)
        except ValueError:
            try:
                return backend.count_per_node(_singular_resource_type(arg))
            except ValueError:
                return 0

    resource_types = {_canonical_resource_type(rtype) for rtype in backend.resource_types()}
    resource_types.update({"cpus", "gpus"})
    resources: dict[str, list[dict[str, Any]]] = {}
    for rtype in sorted(resource_types):
        resources[rtype] = _resource_specs(_count_per_node(rtype), rtype=rtype)
    # One entry for the backend's identical nodes; the pool has one node per id.
    ids = [str(i) for i in range(backend.node_count)]
    nodes: list[dict[str, Any]] = [{"id": ids, "resources": resources}] if ids else []
    props = {"hpc_backend": backend.name, "source": "canary hpc", "node_count": backend.node_count}
    return {"allow_multinode": True, "additional_properties": props, "nodes": nodes}


class CanaryHPCHooks:
    @staticmethod
    @canary.hookspec(firstresult=True)
    def canary_hpc_batch_runner(
        batch: "BatchJob", backend: "hpc_connect.Backend"
    ) -> "HPCConnectRunner":
        """Return a runner for this batch"""
        raise NotImplementedError

    @staticmethod
    @canary.hookspec
    def canary_hpc_batch_setup(batch: "BatchJob") -> None:
        """Configure a batch before it is submitted to the scheduler.

        Called once per batch after batching is complete and before the batch is
        submitted.  Implementations may inspect the batch (for example
        ``batch.jobs``, ``batch.spec.node_count``, or per-job
        ``job.spec.attributes``) and attach raw scheduler submit options with
        :meth:`BatchJob.add_submit_option`.

        Per-batch options are combined with the global submit arguments
        (``-b option=`` / ``--submit-arg``).  The global (command line) options
        take precedence on conflicting flags.

        canary_hpc does not interpret the option strings; they are passed through
        to the scheduler as-is.
        """


@canary.hookimpl
def canary_addhooks(pluginmanager: "canary.CanaryPluginManager"):
    pluginmanager.add_hookspecs(CanaryHPCHooks)


@canary.hookimpl
def canary_runtests_finish(runner: "canary.Runner") -> None:
    """Journal the jobs each ended batch never started (:func:`.batchspec.record_unstarted`)."""
    batches = [
        job
        for job in runner.jobs
        if job.spec.launches and "hpc" in job.spec.attributes and job.state.is_done()
    ]
    if batches:
        from .batchspec import record_unstarted

        record_unstarted(batches)


@canary.hookimpl(specname="canary_runtest_launcher")
def batch_launcher(case: "canary.Job") -> "Launcher | None":
    """The launcher of a batch's job: it submits the batch and waits for it."""
    if not case.spec.launches or "hpc" not in case.spec.attributes:
        return None
    from .batchspec import BatchLauncher

    return BatchLauncher()


@canary.hookimpl(trylast=True, specname="canary_hpc_batch_runner")
def default_runner(batch: "BatchJob", backend: "hpc_connect.Backend") -> "HPCConnectRunner | None":
    """Default implementation"""
    from .batchexec import HPCConnectBatchRunner

    return HPCConnectBatchRunner(backend)


@canary.hookimpl(specname="canary_addendpoint")
def hpc_endpoints(registry) -> None:
    """``/canary/hpc/run`` (imported here so plain ``canary`` commands never load pydantic)."""
    from .endpoint import hpc_run

    registry.register("/canary/hpc/run", hpc_run, lane="work")
