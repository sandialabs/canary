# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The dissolved ``run`` section: its settings are read at their new paths, with a warning."""

import pytest

from _canary import config
from _canary.cli.argparsing import make_argument_parser
from _canary.config import schemas
from _canary.config.config import ConfigError
from _canary.core.jobspec import default_timeout

OLD = """\
canary:
  run:
    default_tag: mine
    timeout:
      fast: 22
      long: 1
    cache:
      dir: /tmp/old-cache
  timeout:
    long: 44
"""


@pytest.fixture
def warnings(monkeypatch, tmp_path):
    messages: list[str] = []

    class Logger:
        def warning(self, message: str) -> None:
            messages.append(message)

    from _canary.util import deprecation

    monkeypatch.setattr(schemas, "logger", Logger())
    monkeypatch.setattr(deprecation, "logger", Logger())
    monkeypatch.setattr(schemas, "_warned", set())
    monkeypatch.chdir(tmp_path)
    with config.override():
        yield messages


def _main_options(*argv: str) -> None:
    parser = make_argument_parser()
    args = parser.parse_args(list(argv))
    config.set_main_options(args)
    for key, value in parser.config_settings(args):
        config.set(key, value)


def test_a_run_section_is_read_at_the_new_paths(warnings, tmp_path):
    (tmp_path / "old.yaml").write_text(OLD)
    _main_options("-f", "old.yaml")
    assert config.get("timeout:fast") == 22.0
    assert config.get("timeout:long") == 44.0  # the new path wins in the same file
    assert config.get("cache:dir") == "/tmp/old-cache"
    assert "run" not in config.data
    assert sorted(m.split()[0] for m in warnings) == ["run:cache", "run:default_tag", "run:timeout"]


def test_old_paths_set_and_read_the_new_ones(warnings):
    config.set("run:timeout:fast", 9)
    assert config.get("timeout:fast") == 9.0
    assert config.get("run:timeout:fast") == 9.0
    config.set("run:cache:dir", "/tmp/c")
    assert config.get("cache:dir") == "/tmp/c"
    assert config.pop("run:cache:dir") == "/tmp/c"
    assert warnings == [
        "run:timeout is deprecated and will be removed in January 2028: use timeout",
        "run:cache is deprecated and will be removed in January 2028: use cache",
    ]


def test_an_unknown_run_setting_is_an_error(warnings, tmp_path):
    (tmp_path / "bad.yaml").write_text("canary:\n  run:\n    color: red\n")
    with pytest.raises(ConfigError, match="run:color is not a configuration setting"):
        _main_options("-f", "bad.yaml")


def test_a_timeout_environment_variable_sets_the_timeout(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CANARY_TIMEOUT_DEFAULT", "7")
    monkeypatch.setenv("CANARY_TIMEOUT_FAST", "1m")
    with config.override():
        assert default_timeout([]) == 7.0
        assert default_timeout(["fast"]) == 60.0
