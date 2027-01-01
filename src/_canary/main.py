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
from typing import Sequence

from . import config
from .app import lifecycle
from .cli.argparsing import Parser
from .cli.argparsing import make_argument_parser
from .config import ConfigError
from .stop import SessionTerminated
from .stop import StopExecution
from .stop import UsageError
from .util import logging
from .util.banner import banner
from .util.collections import contains_any
from .util.returncode import USAGE_ERROR
from .util.rich import colorize

if TYPE_CHECKING:
    from collections.abc import Callable

    from .cli.base import CanarySubcommand


reraise: bool = False


def main(argv: list[str] | None = None) -> int:
    """Perform an in-process test run.

    :param args:
        List of command line arguments. If `None` or not given, defaults to reading
        arguments directly from the process command line (:data:`sys.argv`).

    :returns: An exit code.
    """
    with CanaryMain(argv) as m:
        parser = make_argument_parser()
        parser.add_main_epilog(parser)
        config.pluginmanager.hook.canary_addcommand(parser=parser)
        config.pluginmanager.hook.canary_addoption(parser=parser)
        args = cmdline_parse(parser=parser, args=m.argv)
        if args.echo:
            a = [os.path.join(sys.prefix, "bin/canary")] + [_ for _ in m.argv if _ != "--echo"]
            sys.stderr.write(shlex.join(a) + "\n")
        lifecycle.configure(m.context, bootstrap_options(args), settings=settings(parser, args))
        if args.banner is None:
            # --banner/--no-banner before the subcommand wins; otherwise the subcommand's
            # preference (set_defaults(banner_default=...)) unless -q raised the level above
            # INFO, else no banner.  (A subparser's set_defaults(banner=...) would silently
            # override the global flag.)
            default = bool(getattr(args, "banner_default", False))
            args.banner = default and logging.get_level() <= logging.INFO
        if args.banner and not os.getenv("CANARY_MAKE_DOCS"):
            print(colorize(banner()), file=sys.stderr)
        lifecycle.start(m.context, plugin_options=args)
        command = parser.get_command(args.command)
        if command is None:
            parser.print_help()
            return USAGE_ERROR
        if args.canary_profile or args.sorted_profile:
            return invoke_profiled_command(command, args)
        return invoke_command(command, args)


def bootstrap_options(args: argparse.Namespace) -> lifecycle.BootstrapOptions:
    """The main options of the parsed command line *args*."""
    return lifecycle.BootstrapOptions(
        cwd=args.C,
        canary_dir=args.canary_dir,
        plugins=list(args.session_plugins or []),
        config_file=args.config_file,
        config_mods=args.config_mods or {},
        verbosity=(args.v or 0) - (args.q or 0),
        debug=bool(args.debug),
        color=args.color,
        no_pager=bool(getattr(args, "no_pager", None)),
    )


def settings(parser: Parser, args: argparse.Namespace) -> list[tuple[str, Any]]:
    """The settings the command's options give: ``--timeout`` and the options added
    with ``config=PATH``."""
    result: list[tuple[str, Any]] = []
    if t := getattr(args, "timeout", None):
        result.append(("timeout", {key: float(val) for key, val in t.items()}))
    result.extend(parser.config_settings(args))
    return result


class CanaryMain:
    """Set up and teardown this canary session"""

    def __init__(self, argv: list[str] | None = None) -> None:
        self.argv: list[str] = list(sys.argv[1:] if argv is None else argv)
        self.context: lifecycle.Context

    def __enter__(self) -> "CanaryMain":
        """Preparse the options that take effect before the command line is parsed: the
        plugins (which may add subcommands), ``-C``, ``--canary-dir`` and ``-d``."""
        global reraise
        args = Parser(prog="canary").preparse(self.argv, addopts=True)
        if args.debug:
            reraise = True
        options = lifecycle.BootstrapOptions(
            cwd=args.C, canary_dir=args.canary_dir, plugins=args.plugins
        )
        self.context = lifecycle.load(options)
        return self

    def __exit__(self, _ex_type, _ex_value, _ex_traceback):
        lifecycle.shutdown(self.context)


def invoke_command(command: "CanarySubcommand", args: argparse.Namespace) -> int:
    return command.execute(args)


def cmdline_parse(parser: "Parser", args: list[str]) -> argparse.Namespace:
    ns = config.pluginmanager.hook.canary_cmdline_parse(parser=parser, args=args)
    config.pluginmanager.hook.canary_cmdline_modifyargs(parser=parser, args=ns)
    return ns


class Profiler:
    """pyinstrument if it is installed, else cProfile; with *cprofile*, always cProfile,
    whose statistics the *sort* keys order."""

    def __init__(
        self, nlines: int = -1, sort: Sequence[str] = ("cumulative",), cprofile: bool = False
    ):
        self.nlines = nlines
        self.sort = tuple(sort)
        self.profiler: Any
        try:
            import pyinstrument  # ty: ignore[import-not-found]
        except ImportError:
            pyinstrument = None
        if pyinstrument is not None and not cprofile:
            self.profiler = pyinstrument.Profiler()  # type: ignore
            self.type = 1
        else:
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
            stats = pstats.Stats(self.profiler, stream=sys.stderr)
            stats.sort_stats(*self.sort).print_stats(self.nlines)


def invoke_profiled_command(command, args):
    try:
        nlines = int(args.profiling_lines or 20)
    except ValueError as exc:
        if args.profiling_lines != "all":
            raise ValueError("Invalid number for --lines: %s" % args.profiling_lines) from exc
        nlines = -1

    sort = [key.strip() for key in (args.sorted_profile or "cumulative").split(",") if key.strip()]
    with Profiler(nlines=nlines, sort=sort, cprofile=bool(args.sorted_profile)):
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
    # Some CI/CD agents use yaml to describe jobs.  Quoting can get wonky between parsing the
    # yaml and passing it to the shell.  So, we allow url encoded strings and unquote them
    # here.
    for i, arg in enumerate(sys.argv):
        sys.argv[i] = urllib.parse.unquote(arg)
    return run_entry_point(main)


def log_error(text: str) -> None:
    """Log *text* as an error, as it is: a ``[red]`` in it is not a style."""
    from rich.markup import escape

    logging.get_logger(__name__).error(escape(text))


def run_entry_point(entry: "Callable[[], int]") -> int:
    """Run *entry*, the body of a canary program, and return its exit code.

    The command line and the internal entry points (``python -m canary_hpc.exec``) share
    it, so that an error ends each with the same message and exit code.
    """
    from .util import multiprocessing
    from .util.envtransport import restore_environment

    global reraise
    if contains_any(os.environ.keys(), "CANARY_RERAISE_ERRORS", "GITLAB_CI"):
        reraise = True
    # Variables whose values are unsafe to embed in a batch script are shipped
    # base64-encoded (see util.envtransport); decode them before anything reads
    # the environment.
    restore_environment()
    multiprocessing.initialize()

    logger = logging.get_logger(__name__)
    try:
        returncode = entry()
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
            log_error(e.message)
        return e.exit_code
    except (ConfigError, UsageError) as e:
        if reraise and config.safe_get("debug"):
            raise
        log_error(str(e))
        return USAGE_ERROR
    except TimeoutError as e:
        if reraise:
            raise
        if config.safe_get("debug"):
            print_current_config()
        log_error(e.args[0])
        logger.debug("The command stopped on an error", exc_info=True)
        return 9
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
        return 128 + signal.SIGINT
    except SystemExit as e:
        if e.code in (0, None):
            return 0
        if config.safe_get("debug"):
            print_current_config()
        if reraise:
            traceback.print_exc()
        if isinstance(e.code, int):
            return e.code
        log_error(str(e.code))
        return 1
    except Exception as e:
        if config.safe_get("debug"):
            print_current_config()
        if reraise:
            raise
        from .persistence.database import is_corrupt

        err = str(e)
        if is_corrupt(e):
            err += "; to rebuild it: canary reindex"
        # tb = traceback.extract_tb(e.__traceback__)
        # if plugin := determine_plugin_from_tb(tb):
        #    err += f" (from plugin: {plugin})"
        log_error(err)
        logger.debug("The command stopped on an error", exc_info=True)
        return 3
