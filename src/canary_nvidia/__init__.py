# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import argparse
import copy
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


MIG_PARENTS_PROPERTY = "nvidia_mig_parents"


@canary.hookimpl
def canary_resource_pool_update(config: "canary.Config", pool: "canary.ResourcePool") -> None:
    """Fill local-node GPU resources from the selected GPU backend.

    GPU discovery is local-node discovery: it fills a single-node pool that has no
    GPUs, and leaves a multi-node (HPC) pool and one whose GPUs are set alone.
    """
    # File-backed and configured pools may already contain MIG devices on any node.
    # Validate every node before the single-node guard below, and replace the specs
    # through the mutator so the core's cached constraint metadata is refreshed.
    for each in pool.nodes:
        gpus = each.get_resource("gpus") or []
        if any(_is_mig(gpu) for gpu in gpus):
            specs = copy.deepcopy(gpus)
            _add_mig_constraints(specs)
            each.set_resource("gpus", specs)
    if len(pool.nodes) != 1:
        return
    node = pool.first_node()
    if node.get_resource("gpus"):
        return
    result = _nvidia_smi_discover(config)
    if result is None:
        return
    if result.mig_parents:
        # Remember MIG-enabled physical GPUs so a later override (-r gpus=N)
        # cannot silently hand them out as full GPUs.
        node.additional_properties[MIG_PARENTS_PROPERTY] = list(result.mig_parents)
    if result.gpus:
        node.set_resource("gpus", result.gpus)


def _mig_group_from_metadata(gpu: dict[str, Any]) -> str:
    """Validate the metadata needed for deriving a MIG allocation group."""
    properties = gpu["properties"]
    rid = gpu.get("id", "<missing>")
    parent = properties.get("parent_uuid")
    if not isinstance(parent, str) or not parent.startswith("GPU-") or len(parent) == 4:
        raise ValueError(f"MIG resource {rid!r}: invalid parent_uuid {parent!r}")
    value = properties.get("gpu_instance_id")
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"MIG resource {rid!r}: invalid gpu_instance_id {value!r}")
    try:
        gi = int(value)
    except ValueError as exc:
        raise ValueError(f"MIG resource {rid!r}: invalid gpu_instance_id {value!r}") from exc
    if gi < 0:
        raise ValueError(f"MIG resource {rid!r}: invalid gpu_instance_id {value!r}")
    return discovery.mig_allocation_group(parent, gi)


def _add_mig_constraints(gpus: list[dict[str, Any]]) -> None:
    """Validate file-backed MIG entries and fill in missing constraints."""
    for gpu in gpus:
        if not _is_mig(gpu):
            continue
        properties = gpu["properties"]
        # Validate even if the file already specifies a group. Preserve valid
        # explicit groups (including discovery's conservative split-CI groups).
        derived = _mig_group_from_metadata(gpu)
        group = properties.get("allocation_group")
        if group in (None, ""):
            properties["allocation_group"] = derived
        elif not isinstance(group, str):
            raise ValueError(f"MIG resource {gpu['id']!r}: invalid allocation_group {group!r}")
        cls = properties.setdefault("allocation_class", discovery.MIG_ALLOCATION_CLASS)
        limit = properties.setdefault("allocation_class_limit", discovery.CUDA_MAX_MIG_DEVICES)
        if cls != discovery.MIG_ALLOCATION_CLASS:
            raise ValueError(f"MIG resource {gpu['id']!r}: invalid allocation_class {cls!r}")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit != discovery.CUDA_MAX_MIG_DEVICES
        ):
            raise ValueError(
                f"MIG resource {gpu['id']!r}: invalid allocation_class_limit {limit!r}"
            )


def _unsafe_mig_parents(node: Any) -> list[str]:
    """IDs of plain GPU entries on ``node`` that name a MIG-enabled physical GPU."""
    parents = node.additional_properties.get(MIG_PARENTS_PROPERTY) or []
    indices = {str(p.get("index")) for p in parents if isinstance(p, dict)}
    uuids = {str(p.get("uuid")) for p in parents if isinstance(p, dict)}
    unsafe: list[str] = []
    for gpu in node.get_resource("gpus") or []:
        if _is_mig(gpu):
            continue
        properties = gpu.get("properties") or {}
        uuid = properties.get("uuid") if isinstance(properties, dict) else None
        if (uuid is not None and str(uuid) in uuids) or (
            uuid is None and str(gpu.get("id")) in indices
        ):
            unsafe.append(str(gpu.get("id")))
    return unsafe


@canary.hookimpl(tryfirst=True)
def canary_resource_pool_accommodates(case: "canary.Job") -> Any:
    """Refuse GPU jobs the CUDA process could not use safely.

    * Multi-node GPU jobs on pools with MIG devices: a job has a single
      ``CUDA_VISIBLE_DEVICES`` value, but MIG UUIDs differ on every node.
    * Any GPU job when a resource override turned a MIG-enabled physical GPU
      back into a plain, allocatable GPU.

    Returns ``None`` (defer to the core hook) otherwise.
    """
    from _canary.resource_pool.rpool import Outcome

    request = case.required_resources()
    if not any(r.count("gpus") or r.count("gpu") for r in request):
        return None
    pool = canary.config.resource_manager.get_pool()
    for node in pool.nodes:
        if unsafe := _unsafe_mig_parents(node):
            return Outcome(
                False,
                reason=f"GPU {', '.join(unsafe)} on node {node.id} has MIG enabled and cannot "
                "be scheduled as a full GPU (check -r gpus=N and the resource pool)",
            )
    if len(request) <= 1:
        return None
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
    At most one compute instance per GPU instance and at most 64 MIG devices
    are listed, which is all CUDA (R570+) enumerates.  The scheduler never
    allocates more than that to a non-exclusive job; anything dropped here is
    logged.
    """
    logger = canary.get_logger(__name__)
    visible: list[str] = []
    owner: dict[str, str] = {}
    seen_groups: dict[str, str] = {}
    mig_count = 0
    for gpu in gpus:
        properties = gpu.get("properties") or {}
        rid = str(gpu["id"])
        ident = str(properties.get("uuid") or rid)
        if ident in owner:
            if owner[ident] != rid:
                logger.warning(
                    f"GPU resources {owner[ident]} and {rid} both name device {ident}; "
                    "it is listed once in CUDA_VISIBLE_DEVICES"
                )
            # Same resource repeated: oversubscribed slots of one device.
            continue
        if _is_mig(gpu):
            group = properties.get("allocation_group")
            if group in (None, ""):
                group = _mig_group_from_metadata(gpu)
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
            if mig_count >= discovery.CUDA_MAX_MIG_DEVICES:
                logger.warning(
                    f"CUDA enumerates at most {discovery.CUDA_MAX_MIG_DEVICES} MIG devices; "
                    f"{ident} is left out of CUDA_VISIBLE_DEVICES"
                )
                continue
            mig_count += 1
        owner[ident] = rid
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


def _nvidia_smi_discover(config: canary.Config) -> "discovery.Discovery | None":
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
    return result


def _nvidia_smi_list_gpus(config: canary.Config) -> list[dict] | None:
    """GPU resource specs for the local node (``None`` if discovery failed)."""
    result = _nvidia_smi_discover(config)
    return None if result is None else result.gpus
