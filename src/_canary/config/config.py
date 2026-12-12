# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import importlib.util
import os
import sys
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from string import Template
from typing import IO
from typing import Any
from typing import Literal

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
from ..util.schema import SchemaError
from ..util.schema import check_schema
from ..workspace import locator
from . import schemas
from .schemas import migrate_run_section
from .schemas import moved_path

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
        "timeout": {
            "session": -1.0,
            "multiplier": 1.0,
            "fast": 120.0,
            "default": 300.0,
            "long": 900.0,
            "queue": 4.0 * 60.0 * 60.0,
        },
        "cache": {"dir": None},
        "console_style": {"name": "short", "live": True},
        "copy_all_resources": False,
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
        #: The parsed command line.  Empty when no command line was parsed (the API).
        self.options: argparse.Namespace = argparse.Namespace()
        #: The options of the running operation (``app.options.install``), by field name:
        #: what ``getoption`` answers first.
        self.operation: dict[str, Any] = {}
        #: The options canary was set up with (``app.bootstrap``), as plain data.
        self.bootstrap: dict[str, Any] = {}
        self.session_plugins: list[dict[str, str]] = []
        #: The file this configuration was saved to or loaded from: a session's or a batch's
        #: ``config.json``, which the jobs it runs load.
        self.file: str | None = None
        #: Environment variable -> the configuration path it sets and the function that
        #: converts its value (``add_section(env=...)``).
        self.section_env: dict[str, tuple[str, Callable[[str], Any] | None]] = {}
        self._loaded = False
        if loadini:
            self.load()

    def load(self) -> None:
        data: dict[str, Any] = default_config_values()
        for name in ("site", "global", "local"):
            try:
                scope = get_config_scope_data(name)
            except LocalScopeDoesNotExistError:
                continue
            data = merge_config(data, scope)
        if env_scope := get_env_scope():
            data = merge_config(data, env_scope)
        bootstrap = validate_config(
            {"plugins": data.get("plugins", [])}, source="the merged configuration"
        )
        # Relative path plugins are resolved against the workspace anchor (the
        # directory containing .canary) per the single rule for relative paths
        # in a workspace config.
        base = workspace_anchor()
        for plugin in bootstrap.get("plugins", []):
            self._consider_persisted_plugin(plugin, base=base, source="merged configuration")
        self.pluginmanager.hook.canary_addconfig(config=self)
        for path, value in self._section_env_values(self.section_env).items():
            data = merge_config(data, _nested(path, value))
        self.resource_manager.clear()
        self.data = validate_config(data, source="the merged configuration")
        self._loaded = True
        # Applied here, by the configuration loaded from the scopes; a process loading a
        # snapshot inherits the environment its parent applied.
        self.apply_environment_mods(self.data.get("environment") or {})
        Config._set_log_level(self)

    @staticmethod
    def factory() -> "Config":
        logging.setup_logging()
        config = Config(loadini=False)
        if f := os.getenv(CONFIG_ENV_FILENAME):
            config._apply_snapshot(read_snapshot_file(f))
            config.file = os.path.abspath(f)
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
        self.operation = dict(snapshot.get("operation") or {})
        if "bootstrap" in snapshot:
            self.bootstrap = dict(snapshot["bootstrap"])
        else:  # written by an earlier canary, which kept them with the options
            options = snapshot["options"]
            self.bootstrap = {k: options.get(k) for k in ("canary_dir", "config_mods")}
        self.data.clear()
        self.data.update(snapshot["data"])
        self.file = snapshot.get("file")
        self.resource_manager.clear()
        if resource_manager_snapshot := snapshot.get("resource_manager"):
            self.resource_manager.load_snapshot(resource_manager_snapshot)
        elif "nodes" in (pool := self.data.get("resource_pool") or {}):
            # A saved file holds the pool its process built (``save``), a batch's layer the
            # batch's share of it.  Rebuilding it would apply --oversubscribe and GPU
            # discovery a second time; the process runs on the pool as it was written.
            self.resource_manager.load_snapshot({"resource_pool": pool})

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

    def save(self, path: str | Path) -> None:
        """Write the snapshot to *path*, which becomes :attr:`file`.

        The pool built here is the file's ``resource_pool``, its modifiers applied, so a
        process that loads the file uses it as it is.
        """
        self.file = str(Path(path).absolute())
        snapshot = self.snapshot()
        del snapshot["file"]  # a process that loads the file knows its path
        pool = snapshot.pop("resource_manager")["resource_pool"]
        snapshot["data"] = {**snapshot["data"], "resource_pool": pool}
        json.safesave(self.file, snapshot, indent=2)

    def snapshot(self) -> dict[str, Any]:
        # First, so that building the pool has moved its modifiers out of the data.
        resource_manager = self.resource_manager.snapshot()
        snapshot: dict[str, Any] = {
            "invocation_dir": str(self.invocation_dir),
            "options": vars(self.options),
            "operation": self.operation,
            "bootstrap": self.bootstrap,
            "data": self.data,
            "resource_manager": resource_manager,
            "sys_path": self._snapshot_sys_path(),
            # For processes given the snapshot in memory (workers), to pass on to their jobs.
            "file": self.file,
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
        """The option *name*: the running operation's, else as the command line gave it,
        else the one canary was set up with, else *default*.

        For a plugin reading the options it registered (``canary_addoption``).  The
        operation's options come first: they are the command line's with the defaults
        of the fields it left unset.
        """
        if name in self.operation:
            return self.operation[name]
        if hasattr(self.options, name):
            return getattr(self.options, name)
        return self.bootstrap.get(name, default)

    def get(self, path: str, default: Any = None) -> Any:
        parts = process_config_path(moved_path(path))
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

    def pop(self, path: str, default: Any = None) -> Any:
        """Remove the key at *path* and return its value, or *default* if it is not set."""
        parts = process_config_path(moved_path(path))
        if parts[0] == "config":
            parts = parts[1:]
        parent: Any = self.data
        for key in parts[:-1]:
            if not isinstance(parent, dict) or key not in parent:
                return default
            parent = parent[key]
        if not isinstance(parent, dict) or parts[-1] not in parent:
            return default
        return parent.pop(parts[-1])

    def add_section(
        self,
        name: str,
        schema: dict[str, Any],
        env: Mapping[str, str | tuple[str, Callable[[str], Any]]] | None = None,
        *,
        normalize: Callable[[Any], Any] | None = None,
    ) -> None:
        """Add the configuration section *name*, whose value the JSON Schema *schema*
        validates.

        *normalize*, if given, takes a valid value (a copy) and returns the setting: it
        converts what the schema accepts in more than one form and fills in defaults.

        *env* maps environment variables to the configuration paths they set, above the
        configuration files and below ``-c`` and the command line.  A path may be given
        as ``(path, convert)``, where ``convert`` turns the variable's value into the
        setting's.  Of two variables that set the same path, the later in *env* wins.  A
        process that loads its configuration from a snapshot (a batch, a job) does not
        read them.
        """
        check_schema(schema)
        schemas.sections[name] = schemas.Section(schema, normalize)
        added: dict[str, tuple[str, Callable[[str], Any] | None]] = {}
        for var, target in (env or {}).items():
            added[var] = (target, None) if isinstance(target, str) else target
        self.section_env.update(added)
        if self._loaded:
            for path, value in self._section_env_values(added).items():
                if self.get(path) is None:
                    self.set(path, value)

    @staticmethod
    def _section_env_values(
        section_env: dict[str, tuple[str, Callable[[str], Any] | None]],
    ) -> dict[str, Any]:
        """The settings the variables of *section_env* that are set give, by path."""
        values: dict[str, Any] = {}
        for var, (path, convert) in section_env.items():
            if var in os.environ:
                raw = os.environ[var]
                values[path] = convert(raw) if convert is not None else raw
        return values

    def set(self, path: str, value: Any, *, replace: bool = False) -> None:
        parts = process_config_path(path)
        data = value
        for key in reversed(parts):
            data = {key: data}

        data = validate_config(data, source=f"the setting {path}")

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
            self.data = merge_config(self.data, data)

    def write_new(self, path: str, value: Any, scope: ConfigScopes) -> None:
        parts = process_config_path(path)
        data = value
        for key in reversed(parts):
            data = {key: data}
        data = validate_config(data, source=f"the setting {path}")
        file = get_scope_filename(scope)
        if fd := read_config_file(file):
            data = merge_config(fd, data)
        write_config_file(file, {TOP_LEVEL_CONFIG_KEY: data})

    def set_main_options(self, args: argparse.Namespace) -> None:
        """Apply the main options of a parsed command line; *args* becomes the options.

        The command-line form of :meth:`apply_main_options`, which also applies the
        command's ``--timeout``.
        """
        self.apply_main_options(
            config_file=args.config_file,
            config_mods=args.config_mods,
            debug=bool(args.debug),
            no_pager=bool(getattr(args, "no_pager", None)),
            verbosity=(args.v or 0) - (args.q or 0),
            color=args.color,
            session_plugins=getattr(args, "session_plugins", None),
        )
        if t := getattr(args, "timeout", None):
            self.set("timeout", {key: float(val) for key, val in t.items()})
        self.bootstrap.update(
            canary_dir=getattr(args, "canary_dir", None), config_mods=args.config_mods
        )
        self.options = args

    def apply_main_options(
        self,
        *,
        config_file: str | None = None,
        config_mods: dict[str, Any] | None = None,
        debug: bool = False,
        no_pager: bool = False,
        verbosity: int = 0,
        color: str | None = None,
        session_plugins: list[str] | None = None,
    ) -> None:
        """Apply the settings a canary invocation gives: ``-f``, ``-c``/``-e``, ``-d``,
        ``--no-pager``, ``-v``/``-q`` (*verbosity*, the count of ``-v`` less that of ``-q``),
        ``--color`` and ``-p`` (*session_plugins*)."""
        data: dict[str, Any] = {}

        if config_file:
            if fd := read_config_file(config_file):
                data = validate_config(fd, source=f"configuration file {config_file}")

        if color is not None:
            set_color_when(color)

        if debug:
            data["debug"] = True

        if no_pager:
            data["no_pager"] = True

        if config_mods:
            data = merge_config(data, validate_config(config_mods, source="-c settings"))
        if envmods := data.get("environment"):
            # -f's and -c/-e's, merged; the scopes' were applied when they loaded.
            self.apply_environment_mods(envmods)

        # -v/-q step from the configured level; debug means at least DEBUG.
        base = data.get("log_level") or self.get("log_level") or "INFO"
        index = log_levels.index(logging.get_levelno(base)) - verbosity
        if data.get("debug") or self.get("debug"):
            index = min(index, log_levels.index(logging.DEBUG))
        levelno = log_levels[max(0, min(len(log_levels) - 1, index))]
        data["log_level"] = logging.get_level_name(levelno)
        logging.set_level(levelno, only="stream")

        persistent_plugins = data.get("plugins") or []
        normalized = normalize_plugin_specs(session_plugins, base=self.invocation_dir)
        autoload_plugin = maybe_get_autoload_plugin_spec(base=self.invocation_dir)
        effective_plugins = list(normalized)
        if autoload_plugin is not None and autoload_plugin not in effective_plugins:
            effective_plugins.append(autoload_plugin)

        if effective_plugins:
            self.session_plugins = effective_plugins
            data["plugins"] = merge(list(persistent_plugins), effective_plugins)
        elif persistent_plugins:
            data["plugins"] = persistent_plugins

        self.data = merge_config(self.data, data)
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
                    if existing == path or existing.startswith(f"{path}:"):
                        continue  # already applied in this process
                    os.environ[pathname] = f"{path}:{existing}" if existing else path
            elif action == "append-path":
                for pathname, path in values.items():
                    existing = os.getenv(pathname, "")
                    if existing == path or existing.endswith(f":{path}"):
                        continue  # already applied in this process
                    os.environ[pathname] = f"{existing}:{path}" if existing else path

    def create_scope(self, name: str, file: str | None, data: dict[str, Any]) -> None:
        # Deprecated method still used by some applications
        data = validate_config(data, source=f"the {name} scope")
        self.data = merge_config(self.data, data)


def _nested(path: str, value: Any) -> dict[str, Any]:
    data: Any = value
    for key in reversed(process_config_path(path)):
        data = {key: data}
    return data


def read_snapshot_file(path: "str | os.PathLike[str]") -> dict[str, Any]:
    """Read a snapshot that :meth:`Config.save` wrote, or a layer over one.

    A layer, ``{"layer_of": FILE, "data": {...}}``, is the snapshot in *FILE* (relative to
    the layer's directory) with *data* merged over its data.  A layer that sets the
    resource pool replaces *FILE*'s, and the process loading it runs on the layer's pool.
    """
    with open(path) as fh:
        snapshot = json.load(fh)
    if base := snapshot.get("layer_of"):
        layer: dict[str, Any] = snapshot.get("data") or {}
        snapshot = read_snapshot_file(Path(path).parent / base)
        snapshot["data"] = merge_config(snapshot["data"], layer)
        if "resource_pool" in layer:
            snapshot.pop("resource_manager", None)
    return snapshot


def merge_config(dest: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """``merge`` *source* into *dest*, except that a resource pool replaces the one below it.

    ``merge`` joins lists, and two sources' nodes are not one pool: when *source* defines
    ``resource_pool:nodes``, the pool in *dest* is dropped.
    """
    upper = source.get("resource_pool")
    if isinstance(upper, dict) and "nodes" in upper:
        dest.pop("resource_pool", None)
    return merge(dest, source)


def get_config_scope_data(scope: ConfigScopes) -> dict[str, Any]:
    """Read the data from config scope ``data``

    By the time the data leaves, it is validated and does not contain a top-level ``canary`` field

    """
    data: dict[str, Any] = {}
    file = get_scope_filename(scope)
    if file is not None and (fd := read_config_file(file)):
        fd = migrate_run_section(fd)
        # Validate each scope on its own so errors name the file they came from.
        validate_config(fd, source=f"{scope} configuration file {file}")
        data.update(fd)
    return data


class ConfigError(ValueError):
    """A configuration file, environment variable or option is invalid.

    The message names the offending source so users can fix it without a
    traceback.
    """


def validate_config(data: Any, *, source: str) -> dict[str, Any]:
    """Validate *data* against the config schema, raising :class:`ConfigError` naming *source*."""
    try:
        return schemas.validate_config(data)
    except SchemaError as e:
        raise ConfigError(f"Invalid configuration in {source}: {e}") from None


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
    try:
        return schemas.environment_settings(variables)
    except SchemaError as e:
        raise ConfigError(f"Invalid canary environment variable {e}") from None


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
            result.append(load_config_value(path))
            return result
    return result


def parse_config_assignment(text: str) -> tuple[list[str], Any]:
    """Split a ``PATH:VALUE`` setting, as ``-c`` and ``canary config set`` take it.

    The path is one or two keys (``debug:true``, ``timeout:fast:10``), and the value is the
    rest, read by :func:`load_config_value`; a list or mapping value may follow the first
    key (``timeout:{fast: 10}``).

    Raises:
        ValueError: If *text* has no value or an empty key.
    """
    keys: list[str] = []
    rest = text
    while len(keys) < 2 and not rest.startswith(("{", "[")):
        key, sep, tail = rest.partition(":")
        if not sep:
            break
        keys.append(key)
        rest = tail
    if not keys or not all(keys):
        raise ValueError(f"Invalid setting {text!r}; expected PATH:VALUE, e.g. debug:true")
    return keys, load_config_value(rest)


def load_config_value(text: str) -> Any:
    """Deserialize a value given on the command line (``config set``, ``-c``).

    JSON first; then a YAML flow-style list or mapping, such as ``[a, b]``, as a
    configuration file would write it; else the text itself.  Bare words stay strings
    (YAML would read ``no`` as false).
    """
    value = json.try_loads(text)
    if value is text and text.lstrip().startswith(("[", "{")):
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError:
            return text
    return value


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
