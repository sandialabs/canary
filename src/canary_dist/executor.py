# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os
import threading
from pathlib import Path

import canary

from .batchspec import TestBatch

global_lock = threading.Lock()
logger = canary.get_logger(__name__)


class DistributedPoolExecutor:
    def __init__(self, workspace: str, job: str | None = None) -> None:
        src = canary.config.resource_manager.get_property("source")
        if src != "distributed-checkout":
            raise ValueError(
                f"expected resource manager source to be 'distributed-checkout' but got {src}"
            )
        self.config = TestBatch.loadconfig(workspace)
        self.session: str = self.config["session"]
        self.batch: str = self.config["id"]
        self.workspace = Path(workspace)
        self.jobs: list[str] = []
        if job is not None:
            self.jobs.append(job)
        else:
            self.jobs.extend(job["id"] for job in self.config["jobs"])
        if "CANARY_BATCH_ID" not in os.environ:
            os.environ["CANARY_BATCH_ID"] = self.batch
        elif self.batch != os.environ["CANARY_BATCH_ID"]:
            raise ValueError("env batch id inconsistent with cli batch id")

    def run(self, args: argparse.Namespace) -> int:
        from _canary.app.run import run_batch

        n = len(self.jobs)
        workspace = canary.Workspace.load()
        f = workspace.logs_dir / f"canary.{self.batch[:7]}.log"
        canary.logging.add_handler(canary.logging.json_file_handler(f))
        logger.trace(f"dist exec: batch {self.batch[:7]} session {self.session}")
        logger.info(f"Selected {n} {canary.string.pluralize('test', n)} from batch {self.batch}")
        parent = {"session": self.session, "job": self.batch}
        name = self.config.get("child_session")
        return run_batch(self.jobs, workspace, parent=parent, name=name, workers=args.workers)

    @staticmethod
    def setup_parser(parser: canary.Parser) -> None:
        parser.add_argument(
            "--workers", type=int, help="Run tests in batch using this many workers"
        )
        parser.add_argument(
            "--workspace", dest="dist_workspace", help="The batch's workspace", required=True
        )
