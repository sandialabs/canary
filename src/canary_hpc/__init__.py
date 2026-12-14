# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import canary
from _canary.cli.run import Run
from _canary.plugins.user_execspace import add_exec_prefix_option
from _canary.resource_pool.hooks import add_oversubscribe_option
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
    from .conductor import LegacyParserAdapter

    parser.add_argument(
        "--hpc-batch-name",
        dest="hpc_batch_name",
        metavar="TEMPLATE",
        group="canary hpc",
        default="canary.{batch_short_id}",
        help=(
            "Template for the scheduler-visible HPC batch job name. "
            "Expanded with batch fields such as {batch_short_id}. "
            "[alias: -b name=TEMPLATE]"
        ),
    )
    add_hpc_arguments(LegacyParserAdapter(parser))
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
    parser, an argument group, or the ``canary run`` adapter)."""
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
def canary_query_subcommand(subparsers: "argparse._SubParsersAction") -> None:  # type: ignore[type-arg]
    """Register ``canary query batch`` and ``canary query batches``."""
    # ---- batch ----
    p_batch = subparsers.add_parser("batch", help="Query the record of a single HPC batch")
    p_batch.add_argument("batchid", metavar="BATCHID", help="Batch ID (7-char prefix or full UUID)")
    p_batch.add_argument(
        "path", nargs="?", default=".", help="JSON path expression (default: whole document)"
    )
    p_batch.add_argument("--clean", action="store_true", help="Strip __type__ wrappers")
    p_batch.add_argument("--terse", action="store_true", help="Compact single-line JSON")
    p_batch.add_argument(
        "--list",
        dest="list_keys",
        action="store_true",
        help="List queryable child keys at the selected path",
    )
    p_batch.add_argument(
        "--session",
        metavar="SESSION",
        default=None,
        help='Session name, prefix, or "latest" [default: latest]',
    )

    # ---- batches ----
    p_batches = subparsers.add_parser(
        "batches", help="List all batches for a session with job counts and timing"
    )
    p_batches.add_argument(
        "--session",
        metavar="SESSION",
        default="latest",
        help='Session name, prefix, or "latest" [default: latest]',
    )
    p_batches.add_argument(
        "--where",
        metavar="EXPR",
        default=None,
        help=(
            'Filter predicate, e.g. "status.category==PASS" or '
            '"timings.queue_wait>3600" (numeric comparisons supported on timings fields)'
        ),
    )
    p_batches.add_argument("--terse", action="store_true", help="Compact single-line JSON")
    p_batches.add_argument(
        "--progress",
        action="store_true",
        default=False,
        help=(
            "Print a single human-readable progress line instead of the full JSON array, "
            "e.g. '8 batches: 3 done (2 pass, 1 fail) | 2 running | 1 pending | 2 unsubmitted'"
        ),
    )


@canary.hookimpl
def canary_query_execute(args: "argparse.Namespace") -> "int | None":
    """Handle ``canary query batch`` and ``canary query batches``."""
    subcmd = getattr(args, "query_subcmd", None)
    if subcmd == "batch":
        return _exec_query_batch(args)
    if subcmd == "batches":
        return _exec_query_batches(args)
    return None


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
        subparsers = parser.add_subparsers(dest="hpc_cmd", title="subcommands", metavar="")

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

        p = subparsers.add_parser("log", help="Print the batch log")
        p.add_argument(
            "batch_id",
            nargs="?",
            help="Batch ID or prefix [default: the latest batched session's batch, "
            "or a list of its batches if it ran several]",
        )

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
                raise ValueError("canary hpc info: name a backend with --backend")
            print(describe_backend(name))
            return 0
        elif args.hpc_cmd == "log":
            display_batch_log(args.batch_id)
        elif args.hpc_cmd == "help":
            self.extra_help(args)
        else:
            raise ValueError(f"canary hpc: unknown subcommand {args.hpc_cmd!r}")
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


# ---------------------------------------------------------------------------
# canary query batch / batches implementation helpers
# ---------------------------------------------------------------------------


#: A batch's directory is named by the first seven characters of its id, which are hex.
_BATCH_DIR = "[0-9a-f]" * 7


def batches(session_dir: "Path", prefix: str = "") -> "list[tuple[Path, dict]]":
    """The directories of the batches of the session at *session_dir* whose id starts with
    *prefix*, each with what it says of its batch (:func:`~.batchspec.read_batch`): those of
    its batch jobs, and of batches with a ``batch.lock``, in the session or, as earlier
    canaries wrote them, in its ``hpc.batches`` or ``dist.batches``."""
    from .batchspec import read_batch

    head = prefix[:7]
    name = head + _BATCH_DIR[len(head) * len("[0-9a-f]") :]
    folders = (session_dir, session_dir / "hpc.batches", session_dir / "dist.batches")
    found = ((d, read_batch(d)) for folder in folders for d in sorted(folder.glob(name)))
    return [(d, data) for d, data in found if data is not None]


def batch_dirs(session_dir: "Path", prefix: str = "") -> "list[Path]":
    """The directories of :func:`batches`."""
    return [d for d, _ in batches(session_dir, prefix)]


def find_batch_dirs(sessions_dir: "Path", prefix: str) -> "list[Path]":
    """The directories of the batches of every session whose id starts with *prefix*."""
    return [d for session in sorted(sessions_dir.iterdir()) for d in batch_dirs(session, prefix)]


def _resolve_batch_dir(workspace: "Any", session_arg: "str | None", batch_id: str) -> "Path":
    """Return the directory for a specific batch, resolving session if needed."""
    from _canary.app.query_helpers import resolve_session_dir as _resolve_session_dir

    if session_arg is None:
        # Search all sessions for this batch ID prefix.
        candidates = find_batch_dirs(workspace.sessions_dir, batch_id)
        if not candidates:
            raise FileNotFoundError(
                f"No batch matching {batch_id!r} found under {workspace.sessions_dir}"
            )
        return candidates[0]

    session_dir = _resolve_session_dir(workspace, session_arg)
    candidates = batch_dirs(session_dir, batch_id)
    if not candidates:
        raise FileNotFoundError(
            f"No batch matching {batch_id!r} found in session {session_dir.name!r}"
        )
    return candidates[0]


def _exec_query_batch(args: "argparse.Namespace") -> int:
    """Implement ``canary query batch <BATCHID> [path]``."""
    from _canary.app.query_helpers import clean as _clean
    from _canary.util.query_data import list_json_object_paths
    from _canary.util.query_data import print_json
    from _canary.util.query_data import print_query_paths
    from _canary.util.query_data import query_json
    from _canary.workspace.workspace import Workspace

    from .batchspec import read_batch

    workspace = Workspace.load()
    batch_dir = _resolve_batch_dir(workspace, getattr(args, "session", None), args.batchid)
    if (data := read_batch(batch_dir)) is None:
        sys.stderr.write(f"canary query batch: no batch in {batch_dir}\n")
        return 1

    path = getattr(args, "path", ".")

    if getattr(args, "list_keys", False):
        print_query_paths(list_json_object_paths(data, path))
        return 0

    result = query_json(data, path)
    if getattr(args, "clean", False):
        result = _clean(result)
    print_json(result, terse=getattr(args, "terse", False))
    return 0


def _batch_scheduler_state(submitted: float, started: float, stopped: float) -> str:
    """Derive a human-readable scheduler state from batch timekeeper timestamps.

    Returns one of four strings that distinguish states that ``status.category``
    conflates as ``"NONE"``:

    - ``"unsubmitted"`` — canary has not yet dispatched this batch to the
      scheduler (``_submitted`` is unset).
    - ``"pending"`` — submitted to the scheduler, waiting for a node
      (``_submitted`` set, ``_started`` unset).
    - ``"running"`` — executing on the allocated node(s)
      (``_started`` set, ``_stopped`` unset).
    - ``"done"`` — finished (``_stopped`` set); check ``status.category`` for
      the actual pass/fail outcome.
    """
    if stopped > 0:
        return "done"
    if started > 0:
        return "running"
    if submitted > 0:
        return "pending"
    return "unsubmitted"


def _exec_query_batches(args: "argparse.Namespace") -> int:
    """Implement ``canary query batches [--session S] [--where EXPR] [--progress]``."""
    import datetime

    from _canary.app.query_helpers import parse_where as _parse_where
    from _canary.app.query_helpers import resolve_session_dir as _resolve_session_dir
    from _canary.util.query_data import print_json
    from _canary.workspace.workspace import Workspace

    workspace = Workspace.load()
    session_arg = getattr(args, "session", "latest")
    session_dir = _resolve_session_dir(workspace, session_arg)
    batch_data = batches(session_dir)
    if not batch_data:
        if getattr(args, "progress", False):
            sys.stdout.write("0 batches\n")
            return 0
        print_json([], terse=getattr(args, "terse", False))
        return 0

    rows = []
    for batch_dir, data in batch_data:
        # Build a summary row
        tk = data.get("timekeeper", {})
        if isinstance(tk, str):
            try:
                tk = json.loads(tk)
            except Exception:
                tk = {}
        submitted = tk.get("_submitted", -1)
        started = tk.get("_started", -1)
        stopped = tk.get("_stopped", -1)
        total = (stopped - submitted) if submitted > 0 and stopped > 0 else None
        queue_wait = (started - submitted) if submitted > 0 and started > 0 else None
        running = (stopped - started) if started > 0 and stopped > 0 else None

        raw_status = data.get("status", {})
        if isinstance(raw_status, str):
            try:
                raw_status = json.loads(raw_status)
            except Exception:
                raw_status = {}

        sm = data.get("schedule_metadata", {})

        jobs: list[dict[str, str]] = data.get("jobs", [])

        row = {
            "id": data.get("id", batch_dir.name),
            "id_prefix": batch_dir.name,
            "session": data.get("session", session_dir.name),
            "job_count": len(jobs),
            "jobs": jobs,
            "estimated_runtime": data.get("estimated_runtime"),
            "algorithm": sm.get("algorithm"),
            "node_count": sm.get("node_count"),
            "width": sm.get("width"),
            "scheduler_state": _batch_scheduler_state(submitted, started, stopped),
            "status": {
                "category": raw_status.get("category"),
                "outcome": raw_status.get("outcome"),
                "reason": raw_status.get("reason"),
            },
            "timings": {
                "total": round(total, 3) if total is not None else None,
                "queue_wait": round(queue_wait, 3) if queue_wait is not None else None,
                "running": round(running, 3) if running is not None else None,
            },
            "submitted_on": (
                datetime.datetime.fromtimestamp(submitted).isoformat() if submitted > 0 else None
            ),
        }
        rows.append(row)

    # Sort by job count descending so heaviest batches come first.
    rows.sort(key=lambda r: -(r["job_count"] if isinstance(r["job_count"], int) else 0))

    where = getattr(args, "where", None)
    if where:
        predicate = _parse_where(where)
        rows = [r for r in rows if predicate(r)]

    if getattr(args, "progress", False):
        sys.stdout.write(_format_batch_progress(rows) + "\n")
        return 0

    print_json(rows, terse=getattr(args, "terse", False))
    return 0


def _format_batch_progress(rows: list[dict]) -> str:
    """Format a compact one-line progress summary from a list of batch rows.

    Example outputs::

        8 batches: 3 done (2 pass, 1 fail) | 2 running | 1 pending | 2 unsubmitted
        4 batches: 4 done (4 pass)
        6 batches: 0 done | 2 running | 1 pending | 3 unsubmitted
    """
    total = len(rows)
    counts: dict[str, int] = {"unsubmitted": 0, "pending": 0, "running": 0, "done": 0}
    pass_count = 0
    fail_count = 0

    for r in rows:
        state = r.get("scheduler_state", "unsubmitted")
        counts[state] = counts.get(state, 0) + 1
        if state == "done":
            cat = (r.get("status") or {}).get("category", "")
            if isinstance(cat, str) and cat.upper() == "PASS":
                pass_count += 1
            else:
                fail_count += 1

    batch_word = "batch" if total == 1 else "batches"
    parts: list[str] = []

    done = counts["done"]
    if done:
        done_detail = (
            f"{pass_count} pass" if not fail_count else f"{pass_count} pass, {fail_count} fail"
        )
        parts.append(f"{done} done ({done_detail})")
    else:
        parts.append("0 done")

    for state in ("running", "pending", "unsubmitted"):
        n = counts[state]
        if n:
            parts.append(f"{n} {state}")

    return f"{total} {batch_word}: {' | '.join(parts)}"


def display_batch_log(id: str | None) -> None:
    """Print the log of batch *id* (a prefix), searching every session.

    With no *id*, print the log of the latest batched session's batch if it has only one,
    or else list that session's batch IDs.
    """
    from _canary.util.pager import page
    from _canary.workspace.workspace import Workspace

    workspace = Workspace.load()
    if id is None:
        session, dirs = _latest_session_batches(workspace.sessions_dir)
        if len(dirs) > 1:
            print(f"Session {session} ran {len(dirs)} batches; name one to print its log:")
            for batch_dir in dirs:
                print(f"  canary hpc log {batch_dir.name}")
            return
        d = dirs[0]
    else:
        # Search all sessions for a batch matching the given ID prefix.
        candidates = find_batch_dirs(workspace.sessions_dir, id)
        if not candidates:
            raise FileNotFoundError(
                f"No batch matching {id!r} found under {workspace.sessions_dir}"
            )
        d = candidates[0]
    file = d / "canary-out.txt"
    print(f"{file}:")
    if not file.exists():
        raise FileNotFoundError(file)
    page(file.read_text(), no_pager=canary.config.get("no_pager"))


def _latest_session_batches(sessions_dir: "Path") -> "tuple[str, list[Path]]":
    """The newest session (by name, its start time) that ran batches, and its batch dirs."""
    for session_dir in sorted(sessions_dir.iterdir(), reverse=True):
        if dirs := batch_dirs(session_dir):
            return session_dir.name, dirs
    raise FileNotFoundError(f"No batches found under {sessions_dir}")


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


@canary.hookimpl(specname="canary_runtest_launcher")
def batch_launcher(case: "canary.Job") -> "Launcher | None":
    """The launcher of a batch's job: it submits the batch and waits for it."""
    if not case.spec.runs or "hpc" not in case.spec.attributes:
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
