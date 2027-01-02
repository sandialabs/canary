# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json as rawjson
import types
from pathlib import Path

import pytest

from _canary.core.job import JOB_ID_ENV
from _canary.core.job import BaseJob
from _canary.core.job import Dependency
from _canary.core.job import Job
from _canary.core.job import JobPhase
from _canary.core.job import JobState
from _canary.core.job import Measurements
from _canary.core.job import UpstreamRef
from _canary.core.jobspec import JobSpec
from _canary.core.jobspec import Mask
from _canary.core.jobspec import SpecDependency
from _canary.core.status import Status
from _canary.core.timekeeper import Timekeeper
from _canary.util import json_helper as json


def test_jobphase_values() -> None:
    assert JobPhase.PENDING.value == "PENDING"
    assert JobPhase.STAGING.value == "STAGING"
    assert JobPhase.RUNNING.value == "RUNNING"
    assert JobPhase.FINISHING.value == "FINISHING"
    assert JobPhase.DONE.value == "DONE"


def test_jobstate_defaults_to_pending() -> None:
    s = JobState()
    assert s.phase == JobPhase.PENDING
    assert s.is_pending()
    assert not s.is_running()
    assert not s.is_done()


def test_jobstate_running() -> None:
    s = JobState(phase=JobPhase.RUNNING)
    assert not s.is_pending()
    assert s.is_running()
    assert not s.is_done()


def test_jobstate_done() -> None:
    s = JobState(phase=JobPhase.DONE)
    assert not s.is_pending()
    assert not s.is_running()
    assert s.is_done()


def test_basejob_is_abstract() -> None:
    with pytest.raises(TypeError):
        BaseJob()  # type: ignore[abstract]


def test_basejob_default_phase_transitions() -> None:

    class DummyJob(BaseJob):
        id = "dummy"

        def __init__(self) -> None:
            self.state = JobState()
            self.timekeeper = Timekeeper()

        def cost(self) -> float:
            return 1.0

        @property
        def status(self) -> "Status":
            raise NotImplementedError

        def required_resources(self):
            return [{"type": "cpus", "slots": 1}]

        def assign_resources(self, arg):
            self._resources = arg

        def free_resources(self):
            return getattr(self, "_resources", {})

        def refresh_readiness(self) -> None:
            return

        def is_runnable(self) -> bool:
            return True

        def is_ready(self) -> bool:
            return True

        @property
        def timeout(self) -> float:
            return 1.0

        def refresh(self) -> None:
            return

        def save(self) -> None:
            return

        def display_name(self, **kwargs) -> str:
            return "DummyJob"

    job = DummyJob()
    assert job.state.phase == JobPhase.PENDING

    job.on_start()
    assert job.state.phase == JobPhase.RUNNING

    job.on_finish()
    assert job.state.phase == JobPhase.DONE


def test_basejob_validate_enqueuable_rejects_running_or_done() -> None:
    class DummyJob(BaseJob):
        id = "dummy"

        def __init__(self, phase: JobPhase) -> None:
            self.state = JobState(phase=phase)
            self.timekeeper = Timekeeper()

        def cost(self) -> float:
            return 1.0

        @property
        def status(self) -> "Status":
            raise NotImplementedError

        def required_resources(self):
            return [{"type": "cpus", "slots": 1}]

        def assign_resources(self, arg):
            self._resources = arg

        def free_resources(self):
            return getattr(self, "_resources", {})

        def refresh_readiness(self) -> None:
            return

        def is_runnable(self) -> bool:
            return True

        def is_ready(self) -> bool:
            return True

        def total_timeout(self) -> float:
            return 1.0

        @property
        def timeout(self) -> float:
            return 1.0

        def refresh(self) -> None:
            return

        def save(self) -> None:
            return

        def display_name(self, **kwargs) -> str:
            return "DummyJob"

    pending = DummyJob(JobPhase.PENDING)
    pending.validate_enqueuable()  # should not raise

    running = DummyJob(JobPhase.RUNNING)
    with pytest.raises(ValueError):
        running.validate_enqueuable()

    done = DummyJob(JobPhase.DONE)
    with pytest.raises(ValueError):
        done.validate_enqueuable()


class DummyLauncher:
    def run(self, job=None, case=None):
        return 0


@pytest.fixture(autouse=True)
def _patch_pluginmanager_and_config(monkeypatch):
    """
    Job.__init__ relies on config.pluginmanager.hook for:
      - canary_runtest_launcher
    and on config.get/config.getoption/config.serialize in a few methods.
    """
    from _canary import config

    hook = types.SimpleNamespace(
        canary_runtest_launcher=lambda case=None, job=None: DummyLauncher()
    )
    monkeypatch.setattr(config, "pluginmanager", types.SimpleNamespace(hook=hook), raising=True)
    monkeypatch.setattr(config, "getoption", lambda *a, **k: None, raising=True)
    monkeypatch.setattr(config, "get", lambda *a, **k: None, raising=True)
    monkeypatch.setattr(config, "serialize", lambda: "CFG", raising=True)
    try:
        yield
    finally:
        # ``_canary.config`` serves these names via a module ``__getattr__``
        # proxy that forwards to the live Config singleton, so they are not real
        # module attributes.  ``monkeypatch`` restores them as *real* attributes
        # bound to a now-stale Config, which would shadow the proxy for tests in
        # other packages (e.g. canary_hpc) that share this interpreter session.
        # Undo the patches first, then delete the leaked names so the proxy is
        # restored.
        monkeypatch.undo()
        for name in ("pluginmanager", "getoption", "get", "serialize"):
            config.__dict__.pop(name, None)


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "suite").mkdir()
    (root / "suite" / "test_x.py").write_text("# test file")
    return root


@pytest.fixture
def spec(repo: Path) -> JobSpec:
    return JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), id="a" * 64, timeout=300.0)


@pytest.fixture
def space(tmp_path):
    from _canary.core.execspace import ExecutionSpace

    sess = tmp_path / "sessions" / "s1"
    sess.mkdir(parents=True)
    return ExecutionSpace(root=sess, path=sess / "w1", session="s1")


def test_jobphase_roundtrip_json():
    out = json.loads(json.dumps(JobPhase.RUNNING))
    assert out == JobPhase.RUNNING


def test_jobstate_roundtrip_json():
    st = JobState(phase=JobPhase.STAGING)
    out = json.loads(json.dumps(st))
    assert out == st
    assert out.phase == JobPhase.STAGING


def test_measurements_roundtrip_json():
    m = Measurements(data={"a": 1, "b": "x"})
    out = json.loads(json.dumps(m))
    assert out == m


def test_job_minimal_construction(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    assert job.id == spec.id
    assert job.state.phase == JobPhase.PENDING
    assert job.status is not None
    assert job.timekeeper is not None
    assert job.measurements is not None
    assert isinstance(job.variables, dict)


def test_job_leases_its_resources_for_its_hard_limit(spec: JobSpec, space, monkeypatch):
    from _canary import config

    monkeypatch.setattr(config, "timeout_multiplier", lambda: 2.0)
    job = Job(spec=spec, workspace=space)
    assert job.resource_checkout_timeout() == 600.0


def test_job_frees_the_whole_allocation_for_a_lease_to_be_checked_in(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    lease = {"metadata": {"transaction_id": "tx-1"}, "resources": {"cpus": [{"id": "0"}]}}
    job.assign_resources(lease)
    assert job.allocation["metadata"] == lease["metadata"]
    assert job.free_resources() == lease


def _instances(node: str, *ids: str) -> list[dict]:
    return [{"node": node, "id": id, "slots": 1} for id in ids]


def test_single_node_job_sees_comma_separated_ids(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    job.variables["MY_CPUS"] = "%(cpu_ids)s on %(node_ids)s"
    job.assign_resources({"resources": {"cpus": _instances("n0", "0", "1"), "gpus": []}})
    assert job.variables["CANARY_CPU_IDS"] == "0,1"
    assert job.variables["CANARY_GPU_IDS"] == ""
    assert job.variables["CANARY_NODE_IDS"] == "n0"
    assert job.variables["MY_CPUS"] == "0,1 on n0"
    assert job.node_ids == ["n0"]
    assert job.cpu_ids == ["0", "1"]


def test_multi_node_job_sees_its_ids_grouped_by_node(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    cpus = _instances("n0", "0", "1") + _instances("n1", "0", "1")
    gpus = _instances("n0", "0") + _instances("n1", "3")
    job.assign_resources({"resources": {"cpus": cpus, "gpus": gpus}})
    assert job.variables["CANARY_NODE_IDS"] == "n0,n1"
    assert job.variables["CANARY_CPU_IDS"] == "0,1:0,1"
    assert job.variables["CANARY_GPU_IDS"] == "0:3"
    assert job.node_ids == ["n0", "n1"]
    assert job.cpu_ids == ["0", "1", "0", "1"]
    assert job.resources_by_node == {
        "n0": {"cpus": ["0", "1"], "gpus": ["0"]},
        "n1": {"cpus": ["0", "1"], "gpus": ["3"]},
    }


def test_multi_node_ids_keep_a_place_for_a_node_without_the_type(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    cpus = _instances("n0", "0") + _instances("n1", "0")
    job.assign_resources({"resources": {"cpus": cpus, "gpus": _instances("n1", "0")}})
    assert job.variables["CANARY_GPU_IDS"] == ":0"


def test_ids_without_a_node_come_after_the_nodes(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    gpus = [{"id": "7", "slots": 1}] + _instances("n1", "0")
    job.assign_resources({"resources": {"gpus": gpus, "cpus": _instances("n1", "0", "1")}})
    assert job.variables["CANARY_NODE_IDS"] == "n1"
    assert job.variables["CANARY_CPU_IDS"] == "0,1:"
    assert job.variables["CANARY_GPU_IDS"] == "0:7"


def test_instances_without_a_node_set_no_node_ids(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    job.assign_resources({"resources": {"cpus": [{"id": "0"}, {"id": "1"}]}})
    assert job.variables["CANARY_CPU_IDS"] == "0,1"
    assert "CANARY_NODE_IDS" not in job.variables
    assert job.node_ids == []


def test_job_mask_override(spec: JobSpec, space):
    assert bool(spec.mask) is False
    job = Job(spec=spec, workspace=space)
    assert bool(job.mask) is False
    job.mask = Mask.masked("nope")
    assert bool(job.mask) is True
    assert job.mask.reason == "nope"


def test_dependency_json_holds_only_the_upstream_id(spec: JobSpec, space):
    j = Job(spec=spec, workspace=space)
    dep = Dependency(job=j, when="on_success")
    out = json.loads(json.dumps(dep))
    assert out.when == dep.when
    assert out.job == UpstreamRef(j.id)


def test_job_roundtrip_json_includes_base_state(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    job.state.phase = JobPhase.RUNNING
    job.status.set(category="PASS", outcome="SUCCESS", reason=None, code=0)
    job.measurements.add_measurement("x", 2)
    job.timekeeper.open(at=1.0)
    job.timekeeper.stage(at=1.5)
    job.timekeeper.start(at=2.0)
    job.timekeeper.stop(at=2.5)
    job.timekeeper.close(at=3.0)
    job.variables["FOO"] = "BAR"
    job._allocation = {"metadata": {}, "resources": {"cpus": [{"id": "0", "slots": 1}]}}

    out = json.loads(json.dumps(job))
    assert isinstance(out, Job)
    assert out.id == job.id
    assert out.state.phase == JobPhase.RUNNING
    assert out.status.category == job.status.category
    assert out.measurements.data["x"] == 2
    assert out.timekeeper._finished == 3.0
    assert out.variables["FOO"] == "BAR"
    assert out.resources == {"cpus": [{"id": "0", "slots": 1}]}


def test_job_deserialize_honors_stored_rparameters(spec: JobSpec, space, monkeypatch):
    """Rehydrating a Job must use the persisted rparameters, never recompute.

    Regression: recomputation happens against the live resource pool (available
    slots per node), which is transient during a run.  A deserialized job must
    reflect what was stored in its lock file, independent of current pool state.
    """
    job = Job(spec=spec, workspace=space)
    # Simulate the value that was computed once and persisted.
    job.rparameters = {"cpus": 3, "gpus": 3, "nodes": 1}
    payload = json.dumps(job)

    # If deserialization recomputed from the spec, it would call this and get a
    # different (wrong, pool-dependent) answer.  It must NOT be called.
    def _boom(self):  # pragma: no cover - must not run
        raise AssertionError("rparameters must not be recomputed on deserialize")

    monkeypatch.setattr(type(spec), "compute_resource_parameters", _boom, raising=True)

    out = json.loads(payload)
    assert isinstance(out, Job)
    assert out.rparameters == {"cpus": 3, "gpus": 3, "nodes": 1}
    assert out.nodes == 1


def test_job_dependency_graph_roundtrip_json(repo: Path, space, tmp_path):
    """Ensure a Job with dependencies serializes and loads without errors."""
    f = Path("suite/test_x.py")
    spec_a = JobSpec(file_root=repo, file_path=f, id="a" * 64, family="a", timeout=10.0)
    spec_b = JobSpec(file_root=repo, file_path=f, id="b" * 64, family="b", timeout=10.0)

    # Spec-level dependency (b depends on a)
    spec_b.dependencies.append(SpecDependency(spec=spec_a, when="on_success"))

    job_a = Job(spec=spec_a, workspace=space)
    job_b = Job(
        spec=spec_b, workspace=space, dependencies=[Dependency(job=job_a, when="on_success")]
    )

    out = json.loads(json.dumps(job_b))
    assert isinstance(out, Job)
    assert out.dependencies[0].when == "on_success"
    assert out.dependencies[0].job.id == job_a.id


def _chain(repo: Path, space, families: str, *, diamond: bool = False) -> list[Job]:
    """Jobs for *families*, each depending on the one before (and, if *diamond*, on the
    one before that too)."""
    jobs: list[Job] = []
    for family in families:
        spec = JobSpec(
            file_root=repo,
            file_path=Path(f"{family}.pyt"),
            id=family * 64,
            family=family,
            timeout=10.0,
        )
        upstreams = jobs[-2:] if diamond else jobs[-1:]
        deps = [Dependency(job=up, when="on_success") for up in upstreams]
        jobs.append(Job(spec=spec, workspace=space, dependencies=deps))
    return jobs


def test_a_shared_upstream_is_stored_once_and_loaded_as_one_job(repo: Path, space):
    *_, last = _chain(repo, space, "abcd", diamond=True)  # c and d both reach b and a
    stored = rawjson.loads(json.dumps(last))
    assert sorted(stored["upstream"]) == ["b" * 64, "c" * 64]
    assert stored["dependencies"][0]["job"] == {"id": "b" * 64}
    out = json.loads(json.dumps(last))
    b_via_d, c_via_d = (d.job for d in out.dependencies)
    a_via_c, b_via_c = (d.job for d in c_via_d.dependencies)
    assert b_via_d is b_via_c
    assert a_via_c == UpstreamRef("a" * 64)


def test_a_shared_upstream_is_one_test_instance(repo: Path, space):
    from _canary.core.testinst import from_job

    *_, last = _chain(repo, space, "abcd", diamond=True)
    b, c = from_job(last).dependencies
    assert c.dependencies[1] is b


def test_lock_size_depends_only_on_the_direct_dependencies(repo: Path, space):
    _, _, *jobs = _chain(repo, space, "abcdefghijklmnop")
    assert len({len(json.dumps(job)) for job in jobs}) == 1


def test_a_loaded_job_is_written_back_as_it_was(repo: Path, space):
    """``canary measurement`` rewrites the lock of a finished job."""
    *_, last = _chain(repo, space, "abcd", diamond=True)
    text = json.dumps(last)
    assert rawjson.loads(json.dumps(json.loads(text))) == rawjson.loads(text)


def test_a_lock_nesting_its_upstream_jobs_still_loads(repo: Path, space, monkeypatch):
    """Locks written before the upstream table nest each upstream job in its dependency."""
    *_, last = _chain(repo, space, "abc")
    monkeypatch.setattr(Dependency, "__serialize__", lambda d: {"job": d.job, "when": d.when})
    monkeypatch.setattr(Job, "__serialize__", Job._fields)
    old = json.dumps(last)
    monkeypatch.undo()
    assert "upstream" not in rawjson.loads(old)
    out = json.loads(old)
    assert isinstance(out, Job)
    [b] = [d.job for d in out.dependencies]
    assert isinstance(b, Job) and b.id == "b" * 64
    assert [d.job.id for d in b.dependencies] == ["a" * 64]


def test_a_job_reaches_its_upstreams_at_any_depth(tmp_path):
    from _canary.testing import CanaryCommand
    from _canary.util.filesystem import working_dir

    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.pyt").write_text(
        "import canary\n"
        "canary.directives.parameterize('n', [1, 2])\n"
        "canary.directives.aggregate()\n"
    )
    for name, upstream in ("b", "sub/a"), ("c", "b"):
        (tmp_path / f"{name}.pyt").write_text(
            f"import canary\ncanary.directives.depends_on({upstream!r})\n"
        )
    (tmp_path / "d.pyt").write_text(
        "import canary\n"
        "canary.directives.depends_on('c')\n"
        "if __name__ == '__main__':\n"
        "    [c] = canary.get_instance().dependencies\n"
        "    [a] = c.get_dependency('b').dependencies\n"
        "    assert a.parameters.n == (1, 2)\n"
        "    assert [d.name for d in a.dependencies] == ['a.n=1', 'a.n=2']\n"
    )
    with working_dir(str(tmp_path)):
        assert CanaryCommand("run")("-w", ".", check=False).returncode == 0
        cp = CanaryCommand("run")("--only", "all", "d.pyt", check=False)
    assert cp.returncode == 0, cp.stderr


def test_job_saves_numpy_measurements(spec: JobSpec, space):
    np = pytest.importorskip("numpy")
    job = Job(spec=spec, workspace=space)
    job.status.set(outcome="SUCCESS")
    job.add_measurement("design_rule_stress_violated", np.float64(3.0) > 2.0)
    job.add_measurement("cycles", np.int64(7))

    job.save()

    loaded = json.loads(job.lockfile.read_text())
    assert loaded.measurements.data["design_rule_stress_violated"] is True
    assert loaded.measurements.data["cycles"] == 7


def test_job_save_uses_atomic_tmp_cleanup(spec: JobSpec, space):
    job = Job(spec=spec, workspace=space)
    job.status.set(outcome="SUCCESS")

    job.save()

    assert job.lockfile.exists()
    assert not (job.lockfile.parent / f".{job.lockfile.name}.tmp").exists()

    loaded = json.loads(job.lockfile.read_text())
    assert loaded.id == job.id


def test_measurements_are_stored_by_name_and_old_locks_still_load():
    import json

    from _canary.core.job import Measurements
    from _canary.util import json_helper

    m = Measurements(data={"loss": 0.5, "data": [1, 2]})  # "data" is just a name now
    stored = json_helper.loads(json_helper.dumps(m))
    assert stored == m
    raw = json.loads(json_helper.dumps(m))
    assert {k for k in raw if k != "__type__"} == {"loss", "data"}
    old = '{"data": {"loss": 0.5}, "__type__": "_canary.core.job::Measurements"}'
    assert json_helper.loads(old) == Measurements(data={"loss": 0.5})


def test_the_first_value_of_a_measurement_is_kept():
    from _canary.core.job import Job

    job = Job.__new__(Job)  # only its measurements are used
    job.measurements = Measurements()
    job.workspace = types.SimpleNamespace(session=None)  # type: ignore[assignment]
    job.display_name = lambda **kwargs: "j"  # type: ignore[method-assign]
    assert job.add_measurement("time", 1.0)  # e.g. a plugin's
    assert not job.add_measurement("time", 2.0)  # e.g. a hook's, warned of
    assert job.measurements.data == {"time": 1.0}
    assert job.add_measurement("time", 3.0, replace=True)  # updating one's own
    job.add_measurement("loss", 0.5)
    assert job.measurements.data == {"time": 3.0, "loss": 0.5}
    assert not job.add_measurement("duration", 4.0, replace=True)  # canary's own
    assert "duration" not in job.measurements.data


def test_a_done_jobs_lock_shows_what_its_processes_journaled(spec: JobSpec, space, monkeypatch):
    import getpass

    from _canary.core import jobjournal
    from _canary.core import jobrecords
    from _canary.core.testinst import from_job

    job = Job(spec=spec, workspace=space)
    job.add_measurement("canary.mine", 1)
    job.add_measurement("shared", "parent")
    job.save()

    # The test, a process of the job, writes to the journal only.
    monkeypatch.setenv(jobjournal.JOURNAL_ENV, str(jobjournal.journal_dir(job)))
    monkeypatch.setenv(JOB_ID_ENV, job.id)
    with from_job(job).open() as f:
        f.add_measurement("job.value", 2)
        f.add_note("solved with solver")
        f.add_measurement("job.value", 3)  # a second value in the block loses
    with from_job(job).open() as f:
        f.add_measurement("shared", "job")  # recorded already, so it loses
        f.add_note("kept anyway")
    jobjournal.close()
    monkeypatch.delenv(JOB_ID_ENV)
    assert json.loads(Path(job.lockfile).read_text()).measurements.data.get("job.value") is None

    job.state.phase = JobPhase.DONE
    job.save()

    stored = json.loads(Path(job.lockfile).read_text())
    assert stored.measurements.data == {"canary.mine": 1, "shared": "parent", "job.value": 2}
    folded = jobjournal.run_fold(jobjournal.journal_dir(job), space.session, job.id, None)
    notes = [(row[-2], row[-4]) for row in folded.rows(jobrecords.NOTES)]
    assert sorted(notes) == [
        ("kept anyway", getpass.getuser()),
        ("solved with solver", getpass.getuser()),
    ]


def test_setup_empties_a_directory_left_with_files(spec: JobSpec, tmp_path):
    from _canary.core.execspace import ExecutionSpace

    root = tmp_path / "sessions" / "s1"
    space = ExecutionSpace(root=root, path=Path("w1"), session="s1")
    job = Job(spec=spec, workspace=space)
    space.create(exist_ok=True)
    (space.dir / "left-by-the-last-run.txt").write_text("stale")
    job.setup()
    assert not (space.dir / "left-by-the-last-run.txt").exists()
    assert (space.dir / spec.file.name).is_file()


def test_a_job_loaded_without_its_submission_takes_its_latest_run_in_the_session(
    spec: JobSpec, space, monkeypatch
):
    from _canary.core import jobjournal

    runner = Job(spec=spec, workspace=space)
    monkeypatch.setenv(jobjournal.JOURNAL_ENV, str(jobjournal.journal_dir(runner)))
    monkeypatch.setenv(JOB_ID_ENV, runner.id)
    for submitted in (50.0, 100.0):  # an earlier run, then the one a dead node left running
        runner.timekeeper.reset()
        runner.timekeeper._submitted = submitted
        runner.timekeeper._started = submitted + 1
        runner.state.phase = JobPhase.RUNNING
        runner.save()
    monkeypatch.delenv(JOB_ID_ENV)
    Path(runner.lockfile).unlink()  # lost with the node

    job = Job(spec=spec, workspace=space)  # as a batch loads it: not submitted
    job.refresh()
    jobjournal.close()
    assert job.state.phase == JobPhase.RUNNING
    assert (job.timekeeper._submitted, job.timekeeper._started) == (100.0, 101.0)


def test_the_lock_of_an_earlier_run_is_not_read_as_this_ones(spec: JobSpec, tmp_path):
    """A rerun in place that could write neither its journal nor its lock."""
    from _canary.core.execspace import ExecutionSpace

    space = ExecutionSpace(root=tmp_path, path=Path("w1"), session="s1")
    job = Job(spec=spec, workspace=space)
    job.workspace.create()
    job.timekeeper.open(at=100.0)
    job.set_status(outcome="SUCCESS")
    job.state.phase = JobPhase.DONE
    job.save()
    rerun = Job(spec=spec, workspace=space)
    rerun.timekeeper.open(at=200.0)
    rerun.refresh()
    assert rerun.status.is_unset()
    rerun.timekeeper = job.timekeeper
    rerun.refresh()
    assert rerun.status.outcome.name == "SUCCESS"
