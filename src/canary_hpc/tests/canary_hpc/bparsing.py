# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse

import pytest

import canary
from canary_hpc.argparsing import CanaryHPCBatchExec
from canary_hpc.argparsing import CanaryHPCBatchSpec
from canary_hpc.argparsing import CanaryHPCResourceSetter
from canary_hpc.argparsing import CanaryHPCSchedulerArgs
from canary_hpc.batching import MAX_COUNT
from canary_hpc.batching import BatchingSpec
from canary_hpc.batching import CountTarget
from canary_hpc.batching import DurationTarget


def test_scheduler_args_parse() -> None:
    assert CanaryHPCSchedulerArgs.parse("--queue=foo,--account=bar") == [
        "--queue=foo",
        "--account=bar",
    ]


def test_batch_exec_parse() -> None:
    spec = CanaryHPCBatchExec.parse("backend=slurm,batch=sbatch,job=srun")

    assert spec == {"backend": "slurm", "batch": "sbatch", "job": "srun"}


def test_batch_exec_parse_requires_backend() -> None:
    with pytest.raises(ValueError, match="backend"):
        CanaryHPCBatchExec.parse("batch=sbatch")


def test_batch_exec_parse_requires_batch() -> None:
    with pytest.raises(ValueError, match="batch"):
        CanaryHPCBatchExec.parse("backend=slurm")


def test_batch_spec_parse_duration() -> None:
    spec = CanaryHPCBatchSpec.parse("layout=flat,nodes=same,duration=30m")

    assert spec == {"layout": "flat", "nodes": "same", "duration": 1800.0}


def test_batch_spec_parse_count() -> None:
    spec = CanaryHPCBatchSpec.parse("layout=flat,nodes=any,count=4")

    assert spec == {"layout": "flat", "nodes": "any", "count": 4}


def test_batch_spec_parse_count_max() -> None:
    spec = CanaryHPCBatchSpec.parse("layout=atomic,nodes=any,count=max")

    assert spec == {"layout": "atomic", "nodes": "any", "count": MAX_COUNT}


def test_batch_spec_parse_atomic_bare_defaults_true() -> None:
    # ``atomic`` with no value means atomic=true -> layout=atomic
    assert CanaryHPCBatchSpec.parse("atomic") == {"layout": "atomic"}


@pytest.mark.parametrize("token", ["atomic:true", "atomic=true", "atomic:1", "atomic:yes"])
def test_batch_spec_parse_atomic_true(token: str) -> None:
    assert CanaryHPCBatchSpec.parse(token) == {"layout": "atomic"}


@pytest.mark.parametrize("token", ["atomic:false", "atomic=false", "atomic:0", "atomic:no"])
def test_batch_spec_parse_atomic_false_is_flat(token: str) -> None:
    assert CanaryHPCBatchSpec.parse(token) == {"layout": "flat"}


def test_batch_spec_parse_atomic_composes() -> None:
    spec = CanaryHPCBatchSpec.parse("atomic,nodes=any,count=2")
    assert spec == {"layout": "atomic", "nodes": "any", "count": 2}


def test_batch_spec_parse_atomic_rejects_bad_value() -> None:
    with pytest.raises(ValueError, match="invalid batch spec arg"):
        CanaryHPCBatchSpec.parse("atomic:maybe")


def test_batch_spec_parse_layout_still_accepted() -> None:
    # layout=(flat|atomic) remains valid for backward compatibility (just
    # undocumented in the help page).
    assert CanaryHPCBatchSpec.parse("layout=atomic") == {"layout": "atomic"}
    assert CanaryHPCBatchSpec.parse("layout=flat") == {"layout": "flat"}


def test_batch_spec_parse_rejects_count_auto() -> None:
    with pytest.raises(ValueError, match="count=auto"):
        CanaryHPCBatchSpec.parse("count=auto")


def test_batch_spec_parse_rejects_nonpositive_count() -> None:
    with pytest.raises(ValueError, match="count <= 0"):
        CanaryHPCBatchSpec.parse("count=0")


def test_batch_spec_parse_rejects_nonpositive_duration() -> None:
    with pytest.raises(ValueError, match="duration"):
        CanaryHPCBatchSpec.parse("duration=0")


def test_batch_spec_parse_rejects_unknown_arg() -> None:
    with pytest.raises(ValueError, match="invalid batch spec arg"):
        CanaryHPCBatchSpec.parse("spam=eggs")


def test_batch_spec_validate_defaults_flat() -> None:
    spec = CanaryHPCBatchSpec.validate_and_set_defaults(None)

    assert isinstance(spec, BatchingSpec)
    assert spec.layout == "flat"
    assert spec.node_policy == "same"
    assert isinstance(spec.target, DurationTarget)
    assert spec.duration == 30 * 60.0
    assert spec.count is None


def test_batch_spec_validate_defaults_atomic() -> None:
    raw = {"layout": "atomic", "nodes": None, "count": None, "duration": None}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(raw)

    assert isinstance(spec, BatchingSpec)
    assert spec.layout == "atomic"
    assert spec.node_policy == "any"
    assert isinstance(spec.target, CountTarget)
    assert spec.count == MAX_COUNT
    assert spec.duration is None


def test_batch_spec_validate_duration_target() -> None:
    raw = {"layout": "flat", "nodes": "same", "count": None, "duration": 120.0}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(raw)

    assert spec.layout == "flat"
    assert spec.node_policy == "same"
    assert isinstance(spec.target, DurationTarget)
    assert spec.duration == 120.0
    assert spec.count is None


def test_batch_spec_validate_count_target() -> None:
    raw = {"layout": "flat", "nodes": "any", "count": 3, "duration": None}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(raw)

    assert spec.layout == "flat"
    assert spec.node_policy == "any"
    assert isinstance(spec.target, CountTarget)
    assert spec.count == 3
    assert spec.duration is None


def test_batch_spec_validate_count_target_no_explicit_nodes_defaults_to_any() -> None:
    # The typical CI config: -b spec=count:N with no nodes= value.
    # with_defaults() must resolve nodes to "any" so the count is honoured as
    # a global budget even when the suite has mixed node counts.
    raw = {"layout": "flat", "nodes": None, "count": 1, "duration": None}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(raw)

    assert spec.layout == "flat"
    assert spec.node_policy == "any"
    assert isinstance(spec.target, CountTarget)
    assert spec.count == 1


def test_batch_spec_validate_count_max_target() -> None:
    raw = {"layout": "atomic", "nodes": "any", "count": "max", "duration": None}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(raw)

    assert spec.layout == "atomic"
    assert spec.node_policy == "any"
    assert isinstance(spec.target, CountTarget)
    assert spec.count == MAX_COUNT


def test_batch_spec_validate_rejects_duration_and_count() -> None:
    raw = {"layout": "flat", "nodes": "same", "count": 2, "duration": 120.0}

    with pytest.raises(ValueError, match="duration.*count|count.*duration"):
        CanaryHPCBatchSpec.validate_and_set_defaults(raw)


def test_batch_spec_validate_rejects_atomic_nodes_same() -> None:
    raw = {"layout": "atomic", "nodes": "same", "count": "max", "duration": None}

    with pytest.raises(ValueError, match="layout=atomic requires nodes=any"):
        CanaryHPCBatchSpec.validate_and_set_defaults(raw)


def test_batch_spec_validate_rejects_atomic_duration() -> None:
    raw = {"layout": "atomic", "nodes": "any", "count": None, "duration": 120.0}

    with pytest.raises(ValueError, match="duration-targeted atomic"):
        CanaryHPCBatchSpec.validate_and_set_defaults(raw)


def test_hpc_resource_setter_workers() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")

    ns = parser.parse_args(["-b", "workers=7"])

    assert ns.hpc_batch_workers == 7


def test_hpc_resource_setter_batch_name_alias() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")

    ns = parser.parse_args(["-b", "name=mr-{batch_short_id}"])

    assert ns.hpc_batch_name == "mr-{batch_short_id}"


def test_hpc_resource_setter_job_name_alias() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")

    ns = parser.parse_args(["-b", "job_name=mr-{batch_short_id}"])

    assert ns.hpc_batch_name == "mr-{batch_short_id}"


def test_hpc_resource_setter_queue_timeout_backward_compat() -> None:
    # -b queue_timeout=T (and queue-timeout=T) is the deprecated spelling of
    # --timeout queue=T; both must land in the shared `timeout` dict as "queue".
    parser = argparse.ArgumentParser()
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")

    ns = parser.parse_args(["-b", "queue_timeout=999h"])
    assert ns.timeout == {"queue": 999 * 60 * 60}

    ns = parser.parse_args(["-b", "queue-timeout=20m"])
    assert ns.timeout == {"queue": 20 * 60}


def test_hpc_resource_setter_rejects_nonpositive_workers() -> None:
    parser = argparse.ArgumentParser(exit_on_error=False)
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")

    with pytest.raises(argparse.ArgumentError, match="workers"):
        parser.parse_args(["-b", "workers=0"])


def test_batch_spec_argparse_action_stores_raw_batchspec_dict() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", action=CanaryHPCBatchSpec, dest="hpc_batchspec")

    ns = parser.parse_args(["--batch", "layout=flat,nodes=any,duration=10m"])

    assert ns.hpc_batchspec == {"nodes": "any", "layout": "flat", "count": None, "duration": 600.0}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(ns.hpc_batchspec)

    assert isinstance(spec, BatchingSpec)
    assert spec.layout == "flat"
    assert spec.node_policy == "any"
    assert isinstance(spec.target, DurationTarget)
    assert spec.duration == 600.0
    assert spec.count is None


def test_batch_spec_argparse_action_merges_repeated_values() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", action=CanaryHPCBatchSpec, dest="hpc_batchspec")

    ns = parser.parse_args(["--batch", "layout=flat,nodes=same", "--batch", "count=2"])

    assert ns.hpc_batchspec == {"nodes": "same", "layout": "flat", "count": 2, "duration": None}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(ns.hpc_batchspec)

    assert isinstance(spec, BatchingSpec)
    assert spec.layout == "flat"
    assert spec.node_policy == "same"
    assert isinstance(spec.target, CountTarget)
    assert spec.count == 2
    assert spec.duration is None


def test_hpc_resource_setter_spec_stores_raw_batchspec_dict() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")

    ns = parser.parse_args(["-b", "spec=layout=flat,nodes=any,count=3"])

    assert ns.hpc_batchspec == {"nodes": "any", "layout": "flat", "count": 3, "duration": None}

    spec = CanaryHPCBatchSpec.validate_and_set_defaults(ns.hpc_batchspec)

    assert isinstance(spec, BatchingSpec)
    assert spec.layout == "flat"
    assert spec.node_policy == "any"
    assert isinstance(spec.target, CountTarget)
    assert spec.count == 3
    assert spec.duration is None


# ---------------------------------------------------------------------------
# allow_hyperthreading (-b allow_hyperthreading and --hpc-allow-hyperthreading)
# ---------------------------------------------------------------------------


def _resource_setter_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("-b", action=CanaryHPCResourceSetter, dest="hpc_resource")
    return parser


@pytest.mark.parametrize("token", ["allow_hyperthreading", "allow-hyperthreading"])
def test_b_allow_hyperthreading_bare_is_true(token) -> None:
    ns = _resource_setter_parser().parse_args(["-b", token])
    assert ns.hpc_allow_hyperthreading is True


@pytest.mark.parametrize("token", ["allow_hyperthreading=false", "allow_hyperthreading:no"])
def test_b_allow_hyperthreading_false(token) -> None:
    ns = _resource_setter_parser().parse_args(["-b", token])
    assert ns.hpc_allow_hyperthreading is False


def test_backend_options_reflects_config(monkeypatch) -> None:
    import _canary.config as config
    from canary_hpc import backend_options

    with config.override():
        config.options.hpc_allow_hyperthreading = True
        assert backend_options() == {"allow_hyperthreading": True}
        config.options.hpc_allow_hyperthreading = False
        assert backend_options() == {}


def test_allow_hyperthreading_from_env(monkeypatch) -> None:
    import _canary.config as config
    from canary_hpc import allow_hyperthreading

    monkeypatch.setenv("CANARY_HPC_ALLOW_HYPERTHREADING", "1")
    with config.override():
        config.options.hpc_allow_hyperthreading = False
        assert allow_hyperthreading() is True


@pytest.fixture
def run_parser() -> argparse.ArgumentParser:
    import _canary.cli.argparsing as argparsing

    parser = argparsing.make_argument_parser()
    canary.config.pluginmanager.hook.canary_addcommand(parser=parser)
    canary.config.pluginmanager.hook.canary_addoption(parser=parser)
    return parser


@pytest.mark.parametrize(
    "old,new",
    [
        (["--hpc-backend", "shell"], ["backend=shell"]),
        (["--hpc-submit-arg", "-q debug"], ["options=-q debug"]),
        (["--hpc-batch-spec", "count=2"], ["spec=count:2"]),
        (["--hpc-batch-workers", "2"], ["workers=2"]),
        (["--hpc-allow-hyperthreading"], ["allow_hyperthreading"]),
        (["--hpc-batch-exact-estimate"], ["exact_estimate"]),
    ],
)
def test_each_hpc_option_of_run_warns_and_names_its_b_key(run_parser, caplog, old, new) -> None:
    before = run_parser.parse_args(["run", *old, "."])
    (warning,) = [r.getMessage() for r in caplog.records if "deprecated" in r.getMessage()]
    assert warning.startswith(old[0]) and f"use -b {new[0].partition('=')[0]}" in warning
    after = run_parser.parse_args(["run", "-b", *new, "."])
    assert vars(before) == vars(after)
