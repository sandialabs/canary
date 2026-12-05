# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import argparse
import os
import shutil
from typing import Any

import canary

from . import discovery

MIG_MODE_ENV = "CANARY_NVIDIA_MIG"


def _mig_mode_t(arg: str) -> str:
    value = str(arg).strip().lower()
    if value not in discovery.MIG_MODES:
        choices = ", ".join(discovery.MIG_MODES)
        raise argparse.ArgumentTypeError(f"invalid NVIDIA MIG mode {arg!r} (choose from {choices})")
    return value


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--nvidia-mig",
        dest="nvidia_mig",
        type=_mig_mode_t,
        metavar="MODE",
        group="canary nvidia",
        default=os.getenv(MIG_MODE_ENV) or discovery.MIG_MODE_AUTO,
        help="How MIG-enabled NVIDIA GPUs are scheduled. 'auto': schedule each MIG device "
        "(driver R570+); 'ignore': schedule only GPUs with MIG disabled. A GPU with MIG "
        f"enabled is never scheduled as a full GPU. [env: {MIG_MODE_ENV}] [default: %(default)s]",
    )


@canary.hookimpl
def canary_configure(config: canary.Config) -> str | None:
    if shutil.which("nvidia-smi") is None:
        raise ValueError("canary_nvidia plugin requires nvidia-smi on PATH")


@canary.hookimpl
def canary_resource_pool_update(config: "canary.Config", pool: "canary.ResourcePool") -> None:
    """Fill local-node GPU resources from the selected GPU backend.

    GPU backend discovery is local-node discovery, so this hook populates the
    first node's resources. Multi-node/HPC plugins can replace or populate nodes
    separately.
    """
    node = pool.first_node()
    if node.has_resource("gpus") and node.get_resource("gpus"):
        return
    gpu_specs = _nvidia_smi_list_gpus(config)
    if gpu_specs:
        node.set_resource("gpus", gpu_specs)
        if any(spec.get("properties", {}).get("mig") for spec in gpu_specs):
            mods = config.getoption("resource_pool_mods") or {}
            if any(key in ("gpu", "gpus") for key in mods):
                canary.get_logger(__name__).warning(
                    "-r gpus=N replaces the discovered MIG devices with plain GPU indices "
                    "0..N-1; on a MIG-enabled system these may not be usable CUDA devices"
                )


@canary.hookimpl(tryfirst=True)
def canary_resource_pool_accommodates(case: "canary.Job") -> Any:
    """Reject multi-node GPU jobs when the pool schedules MIG devices.

    A job has a single ``CUDA_VISIBLE_DEVICES`` value, but MIG UUIDs differ on
    every node, so a multi-node job would name devices that do not exist on
    some of its nodes.  Returns ``None`` (defer to the core hook) otherwise.
    """
    from _canary.resource_pool.rpool import Outcome

    request = case.required_resources()
    if len(request) <= 1 or not any(r.count("gpus") or r.count("gpu") for r in request):
        return None
    pool = canary.config.resource_manager.get_pool()
    for node in pool.nodes:
        if any(_is_mig(gpu) for gpu in node.get_resource("gpus") or []):
            return Outcome(
                False,
                reason="multi-node jobs cannot use NVIDIA MIG devices "
                "(MIG UUIDs are node-specific)",
            )
    return None


@canary.hookimpl
def canary_runteststart(case: "canary.Job") -> None:
    if "CUDA_VISIBLE_DEVICES" in case.variables:
        # User already set visible devices: don't override.
        return

    gpus = _nvidia_gpus(case)
    if not gpus:
        return

    if any(_is_mig(gpu) for gpu in gpus):
        if len({str(gpu.get("node")) for gpu in gpus}) > 1:
            canary.get_logger(__name__).warning(
                "MIG devices allocated across several nodes: CUDA_VISIBLE_DEVICES is "
                "node-specific and will be wrong on some nodes"
            )
        visible = ",".join(_mig_visible_devices(gpus))
    else:
        # GPU resource IDs are node-local runtime device IDs in the topology-aware
        # resource model.
        local_ids = [str(gpu["id"]) for gpu in gpus]

        # Preserve order while removing duplicates. This matters for multi-node
        # allocations where each node may contribute local GPU id "0".
        visible = ",".join(dict.fromkeys(local_ids))

    if visible:
        case.variables["CUDA_VISIBLE_DEVICES"] = visible


def _is_mig(gpu: dict[str, Any]) -> bool:
    properties = gpu.get("properties")
    return isinstance(properties, dict) and bool(properties.get("mig"))


def _mig_visible_devices(gpus: list[dict[str, Any]]) -> list[str]:
    """CUDA_VISIBLE_DEVICES entries for an allocation containing MIG devices.

    UUIDs are used for every device, because indices of MIG-enabled parents are
    not usable CUDA devices and mixing integer indices with UUIDs is ambiguous.
    At most one compute instance per GPU instance is listed: CUDA (R570+)
    enumerates only one, and would otherwise pick an arbitrary one.
    """
    logger = canary.get_logger(__name__)
    visible: list[str] = []
    seen_groups: dict[str, str] = {}
    for gpu in gpus:
        properties = gpu.get("properties") or {}
        ident = str(properties.get("uuid") or gpu["id"])
        if _is_mig(gpu):
            group = properties.get("allocation_group")
            if group is None and "parent_uuid" in properties and "gpu_instance_id" in properties:
                group = discovery.mig_allocation_group(
                    str(properties["parent_uuid"]), int(properties["gpu_instance_id"])
                )
            if group is not None:
                group = str(group)
                first = seen_groups.setdefault(group, ident)
                if first != ident:
                    logger.warning(
                        f"MIG device {ident} shares GPU instance {group} with {first}; "
                        "CUDA enumerates only one compute instance per GPU instance, "
                        f"so {ident} is left out of CUDA_VISIBLE_DEVICES"
                    )
                    continue
        if ident not in visible:
            visible.append(ident)
    return visible


def _nvidia_gpus(case: "canary.Job") -> list[dict[str, Any]]:
    resources = getattr(case, "resources", None)
    if not isinstance(resources, dict):
        return []

    gpus = resources.get("gpus", [])
    if not isinstance(gpus, list):
        return []

    nvidia_gpus: list[dict[str, Any]] = []

    for gpu in gpus:
        if not isinstance(gpu, dict):
            return []

        properties = gpu.get("properties", {})
        if not isinstance(properties, dict):
            return []

        vendor = str(properties.get("vendor", "")).upper()
        if vendor not in {"NVIDIA", "UNKNOWN", ""}:
            return []

        if "id" not in gpu:
            return []

        nvidia_gpus.append(gpu)

    return nvidia_gpus


def _nvidia_smi_list_gpus(config: canary.Config) -> list[dict] | None:
    """Discover NVIDIA GPUs and MIG devices for the local node.

    Returns ``None`` when ``nvidia-smi`` is missing or the physical GPU
    inventory cannot be determined.
    """
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None
    logger = canary.get_logger(__name__)
    mig_mode = config.getoption("nvidia_mig") or discovery.MIG_MODE_AUTO
    try:
        result = discovery.discover(nvidia_smi, mig_mode=mig_mode)
    except discovery.NvidiaSmiError as e:
        logger.debug(f"Failed to determine NVIDIA GPUs: {e}")
        return None
    for note in result.notes:
        logger.debug(note)
    for warning in result.warnings:
        logger.warning(warning)
    return result.gpus
