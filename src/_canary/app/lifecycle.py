# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Set up canary for an interface, and tear it down.

An interface (the command line, the API server, the TUI, a Python caller) starts
canary with :func:`bootstrap` and ends it with :func:`shutdown`::

    from canary import app

    ctx = app.bootstrap(app.BootstrapOptions(cwd="project", config_mods={"debug": True}))
    try:
        app.start(ctx)
        ...  # app operations
    finally:
        app.shutdown(ctx)

:func:`bootstrap` is :func:`load` followed by :func:`configure`.  The command line calls
the two separately: it can parse its main options (``-f``, ``-c``, ``-v``, ...) only
after :func:`load` has loaded the plugins that add subcommands and options.  A process
that runs work its parent wrote out (an HPC batch, a Flux job) starts with :func:`resume`,
from the configuration file the parent wrote, instead.
"""

import dataclasses
import os
from collections.abc import Iterable
from typing import Any

from .. import config
from ..config import config as config_mod


@dataclasses.dataclass
class BootstrapOptions:
    """How to set canary up: the main options of the command line, without argparse."""

    #: Directory to change to first (``-C``).
    cwd: str | None = None
    #: The workspace directory, instead of searching for one (``--canary-dir``,
    #: ``CANARY_DIR``).
    canary_dir: str | None = None
    #: Plugins to load, ``no:NAME`` blocking one (``-p``), besides ``CANARY_PLUGINS`` and
    #: the invocation directory's ``canaryhooks.py``.
    plugins: list[str] = dataclasses.field(default_factory=list)
    #: Configuration file to read over the configuration scopes (``-f``).
    config_file: str | None = None
    #: Settings over the file's (``-c``, and ``-e`` as ``environment:set``).
    config_mods: dict[str, Any] = dataclasses.field(default_factory=dict)
    #: Steps of the log level below the configured one, or above it if negative
    #: (``-v`` less ``-q``).
    verbosity: int = 0
    debug: bool = False
    #: ``auto``, ``always`` or ``never`` (``--color``).
    color: str | None = None
    no_pager: bool = False


@dataclasses.dataclass
class Context:
    """The handle an interface holds between :func:`bootstrap` and :func:`shutdown`."""

    options: BootstrapOptions
    #: Whether :func:`start` ran ``canary_configure``, so :func:`shutdown` runs
    #: ``canary_finish`` (in the top-level process only).
    started: bool = False


def _canary_level() -> int:
    """This process's nesting level: 0 for the canary a user ran, more for the batches,
    Flux jobs and job processes it started.  Read as :class:`Workspace` reads it."""
    return int(os.getenv("CANARY_LEVEL_OVERRIDE") or os.getenv("CANARY_LEVEL") or 0)


def bootstrap(options: BootstrapOptions) -> Context:
    """Set canary up as *options* say; :func:`start` it next."""
    ctx = load(options)
    configure(ctx)
    return ctx


def load(options: BootstrapOptions) -> Context:
    """Change to ``options.cwd``, set the workspace directory and load the plugins.

    The configuration is loaded too, from its scopes or from the snapshot a parent
    process passed.
    """
    if options.cwd:
        if not os.path.exists(options.cwd):
            raise ValueError(f"cannot change to {options.cwd!r}: No such file or directory")
        os.chdir(options.cwd)

    if canary_dir := options.canary_dir or os.environ.get("CANARY_DIR"):
        from ..workspace.workspace import set_workspace_dir

        set_workspace_dir(canary_dir)

    for spec in config_mod.get_bootstrap_plugin_specs(argv_plugins=options.plugins):
        config.pluginmanager.consider_plugin_spec(spec)
    config.set_bootstrap(dataclasses.asdict(options))
    return Context(options=options)


def resume(file: str | os.PathLike[str]) -> Context:
    """Set canary up as the configuration *file* (a ``config.json`` a session, a batch or
    a job was given) records it, and nothing else; :func:`start` it next.

    The file's configuration, plugins, options and resource pool are used as written: the
    configuration scopes, ``CANARY_PLUGINS``, ``canaryhooks.py`` and main options that
    :func:`bootstrap` applies are not.
    """
    config.load_snapshot_file(file)
    return Context(options=BootstrapOptions())


def configure(
    ctx: Context,
    options: BootstrapOptions | None = None,
    *,
    settings: Iterable[tuple[str, Any]] = (),
) -> None:
    """Apply the configuration options of *options* (by default those *ctx* was loaded
    with), then *settings*, ``(path, value)`` pairs that options of the operation set."""
    if options is not None:
        ctx.options = options
    opts = ctx.options
    config.set_bootstrap(dataclasses.asdict(opts))
    config.apply_main_options(
        config_file=opts.config_file,
        config_mods=opts.config_mods,
        debug=opts.debug,
        no_pager=opts.no_pager,
        verbosity=opts.verbosity,
        color=opts.color,
        session_plugins=opts.plugins,
    )
    for path, value in settings:
        config.set(path, value)
    # Built, when first used, from the settings above.
    config.resource_manager.clear()


def start(ctx: Context, plugin_options: Any = None) -> None:
    """Run the plugins' ``canary_configure``.

    *plugin_options*, an object with an attribute per option (the parsed command line),
    is what ``config.getoption`` answers plugins reading the options they registered.
    """
    if plugin_options is not None:
        config.set_options(plugin_options)
    config.pluginmanager.hook.canary_configure(config=config)
    ctx.started = True


def shutdown(ctx: Context) -> None:
    """Run the plugins' ``canary_finish`` if :func:`start` ran, and change back to the
    invocation directory.

    ``canary_finish`` ends the run the user started, so it runs once, in the top-level
    process: not in each batch, Flux job or job process (``CANARY_LEVEL`` above 0).
    """
    try:
        if ctx.started:
            ctx.started = False
            if _canary_level() == 0:
                config.pluginmanager.hook.canary_finish(config=config)
    finally:
        # The module-level invocation directory if loading the configuration failed:
        # going through the config proxy would load it again, and raise again.
        directory = config.invocation_dir if config.is_loaded() else config_mod.invocation_dir
        try:
            os.chdir(directory)
        except OSError:  # pragma: no cover - directory removed during the run
            pass
