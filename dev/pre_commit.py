# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Developer-only ``canary pre-commit`` / ``canary check`` subcommand.

This module is **not** part of the installed canary package.  It lives in the
``dev/`` directory at the repository root and is only loaded by
:class:`_canary.plugins.pluginmanager.CanaryPluginManager` when canary is running from
an editable checkout that has the ``dev/`` directory present next to ``.git/``.

The public surface exposed to canary's plugin system is the
:func:`canary_addcommand` hook implementation in :mod:`dev.__init__`.  This
module contains the full implementation.
"""

import argparse
import datetime
import importlib.resources as ir
import json
import os
import re
import shutil
import site
import subprocess
import sys
from concurrent.futures import Future
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import as_completed
from pathlib import Path
from typing import Any
from typing import Sequence

from _canary.cli.base import CanarySubcommand
from _canary.util import logging
from _canary.util.filesystem import working_dir
from _canary.util.pytest_runner import PytestResult
from _canary.util.pytest_runner import run_pytest_one

stdout: Any = subprocess.PIPE
stderr: Any = subprocess.PIPE

logger = logging.get_logger(__name__)

EXAMPLE_INDEX_FILE = Path("examples") / "index.json"
EXAMPLE_INDEX_KEY = "index"


class Action(argparse.Action):
    """Accumulate single-character flag letters into ``namespace.action``."""

    def __call__(self, parser, namespace, values, option_string=None):
        action = getattr(namespace, "action", set())
        assert option_string is not None
        value = option_string[1:]
        action.add(value)
        namespace.action = action


class Check(CanarySubcommand):
    """Run canary's internal code-quality and pre-commit checks.

    Orchestrates formatting (ruff), lint checking (ruff), type checking (ty or
    mypy), security scanning (bandit), pytest test runs (optionally with
    coverage), Sphinx documentation builds, and version stamping.
    Checks run only from an editable install of the Canary repository.
    """

    name = "pre-commit"
    description = "Run canary's internal checks"
    add_help = False
    aliases = ["check"]

    def setup_parser(self, parser: argparse.ArgumentParser) -> None:
        """Register check flags (-f format, -c lint, -m type, -b bandit, -s semgrep, -u vulture, -p deptry, -k codespell, -t test, etc.)."""
        parser.add_argument(
            "--update-version",
            action="store_true",
            help="Update pyproject.toml project.version and exit without running checks.",
        )
        parser.add_argument(
            "-l", nargs=0, action=Action, help="add missing license headers (default)"
        )
        parser.add_argument("-f", nargs=0, action=Action, help="run ruff format (default)")
        parser.add_argument("-c", nargs=0, action=Action, help="run ruff check (default)")
        parser.add_argument("-m", nargs=0, action=Action, help="run mypy (default)")
        parser.add_argument(
            "-b", nargs=0, action=Action, help="run bandit security checks (default)"
        )
        parser.add_argument(
            "-s", nargs=0, action=Action, help="run semgrep static analysis checks (default)"
        )
        parser.add_argument(
            "-u", nargs=0, action=Action, help="run vulture dead-code checks (default)"
        )
        parser.add_argument(
            "-p", nargs=0, action=Action, help="run deptry dependency checks (default)"
        )
        parser.add_argument(
            "-k", nargs=0, action=Action, help="run codespell spelling checks (default)"
        )
        parser.add_argument("-t", nargs=0, action=Action, help="run pytest (default)")
        parser.add_argument("-C", nargs=0, action=Action, help="run coverage")
        parser.add_argument("-e", nargs=0, action=Action, help="run and check canary examples")
        parser.add_argument("-d", nargs=0, action=Action, help="make docs")
        parser.add_argument(
            "--remove-missing-example-jobs",
            action="store_true",
            help="when updating the example index, also remove indexed jobs missing from the latest session",
        )
        parser.add_argument("--verbose", action="store_true", help="verbose")
        parser.add_argument(
            "--local-packages",
            choices=("yes", "no"),
            default="no" if "VIRTUAL_ENV" in os.environ else "yes",
            dest="use_local_packages",
            help="Add local site-packages to search path when running type checker",
        )

    def execute(self, args: argparse.Namespace) -> int:
        """Run the selected checks and return 0 on success, raising on any failure."""
        global stdout
        global stderr

        if args.verbose:
            stdout = sys.stdout
            stderr = sys.stderr

        root = ir.files("canary").joinpath("../..")
        if not root.joinpath(".git").is_dir():
            raise ValueError("canary pre-commit must be run from an editable install of canary")

        self.root = os.path.normpath(str(root))

        if getattr(args, "update_version", False):
            self.stamp_version()
            logger.info("Version update complete!")
            return 0

        has_example_commands = any(
            (
                "e" in getattr(args, "action", set()),
                getattr(args, "assert_example_results", False),
                getattr(args, "update_example_index", False),
            )
        )

        if not hasattr(args, "action") and not has_example_commands:
            args.action = set("lfcmsupkbt")
        elif not hasattr(args, "action"):
            args.action = set()

        if args.remove_missing_example_jobs and "e" not in args.action:
            raise ValueError("--remove-missing-example-jobs requires -e")

        if shutil.which("ruff") is None and "f" in args.action:
            raise ValueError("ruff must be on PATH to format and check code")
        if shutil.which("ruff") is None and "c" in args.action:
            raise ValueError("ruff must be on PATH to lint check code")
        if shutil.which("bandit") is None and "b" in args.action:
            raise ValueError("bandit must be on PATH to format and check code")
        if shutil.which("semgrep") is None and "s" in args.action:
            logger.warning("semgrep not found on PATH, skipping static analysis")
            args.action.remove("s")
        if shutil.which("vulture") is None and "u" in args.action:
            raise ValueError("vulture must be on PATH to run dead-code checks")
        if shutil.which("deptry") is None and "p" in args.action:
            raise ValueError("deptry must be on PATH to run dependency checks")
        if shutil.which("codespell") is None and "k" in args.action:
            raise ValueError("codespell must be on PATH to run spelling checks")
        if "m" in args.action:
            if shutil.which("ty") is None and shutil.which("mypy") is None:
                raise ValueError("type checking requires ty or mypy be on PATH")
        if "t" in args.action or "C" in args.action:
            if shutil.which("pytest") is None:
                raise ValueError("pytest must be on PATH to test code")
            if shutil.which("coverage") is None and "C" in args.action:
                raise ValueError("coverage must be on PATH to run coverage")

        if "l" in args.action:
            self.add_licenses(args)

        if "f" in args.action:
            self.format_code(args)

        if "c" in args.action:
            self.lint_check_code(args)

        if "b" in args.action and shutil.which("bandit"):
            self.security_check(args)

        if "s" in args.action and shutil.which("semgrep"):
            self.semgrep_check(args)

        if "u" in args.action and shutil.which("vulture"):
            self.vulture_check(args)

        if "p" in args.action and shutil.which("deptry"):
            self.deptry_check(args)

        if "k" in args.action and shutil.which("codespell"):
            self.codespell_check(args)

        if "m" in args.action:
            self.type_check_code(args)

        if "t" in args.action or "C" in args.action:
            self.run_tests(args)

        if "d" in args.action:
            self.make_docs(args)

        if "e" in args.action:
            self.run_examples(args)
            self.update_example_index(args)
            self.assert_example_results(args)

        # All selected checks passed: stamp the date-based version
        # unconditionally.
        if args.action & set("lfcmsupkbtdC"):
            self.stamp_version()

        logger.info("All checks complete!")

        return 0

    def stamp_version(self) -> None:
        """Update ``pyproject.toml`` project.version.

        Defaults to today's ``YY.M.D`` value when *version* is ``None`` or the
        ``--update-version`` sentinel ``"today"`` is supplied.
        """
        today = datetime.date.today()
        version = f"{today.year % 100}.{today.month}.{today.day}"
        update_pyproject_version(Path(self.root), version)

    @staticmethod
    def find_pyt_files(top: str) -> list[str]:
        """Recursively collect ``.pyt`` file paths under *top*."""
        pyt_files: list[str] = []

        for dirname, _, files in os.walk(top):
            pyt_files.extend([os.path.join(dirname, f) for f in files if f.endswith(".pyt")])

        return pyt_files

    def add_licenses(self, args: argparse.Namespace):
        """Add missing SPDX license headers to source, docs, and test trees."""
        with working_dir(self.root):
            pm = logger.progress_monitor(f"[bold]Adding[/] missing license headers in {self.root}")
            for top in ("./src", "./docs", "./tests", "./bin", "./dev"):
                if os.path.isdir(top):
                    add_licenses(top)
            pm.done()

    def format_code(self, args: argparse.Namespace):
        """Run ``ruff format`` over all source, docs, and test trees."""
        with working_dir(self.root):
            pm = logger.progress_monitor(
                f"[bold]Formatting[/] examples in {self.root}/src/canary/docs/examples"
            )
            paths = Check.find_pyt_files("./src/canary/docs/examples")
            ruff("format", *paths)
            ruff("format", "./src/canary")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Formatting[/] examples in {self.root}/docs")
            ruff("format", "./docs")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Formatting[/] tests in {self.root}/tests")
            ruff("format", "./tests")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Formatting[/] source in {self.root}/src")
            ruff("format", "./src")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Formatting[/] dev in {self.root}/dev")
            ruff("format", "./dev")
            pm.done()

    def lint_check_code(self, args: argparse.Namespace):
        """Run ``ruff check --fix`` over all source, docs, and test trees."""
        with working_dir(self.root):
            pm = logger.progress_monitor(
                f"[bold]Linting[/] examples in {self.root}/src/canary/docs/examples"
            )
            paths = Check.find_pyt_files("./src/canary/docs/examples")
            ruff_check(*paths)
            ruff_check("./src/canary/docs")
            ruff_check("./docs")
            ruff_check("./bin")
            paths = Check.find_pyt_files("./docs")
            ruff_check(*paths)
            pm.done()

            pm = logger.progress_monitor(
                f"[bold]Linting[/] examples in {self.root}/docs/source/static"
            )
            ruff_check("./docs/source/static")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Linting[/] tests in {self.root}/tests")
            ruff_check("./tests")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Linting[/] source in {self.root}/src")
            ruff_check("./src")
            pm.done()

            pm = logger.progress_monitor(f"[bold]Linting[/] dev in {self.root}/dev")
            ruff_check("./dev")
            pm.done()

    def security_check(self, args: argparse.Namespace):
        """Run bandit security scan over ``src/``."""
        with working_dir(self.root):
            pm = logger.progress_monitor("[bold]Checking[/] source for security violations")
            bandit("-c", "./pyproject.toml", "-r", "src/")
            pm.done()

    def semgrep_check(self, args: argparse.Namespace):
        """Run Semgrep with Canary's repository-local ruleset."""
        with working_dir(self.root):
            pm = logger.progress_monitor("[bold]Checking[/] source for static analysis violations")
            semgrep("scan", "--config", ".semgrep.yml", "src/", "tests/", "dev/")
            pm.done()

    def vulture_check(self, args: argparse.Namespace):
        """Run Vulture over source and developer tooling with a high-confidence threshold."""
        with working_dir(self.root):
            pm = logger.progress_monitor("[bold]Checking[/] source for dead code")
            vulture("src", "dev", "--min-confidence", "100")
            pm.done()

    def deptry_check(self, args: argparse.Namespace):
        """Run Deptry using repository-local configuration from ``pyproject.toml``."""
        with working_dir(self.root):
            pm = logger.progress_monitor("[bold]Checking[/] dependency declarations")
            deptry(".")
            pm.done()

    def codespell_check(self, args: argparse.Namespace):
        """Run Codespell using repository-local configuration from ``pyproject.toml``."""
        with working_dir(self.root):
            pm = logger.progress_monitor("[bold]Checking[/] spelling")
            codespell(
                "src/_canary",
                "src/canary_amd",
                "src/canary_cdash",
                "src/canary_cmake",
                "src/canary_dist",
                "src/canary_flux",
                "src/canary_git",
                "src/canary_gitlab",
                "src/canary_hpc",
                "src/canary_html",
                "src/canary_json",
                "src/canary_junit",
                "src/canary_markdown",
                "src/canary_nvidia",
                "src/canary_pyt",
                "src/canary_vvtest",
                "dev",
                "README.md",
                "pyproject.toml",
            )
            pm.done()

    def type_check_code(self, args: argparse.Namespace):
        """Run ty or mypy type checking over ``src/``."""
        with working_dir(self.root):
            pm = logger.progress_monitor(f"[bold]Type checking[/] source in {self.root}/src")
            typecheck("./src", use_local_packages=args.use_local_packages == "yes")
            pm.done()

    def run_tests(self, args: argparse.Namespace):
        """Discover and execute pytest suites, optionally with coverage collection."""
        with working_dir(self.root):
            test_paths = discover_test_paths(Path(self.root))

            if not test_paths:
                raise ValueError("No test paths discovered")

            if "t" in args.action:
                results = run_pytests_parallel(Path(self.root), test_paths)
                failed = [r for r in results if not r.ok]

                if failed:
                    for r in failed:
                        if r.stdout:
                            sys.stdout.write(r.stdout)
                        if r.stderr:
                            sys.stderr.write(r.stderr)

                    raise ValueError(
                        f"{len(failed)} pytest runs failed: {', '.join(r.path for r in failed)}"
                    )

            else:
                pm = logger.progress_monitor(f"Running coverage in {self.root}")
                coverage("run")
                pm.done()

                pm = logger.progress_monitor("Combining coverage data files")
                coverage("combine")
                pm.done()

                pm = logger.progress_monitor("Creating coverage report")
                coverage("report")
                coverage("html")
                pm.done()

    def make_docs(self, args: argparse.Namespace):
        """Build Sphinx HTML documentation from ``docs/``."""
        with working_dir(f"{self.root}/docs"):
            logger.info(f"Making documentation in {self.root}/docs")
            make("api-docs")
            make("clean")
            make("html")

    def run_examples(self, args: argparse.Namespace) -> None:
        """Run Canary's packaged examples and report the session return code."""
        with working_dir(self.root):
            pm = logger.progress_monitor(
                f"[bold]Running[/] Canary examples in {self.root}/examples"
            )
            cp = canary("run", "-w", "./examples", check=False)
            pm.done()
            logger.info(f"Examples completed with return code {cp.returncode}")

    def assert_example_results(self, args: argparse.Namespace) -> None:
        """Validate the latest example session against the checked-in example index."""
        with working_dir(self.root):
            pm = logger.progress_monitor(
                "[bold]Asserting[/] example results against examples/index.json"
            )
            run_python(".ci/assert_example_results.py")
            pm.done()

    def update_example_index(self, args: argparse.Namespace) -> None:
        """Add new latest-session jobs to the example index without rewriting old outcomes."""
        with working_dir(self.root):
            pm = logger.progress_monitor(
                "[bold]Updating[/] examples/index.json from the latest session"
            )
            expected_results = load_example_index(EXAMPLE_INDEX_FILE)
            actual_job_outcomes = load_latest_job_outcomes()

            updated_index = dict(expected_results)
            added_jobs: list[str] = []
            removed_jobs: list[str] = []
            mismatched_jobs: dict[str, dict[str, str]] = {}

            for name, outcome in actual_job_outcomes.items():
                if name not in updated_index:
                    updated_index[name] = {"outcome": outcome}
                    added_jobs.append(name)
                elif updated_index[name].get("outcome") != outcome:
                    mismatched_jobs[name] = {
                        "indexed": str(updated_index[name].get("outcome")),
                        "actual": outcome,
                    }

            if args.remove_missing_example_jobs:
                for name in sorted(set(expected_results) - set(actual_job_outcomes)):
                    del updated_index[name]
                    removed_jobs.append(name)

            write_example_index(EXAMPLE_INDEX_FILE, updated_index)
            pm.done()

            logger.info(
                "Example index updated: %d added, %d removed, %d existing outcome mismatch(es) left unchanged",
                len(added_jobs),
                len(removed_jobs),
                len(mismatched_jobs),
            )
            for name in added_jobs:
                logger.info("  [bold]Added[/] %s", name)
            for name in removed_jobs:
                logger.info("  [bold]Removed[/] %s", name)
            for name, spec in sorted(mismatched_jobs.items()):
                logger.warning(
                    "Leaving existing example outcome unchanged for %s (indexed=%s, actual=%s)",
                    name,
                    spec["indexed"],
                    spec["actual"],
                )


def make(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``make`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["make", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def ruff(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``ruff`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["ruff", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def ruff_check(*paths: str, **kwargs) -> subprocess.CompletedProcess:
    """Run ``ruff check --fix`` twice (second pass selects S324) on *paths*."""
    ruff("check", "--fix", *paths, **kwargs)
    return ruff("check", "--fix", "--select", "S324", *paths, **kwargs)


def bandit(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``bandit`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["bandit", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def semgrep(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``semgrep`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["semgrep", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        logger.warning(f"{' '.join(command)} failed!")

    return cp


def vulture(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``vulture`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["vulture", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def deptry(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``deptry`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["deptry", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def codespell(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``codespell`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["codespell", "--toml", "pyproject.toml", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def typecheck(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``ty check`` (preferred) or ``mypy`` with optional extra search paths."""
    use_local_packages: bool = bool(kwargs.pop("use_local_packages", True))

    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command: list[str]

    if ty := shutil.which("ty"):
        command = [ty, "check", *args]

        if use_local_packages:
            d = Path(site.getusersitepackages())
            if d.exists():
                command.insert(2, f"--extra-search-path={d}")

        d = Path(str(ir.files("hpc_connect"))).parent
        if d.name == "src" and d.exists():
            command.insert(2, f"--extra-search-path={d}")

    else:
        command = ["mypy", *args]

    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def pytest(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``pytest`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["pytest", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def run_pytests_parallel(
    root: Path,
    test_paths: Sequence[str],
    *,
    max_workers: int | None = None,
    pytest_args: tuple[str, ...] = (),
) -> list[PytestResult]:
    """Run pytest concurrently over multiple paths using a process pool."""
    results: list[PytestResult] = []

    with ProcessPoolExecutor(max_workers=max_workers or os.cpu_count()) as ex:
        futures: dict[Future, str] = {}

        for p in test_paths:
            ap = os.path.abspath(p)
            rp = os.path.relpath(ap, root)
            logger.info(f"[bold]Submitting[/] tests in ./{rp} to pytest")
            fut = ex.submit(run_pytest_one, str(root), str(p), pytest_args)
            futures[fut] = str(p)

        for fut in as_completed(futures):
            res = fut.result()
            results.append(res)
            logger.info(
                f"[bold]Finished[/] pytest: {res.path} ({res.elapsed_s:.1f}s) rc={res.returncode}"
            )

    return results


def coverage(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``coverage`` with the given arguments, raising on non-zero exit."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = ["coverage", *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def canary(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run ``canary`` with the given arguments."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    check = bool(kwargs.pop("check", True))
    command = ["canary", *args]
    cp = subprocess.run(command, **kwargs)

    if check and cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def run_python(*args: str, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run the current Python interpreter with the given arguments."""
    kwargs["stdout"] = stdout
    kwargs["stderr"] = stderr
    kwargs["encoding"] = "utf-8"

    command = [sys.executable, *args]
    cp = subprocess.run(command, **kwargs)

    if cp.returncode != 0:
        if cp.stdout:
            sys.stdout.write(cp.stdout)  # ty: ignore[no-matching-overload]
        if cp.stderr:
            sys.stderr.write(cp.stderr)  # ty: ignore[no-matching-overload]
        raise ValueError(f"{' '.join(command)} failed!")

    return cp


def load_example_index(path: Path) -> dict[str, dict[str, str]]:
    """Load ``examples/index.json`` and return its job mapping."""
    data = json.loads(path.read_text())
    index = data.get(EXAMPLE_INDEX_KEY)
    if not isinstance(index, dict):
        raise ValueError(f"{path}: {EXAMPLE_INDEX_KEY} must be an object")

    normalized: dict[str, dict[str, str]] = {}
    for fullname, spec in index.items():
        if not isinstance(spec, dict):
            raise ValueError(f"{path}: {fullname!r} must map to an object")
        outcome = spec.get("outcome")
        if not isinstance(outcome, str) or not outcome:
            raise ValueError(f"{path}: {fullname!r} must define a non-empty outcome")
        normalized[fullname] = {"outcome": outcome}

    return normalized


def write_example_index(path: Path, index: dict[str, dict[str, str]]) -> None:
    """Write the normalized example index with stable formatting."""
    ordered_index = {name: index[name] for name in sorted(index)}
    path.write_text(json.dumps({EXAMPLE_INDEX_KEY: ordered_index}, indent=2, sort_keys=True) + "\n")


def load_latest_job_outcomes() -> dict[str, str]:
    """Query the latest Canary session and return ``fullname -> outcome``."""
    cp = canary("query", "jobs", "--session", "latest", "--terse")
    jobs = json.loads(cp.stdout)
    if not isinstance(jobs, list):
        raise ValueError("canary query jobs --session latest --terse did not return a list")

    outcomes: dict[str, str] = {}
    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError("canary query jobs returned a non-object job entry")
        fullname = job.get("fullname")
        status = job.get("status")
        if not isinstance(fullname, str) or not fullname:
            raise ValueError("canary query jobs returned a job with invalid fullname")
        if not isinstance(status, dict):
            raise ValueError(f"canary query jobs returned invalid status for {fullname!r}")
        outcome = status.get("outcome")
        if not isinstance(outcome, str) or not outcome:
            raise ValueError(f"canary query jobs returned invalid outcome for {fullname!r}")
        outcomes[fullname] = outcome

    return outcomes


def add_licenses(path: str) -> None:
    """Recursively add missing license headers under *path*.

    Skips ``third_party`` and ``TestResults`` trees.
    """
    for dirname, dirs, files in os.walk(path):
        if dirname.endswith(("third_party", "TestResults")):
            del dirs[:]
            continue
        for file in files:
            if file.endswith((".py", ".pyt", ".vvt", ".cmake", ".sh")):
                add_python_license(os.path.join(dirname, file))
            elif file.endswith(".rst"):
                add_rst_license(os.path.join(dirname, file))


def add_python_license(file: str) -> None:
    """Prepend the ``#``-style SPDX license header if absent (after any shebang)."""
    license = (
        "# Copyright NTESS. See COPYRIGHT file for details.\n#\n# SPDX-License-Identifier: MIT\n\n"
    )
    with open(file) as fh:
        content = fh.read()
    if "# Copyright NTESS" in content:
        return
    logger.info(f"[bold]Adding[/] license to {file}")
    with open(file, "w") as fh:
        if content.startswith("#!"):
            lines = content.splitlines(keepends=True)
            fh.write(lines[0])
            fh.write(license)
            fh.write("".join(lines[1:]))
        else:
            fh.write(license)
            fh.write(content)


def add_rst_license(file: str) -> None:
    """Prepend the reStructuredText-comment SPDX license header if absent."""
    license = (
        ".. Copyright NTESS. See COPYRIGHT file for details.\n\n   SPDX-License-Identifier: MIT\n\n"
    )
    with open(file) as fh:
        content = fh.read()
    if ".. Copyright NTESS" in content:
        return
    logger.info(f"[bold]Adding[/] license to {file}")
    with open(file, "w") as fh:
        fh.write(license)
        fh.write(content)


def update_pyproject_version(root: Path, version: str) -> None:
    """Rewrite the ``version`` field in ``pyproject.toml``'s ``[project]`` table."""
    file = root / "pyproject.toml"

    if not file.exists():
        raise FileNotFoundError(file)

    text = file.read_text()
    lines = text.splitlines(keepends=True)

    project_header_re = re.compile(r"^\s*\[project\]\s*(?:#.*)?$")
    table_header_re = re.compile(r"^\s*\[[^\]]+\]\s*(?:#.*)?$")
    version_re = re.compile(r"""^(\s*version\s*=\s*)(["'])(.*?)(\2)(.*)$""")

    in_project = False
    saw_project = False
    replaced = False
    old_version: str | None = None

    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        ending = line[len(body) :]

        if project_header_re.match(body):
            in_project = True
            saw_project = True
            continue

        if in_project and table_header_re.match(body):
            break

        if not in_project:
            continue

        if match := version_re.match(body):
            old_version = match.group(3)
            quote = match.group(2)
            lines[i] = f"{match.group(1)}{quote}{version}{quote}{match.group(5)}{ending}"
            replaced = True
            break

    if not saw_project:
        raise ValueError(f"{file}: missing [project] table")

    if not replaced:
        raise ValueError(f"{file}: missing project.version")

    file.write_text("".join(lines))
    logger.info(f"[bold]Updated[/] pyproject.toml version: {old_version} -> {version}")


#: In-tree plugins that are not entry points; their tests must be listed explicitly.
OPT_IN_PLUGINS = ("canary_amd", "canary_git", "canary_nvidia")


def discover_test_paths(root: Path) -> tuple[str, ...]:
    """Return pytest paths for Canary core plus registered Canary extensions."""
    import importlib.metadata as importlib_metadata
    import importlib.resources as importlib_resources

    from _canary.plugins.hookspec import project_name

    root = root.resolve()

    paths: list[str] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        if not path.is_dir():
            return

        resolved = path.resolve()
        key = str(resolved)

        if key in seen:
            return

        seen.add(key)
        try:
            p = resolved.relative_to(root).as_posix()
        except ValueError:
            p = str(resolved)
        paths.append(p)

    # Core repository tests are not an entry-point package.
    add(root / "tests")

    # In-tree extensions via the old candidate mechanism.
    for name, module in canary_entry_point_modules(root).items():
        for path in entry_point_test_candidates(root, module):
            if path.is_dir():
                add(path)

    # In-tree extensions that are opt-in (``-p NAME``) and so have no entry point.
    for module in OPT_IN_PLUGINS:
        add(root / "src" / module / "tests")

    # Out-of-tree extensions: use importlib.resources + .canary-ext-tests marker.
    for ep in importlib_metadata.entry_points(group=project_name):
        try:
            pkg_name = ep.value.split(".")[0]
            pkg_files = importlib_resources.files(pkg_name)
        except (ModuleNotFoundError, TypeError, ValueError):
            continue

        try:
            tests_path = pkg_files.joinpath("tests")
            marker = tests_path.joinpath(".canary-ext-tests")
            if not marker.is_file():
                continue
        except (TypeError, FileNotFoundError, NotADirectoryError):
            continue

        try:
            real_tests = Path(str(tests_path))
            add(real_tests)
        except Exception as exc:
            logger.debug("Could not add tests for %s: %s", ep.name, exc)

    logger.info("[bold]Discovered[/] %d pytest path(s):", len(paths))
    for p in paths:
        logger.info("  • %s" % p)
    return tuple(paths)


def canary_entry_point_modules(root: Path) -> dict[str, str]:
    """Return ``{entry_point_name: module}`` for the ``canary`` entry-point group."""
    import importlib.metadata as importlib_metadata

    from _canary.plugins.hookspec import project_name

    modules: dict[str, str] = {}

    for ep in importlib_metadata.entry_points(group=project_name):
        if ep.module:
            modules[str(ep.name)] = ep.module

    return modules


def entry_point_test_candidates(root: Path, module: str) -> tuple[Path, ...]:
    """Return candidate test directory paths for a canary entry-point module."""
    parts = module.split(".")
    top_package = parts[0]

    return (root / "src" / top_package / "tests", root / "src" / Path(*parts) / "tests")
