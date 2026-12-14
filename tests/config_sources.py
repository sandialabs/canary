# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""How the configuration sources combine: the scopes, ``-f FILE``, and ``-c``/``-e``."""

import os

from _canary import config
from _canary.cli.argparsing import make_argument_parser
from _canary.config.config import Config
from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

FILE = """\
canary:
  timeout:
    fast: 22
    long: 44
  environment:
    set:
      FROM_FILE: "file"
      OVERRIDDEN: "file"
"""


def test_dash_c_overrides_only_the_keys_it_names_in_a_dash_f_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("FROM_FILE", "OVERRIDDEN", "FROM_E"):
        monkeypatch.delenv(name, raising=False)  # restored after the test
    (tmp_path / "f.yaml").write_text(FILE)
    argv = ["-f", "f.yaml", "-c", "timeout:long:33", "-e", "OVERRIDDEN=e", "-e", "FROM_E=e"]
    with config.override():
        config.set_main_options(make_argument_parser().parse_args(argv))
        assert config.get("timeout:long") == 33.0
        assert config.get("timeout:fast") == 22.0  # from the file, kept
    assert (os.environ["FROM_FILE"], os.environ["OVERRIDDEN"], os.environ["FROM_E"]) == (
        "file",
        "e",
        "e",
    )


def test_path_modifications_apply_once_however_often_they_are_applied(monkeypatch):
    monkeypatch.setenv("SOME_PATH", "/base")
    mods = {"prepend-path": {"SOME_PATH": "/first"}, "append-path": {"SOME_PATH": "/last"}}
    cfg = Config(loadini=False)
    cfg.apply_environment_mods(mods)
    cfg.apply_environment_mods(mods)
    assert os.environ["SOME_PATH"] == "/first:/base:/last"


ENV_TEST = """\
import os
if __name__ == "__main__":
    assert os.environ.get("FROM_LOCAL") == "local", os.environ.get("FROM_LOCAL")
    assert os.environ.get("FROM_FILE") == "file", os.environ.get("FROM_FILE")
    assert os.environ.get("FROM_E") == "e", os.environ.get("FROM_E")
    assert os.environ["SOME_PATH"].split(":").count("/local") == 1, os.environ["SOME_PATH"]
"""


def test_tests_see_the_environment_section_of_every_source(tmp_path):
    (tmp_path / "f.yaml").write_text(FILE)
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "env.pyt").write_text(ENV_TEST)
    env = {**os.environ, "SOME_PATH": "/base"}
    with working_dir(str(tmp_path)):
        assert CanaryCommand("init")(".", env=env).returncode == 0
        for path in ("environment:set:FROM_LOCAL", "environment:prepend-path:SOME_PATH"):
            value = "local" if path.endswith("LOCAL") else "/local"
            cp = CanaryCommand("config")("set", "--local", path, value, env=env, check=False)
            assert cp.returncode == 0, cp.stderr
        run = CanaryCommand("run")
        run.add_default_args("-f", "f.yaml", "-e", "FROM_E=e")
        cp = run("t", env=env, check=False, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr


def test_pop_removes_a_key_and_returns_its_value():
    cfg = Config(loadini=False)
    cfg.set("timeout:mine", 7)
    assert cfg.pop("timeout:mine") == 7.0
    assert cfg.get("timeout:mine") is None
    assert cfg.pop("timeout:mine", "gone") == "gone"
    assert cfg.pop("no:such:key") is None


def test_a_section_environment_variable_sits_above_files_and_below_dash_c(tmp_path, monkeypatch):
    from _canary.config.config import read_snapshot_file

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CANARY_EXEC_PREFIX", "/from/env")
    (tmp_path / "f.yaml").write_text("canary:\n  exec_prefix: /from/file\n")
    with config.override():
        config._config.load()  # ty: ignore[unresolved-attribute]
        assert config.get("exec_prefix") == "/from/env"
        config.set_main_options(make_argument_parser().parse_args(["-f", "f.yaml"]))
        assert config.get("exec_prefix") == "/from/file"  # -f is given for this invocation
        config.set_main_options(make_argument_parser().parse_args(["-c", "exec_prefix:/from/c"]))
        assert config.get("exec_prefix") == "/from/c"
        config.save(tmp_path / "config.json")
    monkeypatch.setenv("CANARY_EXEC_PREFIX", "/changed")
    with config.override():  # a process loading the snapshot does not read the variable
        config._config._apply_snapshot(read_snapshot_file(tmp_path / "config.json"))  # ty: ignore[unresolved-attribute]
        assert config.get("exec_prefix") == "/from/c"


def test_a_section_environment_variable_can_convert_its_value(monkeypatch):
    monkeypatch.setenv("CANARY_TEST_LEVEL", "3")
    monkeypatch.setenv("CANARY_TEST_LOUD", "1")
    with config.override() as cfg:
        env = {
            "CANARY_TEST_LOUD": ("test_section:level", lambda raw: 10 * int(raw)),
            "CANARY_TEST_LEVEL": ("test_section:level", int),
        }
        cfg.add_section("test_section", {"properties": {"level": {"type": "integer"}}}, env=env)
        assert cfg.get("test_section:level") == 3  # the later variable wins
        cfg.load()
        assert cfg.get("test_section:level") == 3


def test_config_show_prints_plain_json_when_not_a_terminal(tmp_path):
    import json

    with working_dir(str(tmp_path)):
        cp = CanaryCommand("config")(
            "show", "--format", "json", "timeout", capture_output=True, text=True
        )
    assert cp.returncode == 0, cp.stderr
    assert "\x1b[" not in cp.stdout
    assert json.loads(cp.stdout)["canary"]["timeout"]


def test_config_set_reads_a_yaml_flow_list(tmp_path):
    import json

    with working_dir(str(tmp_path)):
        assert CanaryCommand("init")(".").returncode == 0
        cp = CanaryCommand("config")("set", "--local", "plugins", "[myplug]", check=False)
        assert cp.returncode == 0, cp.stderr
        data = json.loads((tmp_path / ".canary" / "etc/config.json").read_text())
    assert data["canary"]["plugins"] == ["myplug"]


def test_command_line_values_are_json_then_yaml_flow_collections():
    from _canary.config.config import load_config_value
    from _canary.config.config import process_config_path

    assert load_config_value('["a", "b"]') == ["a", "b"]
    assert load_config_value("[a, b]") == ["a", "b"]
    assert load_config_value("{fast: 3}") == {"fast": 3}
    assert load_config_value("10.5") == 10.5
    assert load_config_value("no") == "no"
    assert load_config_value("[unclosed") == "[unclosed"
    assert process_config_path("timeout:{fast: 3}") == ["timeout", {"fast": 3}]


def test_dash_c_and_config_set_take_the_same_settings(tmp_path):
    import json

    from _canary.config.config import parse_config_assignment

    assert parse_config_assignment("debug:true") == (["debug"], True)
    assert parse_config_assignment("timeout:fast:10") == (["timeout", "fast"], 10)
    assert parse_config_assignment("plugins:[myplug]") == (["plugins"], ["myplug"])
    assert parse_config_assignment('timeout:{"fast": 3}') == (["timeout"], {"fast": 3})
    assert parse_config_assignment("timeout:{fast: 3}") == (["timeout"], {"fast": 3})

    parser = make_argument_parser()
    args = parser.parse_args(["-c", "timeout:fast:10", "-c", "plugins:[myplug]"])
    assert args.config_mods == {"timeout": {"fast": 10}, "plugins": ["myplug"]}

    with working_dir(str(tmp_path)):
        assert CanaryCommand("init")(".").returncode == 0
        set_ = CanaryCommand("config")
        for argv in (["timeout:fast:10"], ["timeout:long", "20"]):
            cp = set_("set", "--local", *argv, check=False)
            assert cp.returncode == 0, cp.stderr
        data = json.loads((tmp_path / ".canary" / "etc/config.json").read_text())
    assert data["canary"]["timeout"] == {"fast": 10, "long": 20}
