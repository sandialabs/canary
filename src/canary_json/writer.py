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
    notes: dict[str, list[dict[str, Any]]] | None = None
    #: The notes elsewhere that refer to each job, by its ID; ``None`` if they could not be read.
    mentions: dict[str, list[dict[str, Any]]] | None = None


class JsonReporter:
    """JSON renderer for Canary reports."""

    default_output = "canary.json"

    def write(self, request: JsonReportRequest) -> Path:
        """Write a JSON report and return the output path."""
        output = request.output
        canary.filesystem.mkdirp(output.parent)

        tmp = output.with_name(f".{output.name}.tmp-{os.getpid()}")

        data: dict[str, object] = {}
        for job in request.jobs:
            record = canary.serialize(job, strict=True)
            if request.notes is not None:
                record["notes"] = request.notes.get(job.id, [])
            if request.mentions is not None:
                record["mentions"] = request.mentions.get(job.id, [])
            data[job.id] = record

        try:
            with open(tmp, "w") as fh:
                json.dump(data, fh, indent=2)
                fh.write("\n")
            os.replace(tmp, output)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        rel = os.path.relpath(output, canary.config.invocation_dir)
        logger.info(f"JSON report written to {rel}")
        return output
