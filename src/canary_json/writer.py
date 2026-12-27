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
    #: The notes on each job, by its ID, oldest first.
    notes: dict[str, list[dict[str, Any]]] = dataclasses.field(default_factory=dict)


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
            data[job.id] = {**record, "notes": request.notes.get(job.id, [])}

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
