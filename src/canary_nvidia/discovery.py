# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""NVIDIA GPU and MIG device discovery based on ``nvidia-smi``.

Discovery is split into pure parsing functions and a small driver,
:func:`discover`, that runs ``nvidia-smi`` through an injectable runner so the
whole decision process can be tested without NVIDIA hardware.

Safety rules implemented here:

* A physical GPU whose MIG mode is ``Enabled`` is **never** returned as an
  allocatable full GPU.  It contributes only its MIG devices, or nothing.
* MIG devices are only returned for driver branch R570 or newer, because that
  is the first branch where one CUDA process can enumerate MIG devices from
  several GPU instances.
* If MIG discovery is incomplete or inconsistent, the affected MIG-enabled GPU
  contributes nothing.  There is no fallback to the physical parent.
* Ordinary (non-MIG) GPUs are reported exactly as before: ``id`` is the
  ``nvidia-smi`` index and ``properties`` holds ``vendor`` and ``uuid``.
"""

import dataclasses
import re
import subprocess
import xml.etree.ElementTree as ET  # nosec B405 - parses local nvidia-smi output only
from typing import Any
from typing import Callable

#: First driver branch with multi-GPU-instance MIG enumeration in CUDA.
MIN_MIG_DRIVER_MAJOR = 570
#: First driver branch that supports MIG at all (and reports mig.mode.current).
FIRST_MIG_DRIVER_MAJOR = 450
#: CUDA enumerates at most this many MIG devices in one process.
CUDA_MAX_MIG_DEVICES = 64
#: Allocation class shared by all discovered MIG devices.
MIG_ALLOCATION_CLASS = "nvidia-mig"

MIG_MODE_AUTO = "auto"
MIG_MODE_IGNORE = "ignore"
MIG_MODES = (MIG_MODE_AUTO, MIG_MODE_IGNORE)

QUERY_FIELDS = "index,uuid,name,driver_version,mig.mode.current"
LEGACY_QUERY_FIELDS = "index,uuid,name"
DRIVER_QUERY_FIELDS = "driver_version"
CSV_FORMAT = "--format=csv,noheader,nounits"
DEFAULT_TIMEOUT = 60.0

_MIG_ENABLED = "enabled"
_MIG_DISABLED = "disabled"
_MIG_UNSUPPORTED = "unsupported"
_MIG_UNKNOWN = "unknown"

_GPU_LINE = re.compile(r"^GPU\s+(\d+):\s+(.*?)\s+\(UUID:\s*(GPU-[^)\s]+)\)\s*$")
_MIG_LINE = re.compile(r"^\s+MIG\s+(\S+)\s+Device\s+(\d+):\s+\(UUID:\s*([^)\s]+)\)\s*$")
_GPU_UUID = re.compile(r"^GPU-[0-9A-Fa-f][0-9A-Fa-f-]*$")
_MIG_UUID = re.compile(r"^MIG-[0-9A-Fa-f][0-9A-Fa-f-]*$")
_DRIVER_VERSION = re.compile(r"^(\d+)(?:\.\d+)*$")


class NvidiaSmiError(Exception):
    """Raised when nvidia-smi fails or prints output that cannot be trusted."""


Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


@dataclasses.dataclass(frozen=True)
class PhysicalGPU:
    index: str
    uuid: str
    name: str
    driver_version: str
    mig_mode: str  # one of _MIG_ENABLED, _MIG_DISABLED, _MIG_UNSUPPORTED, _MIG_UNKNOWN
    raw_mig_mode: str = ""


@dataclasses.dataclass(frozen=True)
class MigListing:
    """A MIG device as listed by ``nvidia-smi -L``."""

    uuid: str
    parent_uuid: str
    parent_index: str
    device_index: int
    profile: str


@dataclasses.dataclass(frozen=True)
class MigTopology:
    """GPU instance / compute instance IDs of a MIG device (``nvidia-smi -q -x``)."""

    parent_uuid: str
    device_index: int
    gpu_instance_id: int
    compute_instance_id: int


@dataclasses.dataclass
class Discovery:
    """Result of :func:`discover`."""

    gpus: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)
    notes: list[str] = dataclasses.field(default_factory=list)
    #: Physical GPUs with MIG enabled, or listed with MIG devices by nvidia-smi -L
    #: (index and UUID), scheduled or not.
    mig_parents: list[dict[str, str]] = dataclasses.field(default_factory=list)

    @property
    def has_mig_devices(self) -> bool:
        return any(gpu["properties"].get("mig") for gpu in self.gpus)


def default_runner(timeout: float = DEFAULT_TIMEOUT) -> Runner:
    def run(args: list[str]) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)  # nosec B603 - fixed argument list, no shell

    return run


def driver_major(version: str) -> int | None:
    """Return the major branch of a driver version such as ``570.133.20``."""
    match = _DRIVER_VERSION.match(version.strip())
    return int(match.group(1)) if match else None


def normalize_mig_mode(value: str) -> str:
    text = value.strip().strip("[]").strip().lower()
    if text == "enabled":
        return _MIG_ENABLED
    if text == "disabled":
        return _MIG_DISABLED
    if text in {"n/a", "not supported", "unsupported"}:
        return _MIG_UNSUPPORTED
    return _MIG_UNKNOWN


def parse_query_gpu(text: str, *, legacy: bool = False) -> list[PhysicalGPU]:
    """Parse ``nvidia-smi --query-gpu`` CSV output (``noheader,nounits``)."""
    nfields = 3 if legacy else 5
    gpus: list[PhysicalGPU] = []
    seen_index: set[str] = set()
    seen_uuid: set[str] = set()
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if legacy:
            # Legacy format kept identical to the historical parser: the name may
            # contain commas, so split at most twice.
            parts = [p.strip() for p in line.split(",", 2)]
        else:
            # index, uuid, <name may contain commas>, driver_version, mig.mode.current
            head = [p.strip() for p in line.split(",", 2)]
            if len(head) == 3:
                rest = [p.strip() for p in head[2].rsplit(",", 2)]
                parts = head[:2] + rest
            else:
                parts = head
        if len(parts) != nfields:
            raise NvidiaSmiError(f"malformed nvidia-smi --query-gpu line {lineno}: {line!r}")
        index, uuid, name = parts[0], parts[1], parts[2]
        if not index.isdigit():
            raise NvidiaSmiError(f"invalid GPU index on line {lineno}: {index!r}")
        if not _GPU_UUID.match(uuid):
            raise NvidiaSmiError(f"invalid GPU UUID on line {lineno}: {uuid!r}")
        if index in seen_index:
            raise NvidiaSmiError(f"duplicate GPU index {index} in nvidia-smi output")
        if uuid in seen_uuid:
            raise NvidiaSmiError(f"duplicate GPU UUID {uuid} in nvidia-smi output")
        seen_index.add(index)
        seen_uuid.add(uuid)
        if legacy:
            gpus.append(PhysicalGPU(index, uuid, name, "", _MIG_UNSUPPORTED, ""))
        else:
            driver, mig = parts[3], parts[4]
            gpus.append(PhysicalGPU(index, uuid, name, driver, normalize_mig_mode(mig), mig))
    return gpus


def parse_list_gpus(text: str) -> tuple[dict[str, str], list[MigListing]]:
    """Parse ``nvidia-smi -L``.

    Returns a mapping of physical GPU UUID to index and the list of MIG devices.
    """
    parents: dict[str, str] = {}
    migs: list[MigListing] = []
    current: tuple[str, str] | None = None
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        if match := _GPU_LINE.match(line):
            index, _, uuid = match.groups()
            if uuid in parents:
                raise NvidiaSmiError(f"duplicate GPU UUID {uuid} in nvidia-smi -L")
            parents[uuid] = index
            current = (uuid, index)
            continue
        if line.lstrip().startswith("MIG"):
            match = _MIG_LINE.match(line)
            if match is None:
                raise NvidiaSmiError(f"malformed MIG line {lineno} in nvidia-smi -L: {line!r}")
            if current is None:
                raise NvidiaSmiError(f"MIG device listed before any GPU on line {lineno}")
            profile, dev, uuid = match.groups()
            if not _MIG_UUID.match(uuid):
                # Pre-R470 'MIG-GPU-<uuid>/<gi>/<ci>' names are not supported.
                raise NvidiaSmiError(f"unsupported MIG device name on line {lineno}: {uuid!r}")
            migs.append(MigListing(uuid, current[0], current[1], int(dev), profile))
            continue
        # Other lines (warnings, blank decoration) are ignored.
    return parents, migs


def parse_mig_topology(xml_text: str) -> dict[str, list[MigTopology]]:
    """Parse MIG GPU-instance/compute-instance IDs from ``nvidia-smi -q -x``.

    Returns a mapping of physical GPU UUID to its MIG devices.
    """
    try:
        root = ET.fromstring(xml_text)  # nosec B314 - trusted local nvidia-smi output
    except ET.ParseError as e:
        raise NvidiaSmiError(f"malformed nvidia-smi XML: {e}") from None
    result: dict[str, list[MigTopology]] = {}
    for gpu in root.findall("gpu"):
        uuid = (gpu.findtext("uuid") or "").strip()
        if not _GPU_UUID.match(uuid):
            raise NvidiaSmiError(f"GPU without a valid UUID in nvidia-smi XML: {uuid!r}")
        if uuid in result:
            raise NvidiaSmiError(f"duplicate GPU UUID {uuid} in nvidia-smi XML")
        devices: list[MigTopology] = []
        container = gpu.find("mig_devices")
        if container is not None:
            for dev in container.findall("mig_device"):
                try:
                    index = int((dev.findtext("index") or "").strip())
                    gi = int((dev.findtext("gpu_instance_id") or "").strip())
                    ci = int((dev.findtext("compute_instance_id") or "").strip())
                except ValueError:
                    raise NvidiaSmiError(
                        f"incomplete MIG device entry for GPU {uuid} in nvidia-smi XML"
                    ) from None
                if index < 0 or gi < 0 or ci < 0:
                    raise NvidiaSmiError(f"negative MIG identifier for GPU {uuid}")
                devices.append(MigTopology(uuid, index, gi, ci))
        result[uuid] = devices
    return result


def full_gpu_spec(gpu: PhysicalGPU) -> dict[str, Any]:
    # Deliberately identical to the pre-MIG spec for backward compatibility.
    return {"id": gpu.index, "slots": 1, "properties": {"vendor": "nvidia", "uuid": gpu.uuid}}


def mig_allocation_group(parent_uuid: str, gpu_instance_id: int) -> str:
    return f"{parent_uuid}/gi{gpu_instance_id}"


def mig_device_spec(listing: MigListing, topology: MigTopology, group: str) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "vendor": "nvidia",
        "uuid": listing.uuid,
        "mig": True,
        "mig_profile": listing.profile,
        "parent_uuid": listing.parent_uuid,
        "parent_index": listing.parent_index,
        "mig_device_index": listing.device_index,
        "gpu_instance_id": topology.gpu_instance_id,
        "compute_instance_id": topology.compute_instance_id,
        # CUDA enumerates at most one compute instance per GPU instance, so a
        # single job must never receive two devices from the same group.
        "allocation_group": group,
        # CUDA enumerates at most 64 MIG devices per process.
        "allocation_class": MIG_ALLOCATION_CLASS,
        "allocation_class_limit": CUDA_MAX_MIG_DEVICES,
    }
    return {"id": listing.uuid, "slots": 1, "properties": properties}


def _query(exe: str, runner: Runner, args: list[str]) -> str:
    try:
        proc = runner([exe, *args])
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        # ValueError covers UnicodeDecodeError from undecodable output.
        raise NvidiaSmiError(f"failed to run {exe} {' '.join(args)}: {e}") from None
    if proc.returncode != 0:
        detail = " ".join(x.strip() for x in (proc.stderr, proc.stdout) if x and x.strip())
        raise NvidiaSmiError(
            f"{exe} {' '.join(args)} exited with status {proc.returncode}: {detail}"
        )
    return proc.stdout or ""


def _is_invalid_field_error(error: NvidiaSmiError) -> bool:
    text = str(error).lower()
    return "not a valid field" in text or "invalid field" in text


def _pre_mig_driver(exe: str, runner: Runner) -> str | None:
    """Return the driver version if every GPU's driver predates MIG (< R450).

    An invalid-field error alone does not prove MIG is unsupported (a broken or
    wrapped nvidia-smi can print it too), so the driver branch is checked.
    """
    try:
        text = _query(exe, runner, [f"--query-gpu={DRIVER_QUERY_FIELDS}", CSV_FORMAT])
    except NvidiaSmiError:
        return None
    versions = [line.strip() for line in text.splitlines() if line.strip()]
    if not versions:
        return None
    majors = [driver_major(v) for v in versions]
    if any(m is None or m >= FIRST_MIG_DRIVER_MAJOR for m in majors):
        return None
    return versions[0]


def discover(exe: str, *, mig_mode: str = MIG_MODE_AUTO, runner: Runner | None = None) -> Discovery:
    """Discover allocatable NVIDIA devices.

    :raises NvidiaSmiError: if the physical GPU inventory itself cannot be
        determined.  MIG-specific failures do not raise; they exclude the
        affected GPUs and add a warning.
    """
    if mig_mode not in MIG_MODES:
        raise ValueError(f"invalid NVIDIA MIG mode {mig_mode!r}; choose from {MIG_MODES}")
    run = runner or default_runner()
    result = Discovery()

    try:
        text = _query(exe, run, [f"--query-gpu={QUERY_FIELDS}", CSV_FORMAT])
        gpus = parse_query_gpu(text)
    except NvidiaSmiError as e:
        if not _is_invalid_field_error(e):
            raise
        driver = _pre_mig_driver(exe, run)
        if driver is None:
            raise NvidiaSmiError(
                f"{e}; the driver version could not be confirmed to predate MIG "
                f"(R{FIRST_MIG_DRIVER_MAJOR}), so no GPUs are scheduled"
            ) from None
        # Drivers before R450 cannot create MIG devices: the historical query is safe.
        text = _query(exe, run, [f"--query-gpu={LEGACY_QUERY_FIELDS}", CSV_FORMAT])
        result.notes.append(f"driver {driver} predates MIG; using the pre-MIG GPU query")
        result.gpus = [full_gpu_spec(gpu) for gpu in parse_query_gpu(text, legacy=True)]
        return result

    full: list[PhysicalGPU] = []
    mig_enabled: list[PhysicalGPU] = []
    for gpu in gpus:
        if gpu.mig_mode in (_MIG_DISABLED, _MIG_UNSUPPORTED):
            full.append(gpu)
        elif gpu.mig_mode == _MIG_ENABLED:
            mig_enabled.append(gpu)
        else:
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) reports unrecognized MIG mode "
                f"{gpu.raw_mig_mode!r}; it will not be scheduled"
            )

    result.mig_parents = [{"index": g.index, "uuid": g.uuid} for g in mig_enabled]
    mig_specs: dict[str, list[dict[str, Any]]] = {}
    excluded: set[str] = set()
    any_mig_enabled = bool(mig_enabled)

    if mig_enabled and mig_mode == MIG_MODE_IGNORE:
        for gpu in mig_enabled:
            result.notes.append(
                f"GPU {gpu.index} ({gpu.uuid}) has MIG enabled and is ignored (MIG mode 'ignore')"
            )
        mig_enabled = []

    eligible: list[PhysicalGPU] = []
    for gpu in mig_enabled:
        major = driver_major(gpu.driver_version)
        if major is None or major < MIN_MIG_DRIVER_MAJOR:
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) has MIG enabled but driver "
                f"{gpu.driver_version or 'unknown'} is older than R{MIN_MIG_DRIVER_MAJOR}; "
                "its MIG devices will not be scheduled"
            )
        else:
            eligible.append(gpu)

    if any_mig_enabled:
        # Stage 1: physical-parent consistency, from nvidia-smi -L alone.  This
        # must not depend on the XML topology query, which can fail on its own.
        try:
            parents, listings = parse_list_gpus(_query(exe, run, ["-L"]))
        except NvidiaSmiError as e:
            result.warnings.append(
                f"MIG discovery failed ({e}); MIG-enabled GPUs will not be scheduled"
            )
        else:
            excluded = _validate_physical_inventory(gpus, full, parents, listings, result)
            # A GPU that -L lists with MIG devices is a MIG parent whatever
            # --query-gpu said; record it so overrides cannot reintroduce it.
            known = {p["uuid"] for p in result.mig_parents}
            listed = {item.parent_uuid for item in listings}
            result.mig_parents.extend(
                {"index": g.index, "uuid": g.uuid}
                for g in gpus
                if g.uuid in listed and g.uuid not in known
            )
            remaining = [g for g in eligible if g.uuid not in excluded]
            # Stage 2: MIG topology, only for GPUs whose MIG devices may be scheduled.
            if remaining:
                try:
                    topology = parse_mig_topology(_query(exe, run, ["-q", "-x"]))
                except NvidiaSmiError as e:
                    result.warnings.append(
                        f"MIG discovery failed ({e}); MIG-enabled GPUs will not be scheduled"
                    )
                else:
                    mig_specs = _build_mig_specs(remaining, parents, listings, topology, result)

    specs: list[dict[str, Any]] = []
    for gpu in gpus:
        if gpu.uuid in excluded:
            continue
        if gpu in full:
            specs.append(full_gpu_spec(gpu))
        elif gpu.uuid in mig_specs:
            specs.extend(mig_specs[gpu.uuid])
    result.gpus = specs
    return result


def _validate_physical_inventory(
    gpus: list[PhysicalGPU],
    full: list[PhysicalGPU],
    parents: dict[str, str],
    listings: list[MigListing],
    result: Discovery,
) -> set[str]:
    """Cross-check --query-gpu against nvidia-smi -L; return GPU UUIDs to exclude."""
    excluded: set[str] = set()
    by_parent: dict[str, list[MigListing]] = {}
    for item in listings:
        by_parent.setdefault(item.parent_uuid, []).append(item)

    for gpu in gpus:
        if gpu.uuid not in parents:
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) is missing from nvidia-smi -L; "
                "it will not be scheduled"
            )
            excluded.add(gpu.uuid)
        elif parents[gpu.uuid] != gpu.index:
            result.warnings.append(
                f"GPU {gpu.uuid} has index {gpu.index} in --query-gpu but "
                f"{parents[gpu.uuid]} in nvidia-smi -L; it will not be scheduled"
            )
            excluded.add(gpu.uuid)

    # A GPU reported as MIG-disabled/unsupported must not expose MIG devices.
    for gpu in full:
        if by_parent.get(gpu.uuid):
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) is reported without MIG but nvidia-smi -L "
                "lists MIG devices on it; it will not be scheduled"
            )
            excluded.add(gpu.uuid)

    # MIG UUIDs must be unique across the whole inventory.
    counts: dict[str, int] = {}
    owners: dict[str, set[str]] = {}
    for item in listings:
        counts[item.uuid] = counts.get(item.uuid, 0) + 1
        owners.setdefault(item.uuid, set()).add(item.parent_uuid)
    for uuid, n in counts.items():
        if n > 1:
            result.warnings.append(
                f"MIG device UUID {uuid} is listed {n} times; affected GPUs will not be scheduled"
            )
            excluded.update(owners[uuid])
    return excluded


_CI_PROFILE = re.compile(r"^\d+c\.")


def _build_mig_specs(
    eligible: list[PhysicalGPU],
    parents: dict[str, str],
    listings: list[MigListing],
    topology: dict[str, list[MigTopology]],
    result: Discovery,
) -> dict[str, list[dict[str, Any]]]:
    by_parent: dict[str, list[MigListing]] = {}
    for item in listings:
        by_parent.setdefault(item.parent_uuid, []).append(item)

    specs: dict[str, list[dict[str, Any]]] = {}
    for gpu in eligible:
        devices = sorted(by_parent.get(gpu.uuid, []), key=lambda d: d.device_index)
        if gpu.uuid not in topology:
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) is missing from nvidia-smi -q -x; "
                "it will not be scheduled"
            )
            continue
        topo = {t.device_index: t for t in topology[gpu.uuid]}
        if len(topo) != len(topology[gpu.uuid]):
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) has duplicate MIG device indices; "
                "it will not be scheduled"
            )
            continue
        listed = [d.device_index for d in devices]
        if len(set(listed)) != len(listed) or set(listed) != set(topo):
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) MIG devices differ between nvidia-smi -L "
                f"{sorted(listed)} and nvidia-smi -q -x {sorted(topo)}; it will not be scheduled"
            )
            continue
        pairs = [(topo[i].gpu_instance_id, topo[i].compute_instance_id) for i in listed]
        if len(set(pairs)) != len(pairs):
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) reports duplicate GPU/compute instance IDs; "
                "it will not be scheduled"
            )
            continue
        if not devices:
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}) has MIG enabled but no MIG devices are "
                "configured; it provides no schedulable GPUs"
            )
            specs[gpu.uuid] = []
            continue
        groups = _mig_groups(gpu, devices, topo, result)
        if groups is None:
            continue
        specs[gpu.uuid] = [
            mig_device_spec(d, topo[d.device_index], groups[topo[d.device_index].gpu_instance_id])
            for d in devices
        ]
    return specs


def _mig_groups(
    gpu: PhysicalGPU, devices: list[MigListing], topo: dict[int, MigTopology], result: Discovery
) -> dict[int, str] | None:
    """Return the allocation group of each GPU instance on ``gpu``.

    ``nvidia-smi -L`` and ``nvidia-smi -q -x`` are joined on the MIG device
    index.  NVIDIA does not document that the two use the same index, so the
    grouping must stay safe if they do not.  It relies only on the ``-L``
    profile, which needs no join: compute instances of a GPU instance that is
    split into several always have a ``<n>c.`` profile (e.g. ``1c.3g.20gb``),
    and a device with a full-instance profile (e.g. ``3g.20gb``) is alone in its
    GPU instance.  So when a GPU has two or more ``<n>c.`` devices, all GPU
    instances holding them share one allocation group; every other GPU
    instance keeps its own.  Two compute instances of one GPU instance can
    then never reach one job, however the indices correspond.  This only
    limits multi-device jobs; every device stays schedulable.

    Returns ``None`` (and warns) if the join is provably inconsistent: a GPU
    instance with several compute instances must hold only ``<n>c.`` devices.
    """
    ci_count: dict[int, int] = {}
    for t in topo.values():
        ci_count[t.gpu_instance_id] = ci_count.get(t.gpu_instance_id, 0) + 1
    for d in devices:
        gi = topo[d.device_index].gpu_instance_id
        if ci_count[gi] > 1 and not _CI_PROFILE.match(d.profile):
            result.warnings.append(
                f"GPU {gpu.index} ({gpu.uuid}): MIG device {d.device_index} has profile "
                f"{d.profile!r} but nvidia-smi -q -x places it in GPU instance {gi} with "
                f"{ci_count[gi]} compute instances; it will not be scheduled"
            )
            return None

    split = [d for d in devices if _CI_PROFILE.match(d.profile)]
    shared = sorted({topo[d.device_index].gpu_instance_id for d in split})
    groups: dict[int, str] = {gi: mig_allocation_group(gpu.uuid, gi) for gi in ci_count}
    if len(split) > 1 and len(shared) > 1:
        result.notes.append(
            f"GPU {gpu.index}: GPU instances {shared} share one allocation group because "
            "their compute-instance devices cannot be matched to GPU instances reliably"
        )
        name = f"{gpu.uuid}/gi" + "+gi".join(str(g) for g in shared)
        for gi in shared:
            groups[gi] = name
    return groups
