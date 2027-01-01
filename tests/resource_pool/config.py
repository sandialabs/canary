# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The ``resource_pool`` configuration section, and the options that request or modify a pool."""

import json

import pytest

from _canary import config
from _canary.cli.argparsing import make_argument_parser
from _canary.config.config import merge_config
from _canary.resource_pool.rpool import ResourcePool
from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

POOL = """\
canary:
  resource_pool:
    allow_multinode: false
    nodes:
      - id: n0
        resources:
          cpus: [{id: "0"}, {id: "1"}]
          gpus: [{id: "0"}]
"""


def _parse(*argv: str):
    parser = make_argument_parser()
    config.pluginmanager.hook.canary_addcommand(parser=parser)
    config.pluginmanager.hook.canary_addoption(parser=parser)
    args = parser.parse_args(list(argv))
    config.pluginmanager.hook.canary_cmdline_modifyargs(parser=parser, args=args)
    return parser, args


def _apply(*argv: str) -> None:
    """Apply *argv*'s main options and option settings, as ``canary`` does."""
    parser, args = _parse(*argv)
    config.set_main_options(args)
    for key, value in parser.config_settings(args):
        config.set(key, value)
    config.resource_manager.clear()


def _slots(pool: ResourcePool, rtype: str, node: int = 0) -> list[int]:
    return [r["slots"] for r in pool.nodes[node].resources[rtype]]


@pytest.fixture(autouse=True)
def fresh_config(monkeypatch, tmp_path):
    monkeypatch.setenv("CANARY_TESTING_CPUS", "2")
    monkeypatch.delenv("CANARY_TESTING_GPUS", raising=False)
    monkeypatch.chdir(tmp_path)
    with config.override():
        yield


def test_dash_r_requests_one_local_node():
    _apply("-r", "gpus=4", "-r", "fpgas=2", "run", ".")
    pool = config.resource_manager.get_pool()
    assert len(pool.nodes) == 1
    assert len(pool.nodes[0].resources["cpus"]) == 2  # detected, since -r does not give them
    assert len(pool.nodes[0].resources["gpus"]) == 4
    assert len(pool.nodes[0].resources["fpgas"]) == 2
    assert pool.get_property("source") == "-r"
    assert config.get("resource_pool") is None  # an option, not a setting


def test_dash_r_nodes_and_slots_per_type():
    _apply("--resource-pool", "nodes=3", "-r", "cpus=2", "-r", "slots_per_cpus=4", "run", ".")
    pool = config.resource_manager.get_pool()
    assert len(pool.nodes) == 3
    assert all(_slots(pool, "cpus", i) == [4, 4] for i in range(3))
    assert pool.allow_multinode is True


@pytest.mark.parametrize(
    "argv,error",
    [
        (["-r", "slots_per_nodes=2"], "nodes do not have slots"),
        (["-r", "slots_per_fpgas=2"], "fpgas is not a defined resource pool member"),
        (["-r", "nodes=0"], "at least one node"),
        (["-r", "cpus=0"], "at least one CPU"),
        (["-c", "resource_pool:cpus:-1"], "at least one CPU"),
    ],
)
def test_bad_dash_r_requests(argv, error):
    _apply(*argv, "run", ".")
    with pytest.raises(ValueError, match=error):
        config.resource_manager.get_pool()


def test_enable_hyperthreads_counts_logical_cpus(monkeypatch):
    import _canary.resource_pool.hooks as hooks

    monkeypatch.delenv("CANARY_TESTING_CPUS")
    monkeypatch.setattr(hooks, "cpu_count", lambda logical=False: 8 if logical else 4)
    _apply("run", ".")
    assert len(config.resource_manager.get_pool().nodes[0].resources["cpus"]) == 4
    _apply("--enable-hyperthreads", "run", ".")
    assert len(config.resource_manager.get_pool().nodes[0].resources["cpus"]) == 8


def test_dash_c_shorthand_is_dash_r_and_an_option_wins_over_it():
    _apply("-c", "resource_pool:cpus:3", "-c", "resource_pool:gpus:1", "-r", "cpus=5", "run", ".")
    assert config.get("resource_pool") is None
    pool = config.resource_manager.get_pool()
    assert (len(pool.nodes[0].resources["cpus"]), len(pool.nodes[0].resources["gpus"])) == (5, 1)


def test_a_configuration_file_cannot_request_counts(tmp_path):
    (tmp_path / "mods.yaml").write_text("canary:\n  resource_pool:\n    cpus: 3\n")
    with pytest.raises(Exception, match="'cpus' is not a setting of the pool"):
        _apply("-f", "mods.yaml", "run", ".")


def test_options_left_at_their_defaults_request_nothing():
    _apply("run", ".")
    assert config.get("resource_pool") is None
    assert config.resource_manager.get_pool().get_property("source") is None


def test_a_configured_pool_is_the_pool_and_oversubscribe_multiplies_its_slots(tmp_path):
    (tmp_path / "pool.yaml").write_text(POOL)
    _apply("-f", "pool.yaml", "run", "--oversubscribe", "gpus=4", ".")
    pool = config.resource_manager.get_pool()
    assert pool.node_ids() == ["n0"]
    assert (_slots(pool, "cpus"), _slots(pool, "gpus")) == ([1, 1], [4])
    assert pool.allow_multinode is False
    assert pool.get_property("oversubscribe") == {"gpus": 4}


NO_CPUS = """\
canary:
  resource_pool:
    nodes:
      - id: n0
        resources:
          gpus: [{id: "0"}, {id: "1"}]
"""


def test_a_one_node_pool_without_cpus_gets_the_detected_ones(tmp_path):
    """A pool a plugin or file fills with only some resources (a CTest resource spec often
    lists only GPUs) gets the node's CPUs, and --oversubscribe multiplies them.  (With
    --enable-hyperthreads, a pool request, the configured pool is not used; the
    canary_cmake tests cover logical CPUs.)"""
    (tmp_path / "pool.yaml").write_text(NO_CPUS)
    _apply("-f", "pool.yaml", "run", "--oversubscribe", "cpus=2", ".")
    pool = config.resource_manager.get_pool()
    assert _slots(pool, "cpus") == [2, 2]  # CANARY_TESTING_CPUS=2
    assert _slots(pool, "gpus") == [1, 1]


def test_a_multinode_pool_without_cpus_is_left_alone(tmp_path):
    (tmp_path / "pool.yaml").write_text(
        NO_CPUS + '      - id: n1\n        resources:\n          gpus: [{id: "0"}]\n'
    )
    _apply("-f", "pool.yaml", "run", ".")
    pool = config.resource_manager.get_pool()
    assert [node.get_resource("cpus") for node in pool.nodes] == [None, None]


def test_dash_r_replaces_a_configured_pool(tmp_path):
    (tmp_path / "pool.yaml").write_text(POOL)
    _apply("-f", "pool.yaml", "-r", "cpus=3", "run", ".")
    pool = config.resource_manager.get_pool()
    assert len(pool.nodes) == 1 and pool.node_ids() != ["n0"]
    assert len(pool.nodes[0].resources["cpus"]) == 3


def test_oversubscribe_of_a_type_the_pool_lacks_is_an_error():
    _apply("run", "--oversubscribe", "fpgas=2", ".")
    with pytest.raises(ValueError, match="fpgas is not a defined resource pool member"):
        config.resource_manager.get_pool()


@pytest.mark.parametrize("option", ["--resource-pool-file={}", "-rfile={}"])
def test_a_pool_file_is_the_pool(tmp_path, option):
    (tmp_path / "other.yaml").write_text(
        "resource_pool:\n  nodes:\n    - id: m0\n      resources: {cpus: [{id: '0'}]}\n"
    )
    (tmp_path / "pool.yaml").write_text(POOL)
    _apply("-f", "pool.yaml", option.format(tmp_path / "other.yaml"), "run", ".")
    pool = config.resource_manager.get_pool()
    assert pool.node_ids() == ["m0"]
    assert pool.get_property("resource_pool_file") == str(tmp_path / "other.yaml")


def test_a_pool_file_and_counts_are_mutually_exclusive(tmp_path):
    (tmp_path / "other.yaml").write_text(
        "resource_pool:\n  nodes:\n    - id: m0\n      resources: {cpus: [{id: '0'}]}\n"
    )
    _apply("-r", f"file={tmp_path / 'other.yaml'}", "-r", "gpus=2", "run", ".")
    with pytest.raises(ValueError, match="cannot be combined with -r gpus=2"):
        config.resource_manager.get_pool()


def test_an_unreadable_resource_pool_file_is_a_usage_error(tmp_path):
    (tmp_path / "bad.yaml").write_text("nodes: 3\n")
    with pytest.raises(SystemExit):
        _parse("--resource-pool-file", "bad.yaml", "run", ".")
    with pytest.raises(SystemExit):
        _parse("-r", "file=bad.yaml", "run", ".")


def test_a_higher_source_pool_replaces_the_lower():
    lower = {
        "resource_pool": {
            "nodes": [{"id": "a", "resources": {}}],
            "additional_properties": {"source": "lower"},
        }
    }
    upper = {"resource_pool": {"nodes": [{"id": "b", "resources": {}}]}}
    merged = merge_config(lower, upper)
    assert merged["resource_pool"] == {"nodes": [{"id": "b", "resources": {}}]}


def test_a_process_given_the_snapshot_uses_its_pool():
    _apply("-r", "cpus=3", "run", "--oversubscribe", "cpus=2", ".")
    assert _slots(config.resource_manager.get_pool(), "cpus") == [2, 2, 2]
    snapshot = config.snapshot()
    with config.override():
        config._config._apply_snapshot(snapshot)  # ty: ignore[unresolved-attribute]
        assert _slots(config.resource_manager.get_pool(), "cpus") == [2, 2, 2]


def test_a_process_with_its_own_command_line_does_not_apply_the_parents_requests():
    _apply("-r", "cpus=3", "run", "--oversubscribe", "cpus=2", ".")
    snapshot = config.snapshot()
    with config.override():
        config._config._apply_snapshot(snapshot)  # ty: ignore[unresolved-attribute]
        _apply("run", ".")  # a child: its own command line; the pool is detected again
        assert _slots(config.resource_manager.get_pool(), "cpus") == [1, 1]


def test_a_saved_pool_keeps_allow_multinode():
    pool = ResourcePool({"nodes": [{"id": "a", "resources": {}}]}, allow_multinode=False)
    assert ResourcePool(pool.getstate()).allow_multinode is False


def test_a_new_workspace_keeps_dash_c_settings_but_not_resource_pool_requests(tmp_path):
    (tmp_path / "t.pyt").write_text("")
    with working_dir(str(tmp_path)):
        run = CanaryCommand("run")
        run.add_default_args("-c", "resource_pool:cpus:2", "-c", "timeout:mine:7")
        cp = run("-w", ".", check=False)
    assert cp.returncode == 0
    stored = json.loads((tmp_path / ".canary" / "etc/config.json").read_text())["canary"]
    assert stored["timeout"]["mine"] == 7.0
    assert "resource_pool" not in stored
