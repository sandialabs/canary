# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""MIG-aware discovery, allocation and CUDA_VISIBLE_DEVICES tests (issue #86).

All NVIDIA interaction is mocked with realistic ``nvidia-smi`` output from
``data/mock_nvidia_smi.py``; no GPU is required.
"""

import copy
import importlib.util
import json
import os
import random
import threading
from pathlib import Path
from typing import Any
from typing import cast

import pytest

import canary_nvidia as nvidia
from _canary.resource_pool.manager import ResourceManager
from _canary.resource_pool.rpool import NodeRequest
from _canary.resource_pool.rpool import ResourcePool
from _canary.resource_pool.rpool import ResourceUnavailable
from canary_nvidia import discovery

_spec = importlib.util.spec_from_file_location(
    "canary_nvidia_mock_smi", Path(__file__).parent / "data" / "mock_nvidia_smi.py"
)
assert _spec is not None and _spec.loader is not None
mock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock)

Gpu: Any = mock.Gpu
Mig: Any = mock.Mig


def discover(responses: dict[str, Any], **kwargs: Any) -> discovery.Discovery:
    return discovery.discover("nvidia-smi", runner=mock.Runner(responses), **kwargs)


def ids(result: discovery.Discovery) -> list[str]:
    return [g["id"] for g in result.gpus]


def mig_ids(gpus: list[Any], gpu_index: int) -> list[str]:
    parent = gpus[gpu_index].uuid(gpu_index)
    return [mock.mig_uuid(parent, d) for d in range(len(gpus[gpu_index].devices))]


def make_pool(gpu_specs: list[dict[str, Any]], cpus: int = 32) -> ResourcePool:
    return ResourcePool(
        {
            "nodes": [
                {
                    "id": "ws",
                    "resources": {
                        "cpus": [{"id": str(i), "slots": 1} for i in range(cpus)],
                        "gpus": gpu_specs,
                    },
                }
            ]
        }
    )


def request(gpus: int, cpus: int = 1) -> list[NodeRequest]:
    r = NodeRequest()
    r.add("cpus", cpus)
    r.add("gpus", gpus)
    return [r]


class _FakeJob:
    def __init__(self, resources: dict[str, list[dict[str, Any]]]) -> None:
        self.resources = resources
        self.variables: dict[str, str] = {}


def FakeJob(resources: dict[str, list[dict[str, Any]]]) -> Any:
    return cast(Any, _FakeJob(resources))


class FakeConfig:
    def __init__(self, **options: Any) -> None:
        self.options = options

    def getoption(self, name: str, default: Any = None) -> Any:
        return self.options.get(name, default)


def cfg(**options: Any) -> Any:
    return cast(Any, FakeConfig(**options))


def visible(allocation: dict[str, Any]) -> str | None:
    job = FakeJob(allocation["resources"])
    nvidia.canary_runteststart(job)
    return job.variables.get("CUDA_VISIBLE_DEVICES")


# --------------------------------------------------------------------------
# 1. Ordinary GPUs without MIG
# --------------------------------------------------------------------------


def test_ordinary_gpus_keep_legacy_resource_shape_and_skip_mig_queries():
    gpus = mock.plain_workstation()
    runner = mock.Runner(mock.scenario(gpus, driver="550.127.05"))
    result = discovery.discover("nvidia-smi", runner=runner)

    assert result.gpus == [
        {"id": str(i), "slots": 1, "properties": {"vendor": "nvidia", "uuid": g.uuid(i)}}
        for i, g in enumerate(gpus)
    ]
    assert runner.calls == [mock.QUERY]  # no -L / -q -x on non-MIG systems
    assert not result.warnings


def test_ordinary_gpus_cuda_visible_devices_unchanged():
    pool = make_pool(discover(mock.scenario(mock.plain_workstation())).gpus)
    allocation = pool.checkout(request(2))
    assert visible(allocation) == "0,1"


# --------------------------------------------------------------------------
# 2/3/5/8/14. MIG topologies, parent exclusion, duplicate indices
# --------------------------------------------------------------------------


def test_single_gpu_with_multiple_mig_instances():
    gpus = mock.single_a100_mig()
    result = discover(mock.scenario(gpus))

    assert ids(result) == mig_ids(gpus, 0)
    props = [g["properties"] for g in result.gpus]
    assert [(p["gpu_instance_id"], p["compute_instance_id"]) for p in props] == [
        (1, 0),
        (1, 1),
        (7, 0),
        (8, 0),
    ]
    parent = gpus[0].uuid(0)
    assert {p["parent_uuid"] for p in props} == {parent}
    assert all(p["mig"] is True and p["vendor"] == "nvidia" for p in props)
    # The two compute instances of GPU instance 1 share an allocation group.
    groups = [p["allocation_group"] for p in props]
    assert groups[0] == groups[1] == f"{parent}/gi1"
    assert len(set(groups)) == 3


def test_multiple_mig_gpus_with_duplicate_device_indices():
    gpus = mock.two_h100_mig()
    result = discover(mock.scenario(gpus))

    assert ids(result) == mig_ids(gpus, 0) + mig_ids(gpus, 1)
    assert len(set(ids(result))) == 6  # "Device 0" exists on both GPUs, UUIDs differ
    props = [g["properties"] for g in result.gpus]
    assert [p["mig_device_index"] for p in props] == [0, 1, 2, 0, 1, 2]
    # Same GI ids on different physical GPUs are different groups.
    assert len({p["allocation_group"] for p in props}) == 6


def test_mixed_ordinary_and_mig_gpus():
    gpus = mock.mixed_workstation()
    result = discover(mock.scenario(gpus))

    assert ids(result) == mig_ids(gpus, 0) + ["1", "2"]
    assert any("no MIG devices are configured" in w for w in result.warnings)


@pytest.mark.parametrize(
    "inventory", [mock.single_a100_mig, mock.two_h100_mig, mock.mixed_workstation]
)
def test_mig_enabled_physical_parent_is_never_registered(inventory):
    gpus = inventory()
    result = discover(mock.scenario(gpus))
    for i, gpu in enumerate(gpus):
        if gpu.mig != "Enabled":
            continue
        assert str(i) not in ids(result)
        assert gpu.uuid(i) not in ids(result)
        assert all(g["properties"].get("uuid") != gpu.uuid(i) for g in result.gpus)


def test_mig_enabled_gpu_without_instances_contributes_nothing():
    gpus = [Gpu(mock.H100, "Enabled", [])]
    result = discover(mock.scenario(gpus))
    assert result.gpus == []
    assert any("no MIG devices are configured" in w for w in result.warnings)


# --------------------------------------------------------------------------
# 6. Driver versions
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "driver,expect_mig",
    [
        ("535.230.02", False),
        ("565.57.01", False),
        ("569.99", False),
        ("570.86.10", True),
        ("570.133.20", True),
        ("580.82.07", True),
        ("595.58.03", True),
    ],
)
def test_driver_branch_gate_for_mig(driver, expect_mig):
    gpus = mock.mixed_workstation()
    result = discover(mock.scenario(gpus, driver=driver))
    if expect_mig:
        assert ids(result) == mig_ids(gpus, 0) + ["1", "2"]
    else:
        # Ordinary GPUs are preserved; MIG GPUs contribute nothing.
        assert ids(result) == ["1", "2"]
        assert any("older than R570" in w for w in result.warnings)


@pytest.mark.parametrize("driver", ["", "N/A", "[N/A]", "570.x"])
def test_unparseable_driver_version_disables_mig(driver):
    gpus = mock.single_a100_mig()
    result = discover(mock.scenario(gpus, driver=driver))
    assert result.gpus == []


def test_driver_major_parser():
    assert discovery.driver_major("570.133.20") == 570
    assert discovery.driver_major(" 580 ") == 580
    assert discovery.driver_major("bogus") is None


def test_pre_mig_driver_falls_back_to_legacy_query():
    gpus = mock.plain_workstation()
    responses = mock.scenario(gpus, driver="418.67")
    responses[mock.QUERY] = mock.fail(
        2, 'Field "mig.mode.current" is not a valid field to query.\n'
    )
    runner = mock.Runner(responses)
    result = discovery.discover("nvidia-smi", runner=runner)
    assert ids(result) == ["0", "1", "2", "3"]
    assert runner.calls == [mock.QUERY, mock.DRIVER_QUERY, mock.LEGACY_QUERY]


# --------------------------------------------------------------------------
# 16. Optional MIG-ignore behaviour
# --------------------------------------------------------------------------


def test_ignore_mode_schedules_only_full_gpus():
    gpus = mock.mixed_workstation()
    result = discover(mock.scenario(gpus), mig_mode=discovery.MIG_MODE_IGNORE)
    assert ids(result) == ["1", "2"]
    assert not any(g["properties"].get("mig") for g in result.gpus)
    assert any("ignored" in n for n in result.notes)


def test_ignore_mode_on_all_mig_system_yields_no_gpus():
    result = discover(mock.scenario(mock.two_h100_mig()), mig_mode=discovery.MIG_MODE_IGNORE)
    assert result.gpus == []


def test_invalid_mig_mode_rejected():
    with pytest.raises(ValueError):
        discover(mock.scenario(mock.plain_workstation()), mig_mode="on")
    with pytest.raises(Exception, match="invalid NVIDIA MIG mode"):
        nvidia._mig_mode_t("bogus")
    assert nvidia._mig_mode_t(" IGNORE ") == "ignore"


def test_plugin_reads_mig_mode_option(monkeypatch):
    seen: dict[str, Any] = {}

    def fake_discover(exe, *, mig_mode, runner=None):
        seen["mode"] = mig_mode
        return discovery.Discovery(gpus=[])

    monkeypatch.setattr(nvidia.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(nvidia.discovery, "discover", fake_discover)
    nvidia._nvidia_smi_list_gpus(cfg(nvidia_mig="ignore"))
    assert seen["mode"] == "ignore"
    nvidia._nvidia_smi_list_gpus(cfg())
    assert seen["mode"] == "auto"


# --------------------------------------------------------------------------
# 17/18/19. Malformed output, failures, duplicates, inconsistencies
# --------------------------------------------------------------------------


def _corrupt(key: str, old: str, new: str, inventory=mock.single_a100_mig):
    responses = mock.scenario(inventory())
    responses[key] = mock.ok(responses[key]["stdout"].replace(old, new, 1))
    return responses


@pytest.mark.parametrize(
    "responses",
    [
        pytest.param({mock.QUERY: mock.ok("0, GPU-1234, A100\n")}, id="too-few-fields"),
        pytest.param({mock.QUERY: mock.ok("x, GPU-12, A100, 570.1, Enabled\n")}, id="bad-index"),
        pytest.param({mock.QUERY: mock.ok("0, 1234, A100, 570.1, Enabled\n")}, id="bad-uuid"),
        pytest.param(
            {mock.QUERY: mock.ok("0, GPU-ab, A, 570.1, Disabled\n0, GPU-cd, B, 570.1, Disabled\n")},
            id="duplicate-index",
        ),
        pytest.param(
            {mock.QUERY: mock.ok("0, GPU-ab, A, 570.1, Disabled\n1, GPU-ab, B, 570.1, Disabled\n")},
            id="duplicate-gpu-uuid",
        ),
        pytest.param({mock.QUERY: mock.fail(9, "NVIDIA-SMI has failed")}, id="query-exit-9"),
        pytest.param({mock.QUERY: {"raise": "permission denied"}}, id="oserror"),
        pytest.param({mock.QUERY: {"timeout": True}}, id="timeout"),
    ],
)
def test_physical_inventory_failures_raise(responses):
    with pytest.raises(discovery.NvidiaSmiError):
        discover(responses)


def test_plugin_returns_none_on_inventory_failure(monkeypatch):
    def boom(exe, *, mig_mode, runner=None):
        raise discovery.NvidiaSmiError("NVIDIA-SMI has failed")

    monkeypatch.setattr(nvidia.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(nvidia.discovery, "discover", boom)
    assert nvidia._nvidia_smi_list_gpus(cfg()) is None


def test_missing_nvidia_smi(monkeypatch):
    monkeypatch.setattr(nvidia.shutil, "which", lambda name: None)
    assert nvidia._nvidia_smi_list_gpus(cfg()) is None
    with pytest.raises(ValueError, match="requires nvidia-smi"):
        nvidia.canary_configure(cfg())


def test_empty_inventory():
    result = discover({mock.QUERY: mock.ok("")})
    assert result.gpus == []


@pytest.mark.parametrize(
    "key,failure",
    [
        (mock.LIST, mock.fail(6, "Unable to determine the device handle")),
        (mock.XML, mock.fail(15, "Insufficient permissions")),
        (mock.LIST, {"timeout": True}),
        (mock.XML, mock.ok("<nvidia_smi_log><gpu>")),
    ],
)
def test_mig_query_failures_never_fall_back_to_parent(key, failure):
    gpus = mock.mixed_workstation()
    responses = mock.scenario(gpus)
    responses[key] = failure
    result = discover(responses)
    # Ordinary GPUs survive; no MIG device and no MIG parent is scheduled.
    assert ids(result) == ["1", "2"]
    assert any("MIG discovery failed" in w for w in result.warnings)


@pytest.mark.parametrize(
    "key,old,new,reason",
    [
        (mock.LIST, "Device  1:", "Device  9:", "differ between"),
        (mock.LIST, "  MIG 1g.5gb        Device  3", "  MIG 1g.5gb        Device  2", "differ"),
        (
            mock.XML,
            "<compute_instance_id>1</compute_instance_id>",
            "<compute_instance_id>0</compute_instance_id>",
            "duplicate GPU/compute",
        ),
        (mock.XML, "<index>3</index>", "<index>2</index>", "duplicate MIG device indices"),
    ],
)
def test_inconsistent_mig_topology_excludes_gpu(key, old, new, reason):
    responses = _corrupt(key, old, new)
    assert old in mock.scenario(mock.single_a100_mig())[key]["stdout"]
    result = discover(responses)
    assert result.gpus == []
    assert any(reason in w for w in result.warnings), result.warnings


@pytest.mark.parametrize(
    "key,old,new",
    [
        (mock.LIST, "(UUID: MIG-", "(UUID: MIG-GPU-"),  # pre-R470 naming
        (mock.LIST, "Device  0:", "Device:"),
        (mock.XML, "<gpu_instance_id>1</gpu_instance_id>", "<gpu_instance_id></gpu_instance_id>"),
        (mock.XML, "<gpu_instance_id>1</gpu_instance_id>", "<gpu_instance_id>-1</gpu_instance_id>"),
    ],
)
def test_malformed_mig_output_excludes_mig(key, old, new):
    result = discover(_corrupt(key, old, new))
    assert result.gpus == []
    assert any("MIG discovery failed" in w for w in result.warnings)


def test_mig_line_before_gpu_line():
    responses = mock.scenario(mock.single_a100_mig())
    lines = responses[mock.LIST]["stdout"].splitlines()
    responses[mock.LIST] = mock.ok("\n".join(lines[1:] + lines[:1]) + "\n")
    result = discover(responses)
    assert result.gpus == []


def test_duplicate_mig_uuid_excludes_all_owners():
    gpus = mock.two_h100_mig()
    responses = mock.scenario(gpus)
    dup = mig_ids(gpus, 0)[0]
    target = mig_ids(gpus, 1)[0]
    responses[mock.LIST] = mock.ok(responses[mock.LIST]["stdout"].replace(target, dup))
    result = discover(responses)
    assert result.gpus == []
    assert any("listed 2 times" in w for w in result.warnings)


def test_non_mig_gpu_listing_mig_children_is_excluded():
    gpus = mock.mixed_workstation()
    responses = mock.scenario(gpus)
    # Query says GPU 2 is MIG-disabled, but -L reports a MIG device on it.
    lines = responses[mock.LIST]["stdout"].splitlines()
    i = next(n for n, line in enumerate(lines) if line.startswith("GPU 2:"))
    lines.insert(
        i + 1, "  MIG 1g.10gb       Device  0: (UUID: MIG-00000000-0000-4000-8000-0000000000aa)"
    )
    responses[mock.LIST] = mock.ok("\n".join(lines) + "\n")
    result = discover(responses)
    assert "2" not in ids(result)
    assert ids(result) == mig_ids(gpus, 0) + ["1"]


def test_parent_index_mismatch_between_queries():
    gpus = mock.two_h100_mig()
    responses = mock.scenario(gpus)
    responses[mock.LIST] = mock.ok(responses[mock.LIST]["stdout"].replace("GPU 1:", "GPU 7:"))
    result = discover(responses)
    assert ids(result) == mig_ids(gpus, 0)
    assert any("index 1 in --query-gpu" in w for w in result.warnings)


def test_mig_gpu_missing_from_listing_or_xml():
    gpus = mock.two_h100_mig()
    responses = mock.scenario(gpus)
    second = gpus[1].uuid(1)
    lines = [ln for ln in responses[mock.LIST]["stdout"].splitlines() if second not in ln]
    # drop GPU 1 and its MIG lines from -L
    keep = []
    skipping = False
    for ln in responses[mock.LIST]["stdout"].splitlines():
        if ln.startswith("GPU "):
            skipping = second in ln
        if not skipping:
            keep.append(ln)
    assert lines  # sanity
    responses[mock.LIST] = mock.ok("\n".join(keep) + "\n")
    result = discover(responses)
    assert ids(result) == mig_ids(gpus, 0)
    assert any("missing from nvidia-smi -L" in w for w in result.warnings)

    responses = mock.scenario(gpus)
    xml = responses[mock.XML]["stdout"].replace(f"<uuid>{second}</uuid>", "<uuid>GPU-ffff</uuid>")
    responses[mock.XML] = mock.ok(xml)
    result = discover(responses)
    assert ids(result) == mig_ids(gpus, 0)
    assert any("missing from nvidia-smi -q -x" in w for w in result.warnings)


def test_unrecognized_mig_mode_is_not_scheduled():
    responses = {mock.QUERY: mock.ok("0, GPU-ab, NVIDIA X, 570.1, Pending\n")}
    result = discover(responses)
    assert result.gpus == []
    assert any("unrecognized MIG mode" in w for w in result.warnings)


def test_gpu_names_with_commas_parse():
    responses = {mock.QUERY: mock.ok("0, GPU-ab, NVIDIA RTX A6000, Rev A, 570.1, Disabled\n")}
    result = discover(responses)
    assert ids(result) == ["0"]


# --------------------------------------------------------------------------
# 9/10/11/12/14. Allocation through the real ResourcePool
# --------------------------------------------------------------------------


def test_independent_jobs_get_distinct_mig_devices_until_exhaustion():
    gpus = mock.mixed_workstation()
    pool = make_pool(discover(mock.scenario(gpus)).gpus)
    held = [pool.checkout(request(1)) for _ in range(4)]
    taken = [a["resources"]["gpus"][0]["id"] for a in held]
    assert sorted(taken) == sorted(mig_ids(gpus, 0) + ["1", "2"])
    assert not pool.accommodates(request(1))
    with pytest.raises(ResourceUnavailable):
        pool.checkout(request(1))

    # Release one job and the same device becomes available again.
    pool.checkin(held[0])
    again = pool.checkout(request(1))
    assert again["resources"]["gpus"][0]["id"] == taken[0]
    for a in [again, *held[1:]]:
        pool.checkin(a)
    assert pool.slots_available("gpus") == 4


def test_concurrent_checkout_never_double_allocates():
    gpus = mock.two_h100_mig()
    pool = make_pool(discover(mock.scenario(gpus)).gpus, cpus=64)
    lock = threading.Lock()
    owners: dict[str, int] = {}
    errors: list[str] = []
    done = threading.Event()

    def worker(n: int) -> None:
        rng = random.Random(n)
        for _ in range(200):
            with lock:
                try:
                    a = pool.checkout(request(rng.choice([1, 2])))
                except ResourceUnavailable:
                    continue
                for g in a["resources"]["gpus"]:
                    if g["id"] in owners:
                        errors.append(f"{g['id']} double allocated")
                    owners[g["id"]] = n
            with lock:
                for g in a["resources"]["gpus"]:
                    owners.pop(g["id"], None)
                pool.checkin(a)
        done.set()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert pool.slots_available("gpus") == 6


def test_multi_device_job_never_gets_two_cis_of_one_gpu_instance():
    gpus = mock.single_a100_mig()  # GI1 has 2 CIs, GI7 and GI8 have 1 each
    pool = make_pool(discover(mock.scenario(gpus)).gpus)

    assert pool.accommodates(request(3))
    a = pool.checkout(request(3))
    groups = [g["properties"]["allocation_group"] for g in a["resources"]["gpus"]]
    assert len(set(groups)) == 3
    pool.checkin(a)

    # Only 3 GPU instances exist: a 4-device job can never be enumerated by CUDA.
    outcome = pool.accommodates(request(4))
    assert not outcome
    assert "allocation-group" in (outcome.reason or "")
    with pytest.raises(ResourceUnavailable):
        pool.checkout(request(4))
    assert pool.slots_available("gpus") == 4  # rollback left the pool intact

    # All four devices remain usable by single-device jobs.
    held = [pool.checkout(request(1)) for _ in range(4)]
    assert len({a["resources"]["gpus"][0]["id"] for a in held}) == 4


def test_accommodates_and_checkout_agree_randomized():
    rng = random.Random(86)
    for trial in range(300):
        n_gi = rng.randint(1, 4)
        devices = []
        for gi in range(n_gi):
            for ci in range(rng.randint(1, 3)):
                devices.append(Mig("1c.mixed", gi + 1, ci))
        gpus = [Gpu(mock.A100, "Enabled", devices, seed=f"t{trial}")]
        if rng.random() < 0.5:
            gpus.append(Gpu(mock.L40S, "[N/A]", seed=f"l{trial}"))
        pool = make_pool(discover(mock.scenario(gpus)).gpus)
        held = []
        for _ in range(rng.randint(0, 3)):
            try:
                held.append(pool.checkout(request(1)))
            except ResourceUnavailable:
                pass
        want = rng.randint(1, 6)
        ok = bool(pool.accommodates(request(want)))
        try:
            a = pool.checkout(request(want))
        except ResourceUnavailable:
            assert not ok, f"trial {trial}: accommodates said yes but checkout failed"
        else:
            assert ok, f"trial {trial}: accommodates said no but checkout succeeded"
            groups = [
                g["properties"]["allocation_group"]
                for g in a["resources"]["gpus"]
                if "allocation_group" in g.get("properties", {})
            ]
            assert len(groups) == len(set(groups))
            held.append(a)
        for a in held:
            pool.checkin(a)
        assert pool.slots_available("gpus") == len(pool.first_node().resources["gpus"])


def test_transactional_rollback_on_partial_failure():
    gpus = mock.single_a100_mig()
    pool = make_pool(discover(mock.scenario(gpus)).gpus, cpus=2)
    r = NodeRequest()
    r.add("gpus", 2)
    r.add("cpus", 3)  # not satisfiable: forces a rollback inside Node.checkout
    node = pool.first_node()
    before = json.dumps(node.resources, sort_keys=True)
    with pytest.raises(ResourceUnavailable):
        node.checkout(r.resources)
    assert json.dumps(node.resources, sort_keys=True) == before


def test_multinode_rollback_restores_mig_devices():
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    pool = ResourcePool(
        {
            "nodes": [
                {"id": "a", "resources": {"cpus": [{"id": "0", "slots": 1}], "gpus": specs}},
                {"id": "b", "resources": {"cpus": [{"id": "0", "slots": 1}], "gpus": specs[:1]}},
            ]
        }
    )
    r1, r2 = NodeRequest(), NodeRequest()
    r1.add("gpus", 1)
    r2.add("gpus", 2)
    # Placement can satisfy r2 only on node a; r1 then goes to b. Make b fail
    # mid-checkout by draining it after placement validation would pass.
    before = pool.slots_available("gpus")
    pool.get_node("b").resources["gpus"][0]["slots"] = 0
    pool.get_node("b")._recompute_slots()
    with pytest.raises(ResourceUnavailable):
        pool.checkout([r1, r2])
    assert pool.slots_available("gpus") == before - 1  # only the manual drain


def test_oversubscribed_mig_device_may_repeat_within_its_group():
    specs = discover(mock.scenario([Gpu(mock.A100, "Enabled", [Mig("7g.40gb", 0, 0)])])).gpus
    for s in specs:
        s["slots"] = 2
    pool = make_pool(specs)
    a = pool.checkout(request(2))
    assert [g["id"] for g in a["resources"]["gpus"]] == [specs[0]["id"]] * 2
    assert visible(a) == specs[0]["id"]


def test_job_failure_returns_resources(monkeypatch):
    """A job that crashes still returns its MIG devices (queue.done path)."""
    import threading as _threading

    from _canary.execution.queue import ResourceQueue

    class Job:
        exclusive = False

        def __init__(self, name: str) -> None:
            self.id = name
            self._res: dict[str, Any] | None = None

        def free_resources(self):
            res, self._res = self._res, None
            return res

    pool = make_pool(discover(mock.scenario(mock.single_a100_mig())).gpus)
    q: Any = ResourceQueue.__new__(ResourceQueue)
    q.lock = _threading.Lock()
    q.rpool = pool
    q._busy = {}
    q._finished = {}
    q.exclusive_job_id = None
    job: Any = Job("crashy")
    job._res = pool.checkout(request(2))
    q._busy[job.id] = job
    assert pool.slots_available("gpus") == 2
    q.done(job)  # called by the executor regardless of job outcome
    assert pool.slots_available("gpus") == 4


# --------------------------------------------------------------------------
# 13/14/15. CUDA_VISIBLE_DEVICES
# --------------------------------------------------------------------------


def test_cuda_visible_devices_uses_mig_uuids():
    gpus = mock.two_h100_mig()
    pool = make_pool(discover(mock.scenario(gpus)).gpus)
    a = pool.checkout(request(2))
    value = visible(a)
    assert value is not None
    parts = value.split(",")
    assert len(parts) == 2 and all(p.startswith("MIG-") for p in parts)
    assert set(parts) <= set(mig_ids(gpus, 0) + mig_ids(gpus, 1))


def test_cuda_visible_devices_mixed_allocation_uses_uuids_for_full_gpus():
    gpus = mock.mixed_workstation()
    specs = discover(mock.scenario(gpus)).gpus
    by_id = {s["id"]: s for s in specs}
    job = FakeJob(
        {"gpus": [dict(by_id[mig_ids(gpus, 0)[0]], node="ws"), dict(by_id["1"], node="ws")]}
    )
    nvidia.canary_runteststart(job)
    assert job.variables["CUDA_VISIBLE_DEVICES"] == f"{mig_ids(gpus, 0)[0]},{gpus[1].uuid(1)}"


def test_cuda_visible_devices_drops_second_ci_of_same_gpu_instance(caplog):
    gpus = mock.single_a100_mig()
    specs = discover(mock.scenario(gpus)).gpus
    # e.g. an exclusive job or a hand-written pool that bypasses group checks
    job = FakeJob({"gpus": [dict(s, node="ws") for s in specs]})
    nvidia.canary_runteststart(job)
    m = mig_ids(gpus, 0)
    assert job.variables["CUDA_VISIBLE_DEVICES"] == ",".join([m[0], m[2], m[3]])


def test_cuda_visible_devices_groups_derived_without_allocation_group_property():
    gpus = mock.single_a100_mig()
    specs = discover(mock.scenario(gpus)).gpus
    for s in specs:
        s["properties"].pop("allocation_group")
    job = FakeJob({"gpus": [dict(s, node="ws") for s in specs[:2]]})
    nvidia.canary_runteststart(job)
    assert job.variables["CUDA_VISIBLE_DEVICES"] == mig_ids(gpus, 0)[0]


def test_user_cuda_visible_devices_override_respected_for_mig():
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    job = FakeJob({"gpus": [dict(specs[0], node="ws")]})
    job.variables["CUDA_VISIBLE_DEVICES"] = "MIG-user-choice"
    nvidia.canary_runteststart(job)
    assert job.variables["CUDA_VISIBLE_DEVICES"] == "MIG-user-choice"


def test_amd_allocation_untouched_by_nvidia_mig_logic():
    job = FakeJob(
        {"gpus": [{"node": "ws", "id": "0", "slots": 1, "properties": {"vendor": "AMD"}}]}
    )
    nvidia.canary_runteststart(job)
    assert "CUDA_VISIBLE_DEVICES" not in job.variables


# --------------------------------------------------------------------------
# Resource-pool hook interactions and 21. snapshot/restore
# --------------------------------------------------------------------------


def test_pool_update_respects_manual_gpu_pool(monkeypatch):
    called = []
    monkeypatch.setattr(nvidia, "_nvidia_smi_discover", lambda c: called.append(1))
    pool = make_pool([{"id": "manual", "slots": 1}])
    nvidia.canary_resource_pool_update(cfg(), pool)
    assert not called
    assert pool.first_node().get_resource("gpus") == [{"id": "manual", "slots": 1}]


def test_snapshot_round_trip_preserves_mig_groups():
    gpus = mock.single_a100_mig()
    pool = make_pool(discover(mock.scenario(gpus)).gpus)
    manager: Any = ResourceManager.__new__(ResourceManager)
    manager.config = None
    manager._pool = pool
    manager._snapshot_state = None
    state = json.loads(json.dumps(manager.snapshot()))  # must be plain data

    child: Any = ResourceManager.__new__(ResourceManager)
    child.config = None
    child._pool = None
    child._snapshot_state = None
    child.load_snapshot(state)
    restored = child.get_pool()
    assert restored.getstate() == pool.getstate()
    assert not restored.accommodates(request(4))  # group semantics survive
    a = restored.checkout(request(3))
    assert len({g["properties"]["allocation_group"] for g in a["resources"]["gpus"]}) == 3


def test_resource_pool_file_with_mig_devices(tmp_path):
    """Hand-written pools may describe MIG devices with allocation groups."""
    from _canary.resource_pool.hooks import read_pool_file

    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    f = tmp_path / "pool.json"
    f.write_text(
        json.dumps(
            {
                "nodes": [
                    {"id": "ws", "resources": {"cpus": [{"id": "0", "slots": 1}], "gpus": specs}}
                ]
            }
        )
    )
    data = read_pool_file(str(f))
    assert data is not None
    data.pop("allow_multinode", None)
    pool = ResourcePool(data)
    r = NodeRequest()
    r.add("cpus", 1)
    r.add("gpus", 4)
    assert not pool.accommodates([r])


# --------------------------------------------------------------------------
# End-to-end: real `canary run` with a fake nvidia-smi on PATH
# --------------------------------------------------------------------------

PYT = """\
import os, sys, time
import canary_pyt
canary_pyt.directives.gpus({gpus})
{param}

def test():
    import canary
    inst = canary.get_instance()
    name = inst.display_name if hasattr(inst, "display_name") else inst.name
    start = time.time()
    time.sleep(0.4)
    end = time.time()
    with open(os.environ["MIG_E2E_LOG"], "a") as fh:
        fh.write("%s|%s|%r|%r\\n" % (name, os.environ.get("CUDA_VISIBLE_DEVICES", ""), start, end))
    return {rc}

if __name__ == "__main__":
    sys.exit(test())
"""


def _run_canary(tmp_path: Path, inventory, files: dict[str, str], *extra: str):
    from _canary.testing import CanaryCommand
    from _canary.util.filesystem import working_dir

    env = dict(os.environ)
    env.update(mock.write_fake_nvidia_smi(tmp_path / "bin", mock.scenario(inventory)))
    env["MIG_E2E_LOG"] = str(tmp_path / "e2e.log")
    env.pop("CUDA_VISIBLE_DEVICES", None)
    # Let the mocked NVIDIA inventory populate the GPU pool.
    env.pop("CANARY_TESTING_GPUS", None)
    env.pop("_CANARY_TESTING_GPUS", None)
    work = tmp_path / "suite"
    work.mkdir()
    for name, body in files.items():
        (work / name).write_text(body)
    run = CanaryCommand("run")
    run.add_default_args(*extra)  # global options such as -p must precede 'run'
    with working_dir(str(work)):
        cp = run("--workers", "6", ".", env=env, capture_output=True, text=True)
    log = tmp_path / "e2e.log"
    rows = []
    if log.exists():
        for line in log.read_text().splitlines():
            name, devs, start, end = line.split("|")
            rows.append((name, devs.split(",") if devs else [], float(start), float(end)))
    return cp, rows, tmp_path / "bin" / "calls.log"


def _overlaps(rows):
    for i, (n1, d1, s1, e1) in enumerate(rows):
        for n2, d2, s2, e2 in rows[i + 1 :]:
            if s1 < e2 and s2 < e1:
                yield (n1, n2, set(d1) & set(d2))


@pytest.mark.integration
def test_e2e_canary_run_schedules_mig_devices(tmp_path, monkeypatch):
    monkeypatch.setenv("CANARY_TESTING_GPUS", "4")
    monkeypatch.setenv("_CANARY_TESTING_GPUS", "4")
    inventory = mock.mixed_workstation()
    files = {f"one{i}.pyt": PYT.format(gpus=1, param="", rc=0) for i in range(8)}
    files["two.pyt"] = PYT.format(gpus=2, param="", rc=0)
    files["fails.pyt"] = PYT.format(gpus=1, param="", rc=1)  # job failure
    cp, rows, calls = _run_canary(tmp_path, inventory, files, "-p", "canary_nvidia")
    assert len(rows) == 10, (cp.stdout, cp.stderr)
    m = mig_ids(inventory, 0)
    allowed = set(m) | {"1", "2", inventory[1].uuid(1), inventory[2].uuid(2)}
    parents = {"0", "3", inventory[0].uuid(0), inventory[3].uuid(3)}
    for name, devs, _, _ in rows:
        assert devs and set(devs) <= allowed, (name, devs)
        assert not set(devs) & parents
    two = next(r for r in rows if r[0].startswith("two"))
    assert len(two[1]) == 2
    for n1, n2, shared in _overlaps(rows):
        assert not shared, f"{n1} and {n2} ran concurrently on {shared}"
    # MIG devices were actually used, and discovery ran once in the parent.
    assert any(d.startswith("MIG-") for r in rows for d in r[1])
    assert calls.read_text().splitlines().count(mock.QUERY) == 1


@pytest.mark.integration
def test_e2e_canary_run_mig_ignore(tmp_path):
    inventory = mock.mixed_workstation()
    files = {f"one{i}.pyt": PYT.format(gpus=1, param="", rc=0) for i in range(4)}
    cp, rows, _ = _run_canary(
        tmp_path, inventory, files, "-p", "canary_nvidia", "--nvidia-mig=ignore"
    )
    assert len(rows) == 4, (cp.stdout, cp.stderr)
    assert {d for r in rows for d in r[1]} <= {"1", "2"}


@pytest.mark.integration
def test_e2e_unsatisfiable_multi_mig_job_is_not_run(tmp_path):
    # One A100 with a single GPU instance split into 2 compute instances:
    # CUDA can only see one, so a 2-GPU job must not be scheduled.
    inventory = [Gpu(mock.A100, "Enabled", [Mig("1c.7g.40gb", 0, 0), Mig("1c.7g.40gb", 0, 1)])]
    files = {
        "two.pyt": PYT.format(gpus=2, param="", rc=0),
        "one.pyt": PYT.format(gpus=1, param="", rc=0),
    }
    cp, rows, _ = _run_canary(tmp_path, inventory, files, "-p", "canary_nvidia")
    names = [r[0] for r in rows]
    assert any(n.startswith("one") for n in names), (cp.stdout, cp.stderr)
    assert not any(n.startswith("two") for n in names)
    assert "allocation-group" in (cp.stdout + cp.stderr) or "not enough resources" in (
        cp.stdout + cp.stderr
    )


# --------------------------------------------------------------------------
# Regressions from the independent audit
# --------------------------------------------------------------------------


def test_legacy_fallback_when_invalid_field_message_is_on_stdout():
    responses = mock.scenario(mock.plain_workstation(), driver="418.67")
    responses[mock.QUERY] = {
        "rc": 2,
        "stdout": 'Field "mig.mode.current" is not a valid field to query.\n',
        "stderr": "Run 'nvidia-smi -h' for help.\n",
    }
    assert ids(discover(responses)) == ["0", "1", "2", "3"]


def test_undecodable_output_is_a_discovery_error():
    class Runner:
        def __call__(self, args):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    with pytest.raises(discovery.NvidiaSmiError):
        discovery.discover("nvidia-smi", runner=cast(Any, Runner()))


def _multinode_job(nodes: int, gpus: int) -> Any:
    requests = []
    for _ in range(nodes):
        r = NodeRequest()
        r.add("cpus", 1)
        r.add("gpus", gpus)
        requests.append(r)

    class Job:
        def required_resources(self):
            return requests

    return Job()


def _with_pool(monkeypatch, pool: ResourcePool) -> None:
    class Manager:
        def get_pool(self):
            return pool

    monkeypatch.setattr(nvidia.canary.config, "resource_manager", Manager(), raising=False)


def test_multinode_gpu_job_rejected_on_mig_pool(monkeypatch):
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    _with_pool(monkeypatch, make_pool(specs))
    outcome = nvidia.canary_resource_pool_accommodates(_multinode_job(2, 1))
    assert outcome is not None and not outcome
    assert "multi-node" in outcome.reason
    # Single-node and GPU-free multi-node jobs defer to the core hook.
    assert nvidia.canary_resource_pool_accommodates(_multinode_job(1, 2)) is None
    assert nvidia.canary_resource_pool_accommodates(_multinode_job(2, 0)) is None


def test_multinode_gpu_job_allowed_without_mig(monkeypatch):
    specs = discover(mock.scenario(mock.plain_workstation())).gpus
    _with_pool(monkeypatch, make_pool(specs))
    assert nvidia.canary_resource_pool_accommodates(_multinode_job(2, 1)) is None


def test_vvtest_resource_ids_accept_mig_uuids():
    import canary_vvtest

    specs = discover(mock.scenario(mock.mixed_workstation())).gpus
    gpu_ids = [s["id"] for s in specs]  # MIG UUIDs and plain indices
    assert canary_vvtest._device_ids(gpu_ids) == [int(i) if i.isdigit() else i for i in gpu_ids]
    assert canary_vvtest._device_ids(["0", "3"]) == [0, 3]  # unchanged for plain GPUs


# --------------------------------------------------------------------------
# Second audit (requested review)
# --------------------------------------------------------------------------


def _disabled_gpu_with_mig_children_and_failing_xml():
    gpus = [Gpu(mock.H100, "Disabled"), Gpu(mock.A100, "Enabled", [Mig("3g.20gb", 1, 0)])]
    responses = mock.scenario(gpus)
    lines = responses[mock.LIST]["stdout"].splitlines()
    lines.insert(
        1, "  MIG 1g.10gb       Device  0: (UUID: MIG-00000000-0000-4000-8000-0000000000aa)"
    )
    responses[mock.LIST] = mock.ok("\n".join(lines) + "\n")
    responses[mock.XML] = mock.fail(15, "Insufficient permissions")
    return gpus, responses


def test_contradicted_parent_excluded_even_when_xml_query_fails():
    gpus, responses = _disabled_gpu_with_mig_children_and_failing_xml()
    result = discover(responses)
    assert result.gpus == []
    assert any("is reported without MIG" in w for w in result.warnings)
    assert any("MIG discovery failed" in w for w in result.warnings)


def test_xml_failure_keeps_consistent_full_gpus():
    gpus = mock.mixed_workstation()
    responses = mock.scenario(gpus)
    responses[mock.XML] = mock.fail(15, "Insufficient permissions")
    assert ids(discover(responses)) == ["1", "2"]


def test_xml_not_queried_when_no_mig_gpu_survives_validation():
    gpus = [Gpu(mock.L40S, "[N/A]"), Gpu(mock.A100, "Enabled", [Mig("3g.20gb", 1, 0)])]
    responses = mock.scenario(gpus, driver="565.57.01")  # MIG devices not eligible
    runner = mock.Runner(responses)
    discovery.discover("nvidia-smi", runner=runner)
    assert mock.XML not in runner.calls and mock.LIST in runner.calls


def test_full_gpu_missing_from_listing_is_excluded():
    gpus = mock.mixed_workstation()
    responses = mock.scenario(gpus)
    out = "\n".join(
        ln for ln in responses[mock.LIST]["stdout"].splitlines() if not ln.startswith("GPU 2:")
    )
    responses[mock.LIST] = mock.ok(out + "\n")
    assert ids(discover(responses)) == mig_ids(gpus, 0) + ["1"]


@pytest.mark.parametrize(
    "driver_response,expect",
    [
        (mock.ok("418.67\n418.67\n418.67\n418.67\n"), "fallback"),
        (mock.ok("535.230.02\n"), "error"),  # MIG-capable driver: never assume no MIG
        (mock.ok("570.133.20\n418.67\n"), "error"),
        (mock.ok("garbage\n"), "error"),
        (mock.ok(""), "error"),
        (mock.fail(2, 'Field "driver_version" is not a valid field to query.'), "error"),
    ],
)
def test_legacy_fallback_requires_confirmed_pre_mig_driver(driver_response, expect):
    responses = mock.scenario(mock.plain_workstation(), driver="418.67")
    responses[mock.QUERY] = mock.fail(2, 'Field "mig.mode.current" is not a valid field to query.')
    responses[mock.DRIVER_QUERY] = driver_response
    if expect == "fallback":
        assert ids(discover(responses)) == ["0", "1", "2", "3"]
    else:
        with pytest.raises(discovery.NvidiaSmiError, match="could not be confirmed"):
            discover(responses)


def test_mig_devices_carry_64_device_class():
    for spec in discover(mock.scenario(mock.single_a100_mig())).gpus:
        assert spec["properties"]["allocation_class"] == discovery.MIG_ALLOCATION_CLASS
        assert spec["properties"]["allocation_class_limit"] == 64


def _many_mig_pool(n_mig: int, n_full: int) -> list[dict[str, Any]]:
    gpus = [
        Gpu(mock.H100, "Enabled", [Mig("1g.10gb", 10 + d, 0) for d in range(7)], seed=f"m{i}")
        for i in range((n_mig + 6) // 7)
    ]
    specs = discover(mock.scenario(gpus)).gpus[:n_mig]
    specs += [
        {"id": str(100 + i), "slots": 1, "properties": {"vendor": "nvidia", "uuid": f"GPU-{i:08x}"}}
        for i in range(n_full)
    ]
    return specs


def test_job_gets_at_most_64_mig_devices_without_reducing_pool_capacity():
    specs = _many_mig_pool(70, 2)
    pool = make_pool(specs, cpus=128)
    assert not pool.accommodates(request(67))  # 64 MIG + 2 full is the per-job maximum
    a = pool.checkout(request(66))
    got = a["resources"]["gpus"]
    assert sum(1 for g in got if g["properties"].get("mig")) == 64
    assert len({g["id"] for g in got}) == 66
    v = visible(a)
    assert v is not None and len(v.split(",")) == 66
    # The 6 MIG devices left over are still schedulable by other jobs.
    others = [pool.checkout(request(1)) for _ in range(6)]
    assert all(o["resources"]["gpus"][0]["properties"].get("mig") for o in others)
    for o in [a, *others]:
        pool.checkin(o)
    assert pool.slots_available("gpus") == 72


def test_runtime_visibility_caps_exclusive_allocations_at_64_mig(monkeypatch):
    specs = _many_mig_pool(70, 0)
    warnings: list[str] = []

    class Logger:
        def warning(self, msg):
            warnings.append(msg)

    monkeypatch.setattr(nvidia.canary, "get_logger", lambda name: Logger())
    job = FakeJob({"gpus": [dict(s, node="ws") for s in specs]})
    nvidia.canary_runteststart(job)
    assert len(job.variables["CUDA_VISIBLE_DEVICES"].split(",")) == 64
    assert sum("at most 64" in w for w in warnings) == 6


def test_exclusive_job_sees_at_least_the_devices_it_requested():
    gpus = mock.single_a100_mig()  # 4 devices in 3 GPU instances
    pool = make_pool(discover(mock.scenario(gpus)).gpus)
    r = NodeRequest()
    r.add("cpus", 1)
    r.add("gpus", 3)
    r.exclusive = True
    a = pool.checkout([r])
    v = visible(a)
    assert v is not None and len(v.split(",")) >= 3
    pool.checkin(a)
    r4 = NodeRequest()
    r4.add("gpus", 4)
    r4.exclusive = True
    assert not pool.accommodates([r4])


def test_duplicate_device_names_warn(monkeypatch):
    warnings: list[str] = []

    class Logger:
        def warning(self, msg):
            warnings.append(msg)

    monkeypatch.setattr(nvidia.canary, "get_logger", lambda name: Logger())
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    twin = {"id": "7", "slots": 1, "properties": {"vendor": "nvidia", "uuid": specs[0]["id"]}}
    job = FakeJob({"gpus": [dict(specs[0], node="ws"), dict(twin, node="ws")]})
    nvidia.canary_runteststart(job)
    assert any("both name device" in w for w in warnings)


@pytest.mark.parametrize(
    "devices,expect_groups",
    [
        # Unambiguous: one split GI, profiles unique to it.
        ([Mig("1c.3g.20gb", 1, 0), Mig("1c.3g.20gb", 1, 1), Mig("1g.5gb", 7, 0)], 2),
        # Two split GIs with identical CI profiles: merged conservatively.
        (
            [
                Mig("1c.2g.10gb", 3, 0),
                Mig("1c.2g.10gb", 3, 1),
                Mig("1c.2g.10gb", 4, 0),
                Mig("1c.2g.10gb", 4, 1),
            ],
            1,
        ),
        # A single small CI with the same profile as a split GI's CIs: merged.
        ([Mig("1c.3g.20gb", 1, 0), Mig("1c.3g.20gb", 1, 1), Mig("1c.3g.20gb", 2, 0)], 1),
        # Identical single-CI GIs: no merge needed (a swap cannot mis-group).
        ([Mig("1g.5gb", 7, 0), Mig("1g.5gb", 8, 0), Mig("1g.5gb", 9, 0)], 3),
    ],
)
def test_ambiguous_index_join_merges_groups_conservatively(devices, expect_groups):
    gpus = [Gpu(mock.A100, "Enabled", devices)]
    result = discover(mock.scenario(gpus))
    assert len(result.gpus) == len(devices)  # capacity never reduced
    assert len({g["properties"]["allocation_group"] for g in result.gpus}) == expect_groups


def test_profile_contradicting_xml_topology_excludes_gpu():
    gpus = [
        Gpu(
            mock.A100,
            "Enabled",
            [Mig("1c.3g.20gb", 1, 0), Mig("1c.3g.20gb", 1, 1), Mig("1g.5gb", 7, 0)],
        )
    ]
    responses = mock.scenario(gpus)
    # Swap the profiles of device 1 (in a 2-CI GI) and device 2: an index mismatch.
    out = responses[mock.LIST]["stdout"].splitlines()
    out[2], out[3] = (
        out[2].replace("1c.3g.20gb", "1g.5gb    "),
        out[3].replace("1g.5gb    ", "1c.3g.20gb"),
    )
    responses[mock.LIST] = mock.ok("\n".join(out) + "\n")
    result = discover(responses)
    assert result.gpus == []
    assert any("compute instances" in w for w in result.warnings)


def test_gpu_count_override_cannot_reintroduce_mig_parent(monkeypatch):
    gpus = mock.mixed_workstation()
    result = discover(mock.scenario(gpus))
    monkeypatch.setattr(nvidia, "_nvidia_smi_discover", lambda c: result)
    pool = make_pool([])
    nvidia.canary_resource_pool_update(cfg(), pool)
    pool.set_resource_count("gpus", 2)  # what -r gpus=2 does afterwards
    _with_pool(monkeypatch, pool)
    outcome = nvidia.canary_resource_pool_accommodates(_multinode_job(1, 1))
    assert outcome is not None and not outcome and "MIG enabled" in outcome.reason
    # CPU-only jobs are unaffected.
    assert nvidia.canary_resource_pool_accommodates(_multinode_job(1, 0)) is None


def test_override_without_parent_collision_is_allowed(monkeypatch):
    gpus = [Gpu(mock.L40S), Gpu(mock.L40S), Gpu(mock.A100, "Enabled", [Mig("7g.40gb", 0, 0)])]
    result = discover(mock.scenario(gpus))
    monkeypatch.setattr(nvidia, "_nvidia_smi_discover", lambda c: result)
    pool = make_pool([])
    nvidia.canary_resource_pool_update(cfg(), pool)
    pool.set_resource_count("gpus", 2)  # indices 0,1 are the L40S cards
    _with_pool(monkeypatch, pool)
    assert nvidia.canary_resource_pool_accommodates(_multinode_job(1, 1)) is None


def test_mig_parents_survive_snapshot_and_node_copy():
    from _canary.resource_pool.rpool import Node

    pool = make_pool([])
    pool.first_node().additional_properties[nvidia.MIG_PARENTS_PROPERTY] = [
        {"index": "0", "uuid": "GPU-a"}
    ]
    pool.first_node().set_resource("gpus", [{"id": "0", "slots": 1}])
    first = pool.first_node()
    pool.add_node(
        Node(
            id="1",
            resources=copy.deepcopy(first.resources),
            additional_properties=copy.deepcopy(first.additional_properties),
        )
    )
    restored = ResourcePool(json.loads(json.dumps(pool.getstate())))
    assert all(nvidia._unsafe_mig_parents(n) == ["0"] for n in restored.nodes)


def test_hand_written_mig_pool_gets_derived_constraints():
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    for s in specs:
        for key in ("allocation_group", "allocation_class", "allocation_class_limit"):
            s["properties"].pop(key)
    pool = make_pool(specs)
    nvidia.canary_resource_pool_update(cfg(), pool)
    assert not pool.accommodates(request(4))  # CI pair on GI 1 is grouped again
    a = pool.checkout(request(3))
    v = visible(a)
    assert v is not None and len(v.split(",")) == 3


def test_allocator_randomized_with_groups_classes_and_oversubscription():
    rng = random.Random(8664)
    for trial in range(2000):
        devs: list[dict[str, Any]] = []
        for i in range(rng.randint(1, 12)):
            props: dict[str, Any] = {}
            if rng.random() < 0.7:
                props["allocation_group"] = f"g{rng.randint(0, 4)}"
            if rng.random() < 0.6:
                props["allocation_class"] = "c"
                props["allocation_class_limit"] = rng.randint(1, 4)
            devs.append({"id": f"d{i}", "slots": rng.choice([1, 1, 2, 3]), "properties": props})
        # one limit per class, as discovery produces
        lim = rng.randint(1, 4)
        for d in devs:
            if "allocation_class" in d["properties"]:
                d["properties"]["allocation_class_limit"] = lim
        pool = make_pool(devs, cpus=64)
        held = []
        for _ in range(rng.randint(0, 4)):
            try:
                held.append(pool.checkout(request(rng.randint(1, 3))))
            except ResourceUnavailable:
                pass
        want = rng.randint(1, 8)
        ok = bool(pool.accommodates(request(want)))
        try:
            a = pool.checkout(request(want))
        except ResourceUnavailable:
            assert not ok, trial
        else:
            assert ok, trial
            got = a["resources"]["gpus"]
            groups: dict[str, set[str]] = {}
            classed: set[str] = set()
            for g in got:
                p = g.get("properties", {})
                if "allocation_group" in p:
                    groups.setdefault(p["allocation_group"], set()).add(g["id"])
                if "allocation_class" in p:
                    classed.add(g["id"])
            assert all(len(v) == 1 for v in groups.values()), trial
            assert len(classed) <= lim, trial
            held.append(a)
        for h in held:
            pool.checkin(h)
        assert pool.slots_available("gpus") == sum(d["slots"] for d in devs), trial


# --------------------------------------------------------------------------
# Third audit: contradicted parents and mismatched -L / -q -x indices
# --------------------------------------------------------------------------


def test_contradicted_parent_is_recorded_and_protected_from_gpu_count_override(monkeypatch):
    gpus = [Gpu(mock.H100, "Disabled"), Gpu(mock.A100, "Enabled", [Mig("3g.20gb", 1, 0)])]
    responses = mock.scenario(gpus)
    lines = responses[mock.LIST]["stdout"].splitlines()
    lines.insert(
        1, "  MIG 1g.10gb       Device  0: (UUID: MIG-00000000-0000-4000-8000-0000000000aa)"
    )
    responses[mock.LIST] = mock.ok("\n".join(lines) + "\n")
    result = discover(responses)
    assert "0" not in ids(result)
    assert {"index": "0", "uuid": gpus[0].uuid(0)} in result.mig_parents

    monkeypatch.setattr(nvidia, "_nvidia_smi_discover", lambda c: result)
    pool = make_pool([])
    nvidia.canary_resource_pool_update(cfg(), pool)
    pool.set_resource_count("gpus", 1)  # -r gpus=1 reintroduces index 0
    assert nvidia._unsafe_mig_parents(pool.first_node()) == ["0"]
    _with_pool(monkeypatch, pool)
    outcome = nvidia.canary_resource_pool_accommodates(_multinode_job(1, 1))
    assert outcome is not None and not outcome


def _true_co_gi_pairs(gpus: list[Any]) -> list[tuple[str, str]]:
    """Pairs of MIG UUIDs that really share a GPU instance."""
    pairs = []
    for i, gpu in enumerate(gpus):
        uuids = mig_ids(gpus, i)
        for a in range(len(gpu.devices)):
            for b in range(a + 1, len(gpu.devices)):
                if gpu.devices[a].gi == gpu.devices[b].gi:
                    pairs.append((uuids[a], uuids[b]))
    return pairs


def _permute_xml_indices(responses: dict[str, Any], perm: list[int]) -> None:
    xml = responses[mock.XML]["stdout"]
    for d in range(len(perm)):
        xml = xml.replace(f"<index>{d}</index>", f"<index>@{perm[d]}@</index>")
    responses[mock.XML] = mock.ok(xml.replace("@", ""))


def test_mismatched_index_join_with_different_ci_profiles_cannot_split_a_gpu_instance():
    # GI 1 has two 1c.3g compute instances; GI 3 and GI 4 hold one 1c.2g each.
    gpus = [
        Gpu(
            mock.A100,
            "Enabled",
            [
                Mig("1c.3g.20gb", 1, 0),
                Mig("1c.3g.20gb", 1, 1),
                Mig("1c.2g.10gb", 3, 0),
                Mig("1c.2g.10gb", 4, 0),
            ],
        )
    ]
    responses = mock.scenario(gpus)
    # nvidia-smi -q -x numbers the devices differently from -L: the XML now
    # places the two 1c.2g devices in GI 1 and the 1c.3g devices alone.
    _permute_xml_indices(responses, [2, 3, 0, 1])
    result = discover(responses)
    assert len(result.gpus) == 4  # every device stays schedulable
    group = {g["id"]: g["properties"]["allocation_group"] for g in result.gpus}
    for a, b in _true_co_gi_pairs(gpus):
        assert group[a] == group[b], "two CIs of one GPU instance could go to one job"
    pool = make_pool(result.gpus)
    for _ in range(20):
        a = pool.checkout(request(2)) if pool.accommodates(request(2)) else None
        if a is None:
            break
        got = {g["id"] for g in a["resources"]["gpus"]}
        assert not any({x, y} <= got for x, y in _true_co_gi_pairs(gpus))
        pool.checkin(a)


def test_randomized_index_mismatch_never_splits_a_gpu_instance():
    rng = random.Random(1986)
    profiles_full = ["1g.5gb", "2g.10gb", "3g.20gb", "4g.20gb", "7g.40gb"]
    checked = 0
    for trial in range(3000):
        devices: list[Any] = []
        gi = 1
        for _ in range(rng.randint(1, 4)):
            gpart = rng.choice(["2g.10gb", "3g.20gb", "4g.20gb"])
            n_ci = rng.choice([1, 1, 2, 3])
            for ci in range(n_ci):
                if n_ci == 1 and rng.random() < 0.5:
                    prof = rng.choice(profiles_full)
                else:
                    prof = f"1c.{gpart}"
                devices.append(Mig(prof, gi, ci))
            gi += 1
        gpus = [Gpu(mock.A100, "Enabled", devices, seed=f"r{trial}")]
        responses = mock.scenario(gpus)
        perm = list(range(len(devices)))
        rng.shuffle(perm)
        _permute_xml_indices(responses, perm)
        result = discover(responses)
        if not result.gpus:
            continue  # rejected as inconsistent: safe
        checked += 1
        assert len(result.gpus) == len(devices)
        group = {g["id"]: g["properties"]["allocation_group"] for g in result.gpus}
        for a, b in _true_co_gi_pairs(gpus):
            assert group[a] == group[b], (trial, [d.profile for d in devices], perm)
    assert checked > 1000  # most mismatches are accepted, so the guard is exercised


@pytest.mark.parametrize("invalid", ["x", None, True, -1, 1.5, ""])
@pytest.mark.parametrize("explicit_group", [False, True])
def test_malformed_mig_pool_file_fails_during_loading(tmp_path, invalid, explicit_group):
    from _canary.resource_pool.hooks import read_pool_file

    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    broken = specs[0]
    broken["properties"]["gpu_instance_id"] = invalid
    if not explicit_group:
        broken["properties"].pop("allocation_group")
    path = tmp_path / "resource_pool.json"
    path.write_text(json.dumps(make_pool(specs).getstate()))
    data = read_pool_file(str(path))
    assert data is not None
    data.pop("allow_multinode", None)
    pool = ResourcePool(data)
    with pytest.raises(ValueError, match=r"MIG resource .*invalid gpu_instance_id") as error:
        nvidia.canary_resource_pool_update(cfg(), pool)
    assert broken["id"] in str(error.value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("parent_uuid", ""),
        ("allocation_group", []),
        ("allocation_class", "other"),
        ("allocation_class_limit", 65),
        ("allocation_class_limit", True),
    ],
)
def test_malformed_mig_pool_constraints_rejected(field, value):
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    specs[0]["properties"][field] = value
    pool = make_pool(specs)
    with pytest.raises(ValueError, match=f"MIG resource .*invalid {field}"):
        nvidia.canary_resource_pool_update(cfg(), pool)


def test_malformed_mig_runtime_metadata_has_resource_identity():
    specs = discover(mock.scenario(mock.single_a100_mig())).gpus
    broken = specs[0]
    broken["properties"].pop("allocation_group")
    broken["properties"]["gpu_instance_id"] = "x"
    job = FakeJob({"gpus": [broken]})
    with pytest.raises(ValueError, match=r"MIG resource .*invalid gpu_instance_id") as error:
        nvidia.canary_runteststart(job)
    assert broken["id"] in str(error.value)
