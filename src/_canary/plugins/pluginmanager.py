# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import importlib.util
import os
import pathlib
import sys
import types
import warnings
from typing import Any

import pluggy

from . import hookspec
from .specs import normalize_plugin_spec

warnings.simplefilter("once", DeprecationWarning)


class _HookRelay:
    """The hooks, by name, as :class:`pluggy.HookRelay` (which is final) holds them; one asked
    for by a former name is the one it is named now.

    Looked up, not stored twice: pluggy walks the stored hooks to unregister a plugin.
    """

    def __getattr__(self, name: str) -> pluggy.HookCaller:
        if (current := hookspec.FORMER_NAMES.get(name)) is not None:
            return getattr(self, current)
        raise AttributeError(name)


class CanaryPluginManager(pluggy.PluginManager):
    #: Name of the ``dev/`` plugin an editable checkout loads, if it was loaded.
    developer_plugin: str | None = None

    def __init__(self, project_name: str) -> None:
        super().__init__(project_name)
        setattr(self, "hook", _HookRelay())  # before any plugin or hookspec is added

    def parse_hookimpl_opts(self, plugin: Any, name: str) -> pluggy.HookimplOpts | None:
        """The options of *plugin*'s hook implementation *name*, or ``None`` if it is not one.

        One that has a hook's former name (:data:`~.hookspec.FORMER_NAMES`), as its own or
        its ``specname``, implements the hook as it is named now.  A plugin that has both,
        to work with an earlier canary too, is called once, by the new name.
        """
        opts = super().parse_hookimpl_opts(plugin, name)
        if opts is None:
            return None
        current = hookspec.FORMER_NAMES.get(opts.get("specname") or name)
        if current is None:
            return opts
        if name in hookspec.FORMER_NAMES and hasattr(plugin, current):
            if super().parse_hookimpl_opts(plugin, current) is not None:
                return None
        # A copy: the options are an attribute of the function.
        renamed = opts.copy()
        renamed["specname"] = current
        return renamed

    @classmethod
    def factory(cls) -> "CanaryPluginManager":
        self = cls(hookspec.project_name)
        self.add_hookspecs(hookspec)
        self.register_builtins()
        self.load_setuptools_entrypoints(hookspec.project_name)
        self._load_dev_plugin()
        return self

    def _load_dev_plugin(self) -> None:
        """Load ``dev/`` from the repository root when running an editable install.

        Detection logic:
          1. Resolve the canary package location via ``importlib.resources``.
          2. Walk two levels up (``src/canary`` → repo root).
          3. If a ``.git/`` directory is present there it is an editable
             checkout.
          4. If a ``dev/`` directory also exists there, load it as a plugin
             package using :meth:`_import_plugin_from_directory`.

        This is intentionally silent: if the conditions are not met (installed
        release, no ``.git``, no ``dev/``) the method does nothing.
        """
        import importlib.resources as ir

        try:
            root_traversable = ir.files("canary").joinpath("../..")
            root = os.path.normpath(str(root_traversable))
        except Exception:
            return

        if not os.path.isdir(os.path.join(root, ".git")):
            return

        dev_dir = os.path.join(root, "dev")
        if not os.path.isdir(dev_dir):
            return

        name = os.path.basename(dev_dir)
        try:
            self.import_plugin_spec({"name": name, "path": os.path.dirname(dev_dir)})
            self.developer_plugin = name
        except Exception as exc:
            import warnings

            warnings.warn(f"Failed to load developer plugin from {dev_dir!r}: {exc}", stacklevel=2)

    def register_builtins(self):
        from .. import api
        from ..cli import commands
        from ..execution import launcher
        from ..execution import runtest
        from ..generation import collect
        from ..generation import generate
        from ..history import hooks as history_hooks
        from ..resource_pool import hooks as rp_hooks
        from . import hooks
        from . import pathspec
        from . import selection
        from . import user_execspace

        for subcommand in commands.plugins:
            name = subcommand.__name__.split(".")[-1].lower()
            self.register(subcommand, name=f"command.{name}")
        self.register(collect, "builtin.collect")
        self.register(hooks, "builtin.hooks")
        self.register(generate, "builtin.generate")
        self.register(launcher, "builtin.launcher")
        self.register(runtest, "builtin.runtest")
        self.register(rp_hooks, "builtin.resource_pool")
        self.register(history_hooks, "builtin.history")
        self.register(selection, "builtin.select")
        self.register(user_execspace, "builtin.user_execspace")
        self.register(api, "builtin.api")
        self.register(pathspec, "builtin.pathspec")

    def consider_plugin(self, name: str) -> None:
        assert isinstance(name, str), f"module name as text required, got {name!r}"
        if name.startswith("no:"):
            normalized = derive_plugin_name(name[3:])
            self.unregister(name=normalized)
            self.set_blocked(normalized)
        else:
            self.import_plugin(name)

    def consider_plugin_spec(self, spec: dict[str, str]) -> None:
        self.import_plugin_spec(spec)

    def ensure_loaded(self, name: str) -> None:
        if not self.has_plugin(name):
            self.import_plugin(name)

    def ensure_unloaded(self, name: str) -> None:
        if self.has_plugin(name):
            self.unregister(name)

    def import_plugin(self, name: str) -> None:
        spec = normalize_plugin_spec(name)
        self.import_plugin_spec(spec)

    def import_plugin_spec(self, spec: dict[str, str]) -> None:
        """Import and register a plugin.

        The normalized spec contains the module/package name and optionally a
        directory to prepend to ``sys.path`` before import.
        """
        name = spec["name"]
        if name.startswith("no:"):
            blocked = name[3:]
            self.unregister(name=blocked)
            self.set_blocked(blocked)
            return
        if self.is_blocked(name):
            return

        if self.get_plugin(name) is not None:
            existing = self.get_plugin(name)
            existing_file = getattr(existing, "__file__", None) if existing is not None else None
            if existing_file is not None and spec.get("path") is not None:
                expected = os.path.abspath(os.path.join(spec["path"], f"{name}.py"))
                expected_pkg = os.path.abspath(os.path.join(spec["path"], name, "__init__.py"))
                actual = os.path.abspath(existing_file)
                if actual in (expected, expected_pkg):
                    return
            if spec.get("path") is None:
                return
            raise PluginAlreadyImportedError(
                f"Plugin {name!r} already registered from a different import path"
            )

        path = spec.get("path")
        try:
            if path:
                mod = _import_from_path(name, path)
            else:
                __import__(name)
                mod = sys.modules[name]
        except PluginAlreadyImportedError:
            raise
        except Exception as e:
            msg = f"Error importing plugin {name!r}: {e.args[0] if e.args else e!r}"
            raise ImportError(msg).with_traceback(e.__traceback__) from e
        else:
            if mod in self._name2plugin.values():
                other = next(k for k, v in self._name2plugin.items() if v == mod)
                msg = f"Plugin {name} already registered under the name {other}"
                raise PluginAlreadyImportedError(msg)
            self.register(mod, name)


class PluginAlreadyImportedError(Exception): ...


def _import_from_path(name: str, path: str) -> types.ModuleType:
    """Import plugin ``name`` from the module or package in directory ``path``.

    ``path`` is not put on ``sys.path``: at its front, files beside the plugin would
    shadow modules canary imports later, and ``__import__`` would return whatever module
    of that name is already in ``sys.modules`` instead of the plugin.
    """
    package_init = os.path.join(path, name, "__init__.py")
    if os.path.isfile(package_init):
        location, search = package_init, [os.path.dirname(package_init)]
    elif os.path.isfile(module_file := os.path.join(path, f"{name}.py")):
        location, search = module_file, None
    else:
        raise ImportError(f"no {name}.py or {name}/__init__.py in {path}")

    if (existing := sys.modules.get(name)) is not None:
        existing_file = getattr(existing, "__file__", None)
        if existing_file and os.path.abspath(existing_file) == os.path.abspath(location):
            return existing
        raise PluginAlreadyImportedError(
            f"Plugin {name!r} ({location}) has the name of the already imported module "
            f"{existing_file or name!r}; rename the plugin"
        )

    spec = importlib.util.spec_from_file_location(name, location, submodule_search_locations=search)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {location}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def derive_plugin_name(name: str) -> str:
    path = pathlib.Path(name)
    if name.endswith(".py"):
        return path.stem
    if os.path.isdir(name):
        return path.name
    return name
