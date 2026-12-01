# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import argparse
import os
import threading
from pathlib import Path

import hpc_connect

import canary

from .batchspec import TestBatch

global_lock = threading.Lock()
logger = canary.get_logger(__name__)


class CanaryHPCExecutor:
    def __init__(self, *, workspace: str, backend: str, job: str | None = None) -> None:
        # Backend is used for launching only; the resource pool comes from
        # resource_pool.json, so options here do not re-derive the CPU pool.
        from . import backend_options

        self.backend: hpc_connect.Backend = hpc_connect.get_backend(backend, **backend_options())
        cfg = TestBatch.loadconfig(workspace)
        src = canary.config.resource_manager.get_property("source")
        if src != "hpc-batch":
            raise ValueError(f"expected resource manager source to be 'hpc-batch' but got {src}")
        self.session: str = cfg["session"]
        self.batch: str = cfg["id"]
        assert workspace == cfg["workspace"]
        self.workspace = Path(cfg["workspace"])
        self.jobs: list[str] = []
        if job is not None:
            self.jobs.append(job)
        else:
            self.jobs.extend(job["id"] for job in cfg["jobs"])
        if "CANARY_BATCH_ID" not in os.environ:
            os.environ["CANARY_BATCH_ID"] = self.batch
        elif self.batch != os.environ["CANARY_BATCH_ID"]:
            raise ValueError("env batch id inconsistent with cli batch id")

    def run(self, args: argparse.Namespace) -> int:
        from _canary.app.run import run_batch

        n = len(self.jobs)
        logger.info(f"Selected {n} {canary.string.pluralize('test', n)} from batch {self.batch}")
        workspace = canary.Workspace.load(start=self.workspace)
        logger.trace(
            f"hpc exec: batch {self.batch[:7]} session {self.session} backend {self.backend.name}"
        )
        f = workspace.logs_dir / f"canary.{self.batch[:7]}.log"
        canary.logging.add_handler(canary.logging.json_file_handler(f))
        return run_batch(self.jobs, self.session, workspace)

    @staticmethod
    def setup_parser(parser: canary.Parser) -> None:
        parser.add_argument(
            "--workers", type=int, help="Run tests in batch using this many workers"
        )
        parser.add_argument("--backend", dest="hpc_backend", help="The HPC connect backend name")
        parser.add_argument("--job", dest="hpc_case", help="Run only this job")
        parser.add_argument(
            "--workspace", dest="hpc_workspace", help="The batch's workspace", required=True
        )
