# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import math
import os
import platform
import sys
from pathlib import Path

import canary

EXACT = 2 / math.pi
TOLERANCE = 1e-3


@canary.hookimpl
def canary_runtest_start(case: canary.Job) -> None:
    n = case.spec.parameters["n"]
    case.add_note(
        f"midpoint rule for the integral of sin(pi x) on [0, 1], {n} elements; "
        f"the absolute error must be below {TOLERANCE}",
        author="analysis",
    )
    modules = os.environ.get("LOADEDMODULES", "none")
    case.add_note(
        f"python {platform.python_version()} ({sys.executable}), modules: {modules}",
        author="analysis",
    )


@canary.hookimpl
def canary_runtest_finish(case: canary.Job) -> None:
    result = Path("result.json")
    if not result.exists():
        return
    error = abs(json.loads(result.read_text())["integral"] - EXACT)
    verdict = "pass" if error < TOLERANCE else "fail"
    case.add_measurement("analysis.error", error, replace=True)
    case.add_measurement("analysis.verdict", verdict, replace=True)
    case.add_note(f"error {error:.2e}: {verdict}", author="analysis")


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    # Session hooks see every job of the session, not only the ones in this directory.
    errors = {
        job.spec.parameters["n"]: job.measurements.data["analysis.error"]
        for job in session.jobs
        if "analysis.error" in job.measurements.data
    }
    if len(errors) < 2:
        return
    coarse, fine = min(errors), max(errors)
    order = math.log(errors[coarse] / errors[fine]) / math.log(fine / coarse)
    session.add_measurement("analysis.order", round(order, 2))
