# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os

import pytest

from _canary.app.add import AddOptions
from _canary.app.find import FindOptions
from _canary.app.run import RunOptions
from _canary.app.selection import SelectOptions
from _canary.cli.argparsing import HelpFormatter
from _canary.cli.argparsing import Parser
from _canary.cli.argparsing import make_argument_parser
from _canary.cli.options import from_namespace
from _canary.config import Config
from _canary.config.config import load_config_value
from _canary.plugins import hookspec
from _canary.plugins.pluginmanager import CanaryPluginManager


def make_cli_parser() -> Parser:
    parser = make_argument_parser()
    parser.add_main_epilog(parser)
    pm = CanaryPluginManager(hookspec.project_name)
    pm.add_hookspecs(hookspec)
    pm.register_builtins()
    pm.hook.canary_addcommand(parser=parser)
    pm.hook.canary_addoption(parser=parser)
    return parser


def test_config_args():

    parser = make_argument_parser()
    args = parser.parse_args(["-c", "debug:true", "-e", "SPAM=EGGS"])
    config = Config()
    config.set_main_options(args)
    assert config.get("debug") is True
    assert config.get("environment")["set"]["SPAM"] == "EGGS"
    assert os.environ["SPAM"] == "EGGS"
    os.environ.pop("SPAM")


def test_parser_preparse_plugins_debug_and_C():

    parser = make_argument_parser()

    # -p / --debug / -C should be detected; unknown things ignored; stop on known command
    ns = parser.preparse(["-p", "foo", "-d", "-C", "/tmp", "run", "--other"])
    assert ns.plugins == ["foo"]
    assert ns.debug is True
    assert ns.C == "/tmp"

    # compact forms
    ns2 = parser.preparse(["-pfoo", "-C/tmp", "run"])
    assert ns2.plugins == ["foo"]
    assert ns2.C == "/tmp"


def test_parser_addopts_from_environment(monkeypatch: pytest.MonkeyPatch):
    from _canary.cli.argparsing import make_argument_parser

    parser = make_argument_parser()

    monkeypatch.setenv("CANARY_ADDOPTS", "-d -p plugA")
    argv = ["add", "--x"]
    parser.add_opts_from_environment(argv)
    assert argv[:3] == ["-d", "-p", "plugA"]

    # Clear global addopts so only command-specific addopts apply
    monkeypatch.delenv("CANARY_ADDOPTS", raising=False)

    monkeypatch.setenv("CANARY_RUN_ADDOPTS", "--echo")
    argv2 = ["run", "--y"]
    parser.add_opts_from_environment(argv2)
    assert argv2 == ["run", "--echo", "--y"]


def test_convert_arg_line_to_args_strips_comments_and_splits():

    parser = make_argument_parser()
    assert parser.convert_arg_line_to_args("-c debug:true  # comment") == ["-c", "debug:true"]
    assert parser.convert_arg_line_to_args("   ") == []


def test_configmods_nested_and_safe_loads_types():

    parser = make_argument_parser()
    args = parser.parse_args(
        [
            "-c",
            "a:b:1",  # nested keys, value should become int
            "-c",
            "x:y:true",  # bool
            "-c",
            's:t:"hi"',  # string via json
        ]
    )

    mods = args.config_mods
    assert mods["a"]["b"] == 1
    assert mods["x"]["y"] is True
    assert mods["s"]["t"] == "hi"


def test_configmods_merges_multiple_updates_to_same_tree():

    parser = make_argument_parser()
    args = parser.parse_args(["-c", "a:b:1", "-c", "a:c:2", "-c", "a:b:3"])
    mods = args.config_mods
    assert mods["a"]["b"] == 3
    assert mods["a"]["c"] == 2


def test_configmods_accepts_colons_in_value():

    parser = make_argument_parser()
    args = parser.parse_args(["-c", "scratch:url:http://x.y"])

    assert args.config_mods["scratch"]["url"] == "http://x.y"


def test_configmods_rejects_missing_value():

    parser = make_argument_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["-c", "debug"])


def test_environment_modification_action_sets_os_environ():

    parser = make_argument_parser()
    args = parser.parse_args(["-e", "HELLO=WORLD"])
    cfg = Config()
    cfg.set_main_options(args)

    assert cfg.get("environment")["set"]["HELLO"] == "WORLD"
    assert os.environ["HELLO"] == "WORLD"
    os.environ.pop("HELLO")


def test_config_get_returns_default_for_missing_top_level_key():

    cfg = Config()
    cfg.data = {"run": {"timeout": {"default": 300.0}}}

    assert cfg.get("nokey", 5) == 5


def test_environment_modification_invalid_raises():
    import argparse

    from _canary.cli.argparsing import make_argument_parser

    parser = make_argument_parser()
    with pytest.raises(argparse.ArgumentTypeError):
        parser.parse_args(["-e", "NOVAL"])


def test_register_plugin_action_records_plugins():

    parser = make_argument_parser()
    args = parser.parse_args(["-p", "my.plugin", "-p", "other.plugin"])
    assert args.session_plugins == ["my.plugin", "other.plugin"]


def test_parser_read_args_from_file_updates_parser_argv(tmp_path):

    f = tmp_path / "args.txt"
    f.write_text("-c debug:true\n", encoding="utf-8")
    parser = make_argument_parser()

    ns = parser.parse_args([f"@{f.as_posix()}"])
    assert ns.config_mods["debug"] is True
    # Parser stores the expanded argv after reading file
    assert any("debug:true" in a for a in parser.argv)


def test_helpformatter_split_lines_pad_and_wrapping(monkeypatch: pytest.MonkeyPatch):
    # Basic sanity: [pad] lines should be indented and wrapping should not crash
    from _canary.cli import argparsing as ap

    # Force a deterministic terminal size so wrapping behavior is stable-ish
    monkeypatch.setattr(ap, "terminal_size", lambda: (24, 60))

    fmt = HelpFormatter(prog="x")
    lines = fmt._split_lines("[pad]this is a long line that should wrap", width=20)
    assert lines[0].startswith("  ")
    assert any("wrap" in l for l in lines)


def test_helpformatter_fill_text_keeps_the_lines_of_an_indented_paragraph():
    text = "examples:\n\n  canary add tests    add them\n  canary run          run them"
    assert HelpFormatter(prog="x")._fill_text(text, 80, "") == text


def test_helpformatter_fill_text_preserves_pad_paragraphs(monkeypatch: pytest.MonkeyPatch):
    from _canary.cli import argparsing as ap

    monkeypatch.setattr(ap, "terminal_size", lambda: (24, 60))

    fmt = HelpFormatter(prog="x")
    text = fmt._fill_text("Examples:\n\n[pad]canary status --json", width=20, indent="")
    assert "Examples:" in text
    assert "\n\n  canary status --json" in text


import re


def test_helpformatter_usage_renders():
    parser = make_argument_parser()

    # ensure our formatter class is actually in use
    assert isinstance(parser._get_formatter(), HelpFormatter)

    usage = parser.format_usage()
    assert usage.startswith("usage: canary")

    # argparse versions may render short flags individually:
    #   [-v] [-q]
    # or compact them:
    #   [-hvqd]
    assert _usage_has_short_flag(usage, "v")
    assert _usage_has_short_flag(usage, "q")


def test_query_args_parse_a_scope_and_a_path():
    parser = make_cli_parser()

    args = parser.parse_args(["query", "-j", "a", "-j", "b", "status.outcome", "--terse"])
    assert args.command == "query"
    assert args.scope_jobs == ["a", "b"]
    assert args.scope_session is None
    assert args.path == "status.outcome"
    assert args.terse

    args = parser.parse_args(["query", "-s", "latest", "--list"])
    assert args.scope_session == "latest"
    assert args.path == "."
    assert args.list_keys


@pytest.mark.parametrize("old", [["query", "job", "a"], ["query", "-c", "overview"]])
def test_query_has_no_subcommands_or_capability_options(old, capsys):
    with pytest.raises(SystemExit) as exc:
        make_cli_parser().parse_args(old)
    assert exc.value.code == 5


def test_install_skills_args_parse():
    parser = make_cli_parser()

    assert parser.parse_args(["install-skills"]).targets is None
    args = parser.parse_args(["install-skills", "--claude", "--generic"])
    assert args.targets == ["claude", "generic"]
    assert parser.parse_args(["install-skills", "--all"]).targets == [
        "claude",
        "opencode",
        "generic",
    ]


def test_server_start_has_no_skills_flags():
    parser = make_cli_parser()

    args = parser.parse_args(["server", "start"])
    assert not hasattr(args, "skills")
    assert args.accept_single_user is False


def test_runhook_canary_runtest_finish_args_parse():
    parser = make_cli_parser()

    args = parser.parse_args(["runhook", "canary_runtest_finish", "-s", "latest", "-j", "a"])
    assert args.command == "runhook"
    assert args.runhook_command == "canary_runtest_finish"
    assert args.scope_session == "latest" and args.scope_jobs == ["a"]
    assert args.only is None

    args = parser.parse_args(["runhook", "canary_runtest_finish", "--only", "failed"])
    assert args.command == "runhook"
    assert args.runhook_command == "canary_runtest_finish"
    assert args.only == "failed"


def test_runhook_canary_sessionfinish_args_parse():
    parser = make_cli_parser()

    args = parser.parse_args(["runhook", "canary_session_finish", "-s", "latest"])
    assert args.command == "runhook"
    assert args.runhook_command == "canary_session_finish"
    assert args.session == "latest"


def test_quiet_flag_clamps_to_most_quiet_log_level():

    parser = make_argument_parser()
    args = parser.parse_args(["-qqqq"])
    config = Config()
    config.set_main_options(args)

    assert config.get("log_level") == "CRITICAL"


def test_run_splits_script_args_from_the_pathspec(tmp_path):
    parser = make_cli_parser()
    args = parser.parse_args(["run", "-k", "fast", str(tmp_path), "--", "--foo", "bar"])
    options = from_namespace(RunOptions, args)
    assert (options.pathspec, options.script_args) == ([str(tmp_path)], ["--foo", "bar"])
    assert options.keywords == ["fast"]


def test_run_options_after_the_paths_are_an_error(capsys):
    with pytest.raises(SystemExit):
        make_cli_parser().parse_args(["run", "tests", "--only", "all"])
    assert "--only: options go before the paths" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv, expected",
    [
        (["annotate", "JOB", "-s", "S", "TEXT"], {"object": "JOB", "session": "S", "text": "TEXT"}),
        (["annotate", "JOB", "TEXT", "--author", "ann"], {"object": "JOB", "text": "TEXT"}),
        (["measurement", "JOB", "-s", "S", "{}"], {"job": "JOB", "session": "S", "json": "{}"}),
        (
            ["tag", "NAME", "-m", "why", "PATH", "PATH2"],
            {"tag": "NAME", "pathspec": ["PATH", "PATH2"]},
        ),
    ],
)
def test_an_option_may_come_between_arguments(argv, expected):
    """argparse before Python 3.13 refused the arguments after the option."""
    args = vars(make_cli_parser().parse_args(argv))
    assert {name: args[name] for name in expected} == expected


@pytest.mark.parametrize("command", ["add", "collect"])
def test_add_and_deprecated_collect_parse_to_collect_options(tmp_path, command):
    parser = make_cli_parser()
    args = parser.parse_args([command, "-o", "dbg", "-P", "permissive", str(tmp_path)])

    assert from_namespace(AddOptions, args) == AddOptions(
        pathspec=[str(tmp_path)], on_options=["dbg"], parsing_policy="permissive"
    )


def test_select_parses_to_select_options(tmp_path):
    parser = make_cli_parser()
    args = parser.parse_args(["select", "-k", "fast", "--from", "all", "mytag"])
    assert from_namespace(SelectOptions, args) == SelectOptions(
        tag="mytag", keywords=["fast"], from_tag="all"
    )
    args = parser.parse_args(["select", "mytag", str(tmp_path)])
    assert from_namespace(SelectOptions, args).pathspec == [str(tmp_path)]


def test_find_parses_to_find_options(tmp_path):
    parser = make_cli_parser()
    args = parser.parse_args(["find", "-k", "fast", "--owner", "me", str(tmp_path)])
    assert from_namespace(FindOptions, args) == FindOptions(
        pathspec=[str(tmp_path)], keywords=["fast"], owners=["me"]
    )


def _usage_has_short_flag(usage: str, flag: str) -> bool:
    # Individual form, e.g. [-v]
    if f"[-{flag}]" in usage:
        return True

    # Compact argparse form, e.g. [-hvqd]
    return bool(re.search(rf"\[-[A-Za-z]*{re.escape(flag)}[A-Za-z]*\]", usage))


def test_parser_remove_argument_by_optstring_and_dest():

    parser = make_argument_parser()
    # remove by opt string
    parser.remove_argument("--banner")
    txt = parser.format_help()
    assert "--banner" not in txt

    # remove by dest
    parser.remove_argument("debug")
    txt2 = parser.format_help()
    assert "--debug" not in txt2


def test_parser_get_group_returns_existing_or_creates():

    parser = make_argument_parser()
    g1 = parser.get_group("runtime configuration")
    g2 = parser.get_group("runtime configuration")
    assert g1 is g2

    g3 = parser.get_group("new group")
    assert g3.title == "new group"


def test_load_config_value_falls_back_to_string_on_non_json():
    assert load_config_value("true") is True
    assert load_config_value("1") == 1
    assert load_config_value("not-json") == "not-json"


def _make_parser_tree() -> Parser:
    """
    Build a small nested subparser tree: report -> cdash -> create.

    Uses argparse.ArgumentParser as a stand-in for canary.Parser; the function under
    test only requires `. _actions` and argparse subparser actions.
    """
    parser = make_argument_parser()
    sp1 = parser.add_subparsers(dest="cmd")

    report = sp1.add_parser("report", prog="root report")
    parser._Parser__subcommand_parsers["report"] = report
    sp2 = report.add_subparsers(dest="report_cmd")

    cdash = sp2.add_parser("cdash", prog="root report cdash")
    sp3 = cdash.add_subparsers(dest="cdash_cmd")

    sp3.add_parser("create", prog="root report cdash create")
    return parser


def test_get_nested_subparser_returns_leaf_parser():
    parser = _make_parser_tree()
    leaf = parser.get_subparser("report::cdash::create")
    assert isinstance(leaf, argparse.ArgumentParser)
    assert leaf.prog.endswith("create")


def test_get_nested_subparser_raises_if_no_subparsers_under_current():
    parser = make_argument_parser()
    with pytest.raises(KeyError, match=r"No subparsers found under parser"):
        parser.get_subparser("report")


def test_get_nested_subparser_raises_on_unknown_subcommand():
    parser = _make_parser_tree()
    with pytest.raises(KeyError, match=r"Unknown subcommand nope\. Available:"):
        parser.get_subparser("report::nope")


def test_plugin_option_for_a_command_that_is_not_loaded_goes_only_where_it_can():
    """A plugin adding an option to another plugin's command (``hpc::run``) must not stop
    canary when that plugin is blocked."""
    parser = _make_parser_tree()
    parser.add_plugin_argument(
        "--flag", action="store_true", command=["report::cdash::create", "hpc::run"]
    )
    leaf = parser.get_subparser("report::cdash::create")
    assert any("--flag" in a.option_strings for a in leaf._actions)


def test_main_help_groups_commands_alphabetically():
    from _canary.cli.base import CanarySubcommand

    def command(name, group=None):
        cls = type(name, (CanarySubcommand,), dict(name=name, description=f"{name} help"))
        cls.group = group
        return cls()

    parser = make_argument_parser()
    for cmd in (command("zeta"), command("json", "reporting"), command("alpha")):
        parser.add_command(cmd)
    parser.add_command(command("cdash", "reporting"))
    parser.add_command(command("run", "execution"))
    parser.add_command(command("mine", "custom"))
    text = parser.format_help()
    titles = [line for line in text.splitlines() if line and not line[0].isspace()]
    order = ["execution:", "reporting:", "custom:", "other commands:"]
    assert [t for t in titles if t in order] == order
    assert text.index("alpha help") < text.index("zeta help")
    assert text.index("cdash help") < text.index("json help")
    assert text.count("zeta help") == 1


@pytest.mark.parametrize(
    "argv,level",
    [
        ([], "INFO"),
        (["-v"], "DEBUG"),
        (["-vvv"], "TRACE"),
        (["-q"], "WARNING"),
        (["-qq"], "ERROR"),
        (["-qqqq"], "CRITICAL"),
        (["-v", "-q"], "INFO"),
        (["-d"], "DEBUG"),
        (["-d", "-vv"], "TRACE"),
        (["-d", "-q"], "DEBUG"),
        (["-c", "log_level:ERROR"], "ERROR"),
        (["-c", "log_level:ERROR", "-v"], "WARNING"),
    ],
)
def test_verbosity_flags_set_console_level(argv, level):
    from _canary.util import logging

    logging.setup_logging()
    held = logging.get_level()
    try:
        cfg = Config()
        cfg.set_main_options(make_argument_parser().parse_args(argv))
        assert cfg.get("log_level") == level
        assert logging.get_level_name(logging.get_level()) == level
    finally:
        logging.set_level(held, only="stream")


def test_cache_dir_is_accepted_with_a_warning(tmp_path):
    import subprocess
    import sys

    cp = subprocess.run(
        [sys.executable, "-m", "canary", "--cache-dir", "x", "find", "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert "--cache-dir is deprecated and will be removed in January 2028" in cp.stderr
    assert "invalid choice" not in cp.stderr
