# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tests for CanaryPluginManager file-path and directory-path loading modes.

Covers:
  - import_plugin("path/to/myhook.py")  — single-file module
  - import_plugin("path/to/mypkg/")     — package directory
  - consider_plugin("no:<stem>") unloads a file/dir plugin by stem name
  - duplicate-registration is silently skipped
  - missing __init__.py raises ImportError
  - syntax errors inside the file/directory raise ImportError
"""

import sys
from pathlib import Path

import pytest

from _canary.plugins.pluginmanager import CanaryPluginManager
from _canary.plugins.pluginmanager import PluginAlreadyImportedError

# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #


def _new_pm() -> CanaryPluginManager:
    """A bare PluginManager without builtins (faster, no side-effects)."""
    from _canary.plugins import hookspec

    mgr = CanaryPluginManager(hookspec.project_name)
    mgr.add_hookspecs(hookspec)
    return mgr


@pytest.fixture
def pm():
    return _new_pm()


@pytest.fixture(autouse=True)
def drop_imported_plugins(tmp_path_factory):
    """Many tests here load plugins of the same name from their own tmp_path; a module
    left in ``sys.modules`` is an error for the next test that loads that name."""
    base = str(tmp_path_factory.getbasetemp())
    yield
    for name, module in list(sys.modules.items()):
        if (getattr(module, "__file__", None) or "").startswith(base):
            del sys.modules[name]


def _write_file(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def _write_package(base: Path, pkg_name: str, init_content: str) -> Path:
    pkg = base / pkg_name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(init_content)
    return pkg


# --------------------------------------------------------------------------- #
# Single-file (.py) loading                                                    #
# --------------------------------------------------------------------------- #


def test_import_plugin_from_file_registers_by_stem(tmp_path, pm):
    """A .py file plugin is registered under its stem name."""
    hook_file = _write_file(tmp_path / "myhook.py", "SENTINEL = 42\n")
    pm.import_plugin(str(hook_file))
    assert pm.get_plugin("myhook") is not None


def test_import_plugin_from_file_stem_in_sys_modules(tmp_path, pm):
    """The loaded module is present in sys.modules under its stem."""
    hook_file = _write_file(tmp_path / "sysmod_hook.py", "VALUE = 99\n")
    pm.import_plugin(str(hook_file))
    assert "sysmod_hook" in sys.modules
    assert sys.modules["sysmod_hook"].VALUE == 99  # type: ignore[attr-defined]


def test_import_plugin_from_file_module_attributes_accessible(tmp_path, pm):
    """Attributes defined in the loaded file are accessible via get_plugin."""
    hook_file = _write_file(tmp_path / "attr_hook.py", "MAGIC = 'hello'\n")
    pm.import_plugin(str(hook_file))
    mod = pm.get_plugin("attr_hook")
    assert mod is not None
    assert mod.MAGIC == "hello"  # type: ignore[attr-defined]


def test_import_plugin_from_file_idempotent(tmp_path, pm):
    """Calling import_plugin a second time with the same file is a no-op."""
    hook_file = _write_file(tmp_path / "idem_hook.py", "X = 1\n")
    pm.import_plugin(str(hook_file))
    pm.import_plugin(str(hook_file))  # must not raise
    # still exactly one registration
    plugins_named = [p for p in pm.get_plugins() if pm.get_name(p) == "idem_hook"]
    assert len(plugins_named) == 1


def test_import_plugin_from_file_registers_preimported_same_module(tmp_path, pm):
    hook_file = _write_file(tmp_path / "preimported_hook.py", "VALUE = 123\n")

    import importlib.util

    spec = importlib.util.spec_from_file_location("preimported_hook", hook_file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["preimported_hook"] = mod
    try:
        spec.loader.exec_module(mod)
        pm.import_plugin(str(hook_file))
        assert pm.get_plugin("preimported_hook") is mod
    finally:
        sys.modules.pop("preimported_hook", None)


def test_import_plugin_from_file_blocked_is_skipped(tmp_path, pm):
    """A file plugin whose stem is blocked is not loaded."""
    hook_file = _write_file(tmp_path / "blocked_hook.py", "X = 1\n")
    pm.set_blocked("blocked_hook")
    pm.import_plugin(str(hook_file))
    assert pm.get_plugin("blocked_hook") is None


def test_import_plugin_from_file_syntax_error_raises(tmp_path, pm):
    """A syntax error in the plugin file raises ImportError."""
    bad_file = _write_file(tmp_path / "bad_hook.py", "def (: pass\n")
    with pytest.raises(ImportError, match="bad_hook"):
        pm.import_plugin(str(bad_file))


def test_import_plugin_from_file_relative_path(tmp_path, pm, monkeypatch):
    """A relative .py path is resolved to an absolute location before loading."""
    hook_file = _write_file(tmp_path / "rel_hook.py", "REL = True\n")
    monkeypatch.chdir(tmp_path)
    pm.import_plugin("rel_hook.py")
    assert pm.get_plugin("rel_hook") is not None


# --------------------------------------------------------------------------- #
# Directory / package loading                                                  #
# --------------------------------------------------------------------------- #


def test_import_plugin_from_directory_registers_by_dirname(tmp_path, pm):
    """A directory plugin is registered under the directory base name."""
    pkg = _write_package(tmp_path, "mypkg", "SENTINEL = 7\n")
    pm.import_plugin(str(pkg))
    assert pm.get_plugin("mypkg") is not None


def test_import_plugin_from_directory_in_sys_modules(tmp_path, pm):
    """The loaded package is present in sys.modules under its base name."""
    pkg = _write_package(tmp_path, "sys_pkg", "VALUE = 55\n")
    pm.import_plugin(str(pkg))
    assert "sys_pkg" in sys.modules
    assert sys.modules["sys_pkg"].VALUE == 55  # type: ignore[attr-defined]


def test_import_plugin_from_directory_attributes_accessible(tmp_path, pm):
    """Attributes defined in __init__.py are accessible via get_plugin."""
    pkg = _write_package(tmp_path, "attr_pkg", "KEY = 'world'\n")
    pm.import_plugin(str(pkg))
    mod = pm.get_plugin("attr_pkg")
    assert mod is not None
    assert mod.KEY == "world"  # type: ignore[attr-defined]


def test_import_plugin_from_directory_idempotent(tmp_path, pm):
    """Calling import_plugin a second time with the same directory is a no-op."""
    pkg = _write_package(tmp_path, "idem_pkg", "X = 1\n")
    pm.import_plugin(str(pkg))
    pm.import_plugin(str(pkg))  # must not raise
    plugins_named = [p for p in pm.get_plugins() if pm.get_name(p) == "idem_pkg"]
    assert len(plugins_named) == 1


def test_import_plugin_from_directory_registers_preimported_same_package(tmp_path, pm):
    pkg = _write_package(tmp_path, "preimported_pkg", "VALUE = 123\n")

    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "preimported_pkg", pkg / "__init__.py", submodule_search_locations=[str(pkg)]
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["preimported_pkg"] = mod
    try:
        spec.loader.exec_module(mod)
        pm.import_plugin(str(pkg))
        assert pm.get_plugin("preimported_pkg") is mod
    finally:
        sys.modules.pop("preimported_pkg", None)


def test_import_plugin_from_directory_blocked_is_skipped(tmp_path, pm):
    """A directory plugin whose name is blocked is not loaded."""
    pkg = _write_package(tmp_path, "blocked_pkg", "X = 1\n")
    pm.set_blocked("blocked_pkg")
    pm.import_plugin(str(pkg))
    assert pm.get_plugin("blocked_pkg") is None


def test_import_plugin_from_directory_missing_init_raises(tmp_path, pm):
    """A directory without __init__.py raises ImportError."""
    bare_dir = tmp_path / "bare_dir"
    bare_dir.mkdir()
    with pytest.raises(ImportError, match="__init__.py"):
        pm.import_plugin(str(bare_dir))


def test_import_plugin_from_directory_init_syntax_error_raises(tmp_path, pm):
    """A syntax error in __init__.py raises ImportError."""
    pkg = _write_package(tmp_path, "bad_pkg", "def (: pass\n")
    with pytest.raises(ImportError, match="bad_pkg"):
        pm.import_plugin(str(pkg))


def test_import_plugin_from_directory_relative_path(tmp_path, pm, monkeypatch):
    """A relative directory path is resolved to an absolute location."""
    pkg = _write_package(tmp_path, "rel_pkg", "REL = True\n")
    monkeypatch.chdir(tmp_path)
    pm.import_plugin("rel_pkg")
    assert pm.get_plugin("rel_pkg") is not None


def test_import_plugin_spec_imports_module_from_explicit_path(tmp_path, pm):
    pkg = _write_package(tmp_path, "path_pkg", "VALUE = 7\n")

    pm.import_plugin_spec({"name": "path_pkg", "path": str(tmp_path)})

    mod = pm.get_plugin("path_pkg")
    assert mod is not None
    assert mod.VALUE == 7  # type: ignore[attr-defined]
    assert str(tmp_path) not in sys.path


def test_a_module_left_by_another_directory_is_not_taken_for_the_plugin(tmp_path, pm, monkeypatch):
    stale = _write_file(tmp_path / "old" / "stale_probe.py", "VALUE = 1\n")
    fresh = _write_file(tmp_path / "new" / "stale_probe.py", "VALUE = 2\n")
    monkeypatch.setitem(sys.modules, "stale_probe", None)
    monkeypatch.delitem(sys.modules, "stale_probe")
    pm.import_plugin(str(stale))

    with pytest.raises(PluginAlreadyImportedError, match="already imported module"):
        _new_pm().import_plugin(str(fresh))


def test_a_plugin_named_like_an_imported_module_is_an_error(tmp_path, pm):
    hook_file = _write_file(tmp_path / "json.py", "VALUE = 1\n")
    with pytest.raises(PluginAlreadyImportedError, match="rename the plugin"):
        pm.import_plugin(str(hook_file))
    assert pm.get_plugin("json") is None


def test_files_beside_a_plugin_do_not_shadow_later_imports(tmp_path, pm, monkeypatch):
    _write_file(tmp_path / "shadowed_mod.py", "SHADOW = True\n")
    hook_file = _write_file(tmp_path / "beside_hook.py", "VALUE = 1\n")
    pm.import_plugin(str(hook_file))
    monkeypatch.setitem(sys.modules, "shadowed_mod", None)
    monkeypatch.delitem(sys.modules, "shadowed_mod")
    with pytest.raises(ModuleNotFoundError):
        __import__("shadowed_mod")


def test_a_package_plugin_imports_its_submodules(tmp_path, pm):
    pkg = _write_package(tmp_path, "subs_pkg", "from .inner import VALUE\n")
    _write_file(pkg / "inner.py", "VALUE = 11\n")
    pm.import_plugin(str(pkg))
    assert pm.get_plugin("subs_pkg").VALUE == 11  # type: ignore[union-attr]


def test_a_plugin_that_fails_to_import_leaves_no_module(tmp_path, pm):
    hook_file = _write_file(tmp_path / "raising_hook.py", "raise RuntimeError('boom')\n")
    with pytest.raises(ImportError, match="boom"):
        pm.import_plugin(str(hook_file))
    assert "raising_hook" not in sys.modules


def test_import_plugin_spec_duplicate_name_different_path_raises(tmp_path, pm):
    left = tmp_path / "left"
    right = tmp_path / "right"
    _write_package(left, "dup_pkg", "VALUE = 1\n")
    _write_package(right, "dup_pkg", "VALUE = 2\n")

    pm.import_plugin_spec({"name": "dup_pkg", "path": str(left)})

    with pytest.raises(Exception, match="different import path"):
        pm.import_plugin_spec({"name": "dup_pkg", "path": str(right)})


# --------------------------------------------------------------------------- #
# consider_plugin with no: prefix                                              #
# --------------------------------------------------------------------------- #


def test_consider_plugin_no_prefix_unloads_file_plugin(tmp_path, pm):
    """no:<stem> unloads a previously loaded file plugin."""
    hook_file = _write_file(tmp_path / "unload_hook.py", "X = 1\n")
    pm.import_plugin(str(hook_file))
    assert pm.get_plugin("unload_hook") is not None
    pm.consider_plugin("no:unload_hook")
    assert pm.get_plugin("unload_hook") is None
    assert pm.is_blocked("unload_hook")


def test_consider_plugin_no_prefix_unloads_file_plugin_by_path(tmp_path, pm):
    hook_file = _write_file(tmp_path / "unload_by_path.py", "X = 1\n")
    pm.import_plugin(str(hook_file))

    pm.consider_plugin(f"no:{hook_file}")

    assert pm.get_plugin("unload_by_path") is None
    assert pm.is_blocked("unload_by_path")


def test_consider_plugin_no_prefix_unloads_directory_plugin(tmp_path, pm):
    """no:<pkgname> unloads a previously loaded directory plugin."""
    pkg = _write_package(tmp_path, "unload_pkg", "X = 1\n")
    pm.import_plugin(str(pkg))
    assert pm.get_plugin("unload_pkg") is not None
    pm.consider_plugin("no:unload_pkg")
    assert pm.get_plugin("unload_pkg") is None
    assert pm.is_blocked("unload_pkg")


def test_consider_plugin_no_prefix_unloads_directory_plugin_by_path(tmp_path, pm):
    pkg = _write_package(tmp_path, "unload_dir_by_path", "X = 1\n")
    pm.import_plugin(str(pkg))

    pm.consider_plugin(f"no:{pkg}")

    assert pm.get_plugin("unload_dir_by_path") is None
    assert pm.is_blocked("unload_dir_by_path")


def test_consider_plugin_file_path_loads_plugin(tmp_path, pm):
    """consider_plugin with a .py path delegates to import_plugin correctly."""
    hook_file = _write_file(tmp_path / "consider_hook.py", "X = 1\n")
    pm.consider_plugin(str(hook_file))
    assert pm.get_plugin("consider_hook") is not None


def test_consider_plugin_directory_path_loads_plugin(tmp_path, pm):
    """consider_plugin with a directory path delegates to import_plugin correctly."""
    pkg = _write_package(tmp_path, "consider_pkg", "X = 1\n")
    pm.consider_plugin(str(pkg))
    assert pm.get_plugin("consider_pkg") is not None


def test_duplicate_stem_file_plugins_raise_instead_of_silent_skip(tmp_path, pm):
    d1 = tmp_path / "d1"
    d2 = tmp_path / "d2"
    hook1 = _write_file(d1 / "same.py", "X = 1\n")
    hook2 = _write_file(d2 / "same.py", "X = 2\n")

    pm.import_plugin(str(hook1))
    with pytest.raises(Exception, match="already registered|shadow"):
        pm.import_plugin(str(hook2))


def test_builtins_do_not_register_python_filter_function():
    mgr = CanaryPluginManager.factory()
    assert mgr.get_plugin("builtin.filter") is None


# --------------------------------------------------------------------------- #
# Plugin-path normalization / resolution (portable .canary/config.yaml)        #
# --------------------------------------------------------------------------- #


def test_is_plugin_path_distinguishes_paths_from_modules():
    from _canary.config.config import is_plugin_path

    assert is_plugin_path("hook.py") is True
    assert is_plugin_path("analysis/reverify.py") is True
    assert is_plugin_path("no:analysis/reverify.py") is True
    assert is_plugin_path("mypkg.hooks") is False
    assert is_plugin_path("plugin") is False


def test_normalize_plugin_for_storage_makes_inside_tree_relative(tmp_path):
    """A path inside the workspace anchor is stored relative to the anchor,
    whether the caller passed it relative or as an absolute path."""
    from _canary.config.config import normalize_plugin_for_storage as norm

    anchor = tmp_path / "run17"
    (anchor / "analysis").mkdir(parents=True)
    (anchor / "analysis" / "reverify.py").write_text("X = 1\n")

    assert norm("analysis/reverify.py", anchor=anchor) == {"name": "reverify", "path": "analysis"}
    assert norm(str(anchor / "analysis" / "reverify.py"), anchor=anchor) == {
        "name": "reverify",
        "path": "analysis",
    }


def test_normalize_plugin_for_storage_keeps_module_and_outside_paths(tmp_path):
    from _canary.config.config import normalize_plugin_for_storage as norm

    anchor = tmp_path / "run17"
    anchor.mkdir()
    # dotted module names are never treated as paths
    assert norm("mypkg.hooks", anchor=anchor) == {"name": "mypkg.hooks"}
    # a no:<module> directive is preserved verbatim
    assert norm("no:mypkg.hooks", anchor=anchor) == "no:mypkg.hooks"
    # a path outside the anchor tree is stored absolute
    outside = tmp_path / "elsewhere" / "x.py"
    assert norm(str(outside), anchor=anchor) == {"name": "x", "path": str(outside.parent)}


def test_resolve_plugin_resolves_relative_against_base(tmp_path):
    """resolve_plugin turns a stored relative path into an absolute one anchored
    at the given base directory (portable across mount points / cwds)."""
    from _canary.config.config import resolve_plugin

    base = tmp_path / "container_mount"
    assert resolve_plugin({"name": "reverify", "path": "analysis"}, base=base) == {
        "name": "reverify",
        "path": str(base / "analysis"),
    }
    assert resolve_plugin("no:analysis/reverify.py", base=base) == "no:" + str(
        base / "analysis" / "reverify.py"
    )
    # module names, absolute paths, and a missing base are returned unchanged
    assert resolve_plugin({"name": "mypkg.hooks"}, base=base) == {"name": "mypkg.hooks"}
    assert resolve_plugin({"name": "x", "path": "/opt/hooks"}, base=base) == {
        "name": "x",
        "path": "/opt/hooks",
    }
    assert resolve_plugin({"name": "reverify", "path": "analysis"}, base=None) == {
        "name": "reverify",
        "path": "analysis",
    }


def test_snapshot_relative_plugin_loads_from_batch_child_cwd(tmp_path):
    """A relative plugin in a config snapshot resolves against the workspace
    anchor even when loaded from an HPC batch child's cwd.

    Reproduces the batched-Slurm case: the batch child runs from its execution
    dir deep under ``.canary/sessions/.../batches/<B>`` (which is NOT itself a
    ``.canary`` workspace — only the deck root is), and loads config from the
    snapshot rather than from the deck's config.yaml.  Walking up from the batch
    dir finds the deck's ``.canary`` — the same anchor the relative plugin was
    stored against — so ``analysis/reverify.py`` resolves and the
    canary_runtest_finish hook registers.
    """
    from _canary import config
    from _canary.util.filesystem import working_dir

    deck = tmp_path / "deckroot"
    # The deck root is the ONLY .canary workspace.
    from _canary.workspace.workspace import Workspace

    deck.mkdir()
    Workspace.create(deck)
    (deck / "analysis").mkdir()
    (deck / "analysis" / "reverify.py").write_text(
        "import canary\n\n@canary.hookimpl\ndef canary_runtest_finish(case):\n    pass\n"
    )
    # The batch child's execution dir: inside the deck's .canary tree, with no
    # .canary of its own (as created for an HPC batch ExecutionSpace).
    batch = deck / ".canary" / "sessions" / "S" / "batches" / "B"
    batch.mkdir(parents=True)

    # Build a realistic snapshot from the deck root, then inject the relative
    # plugin exactly as the HPC batch writer does.
    with working_dir(deck), config.override():
        snap = config._config.snapshot()
    snap["invocation_dir"] = str(deck)
    snap["data"] = dict(snap.get("data", {}))
    snap["data"]["plugins"] = [{"name": "reverify", "path": "analysis"}]

    # Act as the batch child: cwd is the batch dir, config comes from the snapshot.
    with working_dir(batch), config.override():
        config.load_snapshot(snap)
        pm = config._config.pluginmanager
        assert pm.get_plugin("reverify") is not None
        impls = [h.plugin_name for h in pm.hook.canary_runtest_finish.get_hookimpls()]
        assert "reverify" in impls


def test_maybe_get_autoload_plugin_spec_prefers_local_file(tmp_path, monkeypatch):
    from _canary.config.config import maybe_get_autoload_plugin_spec

    local = tmp_path / "canaryhooks.py"
    local.write_text("VALUE = 1\n")
    pkgdir = tmp_path / "pkgdir"
    pkgdir.mkdir()
    (pkgdir / "canaryhooks.py").write_text("VALUE = 2\n")
    monkeypatch.syspath_prepend(str(pkgdir))

    assert maybe_get_autoload_plugin_spec(base=tmp_path) == {
        "name": "canaryhooks",
        "path": str(tmp_path),
    }


def test_maybe_get_autoload_plugin_spec_uses_importable_module(tmp_path, monkeypatch):
    from _canary.config.config import maybe_get_autoload_plugin_spec

    pkgdir = tmp_path / "pkgdir"
    pkgdir.mkdir()
    (pkgdir / "canaryhooks.py").write_text("VALUE = 2\n")
    monkeypatch.syspath_prepend(str(pkgdir))

    assert maybe_get_autoload_plugin_spec(base=tmp_path) == {"name": "canaryhooks"}


@pytest.mark.parametrize("spec", ["no:spec_hook", "no:spec_hook.py", "no:sub/spec_hook.py"])
def test_a_no_spec_blocks_the_plugin_it_names(tmp_path, pm, spec):
    from _canary.plugins.specs import normalize_plugin_spec

    pm.import_plugin(str(_write_file(tmp_path / "spec_hook.py", "X = 1\n")))
    assert normalize_plugin_spec(spec, base=tmp_path) == {"name": "no:spec_hook"}
    pm.consider_plugin_spec(normalize_plugin_spec(spec, base=tmp_path))
    assert pm.get_plugin("spec_hook") is None
    assert pm.is_blocked("spec_hook")


@pytest.mark.parametrize("how", ["option", "environment"])
def test_no_name_on_the_command_line_or_in_canary_plugins_blocks_a_plugin(tmp_path, how):
    import os

    from _canary.testing import CanaryCommand
    from _canary.util.filesystem import working_dir

    show = CanaryCommand("config")
    env = dict(os.environ)
    if how == "option":
        show.add_default_args("-p", "no:canary_hpc")
    else:
        env["CANARY_PLUGINS"] = "no:canary_hpc"
    with working_dir(str(tmp_path)):
        cp = show("show", "plugin", env=env, check=False, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
    assert "canary_hpc" not in cp.stdout
    assert "builtin.api" in cp.stdout
