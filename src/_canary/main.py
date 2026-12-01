# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import io
import os
import shlex
import signal
import sys
import traceback
import urllib.parse
from typing import TYPE_CHECKING
from typing import Any

from . import config
from .config import ConfigError
from .config import config as config_mod
from .config.argparsing import make_argument_parser
from .stop import SessionTerminated
from .stop import StopExecution
from .util import logging
from .util.banner import banner
from .util.collections import contains_any
from .util.rich import colorize
from .util.rich import set_color_when

if TYPE_CHECKING:
    from .cli.base import CanarySubcommand
    from .config.argparsing import Parser


reraise: bool = False


def main(argv: list[str] | None = None) -> int:
    """Perform an in-process test run.

    :param args:
        List of command line arguments. If `None` or not given, defaults to reading
        arguments directly from the process command line (:data:`sys.argv`).

    :returns: An exit code.
    """
    if "CANARY_LEVEL" not in os.environ:
        os.environ["CANARY_LEVEL"] = "0"
    with CanaryMain(argv) as m:
        parser = make_argument_parser()
        parser.add_main_epilog(parser)
        config.pluginmanager.hook.canary_addcommand(parser=parser)
        config.pluginmanager.hook.canary_addoption(parser=parser)
        args = cmdline_parse(parser=parser, args=m.argv)
        if args.echo:
            a = [os.path.join(sys.prefix, "bin/canary")] + [_ for _ in m.argv if _ != "--echo"]
            sys.stderr.write(shlex.join(a) + "\n")
        if args.color:
            set_color_when(args.color)
        config.set_main_options(args)
        if args.banner is None:
            # --banner/--no-banner before the subcommand wins; otherwise the subcommand's
            # preference (set_defaults(banner_default=...)) unless -q raised the level above
            # INFO, else no banner.  (A subparser's set_defaults(banner=...) would silently
            # override the global flag.)
            default = bool(getattr(args, "banner_default", False))
            args.banner = default and logging.get_level() <= logging.INFO
        print_banner()
        config.pluginmanager.hook.canary_configure(config=config)
        command = parser.get_command(args.command)
        if command is None:
            parser.print_help()
            return -1
        try:
            if args.canary_profile:
                return invoke_profiled_command(command, args)
            return invoke_command(command, args)
        finally:
            config.pluginmanager.hook.canary_finish(config=config)


class CanaryMain:
    """Set up and teardown this canary session"""

    def __init__(self, argv: list[str] | None = None) -> None:
        self.argv: list[str] = list(argv or sys.argv[1:])

    def __enter__(self) -> "CanaryMain":
        """Preparsing is necessary to parse out options that need to take effect before the main
        program starts up"""
        global reraise
        if contains_any(os.environ.keys(), "CANARY_RERAISE_ERRORS", "GITLAB_CI"):
            reraise = True
        parser = make_argument_parser()
        args = parser.preparse(self.argv, addopts=True)
        if args.debug:
            reraise = True
        if args.C:
            if not os.path.exists(args.C):
                raise ValueError(f"cannot change to {args.C!r}: No such file or directory")
            os.chdir(args.C)

        # --canary-dir / CANARY_DIR: explicit workspace root, bypasses upward discovery.
        # CLI flag takes precedence over env var.
        canary_dir = args.canary_dir or os.environ.get("CANARY_DIR")
        if canary_dir:
            from .workspace.workspace import set_workspace_dir

            set_workspace_dir(canary_dir)

        # Consider plugins passed in the environment and the command line early, before parsing the
        # main command line. This allows plugins to define a subcommand (which must be registered
        # before it can be run)
        for spec in config_mod.get_bootstrap_plugin_specs(argv_plugins=args.plugins):
            config.pluginmanager.consider_plugin_spec(spec)
        return self

    def __exit__(self, _ex_type, _ex_value, _ex_traceback):
        # Use the module-level invocation directory: going through the config
        # proxy would (re)load configuration, and if loading is what failed it
        # would raise again from inside this handler.
        from .config import config as config_mod

        directory = config.invocation_dir if config.is_loaded() else config_mod.invocation_dir
        try:
            os.chdir(directory)
        except OSError:  # pragma: no cover - directory removed during the run
            pass


def invoke_command(command: "CanarySubcommand", args: argparse.Namespace) -> int:
    return command.execute(args)


def cmdline_parse(parser: "Parser", args: list[str]) -> argparse.Namespace:
    ns = config.pluginmanager.hook.canary_cmdline_parse(parser=parser, args=args)
    config.pluginmanager.hook.canary_cmdline_modifyargs(parser=parser, args=ns)
    return ns


class Profiler:
    def __init__(self, nlines: int = -1):
        self.nlines = nlines
        self.profiler: Any
        try:
            import pyinstrument  # ty: ignore[import-not-found]

            self.profiler = pyinstrument.Profiler()  # type: ignore
            self.type = 1
        except ImportError:
            import cProfile

            self.profiler = cProfile.Profile()  # type: ignore
            self.type = 2

    def __enter__(self):
        if self.type == 1:
            self.profiler.start()
        else:
            self.profiler.enable()

    def __exit__(self, *args):
        if self.type == 1:
            self.profiler.stop()
            self.profiler.print(show_all=True)
        else:
            import pstats

            self.profiler.disable()
            stats = pstats.Stats(self.profiler)
            stats.print_stats(self.nlines)


def invoke_profiled_command(command, args):
    try:
        nlines = int(args.profiling_lines or 20)
    except ValueError as exc:
        if args.profiling_lines != "all":
            raise ValueError("Invalid number for --lines: %s" % args.profiling_lines) from exc
        nlines = -1

    with Profiler(nlines=nlines):
        rc = invoke_command(command, args)
    return rc


def determine_plugin_from_tb(tb: traceback.StackSummary) -> None | Any:
    """Determine if the exception was raised inside a plugin"""

    def filename(obj):
        import inspect

        if f := getattr(obj, "__file__", None):
            return f
        try:
            return inspect.getfile(obj.__class__)
        except TypeError:
            return None

    for frame in tb[::-1]:
        # Check if the frame corresponds to a registered plugin
        for plugin in config.pluginmanager.get_plugins():
            if plugin and frame.filename == filename(plugin):
                return plugin
    return None


def print_banner() -> None:
    if os.getenv("CANARY_MAKE_DOCS"):
        return
    if config.getoption("banner"):
        print(colorize(banner()), file=sys.stderr)


def print_current_config() -> None:
    logger = logging.get_logger(__name__)
    fh = io.StringIO()
    if not config.is_loaded():
        return
    try:
        config.dump(fh)
        print("Current canary configuration:")
        print(fh.getvalue())
    except Exception:
        logger.debug("Exception occurred getting current canary configuration")


def console_main() -> int:
    """The CLI entry point of canary.

    This function is not meant for programmable use; use `main()` instead.
    """
    from .util import multiprocessing
    from .util.envtransport import restore_environment

    # Variables whose values are unsafe to embed in a batch script are shipped
    # base64-encoded (see util.envtransport); decode them before anything reads
    # the environment.
    restore_environment()
    multiprocessing.initialize()

    # Some CI/CD agents use yaml to describe jobs.  Quoting can get wonky between parsing the
    # yaml and passing it to the shell.  So, we allow url encoded strings and unquote them
    # here.
    logger = logging.get_logger(__name__)
    for i, arg in enumerate(sys.argv):
        sys.argv[i] = urllib.parse.unquote(arg)
    try:
        returncode = main()
        sys.stdout.flush()
        return returncode
    except BrokenPipeError:
        # Python flushes standard streams on exit; redirect remaining output
        # to devnull to avoid another BrokenPipeError at shutdown
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 1  # Python exits with error code 1 on EPIPE
    except StopExecution as e:
        if e.exit_code == 0:
            logger.info(e.message)
        else:
            logger.error(e.message)
        return e.exit_code
    except ConfigError as e:
        if reraise and config.safe_get("debug"):
            raise
        logger.error(str(e))
        return 2
    except TimeoutError as e:
        if reraise:
            raise
        if config.safe_get("debug"):
            print_current_config()
        logger.error(e.args[0])
        return 4
    except SessionTerminated as e:
        if reraise:
            raise
        logger.error(f"Terminated by {e.signame}.")
        return 128 + e.signum
    except KeyboardInterrupt:
        if reraise:
            raise
        sys.stderr.write("\n")
        logger.error("Keyboard interrupt.")
        return signal.SIGINT.value
    except SystemExit as e:
        if e.code == 0:
            return 0
        if config.safe_get("debug"):
            print_current_config()
        if reraise:
            traceback.print_exc()
        if isinstance(e.code, int):
            return e.code
        return 1
    except Exception as e:
        if config.safe_get("debug"):
            print_current_config()
        if reraise:
            raise
        err = str(e)
        # tb = traceback.extract_tb(e.__traceback__)
        # if plugin := determine_plugin_from_tb(tb):
        #    err += f" (from plugin: {plugin})"
        logger.error(err)
        return 3
