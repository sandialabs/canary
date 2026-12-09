# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Run one job of ``canary flux run`` in its Flux allocation:
``python3 -m canary_flux.exec JOB_DIR``.

``canary flux run`` submits this for each job, and it is how to rerun a job by hand to
debug it.  Everything comes from *JOB_DIR*, which ``canary flux run`` wrote:

- ``job.json``: the job, its session and the workspace;
- ``environment.json``: the environment variables the job runs with;
- ``config.json``: the job's configuration, the session's with ``exec_prefix`` put back.
  Its configuration, plugins, options and pool are used as written; nothing on this
  machine or in this shell adds to them.
"""

import argparse
import json
import os
from pathlib import Path

#: The file in a job directory that names the job, its session and the workspace.
JOB_FILE = "job.json"

#: The file in a job directory that holds the environment the job runs with.
ENVIRONMENT_FILE = "environment.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m canary_flux.exec",
        description="Run the canary flux run job in JOB_DIR (internal: flux run submits it)",
    )
    parser.add_argument("job_dir", metavar="JOB_DIR", help="The job's directory")
    args = parser.parse_args(argv)
    return run_job_dir(args.job_dir)


def run_job_dir(path: str | os.PathLike[str]) -> int:
    """Run the job in the directory *path* and return its exit code."""
    from _canary.app import lifecycle

    job_dir = Path(path).absolute()
    if not job_dir.joinpath(JOB_FILE).is_file():
        raise ValueError(f"{str(path)!r} is not a canary flux job directory (it has no {JOB_FILE})")
    record = json.loads(job_dir.joinpath(JOB_FILE).read_text())
    environ = json.loads(job_dir.joinpath(ENVIRONMENT_FILE).read_text())
    for name, value in environ.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    os.chdir(record["workspace"])
    ctx = lifecycle.resume(job_dir / "config.json")
    try:
        lifecycle.start(ctx)
        from .app import exec_job

        return exec_job(record["job"], record["session"])
    finally:
        lifecycle.shutdown(ctx)


if __name__ == "__main__":
    from _canary.main import run_entry_point

    raise SystemExit(run_entry_point(main))
