# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os
import pstats
import re
import shlex
import sys
import textwrap as textwrap
import urllib
import urllib.parse
from typing import TYPE_CHECKING
from typing import Any
from typing import NoReturn
from typing import Sequence

from .. import version
from ..util import logging
from ..util.collections import merge
from ..util.returncode import USAGE_ERROR
from ..util.rich import colorize
from ..util.term import terminal_size

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from .base import CanarySubcommand

stat_names = pstats.Stats.sort_arg_dict_default

COMMAND_GROUPS = (
    "discovery",
    "execution",
    "schedulers",
    "results",
    "reporting",
    "workspace",
    "help & configuration",
)


def conditional_help(arg: str, suppress: bool = True) -> str:
    return arg if not suppress else argparse.SUPPRESS


class HelpFormatter(argparse.RawTextHelpFormatter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._indent_increment = 2

    def _wrap_paragraph(self, text: str, width: int) -> list[str]:
        text = self._whitespace_matcher.sub(" ", text).strip()
        indent = ""
        if text.startswith("[pad]"):
            text = text[5:]
            indent = "  "
        return textwrap.wrap(text, width, initial_indent=indent, subsequent_indent=indent) or [""]

    def _split_lines(self, text, width):
        """Help messages can add new lines by including \n\n"""
        _, cols = terminal_size()
        width = int(2.0 * cols / 3.0)
        lines = []
        for line in text.split("\n\n"):
            lines.extend(self._wrap_paragraph(line, width) or ["\n"])
        return lines

    def _fill_text(self, text, width, indent):
        _, cols = terminal_size()
        width = int(2.0 * cols / 3.0)
        blocks = []
        for line in text.split("\n\n"):
            if line.startswith("  "):  # an indented block, such as examples: keep its lines
                blocks.append(textwrap.indent(line, indent))
                continue
            wrapped = self._wrap_paragraph(line, width)
            blocks.append("\n".join(f"{indent}{part}" if part else indent for part in wrapped))
        return "\n\n".join(blocks)

    def _format_actions_usage(self, actions, groups):
        """Formatter with more concise usage strings."""
        usage = super(HelpFormatter, self)._format_actions_usage(actions, groups)

        # compress single-character flags that are not mutually exclusive
        # at the beginning of the usage string
        chars = "".join(re.findall(r"\[-(.)\]", usage))
        usage = re.sub(r"\[-.\] ?", "", usage)
        if chars:
            usage = "[-%s] %s" % (chars, usage)
        return usage.strip()

    def _iter_indented_subactions(self, action):
        try:
            get_subactions = action._get_subactions
        except AttributeError:
            pass
        else:
            yield from get_subactions()


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs) -> None:
        positionals_title = kwargs.pop("positionals_title", None)
        kwargs.setdefault("formatter_class", HelpFormatter)
        super().__init__(*args, **kwargs)
        self.register("type", None, identity)
        self.__subcommand_objects: dict[str, "CanarySubcommand"] = {}
        self.__subcommand_parsers: dict[str, "Parser"] = {}
        # dest -> (configuration key, default) of the options declared with config=KEY
        self._config_settings: dict[str, tuple[str, Any]] = {}
        self.argv: Sequence[str] = sys.argv[1:]
        if positionals_title:
            self._positionals.title = positionals_title

    def error(self, message: str) -> NoReturn:
        """As argparse's, but exit ``USAGE_ERROR``: 2 means a job diffed."""
        self.print_usage(sys.stderr)
        self.exit(USAGE_ERROR, f"{self.prog}: error: {message}\n")

    def convert_arg_line_to_args(self, arg_line: str) -> list[str]:
        return shlex.split(arg_line.split("#", 1)[0].strip())

    def preparse(self, args: list[str], addopts: bool = False):
        ns = argparse.Namespace(plugins=[], debug=False, C=None, canary_dir=None)
        if addopts:
            self.add_opts_from_environment(args)
        for i, arg in enumerate(args):
            args[i] = urllib.parse.unquote(arg)
        i = 0
        n = len(args)
        commands = known_commands()
        while i < n:
            opt = args[i]
            i += 1
            if opt in commands:
                return ns
            if isinstance(opt, str):
                if opt == "-p":
                    try:
                        ns.plugins.append(args[i].strip())
                    except IndexError:
                        return ns
                    i += 1
                elif opt.startswith("-p"):
                    ns.plugins.append(opt[2:].strip())
                elif opt in ("-d", "--debug"):
                    ns.debug = True
                elif opt == "-C":
                    try:
                        ns.C = args[i]
                    except IndexError:
                        return ns
                    i += 1
                elif opt.startswith("-C"):
                    ns.C = opt[2:]
                elif opt == "--canary-dir":
                    try:
                        ns.canary_dir = args[i]
                    except IndexError:
                        return ns
                    i += 1
                elif opt.startswith("--canary-dir="):
                    ns.canary_dir = opt[len("--canary-dir=") :]
                else:
                    continue
        return ns

    def add_opts_from_environment(self, argv: list[str]) -> None:
        if env_opts := os.getenv("CANARY_ADDOPTS"):
            argv[0:0] = shlex.split(env_opts)
        i: int = 0
        n: int = len(argv)
        commands = known_commands()
        while i < n:
            arg = argv[i]
            i += 1
            if arg in commands and (env_opts := os.getenv(f"CANARY_{arg.upper()}_ADDOPTS")):
                argv[i:i] = shlex.split(env_opts)

    def parse_known_args(self, args=None, namespace=None):
        if args is not None:
            self.argv = args
        namespace, unknown_args = super().parse_known_args(args, namespace)
        return namespace, unknown_args

    def _match_arguments_partial(self, actions, arg_strings_pattern):
        """Leave an optional positional that matches nothing before an option for what follows the
        option, as Python 3.13 does: ``annotate JOB -s SESSION TEXT``."""
        counts = super()._match_arguments_partial(actions, arg_strings_pattern)
        end = sum(counts)
        if arg_strings_pattern[end : end + 1] == "O":
            while counts and not counts[-1]:
                counts.pop()
        return counts

    def _read_args_from_files(self, arg_strings: list[str]) -> list[str]:
        arg_strings = super()._read_args_from_files(arg_strings)
        self.argv = arg_strings
        return arg_strings

    def add_subparsers(self, *args, **kwargs):
        kwargs.setdefault("parser_class", type(self))
        return super().add_subparsers(*args, **kwargs)

    def add_command(self, command: "CanarySubcommand", add_help_override: bool = False) -> None:
        """Add one subcommand to this parser."""
        # lazily initialize any subparsers
        if not hasattr(self, "subparsers"):
            # remove the dummy "command" argument.
            if self._actions[-1].dest == "command":
                self._remove_action(self._actions[-1])
            self.subparsers = self.add_subparsers(metavar="", dest="command")
        kwds: dict[str, Any] = dict(description=command.description, formatter_class=HelpFormatter)
        if command.add_help or add_help_override:
            kwds["add_help"] = False  # ty: ignore[invalid-assignment]
            kwds["epilog"] = command.epilog  # ty: ignore[invalid-assignment]
            kwds["help"] = command.description
        if hasattr(command, "aliases"):
            kwds["aliases"] = command.aliases  # ty: ignore[invalid-assignment]
        subparser = self.subparsers.add_parser(command.name, **kwds)
        subparser.register("type", None, identity)
        command.setup_parser(subparser)  # type: ignore
        try:
            add_parser_help(subparser)
        except argparse.ArgumentError:
            pass

        self.__subcommand_objects[command.name] = command
        self.__subcommand_parsers[command.name] = subparser

    def format_help(self) -> str:
        """List subcommands alphabetically under their ``group`` headings.

        Built-in groups come first in :data:`COMMAND_GROUPS` order, then other groups
        alphabetically, then ungrouped subcommands under ``other commands``.
        """
        subparsers = getattr(self, "subparsers", None)
        if subparsers is None:
            return super().format_help()
        sections: dict[str, list[argparse.Action]] = {}
        for choice in sorted(subparsers._choices_actions, key=lambda a: a.dest):
            command = self.__subcommand_objects.get(choice.dest)
            title = getattr(command, "group", None) or "other commands"
            sections.setdefault(title, []).append(choice)

        def rank(title: str) -> tuple[int, int, str]:
            if title in COMMAND_GROUPS:
                return (0, COMMAND_GROUPS.index(title), title)
            return (1 if title != "other commands" else 2, 0, title)

        ordered = sorted(sections.items(), key=lambda item: rank(item[0]))

        formatter = self._get_formatter()
        formatter.add_usage(self.usage, self._actions, self._mutually_exclusive_groups)
        formatter.add_text(self.description)
        for title, choices in ordered:
            formatter.start_section(title)
            formatter.add_arguments(choices)
            formatter.end_section()
        for action_group in self._action_groups:
            formatter.start_section(action_group.title)
            formatter.add_text(action_group.description)
            formatter.add_arguments([a for a in action_group._group_actions if a is not subparsers])
            formatter.end_section()
        formatter.add_text(self.epilog)
        return formatter.format_help()

    def get_command(self, cmdname: str) -> "CanarySubcommand | None":
        for name, command in self.__subcommand_objects.items():
            if cmdname == name:
                return command
        # Fall back to alias resolution so that, e.g., ``canary check`` resolves
        # to the ``pre-commit`` command declaring ``aliases = ["check"]``.
        for command in self.__subcommand_objects.values():
            if cmdname in getattr(command, "aliases", ()):
                return command
        return None

    def remove_argument(self, opt_string):
        for action in self._actions:
            opts = action.option_strings
            if (opts and opts[0] == opt_string) or action.dest == opt_string:
                self._remove_action(action)
                break

        for action in self._action_groups:
            for group_action in action._group_actions:
                opts = group_action.option_strings
                if (opts and opts[0] == opt_string) or group_action.dest == opt_string:
                    action._group_actions.remove(group_action)
                    return

    def get_group(self, group_name: str):
        for group in self._action_groups:
            if group.title == group_name:
                break
        else:
            group = self.add_argument_group(group_name)
        return group

    def add_plugin_argument_group(self, *args, **kwargs):
        if "command" in kwargs:
            parser = self.__subcommand_parsers[kwargs.pop("command")]
        else:
            parser = self
        return super(Parser, parser).add_argument_group(*args, **kwargs)

    def add_plugin_argument(self, *args, **kwargs):
        parsers = []
        if "command" in kwargs:
            commands = kwargs.pop("command")
            if isinstance(commands, str):
                commands = [commands]
            for command in set(commands):
                try:
                    parsers.append(self.get_subparser(command))
                except KeyError:
                    # The command comes from a plugin that is not loaded (blocked with
                    # ``-p no:NAME``, say ``hpc::run`` without canary_hpc): the option has
                    # nothing to apply to there, which is no reason to stop canary.
                    logger.debug(f"{args[0]}: not added to {command!r}, which is not loaded")
        else:
            parsers = [self]
        group_name = kwargs.pop("group", "plugin options")
        key = kwargs.pop("config", None)
        for parser in parsers:
            for group in parser._action_groups:
                if group.title == group_name:
                    break
            else:
                group = super(Parser, parser).add_argument_group(group_name)
            action = group.add_argument(*args, **kwargs)
            if key is not None:
                self._config_settings[action.dest] = (key, action.default)

    def config_settings(self, args: argparse.Namespace) -> list[tuple[str, Any]]:
        """The ``(key, value)`` of each option declared with ``config=KEY`` that *args* gives.

        An option sets a configuration key when it is given ``config="section:key"``: the
        value parsed from the command line becomes the key's value for this invocation, as
        ``-c section:key:value`` would make it.  An option left at its default sets nothing.
        """
        settings: list[tuple[str, Any]] = []
        for dest, (key, default) in self._config_settings.items():
            value = getattr(args, dest, None)
            if value is not None and value != default:
                settings.append((key, value))
        return settings

    def get_subparser(self, arg: str) -> "Parser":
        names = arg.split("::")
        current: Parser = self
        ActionClass = argparse._SubParsersAction
        for name in names:
            actions = current._actions
            sub_action = next((a for a in actions if isinstance(a, ActionClass)), None)
            if sub_action is None:
                p = getattr(current, "prog", current)
                raise KeyError(f"No subparsers found under parser {p}")
            try:
                current = sub_action.choices[name]
            except KeyError as e:
                choices = list(sub_action.choices.keys())
                raise KeyError(f"Unknown subcommand {name}. Available: {choices}") from e
        return current

    def update_argument(self, option: str, **kwargs: Any) -> None:
        action = find_option_action(self, option)
        if action is None:
            raise ValueError(f"Could not find parser option {option!r}")
        for key, val in kwargs.items():
            if not hasattr(action, key):
                continue
            orig = getattr(action, key)
            if isinstance(orig, str) and isinstance(val, str):
                val = val % {"orig": orig}
            setattr(action, key, val)

    @staticmethod
    def add_main_epilog(parser: "Parser") -> None:
        epilog = """\
more help:

  canary help --all        list all commands and options
  canary help --pathspec   help on the path specification syntax
  canary docs              open https://canary-wm.readthedocs.io/en/production in a browser
"""
        parser.epilog = epilog


def identity(arg):
    return arg


def known_commands() -> list[str]:
    from .commands import plugins

    return [p.__name__.split(".")[-1] for p in plugins]


class EnvironmentModification(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        del parser, option_string
        assert isinstance(values, str)
        try:
            var, val = [_.strip() for _ in values.split("=", 1)]
        except ValueError:
            msg = f"Invalid environment variable {values!r} specification. Expected form NAME=VAL"
            raise argparse.ArgumentTypeError(msg) from None
        config_mods = getattr(namespace, self.dest, None) or {}
        env_section = config_mods.setdefault("environment", {})
        env_section.setdefault("set", {}).update({var: val})
        setattr(namespace, self.dest, config_mods)


class RegisterPlugin(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        del parser, option_string
        session_plugins = list(getattr(namespace, self.dest, None) or [])
        session_plugins.append(values)
        setattr(namespace, self.dest, session_plugins)


class ConfigMods(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        from ..config.config import parse_config_assignment

        del option_string
        assert isinstance(values, str)
        try:
            keys, value = parse_config_assignment(values)
        except ValueError as e:
            parser.error(str(e))
        data: dict[str, Any] = {}
        current = data
        for key in keys[:-1]:
            current = current.setdefault(key, {})
        current[keys[-1]] = value
        config = getattr(namespace, self.dest, None) or {}
        config = merge(config, data)
        setattr(namespace, self.dest, config)


def make_argument_parser(**kwargs):
    """Create an basic argument parser without any subcommands added."""
    show_all = kwargs.pop("all", False)
    parser = Parser(
        formatter_class=HelpFormatter,
        description="canary - an application testing framework",
        fromfile_prefix_chars="@",
        prog="canary",
        positionals_title="subcommands",
        **kwargs,
    )
    parser.add_argument(
        "--version", action="version", version=version.__version__, help="show version and exit"
    )
    parser.add_argument(
        "-C",
        default=None,
        metavar="path",
        help=colorize(
            "Run as if canary was started in [bold]path[/] instead of the current working directory."
        ),
    )
    parser.add_argument(
        "--canary-dir",
        default=None,
        metavar="path",
        dest="canary_dir",
        help=colorize(
            "Use [bold]path[/] as the workspace directory (``.canary``) instead of "
            "searching upward from the current working directory.  "
            "Equivalent to setting the ``CANARY_DIR`` environment variable."
        ),
    )
    parser.add_argument(
        "-p",
        action=RegisterPlugin,
        default=None,
        dest="session_plugins",
        metavar="name",
        help="Load given plugin module name (multi-allowed). "
        "To avoid loading of plugins, use the `no:` prefix.",
    )
    group = parser.add_argument_group("output")
    group.add_argument(
        "-v",
        default=0,
        action="count",
        help="More console output; repeat for more (-v debug, -vv trace)",
    )
    group.add_argument(
        "-q",
        default=0,
        action="count",
        help="Less console output; repeat for less (-q warnings, -qq errors, -qqq critical only)",
    )
    group.add_argument(
        "-d", "--debug", action="store_true", default=None, help="Debug mode [default: %(default)s]"
    )
    group.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default=None,
        help="When to color output [default: auto]",
    )
    group.add_argument(
        "--banner",
        dest="banner",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Print banner [default: on for run unless -q, off otherwise]",
    )
    group.add_argument(
        "--no-pager",
        dest="no_pager",
        action="store_true",
        default=None,
        help="Do not page output (also settable via CANARY_NO_PAGER or config:no_pager)",
    )
    group.add_argument(
        "--echo",
        action="store_true",
        default=None,
        help=conditional_help(
            "Echo command line to the console [default: %(default)s]", suppress=not show_all
        ),
    )
    group = parser.add_argument_group("profiling")
    group.add_argument(
        "--profile",
        action="store_true",
        default=None,
        dest="canary_profile",
        help=conditional_help("profile execution using cProfile", suppress=not show_all),
    )
    stat_lines = list(zip(*(iter(stat_names),) * 7))
    group.add_argument(
        "--sorted-profile",
        default=None,
        metavar="stat",
        help=conditional_help(
            "profile and sort by one or more of:\n[%s]"
            % ",\n ".join([", ".join(line) for line in stat_lines]),
            suppress=not show_all,
        ),
    )
    group.add_argument(
        "--lines",
        default=None,
        dest="profiling_lines",
        action="store",
        help=conditional_help(
            "lines of profile output or 'all' [default: 20]", suppress=not show_all
        ),
    )
    group = parser.add_argument_group("runtime configuration")
    group.add_argument(
        "-f", dest="config_file", metavar="file", help="Read configuration settings from this file"
    )
    group.add_argument(
        "-c",
        dest="config_mods",
        action=ConfigMods,
        metavar="path",
        help="Add the colon-separated path to test session's configuration, "
        "e.g. %s" % colorize("[bold]-c debug:true[/]"),
    )
    group.add_argument(
        "-e",
        dest="config_mods",
        metavar="var=val",
        default=None,
        action=EnvironmentModification,
        help="Add environment variable %s to the testing environment with value %s. "
        % (colorize("[bold]var[/]"), colorize("[bold]val[/]")),
    )
    parser.add_argument("--cache-dir", type=_deprecated_cache_dir, help=argparse.SUPPRESS)
    return parser


def _deprecated_cache_dir(arg: str) -> str:
    from ..util.deprecation import deprecated

    deprecated("--cache-dir", "it does nothing; use -c cache:dir:PATH")
    return arg


def add_parser_help(p: argparse.ArgumentParser) -> None:
    """
    So we can use consistent capitalization and periods in the help. You must
    use the add_help=False argument to ArgumentParser or add_parser to use
    this. Add this first to be consistent with the default argparse output.

    """
    p.add_argument(
        "-h", "--help", action=argparse._HelpAction, help="Show this help message and exit."
    )


def find_option_action(parser: argparse.ArgumentParser, option: str) -> argparse.Action | None:
    for action in parser._actions:
        if option in action.option_strings:
            return action
    return None


class CanarySubParsersAction(argparse._SubParsersAction):
    def add_parser(self, *args, **kwargs):
        kwargs["formatter_class"] = HelpFormatter
        p = self.add_parser(*args, **kwargs)
        return p
