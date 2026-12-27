# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import subprocess
import sys
from pathlib import Path

import canary

CODE = Path(__file__).with_name("fem1d.py")


@canary.hookimpl
def canary_runtest_start(case: canary.Job) -> None:
    version = subprocess.run([sys.executable, CODE, "--version"], capture_output=True, text=True)
    parameters = ", ".join(f"{name}={value}" for name, value in case.spec.parameters.items())
    case.add_note(f"{version.stdout.strip()}; parameters: {parameters or 'none'}", author="study")


@canary.hookimpl
def canary_runtest_finish(case: canary.Job) -> None:
    # The working directory is the job's.
    result = Path("result.json")
    if result.exists():
        for name, value in json.loads(result.read_text()).items():
            case.add_measurement(f"fem1d.{name}", value, replace=True)
    solution = Path("solution.bin")
    if solution.exists():
        facts = {"path": solution.name, "bytes": solution.stat().st_size}
        case.add_measurement("fem1d.solution", facts, replace=True)
