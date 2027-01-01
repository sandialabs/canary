# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""JSON rendering of Canary jobs."""

import dataclasses
import json
import os
from pathlib import Path
from typing import Any

import canary

logger = canary.get_logger(__name__)


@dataclasses.dataclass
class JsonReportRequest:
    jobs: list[canary.Job]
    output: Path
    #: The notes on each job, by its ID, oldest first; ``None`` if they could not be read.
    notes: dict[str, list[Any]] | None = None


class JsonReporter:
    """JSON renderer for Canary reports."""

    default_output = "canary.json"

    def write(self, request: JsonReportRequest) -> Path:
        """Write a JSON report and return the output path."""
        output = request.output
        canary.filesystem.mkdirp(output.parent)

        data: dict[str, object] = {}
        for job in request.jobs:
            record = canary.serialize(job, strict=True)
            if request.notes is not None:
                record["notes"] = request.notes.get(job.id, [])
            data[job.id] = record

        output.write_text(json.dumps(data, indent=2) + "\n")

        rel = os.path.relpath(output, canary.config.invocation_dir)
        logger.info(f"JSON report written to {rel}")
        return output
