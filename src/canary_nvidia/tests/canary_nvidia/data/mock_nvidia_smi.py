# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Realistic, deterministic ``nvidia-smi`` mocks for the canary_nvidia tests.

This module lives in ``data/`` so pytest does not collect it.  Tests load it by
path.  A *scenario* maps the ``nvidia-smi`` argument string to a response::

    {"-L": {"rc": 0, "stdout": "...", "stderr": ""}, ...}

The same scenario drives the in-process runner used by unit tests and the
standalone fake ``nvidia-smi`` executable used by end-to-end ``canary run``
tests (see :func:`write_fake_nvidia_smi`).
"""

import dataclasses
import json
import os
import stat
import subprocess
import sys
import uuid as uuidlib
from pathlib import Path
from typing import Any

QUERY = "--query-gpu=index,uuid,name,driver_version,mig.mode.current --format=csv,noheader,nounits"
LEGACY_QUERY = "--query-gpu=index,uuid,name --format=csv,noheader,nounits"
DRIVER_QUERY = "--query-gpu=driver_version --format=csv,noheader,nounits"
LIST = "-L"
XML = "-q -x"

_NS = uuidlib.UUID("6f1a9c3e-0000-4000-8000-00000000ca7a")


def gpu_uuid(seed: str) -> str:
    return f"GPU-{uuidlib.uuid5(_NS, 'gpu:' + seed)}"


def mig_uuid(parent: str, device_index: int) -> str:
    return f"MIG-{uuidlib.uuid5(_NS, f'mig:{parent}:{device_index}')}"


@dataclasses.dataclass
class Mig:
    profile: str
    gi: int
    ci: int


@dataclasses.dataclass
class Gpu:
    name: str
    mig: str = "[N/A]"  # "Enabled", "Disabled", "[N/A]"
    devices: list[Mig] = dataclasses.field(default_factory=list)
    seed: str = ""
    pci: str = ""

    def uuid(self, index: int) -> str:
        return gpu_uuid(self.seed or f"{index}:{self.name}")


def ok(stdout: str) -> dict[str, Any]:
    return {"rc": 0, "stdout": stdout, "stderr": ""}


def fail(rc: int, stderr: str) -> dict[str, Any]:
    return {"rc": rc, "stdout": "", "stderr": stderr}


def scenario(gpus: list[Gpu], driver: str = "570.133.20") -> dict[str, dict[str, Any]]:
    """Build mocked outputs for --query-gpu, -L and -q -x."""
    query: list[str] = []
    legacy: list[str] = []
    listing: list[str] = []
    xml_gpus: list[str] = []
    for i, gpu in enumerate(gpus):
        uuid = gpu.uuid(i)
        query.append(f"{i}, {uuid}, {gpu.name}, {driver}, {gpu.mig}")
        legacy.append(f"{i}, {uuid}, {gpu.name}")
        listing.append(f"GPU {i}: {gpu.name} (UUID: {uuid})")
        mig_xml: list[str] = []
        for d, dev in enumerate(gpu.devices):
            listing.append(f"  MIG {dev.profile:<13} Device {d:>2}: (UUID: {mig_uuid(uuid, d)})")
            mig_xml.append(
                "\t\t\t<mig_device>\n"
                f"\t\t\t\t<index>{d}</index>\n"
                f"\t\t\t\t<gpu_instance_id>{dev.gi}</gpu_instance_id>\n"
                f"\t\t\t\t<compute_instance_id>{dev.ci}</compute_instance_id>\n"
                "\t\t\t\t<device_attributes><shared><multiprocessor_count>14"
                "</multiprocessor_count><copy_engine_count>1</copy_engine_count>"
                "</shared></device_attributes>\n"
                "\t\t\t\t<fb_memory_usage><total>4864 MiB</total><used>13 MiB</used>"
                "</fb_memory_usage>\n"
                "\t\t\t</mig_device>"
            )
        mig_block = (
            "\t\t<mig_devices>\n" + "\n".join(mig_xml) + "\n\t\t</mig_devices>"
            if mig_xml
            else "\t\t<mig_devices>None</mig_devices>"
        )
        current = gpu.mig.strip("[]")
        pci = gpu.pci or f"00000000:{0x07 + 0x10 * i:02X}:00.0"
        xml_gpus.append(
            f'\t<gpu id="{pci}">\n'
            f"\t\t<product_name>{gpu.name}</product_name>\n"
            "\t\t<mig_mode>\n"
            f"\t\t\t<current_mig>{current}</current_mig>\n"
            f"\t\t\t<pending_mig>{current}</pending_mig>\n"
            "\t\t</mig_mode>\n"
            f"{mig_block}\n"
            f"\t\t<uuid>{uuid}</uuid>\n"
            f"\t\t<minor_number>{i}</minor_number>\n"
            "\t</gpu>"
        )
    cuda = "12.8" if driver.startswith("57") else "12.4"
    xml = (
        '<?xml version="1.0" ?>\n'
        '<!DOCTYPE nvidia_smi_log SYSTEM "nvsmi_device_v12.dtd">\n'
        "<nvidia_smi_log>\n"
        "\t<timestamp>Sat Dec  5 03:40:00 2026</timestamp>\n"
        f"\t<driver_version>{driver}</driver_version>\n"
        f"\t<cuda_version>{cuda}</cuda_version>\n"
        f"\t<attached_gpus>{len(gpus)}</attached_gpus>\n"
        + "\n".join(xml_gpus)
        + "\n</nvidia_smi_log>\n"
    )
    return {
        QUERY: ok("\n".join(query) + "\n"),
        DRIVER_QUERY: ok("".join(f"{driver}\n" for _ in gpus)),
        LEGACY_QUERY: ok("\n".join(legacy) + "\n"),
        LIST: ok("\n".join(listing) + "\n"),
        XML: ok(xml),
    }


class Runner:
    """In-process replacement for ``subprocess.run`` that records calls."""

    def __init__(self, responses: dict[str, dict[str, Any]]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, args: list[str]) -> "subprocess.CompletedProcess[str]":
        key = " ".join(args[1:])
        self.calls.append(key)
        if key not in self.responses:
            return subprocess.CompletedProcess(args, 6, "", f"mock: unknown arguments {key!r}")
        r = self.responses[key]
        if r.get("raise"):
            raise OSError(r["raise"])
        if r.get("timeout"):
            raise subprocess.TimeoutExpired(args, 60)
        return subprocess.CompletedProcess(args, r["rc"], r["stdout"], r["stderr"])


_EXECUTABLE = """\
import json, os, sys
key = " ".join(sys.argv[1:])
log = os.environ.get("FAKE_NVIDIA_SMI_LOG")
if log:
    with open(log, "a") as fh:
        fh.write(key + "\\n")
with open(os.environ["FAKE_NVIDIA_SMI_SCENARIO"]) as fh:
    responses = json.load(fh)
r = responses.get(key)
if r is None:
    sys.stderr.write("Invalid combination of input arguments\\n")
    sys.exit(2)
sys.stdout.write(r["stdout"])
sys.stderr.write(r["stderr"])
sys.exit(r["rc"])
"""


def write_fake_nvidia_smi(directory: Path, responses: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Install a fake ``nvidia-smi`` in ``directory``; return env vars to use it."""
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "nvidia-smi"
    exe.write_text(f"#!{sys.executable}\n" + _EXECUTABLE)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    data = directory / "scenario.json"
    data.write_text(json.dumps(responses))
    return {
        "PATH": f"{directory}{os.pathsep}{os.environ.get('PATH', '')}",
        "FAKE_NVIDIA_SMI_SCENARIO": str(data),
        "FAKE_NVIDIA_SMI_LOG": str(directory / "calls.log"),
    }


# --- Canonical inventories -------------------------------------------------

A100 = "NVIDIA A100-SXM4-40GB"
H100 = "NVIDIA H100 80GB HBM3"
L40S = "NVIDIA L40S"


def plain_workstation() -> list[Gpu]:
    return [Gpu(L40S, "[N/A]"), Gpu(L40S, "[N/A]"), Gpu(H100, "Disabled"), Gpu(H100, "Disabled")]


def single_a100_mig() -> list[Gpu]:
    # 3g.20gb GI 1 split into two 1c compute instances + two 1g.5gb GIs.
    return [
        Gpu(
            A100,
            "Enabled",
            [
                Mig("1c.3g.20gb", 1, 0),
                Mig("1c.3g.20gb", 1, 1),
                Mig("1g.5gb", 7, 0),
                Mig("1g.5gb", 8, 0),
            ],
        )
    ]


def two_h100_mig() -> list[Gpu]:
    # Both GPUs expose MIG "Device 0..2" with identical GI/CI numbering.
    devs = [Mig("3g.40gb", 1, 0), Mig("2g.20gb", 5, 0), Mig("1g.10gb", 13, 0)]
    return [Gpu(H100, "Enabled", list(devs)), Gpu(H100, "Enabled", list(devs))]


def mixed_workstation() -> list[Gpu]:
    return [
        Gpu(A100, "Enabled", [Mig("3g.20gb", 1, 0), Mig("3g.20gb", 2, 0)]),
        Gpu(L40S, "[N/A]"),
        Gpu(H100, "Disabled"),
        Gpu(H100, "Enabled", []),  # MIG enabled, nothing configured
    ]
