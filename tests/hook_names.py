# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Hooks named ``canary_PHASE_start``/``_finish``, and plugins that use their former names."""

import types

import pytest

import canary
from _canary.plugins import canaryconf
from _canary.plugins import hookspec
from _canary.plugins.pluginmanager import CanaryPluginManager

ARGUMENT = {
    "session": "session",
    "collect": "collector",
    "generate": "generator",
    "select": "selector",
    "rtselect": "selector",
    "runtest": "case",
}


@pytest.fixture
def pm():
    manager = CanaryPluginManager(hookspec.project_name)
    manager.add_hookspecs(hookspec)
    return manager


def plugin(calls, *names, **options):
    """A plugin that implements each hook of *names*, noting its own name in *calls*."""
    made = types.SimpleNamespace()
    for name in names:
        arg = ARGUMENT[hookspec.FORMER_NAMES.get(name, name).split("_")[1]]
        scope = {"calls": calls}
        exec(f"def {name}({arg}): calls.append({name!r})", scope)
        setattr(made, name, canary.hookimpl(**options)(scope[name]))
    return made


def call(pm, name):
    arg = ARGUMENT[hookspec.FORMER_NAMES.get(name, name).split("_")[1]]
    getattr(pm.hook, name)(**{arg: None})


def test_start_and_finish_hooks_are_named_alike():
    names = [name for name in vars(hookspec) if name.startswith("canary_")]
    ends = [name for name in names if name.endswith(("start", "finish"))]
    assert all(name.endswith(("_start", "_finish")) for name in ends), ends


@pytest.mark.parametrize("old,new", hookspec.FORMER_NAMES.items())
def test_a_former_name_is_the_hook(pm, old, new):
    assert hasattr(hookspec, new) and not hasattr(hookspec, old)
    calls = []
    p = plugin(calls, old)
    pm.register(p)
    call(pm, new)
    assert calls == [old]
    call(pm, old)
    assert calls == [old, old]
    pm.check_pending()  # it is a known hook
    pm.unregister(p)
    call(pm, new)
    assert calls == [old, old]


def test_a_plugin_with_both_names_is_called_once(pm):
    calls = []
    pm.register(plugin(calls, "canary_sessionstart", "canary_session_start"))
    call(pm, "canary_session_start")
    assert calls == ["canary_session_start"]


def test_a_former_specname_and_ordering_are_kept(pm):
    calls = []

    @canary.hookimpl(specname="canary_sessionfinish", trylast=True)
    def last(session):
        calls.append("last")

    pm.register(types.SimpleNamespace(last=last))
    pm.register(plugin(calls, "canary_session_finish"))
    pm.register(plugin(calls, "canary_sessionfinish", tryfirst=True))
    call(pm, "canary_session_finish")
    assert calls == ["canary_sessionfinish", "canary_session_finish", "last"]
    assert last.canary_impl["specname"] == "canary_sessionfinish"  # not rewritten


def test_a_former_name_in_a_canaryconf_is_scoped_to_its_directory(pm, tmp_path):
    calls = []
    module = plugin(calls, "canary_runteststart")
    module.__file__ = str(tmp_path / "canaryconf.py")
    spec = types.SimpleNamespace(launches=False)
    pm.register(canaryconf.scoped_plugin(module, tmp_path))
    pm.hook.canary_runtest_start(case=types.SimpleNamespace(spec=spec, file=tmp_path / "a.pyt"))
    assert calls == ["canary_runteststart"]
    pm.hook.canary_runtest_start(
        case=types.SimpleNamespace(spec=spec, file=tmp_path.parent / "b.pyt")
    )
    assert calls == ["canary_runteststart"]


def test_an_unknown_hook_is_an_error(pm):
    with pytest.raises(AttributeError):
        pm.hook.canary_nope


def test_runhook_accepts_the_former_name():
    from _canary.cli.argparsing import make_argument_parser

    parser = make_argument_parser()
    canary.config.pluginmanager.hook.canary_addcommand(parser=parser)
    for name in ("canary_session_finish", "canary_sessionfinish"):
        assert parser.parse_args(["runhook", name, "-s", "x"]).session == "x"
