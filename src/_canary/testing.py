# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Testing utilities for canary's own test suite.

Provides ``CanaryCommand`` (a callable wrapper for ``python -m canary`` sub-commands),
random test-file/job-spec/job generators (``generate_random_test_files``,
``generate_random_jobspecs``, ``generate_random_jobs``), and
``generate_spec_names`` for computing expected parameterized spec IDs.
"""

import io
import os
import random
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Iterable

from . import config as _config_module

if TYPE_CHECKING:
    from .cli.argparsing import Parser
    from .core.job import Job
    from .core.jobspec import JobSpec

#: What ``_canary.config`` holds before any test touches it (see :func:`reset_config`).
_CONFIG_MODULE_NAMES = frozenset(_config_module.__dict__)


class CanaryCommand:
    """Callable wrapper that runs a canary sub-command via ``python -m canary``.

    Attributes:
        command_name: The canary sub-command to invoke (e.g. ``"run"``).
        default_args: Arguments prepended to every call.
        in_process: Run in this process (:func:`run_in_process`) rather than a subprocess.
    """

    def __init__(self, command_name: str, *, in_process: bool = False) -> None:
        self.command_name = command_name
        self.default_args: list[str] = []
        self.in_process = in_process

    def add_default_args(self, *args: str) -> None:
        """Append ``args`` to the list of default arguments for every call.

        Args:
            *args: Additional command-line arguments to prepend.
        """
        self.default_args.extend(args)

    def __call__(self, *args: str, **kwargs: Any) -> subprocess.CompletedProcess:
        """Invoke the canary sub-command with ``args`` and return the completed process.

        Keyword Args:
            env: Environment dict to use (defaults to a copy of ``os.environ``).
            cpus: Request the pool's CPUs (``-r cpus=N``).
            gpus: Request the pool's GPUs (``-r gpus=N``).
            debug: If ``True``, pass ``-d`` to the canary invocation.

        Returns:
            ``subprocess.CompletedProcess`` result of the invocation.
        """
        env: dict[str, str] = {}
        if "env" in kwargs:
            env.update(kwargs.pop("env"))
        else:
            env.update(os.environ)
        env.pop("CANARYCFG64", None)
        env.pop("CANARYCFGFILE", None)
        env["CANARY_DISABLE_KB"] = "1"

        cpus: int = -1
        if "cpus" in kwargs:
            cpus = int(kwargs.pop("cpus"))
        if "_CANARY_TESTING_CPUS" in env:
            # Environment variable takes precedence
            cpus = int(env.pop("_CANARY_TESTING_CPUS"))

        gpus: int = -1
        if "gpus" in kwargs:
            gpus = int(kwargs.pop("gpus"))
        if "_CANARY_TESTING_GPUS" in env:
            # Environment variable takes precedence
            gpus = int(env.pop("_CANARY_TESTING_GPUS"))

        cmd: list[str] = [sys.executable, "-m", "canary"]
        if kwargs.pop("debug", False):
            cmd.append("-d")
        if cpus > 0:
            cmd.extend(["-r", f"cpus={cpus}"])
        if gpus > 0:
            cmd.extend(["-r", f"gpus={gpus}"])
        cmd.extend(self.default_args)
        cmd.append(self.command_name)
        cmd.extend(args)
        if not self.in_process:
            return subprocess.run(cmd, env=env, **kwargs)
        cwd = kwargs.pop("cwd", None) or os.getcwd()
        text = any(kwargs.pop(k, None) for k in ("text", "universal_newlines", "encoding"))
        check = kwargs.pop("check", False)
        kwargs.pop("capture_output", None)
        kwargs.pop("stdout", None)
        merge = kwargs.pop("stderr", None) == subprocess.STDOUT
        if kwargs:
            raise TypeError(f"not supported in process: {', '.join(kwargs)}")
        ran = run_in_process(cwd, *cmd[3:], env=env)
        out: str | bytes = ran.stdout
        err: str | bytes | None = ran.stderr
        if merge:  # not interleaved as a real stderr=STDOUT would be
            out, err = ran.stdout + ran.stderr, None
        if not text:
            out = out.encode() if isinstance(out, str) else out
            err = err.encode() if isinstance(err, str) else err
        cp: subprocess.CompletedProcess[Any] = subprocess.CompletedProcess(
            ran.args, ran.returncode, stdout=out, stderr=err
        )
        if check:
            cp.check_returncode()
        return cp


def cli_parser() -> "Parser":
    """Canary's command-line parser, with every loaded plugin's commands and options."""
    from . import config
    from .cli.argparsing import make_argument_parser

    parser = make_argument_parser()
    config.pluginmanager.hook.canary_addcommand(parser=parser)
    config.pluginmanager.hook.canary_addoption(parser=parser)
    return parser


def reset_config() -> None:
    """Install a fresh configuration singleton, as a new canary process would have."""
    import types

    from . import config

    # ``_canary.config`` serves attributes (get, set, invocation_dir, ...) via a module
    # __getattr__ proxy that forwards to the live Config singleton.  Tests that
    # monkeypatch these names leave real module attributes behind (monkeypatch restores
    # them as real attributes bound to a now-stale Config), which would shadow the proxy
    # for later tests.  Submodules bound by later imports stay.
    for name, value in list(config.__dict__.items()):
        if name not in _CONFIG_MODULE_NAMES and not isinstance(value, types.ModuleType):
            del config.__dict__[name]
    config._config = config.config.Config()


def run_in_process(
    cwd: str | os.PathLike[str], *args: str, env: dict[str, str] | None = None
) -> "subprocess.CompletedProcess[str]":
    """``canary *args`` run in this process, as ``python -m canary`` would run it in *cwd*.

    *env*, if given, is the command's whole environment (as for ``subprocess.run``).

    For tests whose subject is what a command does, not that it runs in its own process.
    Keep real subprocesses for signals, process cleanup and environment isolation.
    Process-wide state a command sets (configuration, logging, color, workspace
    override, cwd, environment, ``sys.argv``) is reset before and restored after.
    """
    import contextlib

    from . import main as canary_main
    from .config import config as config_mod
    from .util import logging
    from .util import rich
    from .workspace import workspace

    saved_cwd, saved_argv, saved_env = os.getcwd(), sys.argv, os.environ.copy()
    saved_invocation_dir = config_mod.invocation_dir
    out, err = io.StringIO(), io.StringIO()
    try:
        os.chdir(cwd)
        if env is not None:
            os.environ.clear()
            os.environ.update(env)
        os.environ.pop("CANARYCFG64", None)
        os.environ.pop("CANARYCFGFILE", None)
        os.environ["CANARY_DISABLE_KB"] = "1"
        config_mod.invocation_dir = os.getcwd()
        reset_config()
        canary_main.reraise = False
        workspace._override_workspace_dir = None
        rich.set_color_when(os.getenv("COLOR_WHEN", "auto"))
        sys.argv = ["canary", *args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            # Handlers bind sys.stderr when made; make them inside the redirect.
            logging.clear_handlers()
            logging.setup_logging()
            logging.set_level(logging.INFO)
            try:
                returncode = canary_main.console_main()
            except SystemExit as e:
                returncode = e.code if isinstance(e.code, int) else 1
            finally:
                logging.clear_handlers()
    finally:
        os.chdir(saved_cwd)
        sys.argv = saved_argv
        os.environ.clear()
        os.environ.update(saved_env)
        config_mod.invocation_dir = saved_invocation_dir
        workspace._override_workspace_dir = None
        logging.setup_logging()
        reset_config()
    return subprocess.CompletedProcess(
        ["canary", *args], returncode, stdout=out.getvalue(), stderr=err.getvalue()
    )


def generate_random_jobs(
    root: Path, count: int = 10, max_params: int = 3, max_rows: int = 5
) -> list["Job"]:
    """Generate a list of random ``Job`` objects for testing.

    Creates random test files under ``root/tests``, collects and generates
    specs, then wraps each spec in a ``Job`` with appropriate dependencies.

    Args:
        root: Base directory for the generated session.
        count: Number of test files to generate.
        max_params: Maximum number of parameters per test.
        max_rows: Maximum number of parameter rows per test.

    Returns:
        List of ``Job`` objects in topological order.
    """
    from .core.execspace import ExecutionSpace
    from .core.job import Dependency
    from .core.job import Job
    from .core.jobspec_graph import make_spec_graph

    session = root / "session"
    lookup: dict[str, Job] = {}
    jobs: list[Job] = []
    specs = generate_random_jobspecs(
        root=root, count=count, max_params=max_params, max_rows=max_rows
    )
    graph = make_spec_graph(specs)
    for spec in graph.topo_order():
        deps = [Dependency(job=lookup[d.spec.id], when=d.when) for d in spec.dependencies]
        space = ExecutionSpace(root=session, path=spec.exec_dir, session=session.name)
        job: Job = Job(spec=spec, workspace=space, dependencies=deps)
        lookup[spec.id] = job
        jobs.append(job)
    return jobs


def generate_random_jobspecs(
    root: Path, count: int = 10, max_params: int = 3, max_rows: int = 5
) -> list["JobSpec"]:
    """Generate a list of random ``JobSpec`` objects for testing.

    Writes random ``.pyt`` test files under ``root/tests`` and runs the
    collector and generator to produce specs.

    Args:
        root: Base directory under which ``tests/`` is created.
        count: Number of test files to generate.
        max_params: Maximum parameter count per test.
        max_rows: Maximum number of parameter rows per test.

    Returns:
        List of ``JobSpec`` objects.
    """
    from .generation.collect import Collector
    from .generation.generate import Generator

    generate_random_test_files(
        root / "tests", count=count, max_params=max_params, max_rows=max_rows
    )
    collector = Collector()
    collector.add_scanpath((root / "tests").as_posix(), [])
    generators = collector.run()
    generator = Generator(generators, workspace=root, on_options=[])
    specs = generator.run()
    return specs


def generate_random_test_files(
    root: Path, count: int = 10, max_params: int = 3, max_rows: int = 5, _with_deps: bool = True
) -> None:
    """Generate a random Canary test suite for performance testing."""

    PARAM_NAMES: list[str] = ["a", "b", "c", "x", "y", "z"]
    KEYWORDS: list[str] = ["fast", "long", "spam", "eggs", "ham"]

    def chunked(seq: list[str], size: int) -> Iterable[list[str]]:
        for i in range(0, len(seq), size):
            yield seq[i : i + size]

    root.mkdir(parents=True, exist_ok=True)
    filenames: list[str] = []
    for i in range(count):
        name = f"test_{i:06d}.pyt"
        filenames.append(name)

    cache: list[str] = []
    for group in chunked(filenames, 1_000):
        for fname in group:
            name = Path(fname).stem

            num_params = random.randint(1, max_params)
            num_rows = random.randint(1, max_rows)

            names = sorted(random.sample(PARAM_NAMES, num_params))
            params = {n: list(range(num_rows)) for n in names}

            kws = random.sample(KEYWORDS, random.randint(0, 3))
            deps = []
            if cache and random.random() < 0.2:
                dep = cache.pop(0)
                deps = [dep]

            cache.append(name)
            fp = io.StringIO()
            fp.write("#/usr/bin/env python3\n")
            fp.write("import canary_pyt\n")
            if kws:
                fp.write(f"canary_pyt.directives.keywords({', '.join(repr(kw) for kw in kws)})\n")
            if params:
                p_names = ",".join(params.keys())
                p_values = list(zip(*params.values()))
                fp.write(f"canary_pyt.directives.parameterize('{p_names}', {p_values})\n")
                cache.extend(generate_spec_names(name, p_names, p_values))

            if deps:
                fp.write("\n".join(f"canary_pyt.directives.depends_on({dep!r})" for dep in deps))

            (root / fname).write_text(fp.getvalue())


def generate_spec_names(family: str, arg_names: str, values: list[tuple[Any, ...]]) -> list[str]:
    """Compute the expected parameterized spec IDs for a test family.

    Args:
        family: Base test family name.
        arg_names: Comma-separated parameter names.
        values: List of value tuples, one per parameterization row.

    Returns:
        List of spec name strings in the form ``family.name=v.name=v...``.

    Raises:
        ValueError: If the number of names does not match the length of any value tuple.
    """
    param_names = [n.strip() for n in arg_names.split(",")]
    if any(len(param_names) != len(v) for v in values):
        raise ValueError("Incorrect param name/value shape")
    names: list[str] = []
    for value in values:
        parts = [f"{name}={v}" for name, v in zip(param_names, value)]
        name = f"{family}.{'.'.join(sorted(parts))}"
        names.append(name)
    return names


def journal_differences(root: Path) -> list[str]:
    """How the journal's index of the workspace at *root* differs from its ``results``.

    Each difference is one line, ``JOB SESSION FIELD: results=... journal=...``.  Runs
    write both while the journal is introduced; the suite checks that they agree.
    """
    import json
    import sqlite3

    from .core.job import unnest_measurements
    from .persistence.journal_index import JournalIndex

    db, journal = root / "workspace.sqlite3", root / "journal"
    if not journal.is_dir() or not db.exists():
        return []
    JournalIndex(db, journal).catch_up()
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        results = {(r["spec_id"], r["session"]): r for r in conn.execute("SELECT * FROM results")}
        latest = {(r["spec_id"], r["session"]): r for r in conn.execute("SELECT * FROM job_latest")}
        measurements: dict[tuple, dict[str, Any]] = {}
        for r in conn.execute("SELECT * FROM job_measurements"):
            key = (r["spec_id"], r["session"], r["attempt"])
            measurements.setdefault(key, {})[r["name"]] = json.loads(r["value"])
        records: dict[tuple, set[str]] = {}
        for r in conn.execute("SELECT rid, spec_id, session, attempt FROM job_records"):
            records.setdefault((r["spec_id"], r["session"], r["attempt"]), set()).add(r["rid"])
    finally:
        conn.close()

    # A removed session leaves its records in the journal, and tests that seed results
    # write no session directory; only sessions that have one are compared.
    sessions = (
        {p.name for p in (root / "sessions").iterdir()} if (root / "sessions").is_dir() else set()
    )
    differences: list[str] = []
    for key in sorted(k for k in set(results) | set(latest) if k[1] in sessions):
        label = f"{key[0][:7]} {key[1]}"
        if key not in latest:
            differences.append(f"{label}: in results only")
            continue
        if key not in results:
            differences.append(f"{label}: in the journal only")
            continue
        row, state = results[key], latest[key]
        timekeeper = json.loads(row["timekeeper"] or "{}")
        expected: dict[str, Any] = {
            "phase": row["job_state"],
            "category": row["status_category"],
            "status": row["status_outcome"],
            "reason": row["status_reason"] or None,
            "exit_code": row["status_code"],
        }
        for name in ("submitted", "staged", "started", "stopped", "finished"):
            value = timekeeper.get(f"_{name}", -1.0)
            expected[name] = None if value is None or value < 0 else float(value)
        for name, value in expected.items():
            actual = state[name] or None if name == "reason" else state[name]
            if actual != value:
                differences.append(f"{label} {name}: results={value!r} journal={actual!r}")
        run = (key[0], key[1], state["attempt"])
        mine = unnest_measurements(json.loads(row["measurements"] or "{}"))
        theirs = measurements.get(run, {})
        for name in sorted(set(mine) | set(theirs)):
            if mine.get(name) != theirs.get(name):
                differences.append(
                    f"{label} measurement {name}: results={mine.get(name)!r:.80} "
                    f"journal={theirs.get(name)!r:.80}"
                )
        ids = {r["id"] for r in json.loads(row["records"] or "[]")}
        if ids != records.get(run, set()):
            differences.append(
                f"{label} records: results only {sorted(ids - records.get(run, set()))}, "
                f"journal only {sorted(records.get(run, set()) - ids)}"
            )
    return differences
