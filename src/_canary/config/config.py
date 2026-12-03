# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import importlib.util
import os
import sys
from pathlib import Path
from string import Template
from typing import IO
from typing import Any
from typing import Literal

from schema import Optional
from schema import Or
from schema import Schema
from schema import SchemaError

from ..plugins.pluginmanager import CanaryPluginManager
from ..plugins.specs import normalize_plugin_for_storage_spec
from ..plugins.specs import normalize_plugin_specs
from ..plugins.specs import parse_env_plugins
from ..plugins.specs import plugin_display_name
from ..resource_pool.manager import ResourceManager
from ..util import json_helper as json
from ..util import logging
from ..util import yaml_helper as yaml
from ..util.collections import merge
from ..util.compression import deserialize
from ..util.compression import serialize
from ..util.rich import set_color_when
from ..workspace import locator
from .schemas import config_schema
from .schemas import environment_variable_schema
from .schemas import plugin_schema

invocation_dir = os.getcwd()


log_levels: tuple[int, ...] = (
    logging.TRACE,
    logging.DEBUG,
    logging.INFO,
    logging.WARNING,
    logging.ERROR,
    logging.CRITICAL,
)

TOP_LEVEL_CONFIG_KEY = "canary"

#: The workspace (``local`` scope) configuration file in ``.canary``.
LOCAL_CONFIG_FILENAME = "config.json"
#: Its name before 26.12.3; converted to :data:`LOCAL_CONFIG_FILENAME` when found.
LEGACY_LOCAL_CONFIG_FILENAME = "config.yaml"
CONFIG_ENV_FILENAME = "CANARYCFGFILE"
CONFIG_ENV_CFG64 = "CANARYCFG64"
ConfigScopes = Literal["site", "global", "local"]

logger = logging.get_logger(__name__)

AUTOLOAD_PLUGIN_NAME = "canaryhooks"
AUTOLOAD_PLUGIN_FILENAME = f"{AUTOLOAD_PLUGIN_NAME}.py"


def default_config_values() -> dict[str, Any]:
    uname = os.uname()
    defaults = {
        "debug": False,
        "log_level": "INFO",
        "no_pager": False,
        "plugins": [],
        "environment": {"prepend-path": {}, "append-path": {}, "set": {}, "unset": []},
        "workspace": {
            "view": {"name": "TestResults", "mode": "symlink", "when": "always", "only": "all"}
        },
        "run": {
            "default_tag": ":all:",
            "timeout": {
                "session": -1.0,
                "multiplier": 1.0,
                "fast": 120.0,
                "default": 300.0,
                "long": 900.0,
                "queue": 4.0 * 60.0 * 60.0,
            },
            "cache": {"dir": None},
        },
        "scratch": {},
        "paths": {"remap": []},
        "system": {
            "sysname": uname.sysname,
            "nodename": uname.nodename,
            "release": uname.release,
            "version": uname.version,
            "machine": uname.machine,
        },
    }
    return defaults


class Config:
    def __init__(self, loadini: bool = True) -> None:
        self.invocation_dir = invocation_dir
        self.pluginmanager: CanaryPluginManager = CanaryPluginManager.factory()
        self.pluginmanager.hook.canary_addhooks(pluginmanager=self.pluginmanager)
        self.resource_manager: ResourceManager = ResourceManager(self)
        self.data: dict[str, Any] = {}
        self.options: argparse.Namespace = argparse.Namespace()
        self.session_plugins: list[dict[str, str]] = []
        if loadini:
            self.load()

    def load(self) -> None:
        data: dict[str, Any] = default_config_values()
        for name in ("site", "global", "local"):
            try:
                scope = get_config_scope_data(name)
            except LocalScopeDoesNotExistError:
                continue
            data = merge(data, scope)  # type: ignore
        if env_scope := get_env_scope():
            data = merge(data, env_scope)  # type: ignore
        bootstrap = Schema(
            {Optional("plugins"): [Or(str, plugin_schema)]}, ignore_extra_keys=True
        ).validate(data)
        # Relative path plugins are resolved against the workspace anchor (the
        # directory containing .canary) per the single rule for relative paths
        # in a workspace config.
        base = workspace_anchor()
        for plugin in bootstrap.get("plugins", []):
            self._consider_persisted_plugin(plugin, base=base, source="merged configuration")
        self.pluginmanager.hook.canary_addconfig(config=self)
        self.resource_manager.clear()
        self.data = validate_config(data, source="the merged configuration")
        Config._set_log_level(self)

    @staticmethod
    def factory() -> "Config":
        logging.setup_logging()
        config = Config(loadini=False)
        if f := os.getenv(CONFIG_ENV_FILENAME):
            with open(f, "r") as fh:
                snapshot = json.load(fh)
            config._apply_snapshot(snapshot)
            config._load_plugins_from_data()
        elif envcfg := os.getenv(CONFIG_ENV_CFG64):
            snapshot = deserialize(envcfg)
            config._apply_snapshot(snapshot)
            config._load_plugins_from_data()
        else:
            config.load()
        Config._set_log_level(config)
        return config

    @staticmethod
    def from_snapshot(snapshot: dict[str, Any]) -> "Config":
        logging.setup_logging()
        config = Config(loadini=False)
        config._apply_snapshot(snapshot)
        config._load_plugins_from_data()
        Config._set_log_level(config)
        return config

    def _apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        self.invocation_dir = snapshot["invocation_dir"]
        self._restore_sys_path(snapshot.get("sys_path", []))
        self.options = argparse.Namespace(**snapshot["options"])
        self.data.clear()
        self.data.update(snapshot["data"])
        self.resource_manager.clear()
        if resource_manager_snapshot := snapshot.get("resource_manager"):
            self.resource_manager.load_snapshot(resource_manager_snapshot)

    @staticmethod
    def _restore_sys_path(entries: list[str]) -> None:
        """Prepend snapshot ``sys.path`` entries missing from the child.

        A snapshot must be self-contained: a consumer (an HPC batch child, a
        flux job, a worker process) may run from a different working directory
        and without the parent's ``PYTHONPATH``, so plugins listed in the
        snapshot could otherwise be unimportable.  Prepending the parent's
        (absolute) path entries makes them importable without relying on the
        child's environment or on reading a workspace config file.
        """
        for entry in reversed(entries):
            if entry and entry not in sys.path:
                sys.path.insert(0, entry)

    def _load_plugins_from_data(self) -> None:
        # Load plugins listed in current self.data, then let them add config
        # sections.  These come from a config snapshot (an HPC batch child, flux
        # job, or worker); relative plugin paths follow the same rule as the
        # workspace config.yaml — resolved against the workspace anchor (the
        # directory containing .canary).  A batch child runs from within the
        # workspace tree (.canary/sessions/.../batches/<B>), so walking up finds
        # the same anchor the plugin was stored against, regardless of the
        # absolute mount point (e.g. /gpfs on the host vs /projects in a
        # container).
        base = workspace_anchor()
        for plugin in self.data.get("plugins", []):
            self._consider_persisted_plugin(plugin, base=base, source="config snapshot")
        self.pluginmanager.hook.canary_addconfig(config=self)

    def _consider_persisted_plugin(
        self, plugin: str | dict[str, str], *, base: str | Path | None, source: str
    ) -> None:
        """Load a plugin recorded in persisted config, best-effort.

        Relative path plugins are resolved against *base* (see
        :func:`resolve_plugin`).  A load failure is downgraded to a warning
        rather than crashing every command in the workspace: a stale or
        unresolvable persisted plugin must not brick the CLI.  Plugins requested
        on the CURRENT command line still surface hard errors because they flow
        through ``consider_plugin`` directly.
        """
        resolved = resolve_plugin(plugin, base=base)
        try:
            if isinstance(resolved, dict):
                self.pluginmanager.consider_plugin_spec(resolved)
            else:
                self.pluginmanager.consider_plugin(resolved)
        except Exception as e:
            display = plugin_display_name(resolved) if isinstance(resolved, dict) else plugin
            logger.warning(
                f"failed to load plugin {display!r} recorded in {source}: {e}; "
                "continuing without it (pass -p explicitly to force an error)"
            )

    @staticmethod
    def _set_log_level(config: "Config") -> None:
        levelno = logging.get_levelno(config.get("log_level"))
        if config.get("debug"):
            levelno = min(levelno, logging.DEBUG)
        logging.set_level(levelno, only="stream")

    def dump(self, file: IO[Any]) -> None:
        file.write(json.dumps(self.snapshot(), indent=2))

    def snapshot(self) -> dict[str, Any]:
        snapshot: dict[str, Any] = {
            "invocation_dir": str(self.invocation_dir),
            "options": vars(self.options),
            "data": self.data,
            "resource_manager": self.resource_manager.snapshot(),
            "sys_path": self._snapshot_sys_path(),
        }
        return snapshot

    def _snapshot_sys_path(self) -> list[str]:
        """Capture ``sys.path`` as absolute entries for a self-contained snapshot.

        Relative entries are resolved against the invocation directory so a
        consumer running from a different working directory resolves them the
        same way the parent did.
        """
        invocation_dir = str(self.invocation_dir)
        resolved: list[str] = []
        for entry in sys.path:
            if not entry:
                continue
            if os.path.isabs(entry):
                resolved.append(entry)
            else:
                resolved.append(os.path.abspath(os.path.join(invocation_dir, entry)))
        return resolved

    def serialize(self) -> str:
        return serialize(self.snapshot())

    def getoption(self, name: str, default: Any = None) -> Any:
        return getattr(self.options, name, default)

    def get(self, path: str, default: Any = None) -> Any:
        parts = process_config_path(path)
        if parts[0] == "config":
            # Legacy support for top level config key
            parts = parts[1:]
        if parts[0] not in self.data:
            return default
        value = self.data.get(parts[0], {})
        for key in parts[1:]:
            # cannot use value.get(key, default) in case there is another part
            # and default is not a dict
            if key not in value:
                return default
            value = value[key]
        return value

    def add_section(self, name: str, schema: Schema) -> None:
        config_schema._schema.update({Optional(name): schema})

    def set(self, path: str, value: Any, *, replace: bool = False) -> None:
        parts = process_config_path(path)
        data = value
        for key in reversed(parts):
            data = {key: data}

        data = config_schema.validate(data)

        if parts[0] == "environment":
            self.apply_environment_mods(data["environment"])

        if replace:
            validated_value = data
            for key in parts:
                validated_value = validated_value[key]

            target = self.data
            for key in parts[:-1]:
                child = target.get(key)
                if not isinstance(child, dict):
                    child = {}
                    target[key] = child
                target = child

            target[parts[-1]] = validated_value
        else:
            self.data = merge(self.data, data)

    def write_new(self, path: str, value: Any, scope: ConfigScopes) -> None:
        parts = process_config_path(path)
        data = value
        for key in reversed(parts):
            data = {key: data}
        data = config_schema.validate(data)
        file = get_scope_filename(scope)
        if fd := read_config_file(file):
            data = merge(fd, data)
        write_config_file(file, {TOP_LEVEL_CONFIG_KEY: data})

    def set_main_options(self, args: argparse.Namespace) -> None:
        """Set main configuration options based on command-line arguments.

        Updates the configuration attributes based on the provided argparse Namespace containing
        command-line arguments.

        Args:
            args: An argparse.Namespace object containing command-line arguments.
        """
        data: dict[str, Any] = {}

        if args.config_file:
            if fd := read_config_file(args.config_file):
                data = validate_config(fd, source=f"configuration file {args.config_file}")

        if args.color is not None:
            set_color_when(args.color)

        if args.debug:
            data["debug"] = True

        if getattr(args, "no_pager", None):
            data["no_pager"] = True

        if args.config_mods:
            validated_mods = config_schema.validate(args.config_mods)
            data.update(validated_mods)
            if envmods := validated_mods.get("environment"):
                self.apply_environment_mods(envmods)

        # -v/-q step from the configured level; debug means at least DEBUG.
        base = data.get("log_level") or self.get("log_level") or "INFO"
        index = log_levels.index(logging.get_levelno(base)) + (args.q or 0) - (args.v or 0)
        if data.get("debug") or self.get("debug"):
            index = min(index, log_levels.index(logging.DEBUG))
        levelno = log_levels[max(0, min(len(log_levels) - 1, index))]
        data["log_level"] = logging.get_level_name(levelno)
        logging.set_level(levelno, only="stream")

        persistent_plugins = data.get("plugins") or []
        session_plugins = normalize_plugin_specs(
            getattr(args, "session_plugins", None), base=self.invocation_dir
        )
        autoload_plugin = maybe_get_autoload_plugin_spec(base=self.invocation_dir)
        effective_plugins = list(session_plugins)
        if autoload_plugin is not None and autoload_plugin not in effective_plugins:
            effective_plugins.append(autoload_plugin)

        if effective_plugins:
            self.session_plugins = effective_plugins
            data["plugins"] = merge(list(persistent_plugins), effective_plugins)
        elif persistent_plugins:
            data["plugins"] = persistent_plugins

        # Put timeouts passed on the command line into the regular configuration
        if t := getattr(args, "timeout", None):
            runcfg: dict[str, Any] = data.setdefault("run", {})
            timeouts: dict[str, float] = runcfg.setdefault("timeout", {})
            for key, val in t.items():
                timeouts[key] = float(val)

        self.data = merge(self.data, data)  # type: ignore
        self.options = args
        self.resource_manager.clear()

    def apply_environment_mods(self, envmods: dict[str, Any]) -> None:
        """Apply modifications to the environment

        Warning:
          This modifies os.environ for the entire process
        """
        for action, values in envmods.items():
            if action == "set":
                os.environ.update(values)
            elif action == "unset":
                for value in values:
                    os.environ.pop(value, None)
            elif action == "prepend-path":
                for pathname, path in values.items():
                    existing = os.getenv(pathname, "")
                    os.environ[pathname] = f"{path}:{existing}" if existing else path
            elif action == "append-path":
                for pathname, path in values.items():
                    existing = os.getenv(pathname, "")
                    os.environ[pathname] = f"{existing}:{path}" if existing else path

    def create_scope(self, name: str, file: str | None, data: dict[str, Any]) -> None:
        # Deprecated method still used by some applications
        data = config_schema.validate(data)
        self.data = merge(self.data, data)


def get_config_scope_data(scope: ConfigScopes) -> dict[str, Any]:
    """Read the data from config scope ``data``

    By the time the data leaves, it is validated and does not contain a top-level ``canary`` field

    """
    data: dict[str, Any] = {}
    file = get_scope_filename(scope)
    if file is not None and (fd := read_config_file(file)):
        # Validate each scope on its own so errors name the file they came from.
        validate_config(fd, source=f"{scope} configuration file {file}")
        data.update(fd)
    return data


class ConfigError(ValueError):
    """A configuration file, environment variable or option is invalid.

    The message names the offending source so users can fix it without a
    traceback.
    """


def _schema_message(e: SchemaError) -> str:
    """Return the most specific, de-duplicated message from a :class:`SchemaError`."""
    msgs = [m for m in (e.errors or []) if m] or [m for m in (e.autos or []) if m]
    if not msgs:
        return str(e)
    seen: list[str] = []
    for m in msgs:
        m = str(m).strip().rstrip(":").strip()
        if m and m not in seen:
            seen.append(m)
    return seen[0] if len(seen) == 1 else ": ".join(seen[-3:])


def validate_config(data: Any, *, source: str) -> dict[str, Any]:
    """Validate *data* against the config schema, raising :class:`ConfigError` naming *source*."""
    try:
        return config_schema.validate(data)
    except SchemaError as e:
        raise ConfigError(f"Invalid configuration in {source}: {_schema_message(e)}") from None


def read_config_file(file: str | Path) -> dict[str, Any] | None:
    """Load configuration settings from ``file``.

    Returns ``None`` if the file does not exist or is empty.

    Raises:
        ConfigError: If the file is not valid YAML or its top level is not a mapping.
    """
    file = Path(file)
    if not file.exists():
        return None
    fd: Any
    try:
        text = file.read_text()
        fd = json.loads(text) if file.suffix == ".json" else yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"Invalid YAML in configuration file {file}: {e}") from None
    except ValueError as e:  # json.JSONDecodeError
        raise ConfigError(f"Invalid JSON in configuration file {file}: {e}") from None
    except OSError as e:
        raise ConfigError(f"Cannot read configuration file {file}: {e}") from None
    if fd is None:
        return None
    if not isinstance(fd, dict):
        raise ConfigError(
            f"Invalid configuration file {file}: expected a mapping at the top level, "
            f"got {type(fd).__name__}"
        )
    if TOP_LEVEL_CONFIG_KEY in fd:
        fd = fd[TOP_LEVEL_CONFIG_KEY]
        if fd is None:
            return None
        if not isinstance(fd, dict):
            raise ConfigError(
                f"Invalid configuration file {file}: '{TOP_LEVEL_CONFIG_KEY}' must be a "
                f"mapping, got {type(fd).__name__}"
            )
    return fd


def write_config_file(file: Path, data: dict[str, Any]) -> None:
    """Write configuration *data* to *file*: JSON for a ``.json`` file, else YAML."""
    tmp = file.with_name(f".{file.name}.{os.getpid()}.tmp")
    with open(tmp, "w") as fh:
        if file.suffix == ".json":
            json.dump(data, fh, indent=2)
            fh.write("\n")
        else:
            yaml.dump(data, fh, default_flow_style=False)
    os.replace(tmp, file)


def local_config_file(workspace_dir: Path) -> Path:
    """The workspace's ``config.json``, converted from a ``config.yaml`` on first encounter.

    The workspace configuration is canary's own file and JSON reads without PyYAML, which
    every process in a workspace (each test included) would otherwise import.  Workspaces
    written before 26.12.3 have a ``config.yaml``; it is converted once and removed.
    """
    file = workspace_dir / LOCAL_CONFIG_FILENAME
    legacy = workspace_dir / LEGACY_LOCAL_CONFIG_FILENAME
    if not file.exists() and legacy.exists():
        _convert_legacy_local_config(legacy, file)
    return file


def _convert_legacy_local_config(legacy: Path, file: Path) -> None:
    try:
        text = legacy.read_text()
    except FileNotFoundError:
        return  # another process converted it meanwhile
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"Cannot convert {legacy} to {file.name}: invalid YAML: {e}") from None
    if data is None:
        data = {TOP_LEVEL_CONFIG_KEY: {}}
    if not isinstance(data, dict):
        raise ConfigError(
            f"Cannot convert {legacy} to {file.name}: expected a mapping at the top level, "
            f"got {type(data).__name__}"
        )
    write_config_file(file, data)
    legacy.unlink(missing_ok=True)
    logger.info(f"Converted the workspace configuration {legacy} to {file}")


def get_scope_filename(scope: str) -> Path:
    if scope == "site":
        if var := os.getenv("CANARY_SITE_CONFIG"):
            return Path(var)
        return Path(sys.prefix) / "etc/canary/config.yaml"
    elif scope == "global":
        if var := os.getenv("CANARY_GLOBAL_CONFIG"):
            return Path(var)
        elif var := os.getenv("XDG_CONFIG_HOME"):
            file = Path(var) / "canary/config.yaml"
            if file.exists():
                return file
        return Path("~/.config/canary.yaml").expanduser()
    elif scope == "local":
        if path := locator.find_workspace():
            return local_config_file(path)
        raise LocalScopeDoesNotExistError(
            f"not a Canary workspace (or any of its parent directories): {Path.cwd()}"
        )
    raise ValueError(f"Could not determine filename for scope {scope!r}")


def is_plugin_path(name: str) -> bool:
    """Return True if *name* denotes a filesystem path rather than a dotted module.

    A plugin spec is treated as a path when it looks like a ``.py`` file or when
    it contains a path separator (``os.sep`` or ``/``).  Bare dotted module names
    (e.g. ``mypkg.hooks``) are never treated as paths.  A leading ``no:`` prefix
    (used to *block* a plugin) is stripped before the test.
    """
    if name.startswith("no:"):
        name = name[3:]
    if name.endswith(".py"):
        return True
    return os.sep in name or "/" in name


def normalize_plugin_for_storage(name: str, *, anchor: str | Path) -> str | dict[str, str]:
    """Normalize a plugin spec for persistence in a workspace ``config.yaml``.

    Path-like plugins are stored RELATIVE to the workspace *anchor* (the
    directory containing ``.canary``) when they live inside that tree, so the
    same workspace resolves them regardless of the absolute mount point through
    which it is accessed (e.g. ``/gpfs`` on the host vs ``/projects`` in a
    container).  Paths outside the anchor tree are stored as absolute paths.
    Dotted module names and ``no:`` block directives are stored verbatim.
    """
    if name.startswith("no:"):
        return name
    return normalize_plugin_for_storage_spec(name, anchor=anchor)


def resolve_plugin(name: str | dict[str, str], *, base: str | Path | None) -> str | dict[str, str]:
    """Resolve a persisted plugin spec to something loadable in this process.

    A relative *path* plugin is resolved against *base*, which is always the
    workspace anchor (the directory containing ``.canary``) — the single rule
    for relative paths in a workspace config, whether they come from
    ``.canary/config.yaml`` or from a config snapshot consumed by an HPC batch
    child, flux job, or worker.  Because such children run from within the
    workspace tree, the anchor they discover is the same one the plugin was
    stored against, so the path resolves identically regardless of the absolute
    mount point (e.g. ``/gpfs`` on the host vs ``/projects`` in a container).

    Absolute paths, dotted module names, and ``no:`` block directives are
    returned unchanged.  Returns *name* unchanged when *base* is ``None``.
    """
    if isinstance(name, dict):
        spec = dict(name)
        path = spec.get("path")
        if path and base is not None and not os.path.isabs(path):
            spec["path"] = os.path.abspath(os.path.join(str(base), path))
        return spec
    if base is None or not is_plugin_path(name):
        return name
    prefix = ""
    raw = name
    if raw.startswith("no:"):
        prefix, raw = "no:", raw[3:]
    if os.path.isabs(raw):
        return name
    return f"{prefix}{os.path.abspath(os.path.join(str(base), raw))}"


def workspace_anchor() -> Path | None:
    """Return the workspace anchor (directory containing ``.canary``) or None."""
    return locator.find_anchor()


def get_env_scope() -> dict[str, Any]:
    variables = {key: var for key, var in os.environ.items() if key.startswith("CANARY_")}
    if variables:
        try:
            variables = environment_variable_schema.validate(variables)
        except SchemaError as e:
            names = ", ".join(f"{k}={v!r}" for k, v in sorted(variables.items()) if k in str(e))
            where = f" ({names})" if names else ""
            raise ConfigError(
                f"Invalid canary environment variable{where}: {_schema_message(e)}"
            ) from None
    return variables


def get_bootstrap_plugin_specs(*, argv_plugins: list[str] | None = None) -> list[dict[str, str]]:
    env_plugins = parse_env_plugins(os.getenv("CANARY_PLUGINS"))
    specs = normalize_plugin_specs(env_plugins + list(argv_plugins or []), base=os.getcwd())
    autoload = maybe_get_autoload_plugin_spec(base=os.getcwd())
    if autoload is not None and autoload not in specs:
        specs.append(autoload)
    return specs


def maybe_get_autoload_plugin_spec(*, base: str | Path) -> dict[str, str] | None:
    local = Path(base) / AUTOLOAD_PLUGIN_FILENAME
    if local.is_file():
        return normalize_plugin_specs([AUTOLOAD_PLUGIN_FILENAME], base=base)[0]

    if importlib.util.find_spec(AUTOLOAD_PLUGIN_NAME) is not None:
        return {"name": AUTOLOAD_PLUGIN_NAME}

    return None


def process_config_path(path: str) -> list[str]:
    result: list[str] = []
    if path.startswith(":"):
        raise ValueError(f"Illegal leading ':' in path {path}")
    while path:
        front, _, path = path.partition(":")
        result.append(front)
        if path.startswith(("{", "[")):
            result.append(json.try_loads(path))
            return result
    return result


def isnullpath(path: str) -> bool:
    return path in ("null", os.devnull)


def boolean(arg: Any) -> bool:
    if isinstance(arg, str):
        return arg.lower() in ("on", "1", "true", "yes")
    return bool(arg)


def expandvars(arg: Any, mapping: dict) -> Any:
    if isinstance(arg, list):
        for i, item in enumerate(arg):
            arg[i] = expandvars(item, mapping)
        return arg
    elif isinstance(arg, dict):
        for key, value in arg.items():
            arg[key] = expandvars(value, mapping)
        return arg
    elif isinstance(arg, str):
        t = Template(arg)
        return t.safe_substitute(mapping)
    return arg


class LocalScopeDoesNotExistError(Exception):
    pass
