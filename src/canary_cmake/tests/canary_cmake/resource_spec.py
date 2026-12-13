# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json

import pytest

from canary_cmake.ctest import validate_resource_specs


def test_ctest_schema():
    data = {
        "local": {
            "cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}],
            "gpus": [{"id": "0", "slots": 1}],
        }
    }
    validate_resource_specs(data)


def test_ctest_resource_spec_file_format():
    data = {
        "version": {"major": 1, "minor": 0},
        "local": [{"gpus": [{"id": "0", "slots": 4}, {"id": "1"}], "crypto_chips": []}],
    }
    assert validate_resource_specs(data)["local"] == {
        "gpus": [{"id": "0", "slots": 4}, {"id": "1", "slots": 1}],
        "crypto_chips": [],
    }


def test_resource_sets_are_merged():
    data = {"local": [{"gpus": [{"id": "0"}]}, {"gpus": [{"id": "1"}]}]}
    assert validate_resource_specs(data)["local"] == {
        "gpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}]
    }


GPUS_ONLY = {"version": {"major": 1, "minor": 0}, "local": [{"gpus": [{"id": "0"}, {"id": "1"}]}]}


def _pool(*argv):
    """The resource pool of ``canary [argv]``, built as ``canary`` builds it."""
    from _canary import config
    from _canary.cli.argparsing import make_argument_parser

    parser = make_argument_parser()
    config.pluginmanager.hook.canary_addcommand(parser=parser)
    config.pluginmanager.hook.canary_addoption(parser=parser)
    args = parser.parse_args(list(argv))
    config.pluginmanager.hook.canary_cmdline_modifyargs(parser=parser, args=args)
    config.set_main_options(args)
    config.resource_manager.clear()
    return config.resource_manager.get_pool()


@pytest.mark.parametrize("hyperthreads", [False, True])
def test_a_spec_without_cpus_gets_the_detected_ones(tmp_path, monkeypatch, hyperthreads):
    """CTest specs often list only GPUs; the resource pool plugin gives the node its CPUs,
    logical ones with --enable-hyperthreads."""
    import _canary.resource_pool.hooks as hooks
    from _canary import config

    monkeypatch.delenv("CANARY_TESTING_CPUS", raising=False)
    monkeypatch.delenv("CANARY_TESTING_GPUS", raising=False)
    monkeypatch.setattr(hooks, "cpu_count", lambda logical=False: 8 if logical else 4)
    monkeypatch.chdir(tmp_path)
    spec = tmp_path / "resources.json"
    spec.write_text(json.dumps(GPUS_ONLY))
    flags = ["--enable-hyperthreads"] if hyperthreads else []
    with config.override():
        pool = _pool(*flags, "run", "--ctest-resource-spec-file", str(spec), ".")
    (node,) = pool.nodes
    assert len(node.resources["cpus"]) == (8 if hyperthreads else 4)
    assert [gpu["id"] for gpu in node.resources["gpus"]] == ["0", "1"]
    assert pool.get_property("ctest") == {"resource_spec_file": str(spec)}
