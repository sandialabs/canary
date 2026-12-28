# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Defines launchers for individual test jobs"""

import os
import shlex
import signal
import subprocess
import threading
import time
from abc import ABC
from abc import abstractmethod
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import Generator
from typing import TextIO

from .. import config
from ..core.error import TestTimedOut
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util import procutil
from ..util.module import load as load_module
from ..util.shell import source_rcfile

if TYPE_CHECKING:
    import psutil

    from ..core.job import Job

logger = logging.get_logger(__name__)
StdErrorT = TextIO | int


class Launcher(ABC):
    @abstractmethod
    def run(self, job: "Job") -> int: ...


class SubprocessLauncher(Launcher):
    def __init__(self, args: list[str] | None = None) -> None:
        self.default_args: list[str] = list(args or [])

    @contextmanager
    def context(self, job: "Job") -> Generator[None, None, None]:
        old_env = os.environ.copy()
        old_cwd = Path.cwd()
        try:
            job.set_runtime_env(os.environ)
            for module in job.spec.modules or []:
                load_module(module)
            for rcfile in job.spec.rcfiles or []:
                source_rcfile(rcfile)
            os.chdir(job.workspace.dir)
            _write_env_json(job)
            yield
        finally:
            os.chdir(old_cwd)
            os.environ.clear()
            os.environ.update(old_env)

    def command(self, job: "Job") -> list[str]:
        """The command line that runs *job*, in its directory and environment."""
        args: list[str] = list(job.spec.command)
        args.extend(self.default_args)
        args.extend(job.script_args)
        if a := job.get_attribute("script_args"):
            args.extend(a)
        if not args:
            raise RuntimeError(f"{job}: not command defined")
        return args

    def stop(self, mp: "MeasuredProcess") -> None:
        """Stop the job's command before it finished."""
        mp.kill_tree()

    def run(self, job: "Job") -> int:
        logger.debug(f"Starting {job.display_name()} on pid {os.getpid()}")
        with self.context(job):
            args = self.command(job)
            job.measurements.add_measurement("command_line", shlex.join(args))
            stdout: TextIO = open(job.stdout, "a")
            stderr: StdErrorT = subprocess.STDOUT if job.stderr is None else open(job.stderr, "a")
            mp = MeasuredProcess(
                lambda: subprocess.Popen(
                    args, stdout=stdout, stderr=stderr, start_new_session=True
                ),
                name=f"{job.short_id}",
                sample_children=False,
            )
            wall_limit = config.timeout_multiplier() * job.timeout
            try:
                mp.start()
                start = time.time()
                deadline = start + wall_limit
                while True:
                    mp.sample_metrics()
                    rc = mp.poll()
                    if rc is not None:
                        job.measurements.update(mp.get_measurements())
                        logger.debug(f"Finished {job.display_name()}")
                        return rc

                    if time.time() > deadline:
                        # kill whole process group (requires start_new_session=True)
                        self.stop(mp)
                        raise TestTimedOut(f"Test exceeded timeout of {wall_limit:.1f} s")

                    mp.wait_for_exit(timeout=0.1)
            finally:
                # Whatever got us here (normal return, timeout, KeyboardInterrupt,
                # SIGTERM converted to an exception, or an unexpected error), the
                # test must not outlive this call.  The test runs in its own
                # session so it never sees terminal signals; reap the whole group.
                try:
                    if mp.popen is not None and mp.poll() is None:
                        logger.debug(f"Terminating still-running test {job.display_name()}")
                        self.stop(mp)
                except BaseException:  # pragma: no cover - never mask the original error
                    logger.debug("Failed to terminate test process", exc_info=True)
                stdout.close()
                if not isinstance(stderr, int):
                    stderr.close()


class MeasuredProcess:
    """
    Wrapper around subprocess.Popen that samples resource usage via psutil.

    Notes:
      - This is *not* a multiprocessing.Process. It's intended to measure the
        actual launched workload PID (e.g., mpiexec/srun) and later can be
        extended to include children.
      - Sampling is explicit: call sample_metrics() from your polling loop.
    """

    def __init__(
        self,
        factory: Callable[[], subprocess.Popen],
        *,
        name: str | None = None,
        sample_children: bool = False,
    ) -> None:
        """
        Args:
            popen_factory: thunk that returns a subprocess.Popen (or compatible) instance.
                          We use a factory so you can prepare args/env/cwd cleanly.
            name: optional name for logging/measurement labeling
            sample_children: if True, include direct+recursive children in aggregates (optional)
        """
        self.name = name or "popen"
        self.sample_children = sample_children

        self.factory = factory
        self.popen: subprocess.Popen | None = None

        self._ps: "psutil.Process | None" = None
        self._start_time: float | None = None
        self.samples: list[dict[str, Any]] = []
        self._exited: threading.Event | None = None

    # --- lifecycle ---------------------------------------------------------

    @property
    def pid(self) -> int | None:
        return None if self.popen is None else self.popen.pid

    @property
    def returncode(self) -> int | None:
        return None if self.popen is None else self.popen.returncode

    def start(self) -> None:
        if self.popen is not None:
            raise RuntimeError("MeasuredProcess.start() called twice")
        self.popen = self.factory()
        self._start_time = time.time()
        import psutil  # here, not at module level: every ``import canary`` loads this module

        try:
            self._ps = psutil.Process(self.popen.pid)
        except Exception as e:
            logger.debug("MeasuredProcess: could not attach psutil to pid=%s: %s", self.pid, e)
            self._ps = None

    def poll(self) -> int | None:
        if self.popen is None:
            raise RuntimeError("MeasuredProcess.poll() called before start()")
        return self.popen.poll()

    def wait(self, timeout: float | None = None) -> int:
        if self.popen is None:
            raise RuntimeError("MeasuredProcess.wait() called before start()")
        return self.popen.wait(timeout=timeout)

    def wait_for_exit(self, timeout: float) -> None:
        """Return when the process exits or after *timeout* seconds, whichever is first.

        ``Popen.wait(timeout=...)`` polls with sleeps that double up to 50 ms, so a short
        test was seen to exit tens of milliseconds late; a thread blocked in ``waitpid``
        wakes as soon as it exits.
        """
        if self.popen is None:
            raise RuntimeError("MeasuredProcess.wait_for_exit() called before start()")
        if self._exited is None:
            popen, exited = self.popen, threading.Event()

            def reap() -> None:
                try:
                    popen.wait()
                except Exception:  # pragma: no cover - the polling loop still sees the exit
                    logger.debug(
                        "MeasuredProcess: wait for pid=%s failed", popen.pid, exc_info=True
                    )
                finally:
                    exited.set()

            threading.Thread(target=reap, name=f"reap-{self.name}", daemon=True).start()
            self._exited = exited
        self._exited.wait(timeout)

    # --- termination -------------------------------------------------------

    def terminate(self) -> None:
        if self.popen is None:
            return
        try:
            self.popen.terminate()
        except Exception as e:
            logger.debug("MeasuredProcess.terminate failed pid=%s: %s", self.pid, e)

    def kill(self) -> None:
        if self.popen is None:
            return
        try:
            self.popen.kill()
        except Exception as e:
            logger.debug("MeasuredProcess.kill failed pid=%s: %s", self.pid, e)

    def kill_tree(self, signum: int = signal.SIGTERM, grace_period: float | None = None) -> None:
        """Terminate the process, its process group and all descendants, then reap it.

        Sends *signum* to the whole tree, waits up to *grace_period* seconds
        (default :func:`~_canary.util.procutil.kill_grace_period`), escalates to
        ``SIGKILL`` and finally waits on the child so no zombie is left.
        """
        if self.popen is None:
            return
        pid = self.pid
        if pid is None:
            return
        try:
            procutil.kill_session_leader(pid, sig=signum, grace=grace_period)
        except Exception as e:  # pragma: no cover - fall back to direct kill
            logger.debug("kill_tree(%s) failed: %s", pid, e)
            self.kill()
        try:
            self.popen.wait(timeout=5.0)
        except Exception as e:  # pragma: no cover
            logger.debug("wait after kill_tree failed pid=%s: %s", pid, e)

    def shutdown(self, signum: int, grace_period: float | None = None) -> None:
        """Best-effort: send `signum` to the whole process tree, then SIGKILL if still alive."""
        if self.popen is None:
            return
        self.sample_metrics()
        self.kill_tree(signum, grace_period)

    # --- measurement API ---------------------------------------------------

    def _collect_one(self, p: "psutil.Process") -> dict[str, Any] | None:
        import psutil

        try:
            with p.oneshot():
                mem = p.memory_info()
                return {
                    "cpu_percent": p.cpu_percent(),
                    "memory_rss_mb": mem.rss / (1024 * 1024),
                    "memory_vms_mb": mem.vms / (1024 * 1024),
                    "num_threads": p.num_threads(),
                }
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return None
        except Exception as e:
            logger.debug("MeasuredProcess metric read failed pid=%s: %s", getattr(p, "pid", "?"), e)
            return None

    def sample_metrics(self) -> None:
        """
        Append a sample dict to self.samples. Safe to call frequently.
        """
        if self._ps is None:
            return

        now = time.time()

        # Base process
        base = self._collect_one(self._ps)
        if base is None:
            return

        sample: dict[str, Any] = {"timestamp": now, **base}

        # Optional: children aggregation (off by default)
        if self.sample_children:
            try:
                children = self._ps.children(recursive=True)
            except Exception:
                children = []

            rss = base["memory_rss_mb"]
            vms = base["memory_vms_mb"]
            cpu = base["cpu_percent"]
            thr = base.get("num_threads", 0)

            nchildren = 0
            for ch in children:
                chm = self._collect_one(ch)
                if not chm:
                    continue
                nchildren += 1
                rss += chm["memory_rss_mb"]
                vms += chm["memory_vms_mb"]
                cpu += chm["cpu_percent"]
                thr += chm.get("num_threads", 0)

            sample["children"] = nchildren
            sample["cpu_percent_tree"] = cpu
            sample["memory_rss_mb_tree"] = rss
            sample["memory_vms_mb_tree"] = vms
            sample["num_threads_tree"] = thr

        self.samples.append(sample)

    def get_measurements(self) -> dict[str, Any]:
        """
        Summarize collected samples into min/max/ave by key.
        """
        duration = time.time() - self._start_time if self._start_time else 0.0
        measurements: dict[str, Any] = {"duration": duration, "samples": len(self.samples)}
        if not self.samples:
            return measurements

        # Keys we know we might emit
        keys = set().union(*(s.keys() for s in self.samples))
        keys.discard("timestamp")

        for k in sorted(keys):
            vals = [s[k] for s in self.samples if isinstance(s.get(k), (int, float))]
            if not vals:
                continue
            measurements[k] = {"min": min(vals), "max": max(vals), "ave": sum(vals) / len(vals)}
        return measurements


@hookimpl(trylast=True, specname="canary_runtest_launcher")
def default_job_launcher(case: "Job") -> Launcher:
    return SubprocessLauncher()


def _write_env_json(job: "Job") -> None:
    """Write the current ``os.environ`` to ``env.json`` in the job workspace.

    Called from :meth:`SubprocessLauncher.context` immediately after
    :meth:`~_canary.core.job.Job.set_runtime_env` has injected the job's variables
    into ``os.environ`` -- capturing the environment the test subprocess will
    inherit.  Written best-effort; failures are logged at DEBUG and do not
    affect job execution.

    The file lives in the test's working directory, which is commonly on a
    shared filesystem, published as a CI artifact, or linked into reports, so:

    * values of secret-looking variables (tokens, passwords, keys, ...; see
      :func:`_canary.util.envtransport.is_secret_name`) are replaced with
      ``<redacted>``, and
    * the file is created with mode ``0600``.

    Set ``CANARY_ENV_JSON=0`` to disable writing it altogether.

    The file is a plain ``{"VAR": "value", ...}`` JSON object, queryable via
    ``canary query -j ID env`` or ``canary query -j ID env.KEY``.
    """
    import json as _json

    from ..util.envtransport import redact
    from ..util.misc import boolean

    if not boolean(os.getenv("CANARY_ENV_JSON", "1")):
        return
    try:
        path = job.workspace.joinpath("env.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):  # pragma: no cover - non-POSIX
            pass
        with os.fdopen(fd, "w") as fh:
            _json.dump(redact(dict(os.environ)), fh, sort_keys=True, indent=2)
    except Exception:
        logger.debug("Failed to write env.json for %s", job.short_id, exc_info=True)
