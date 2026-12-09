# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import typing
from contextlib import contextmanager

from .config import CONFIG_ENV_CFG64
from .config import CONFIG_ENV_FILENAME
from .config import Config
from .config import ConfigError
from .config import get_scope_filename
from .config import read_snapshot_file

__all__ = ["Config", "ConfigError", "CONFIG_ENV_CFG64", "CONFIG_ENV_FILENAME", "get_scope_filename"]


_config: Config | None = None

if typing.TYPE_CHECKING:
    _config = typing.cast(Config, _config)
    pluginmanager = _config.pluginmanager
    resource_manager = _config.resource_manager
    getoption = _config.getoption
    add_section = _config.add_section
    get = _config.get
    set = _config.set
    pop = _config.pop
    data = _config.data
    bootstrap = _config.bootstrap
    file = _config.file
    save = _config.save
    snapshot = _config.snapshot
    write_new = _config.write_new


def ensure_loaded() -> None:
    global _config
    if _config is None:
        _config = Config.factory()


def set_bootstrap(options: dict[str, typing.Any]) -> None:
    """Keep *options*, those canary was set up with, for the code that reads them."""
    ensure_loaded()
    assert _config is not None
    _config.bootstrap = options


def set_options(options: typing.Any) -> None:
    """Make *options*, the parsed command line, what ``getoption`` answers."""
    ensure_loaded()
    assert _config is not None
    _config.options = options


def set_operation(options: typing.Mapping[str, typing.Any]) -> None:
    """Make *options*, the running operation's by field name, what ``getoption`` answers
    first."""
    ensure_loaded()
    assert _config is not None
    _config.operation = dict(options)


def load_snapshot(snapshot: dict[str, typing.Any]) -> None:
    global _config
    _config = None
    _config = Config.from_snapshot(snapshot)


def load_snapshot_file(path: str | os.PathLike[str]) -> None:
    """Load the configuration from the file :meth:`Config.save` wrote (or a layer over one),
    which becomes :attr:`Config.file`, so the processes this one starts load it too."""
    load_snapshot(read_snapshot_file(path))
    assert _config is not None
    _config.file = os.path.abspath(path)


def get_timeout(name: str, default: float | None = None) -> float | None:
    """The ``timeout:<name>`` setting, which ``--timeout name=T`` sets for a run."""
    ensure_loaded()
    assert _config is not None
    value = _config.get(f"timeout:{name}")
    return default if value is None else float(value)


#: The former name of :func:`get_timeout`.
get_timeout_option = get_timeout


def timeout_multiplier() -> float:
    return get_timeout("multiplier") or 1.0


def __getattr__(name: str) -> typing.Any:
    global _config
    if _config is None:
        _config = Config.factory()
    return getattr(_config, name)


def is_loaded() -> bool:
    """True if the configuration singleton has been successfully created."""
    return _config is not None


def safe_get(path: str, default: typing.Any = None) -> typing.Any:
    """``get(path)`` that never (re)loads configuration and never raises.

    For use in error handlers: if loading the configuration is what failed,
    calling :func:`get` would try to load it again and raise inside the handler.
    """
    if _config is None:
        return default
    try:
        return _config.get(path, default)
    except Exception:
        return default


@contextmanager
def override() -> typing.Generator[Config, None, None]:
    global _config
    save_config = _config
    try:
        _config = Config()
        yield _config
    finally:
        _config = save_config
