# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Run one HPC batch on its allocation: ``python3 -m canary_hpc.exec BATCH_DIR``.

The batch's ``submit.sh`` runs this on the compute nodes, and it is how to rerun a batch
by hand to debug it.  Everything comes from *BATCH_DIR*, which ``canary hpc run`` (or
``canary run -b ...``) wrote:

- ``environment.json``: the environment variables the batch runs with;
- ``config.json``: the batch's configuration, a layer over the session's that sets the
  batch's resource pool.  Its configuration, plugins, options and pool are used as
  written; nothing on this machine or in this shell adds to them;
- ``testcase.lock``: the batch's job, which names the jobs it runs and their session.

The jobs run in a new session whose parent is the batch: the one the batch was given when
it was set up, or one named afresh when that session exists (the batch is run again).
"""

import json
import os
from pathlib import Path

#: The file in a batch directory that holds the environment the batch runs with.
ENVIRONMENT_FILE = "environment.json"


def main(argv: list[str] | None = None) -> int:
    from _canary.cli.argparsing import Parser

    parser = Parser(
        prog="python3 -m canary_hpc.exec",
        description="Run the HPC batch in BATCH_DIR (internal: submit.sh runs it)",
    )
    parser.add_argument("batch_dir", metavar="BATCH_DIR", help="The batch's directory")
    args = parser.parse_args(argv)
    return run_batch_dir(args.batch_dir)


def run_batch_dir(path: str | os.PathLike[str], source: str = "hpc-batch") -> int:
    """Run the batch in the directory *path* and return its exit code.  Its configuration
    must hold the pool its batch runner wrote, whose ``source`` is *source*."""
    from _canary.app import lifecycle

    from .batchspec import read_batch

    batch_dir = Path(path).absolute()
    if read_batch(batch_dir) is None:
        raise ValueError(f"{str(path)!r} is not an HPC batch directory")
    environ = json.loads(batch_dir.joinpath(ENVIRONMENT_FILE).read_text())
    for name, value in environ.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    os.chdir(batch_dir)
    ctx = lifecycle.resume(batch_dir / "config.json")
    try:
        lifecycle.start(ctx)
        return _run(batch_dir, source)
    finally:
        lifecycle.shutdown(ctx)


def _run(batch_dir: Path, source: str) -> int:
    import canary
    from _canary.app.run import run_batch
    from _canary.core.job import EVENTS_FILE
    from _canary.core.jobspec import short_id

    from .batchspec import read_batch

    logger = canary.get_logger(__name__)
    pool = canary.config.resource_manager.get_pool()
    if (found := pool.get_property("source")) != source:
        raise ValueError(f"{batch_dir}: expected a batch resource pool, got one from {found!r}")
    cfg = read_batch(batch_dir)
    assert cfg is not None
    batch: str = cfg["id"]
    if batch != os.environ.get("CANARY_BATCH_ID"):
        raise ValueError(
            f"{batch_dir}: CANARY_BATCH_ID={os.environ.get('CANARY_BATCH_ID')!r} "
            f"does not name the batch, {batch!r}"
        )
    jobs = [job["id"] for job in cfg["jobs"]]
    n = len(jobs)
    logger.info(f"Selected {n} {canary.string.pluralize('test', n)} from batch {batch}")
    workspace = canary.Workspace.load(start=batch_dir)
    logger.trace(
        f"hpc exec: batch {short_id(batch)} session {cfg['session']} "
        f"backend {pool.get_property('backend')}"
    )
    f = batch_dir / EVENTS_FILE
    canary.logging.add_handler(canary.logging.json_file_handler(f))
    workers = canary.config.getoption("hpc_batch_workers") or -1
    parent = {"session": cfg["session"], "job": batch}
    return run_batch(jobs, workspace, parent=parent, name=cfg.get("child_session"), workers=workers)


if __name__ == "__main__":
    from _canary.main import run_entry_point

    raise SystemExit(run_entry_point(main))
