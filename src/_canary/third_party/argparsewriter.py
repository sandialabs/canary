# Copyright 2013-2023 Lawrence Livermore National Security, LLC and other
# Spack Project Developers. See the top-level COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import argparse
import errno
import io
import os
import re
import sys
import textwrap


def get_argparse_writer_width() -> int | None:
    """Get the width for ArgparseWriter from environment variable or return None.

    Checks for ARGPARSE_WRITER_WIDTH environment variable and returns its
    integer value. Returns None if not set or invalid.

    Returns:
        int | None: The width as integer, or None if not specified/invalid
    """
    env_var = os.environ.get("ARGPARSE_WRITER_WIDTH")
    if env_var is None:
        return None

    try:
        width = int(env_var)
        if width <= 0:
            return None  # Invalid width
        return width
    except ValueError:
        return None  # Invalid integer


class Command(object):
    """Parsed representation of a command from argparse.

    This is a single command from an argparse parser. ``ArgparseWriter``
    creates these and returns them from ``parse()``, and it passes one of
    these to each call to ``format()`` so that we can take an action for
    a single command.

    Parts of a Command:
      - prog: command name (str)
      - description: command description (str)
      - usage: command usage (str)
      - positionals: list of positional arguments (list)
      - optionals: list of optional arguments (list)
      - subcommands: list of subcommand parsers (list)
    """

    def __init__(self, prog, description, usage, positionals, optionals, subcommands, epilog):
        self.prog = prog
        self.description = description
        self.usage = usage
        self.positionals = positionals
        self.optionals = optionals
        self.subcommands = subcommands
        self.epilog = epilog


# NOTE: The only reason we subclass argparse.HelpFormatter is to get access
# to self._expand_help(), ArgparseWriter is not intended to be used as a
# formatter_class.
class ArgparseWriter(argparse.HelpFormatter):
    """Analyzes an argparse ArgumentParser for easy generation of help."""

    def __init__(self, prog, out=None, aliases=False, width=None):
        """Initializes a new ArgparseWriter instance.

        Parameters:
            prog (str): the program name
            out (file object): the file to write to (default sys.stdout)
            aliases (bool): whether or not to include subparsers for aliases
            width (int): fixed width for formatting (default None for terminal width,
                       or from ARGPARSE_WRITER_WIDTH environment variable)
        """
        # If width is not provided, try to get it from environment variable
        if width is None:
            width = get_argparse_writer_width()

        # Set a fixed width if provided, otherwise use terminal width
        if width is not None:
            # Create a custom formatter with fixed width
            class FixedWidthHelpFormatter(argparse.HelpFormatter):
                def __init__(self, prog, width):
                    # Initialize with fixed width instead of terminal width
                    argparse.HelpFormatter.__init__(self, prog, width=width)

            # We need to set the width on the instance
            argparse.HelpFormatter.__init__(self, prog, width=width)
        else:
            super(ArgparseWriter, self).__init__(prog)

        self.level = 0
        self.prog = prog
        self.out = sys.stdout if out is None else out
        self.aliases = aliases
        self.fixed_width = width

    def parse(self, parser, prog):
        """Parses the parser object and returns the relavent components.

        Parameters:
            parser (argparse.ArgumentParser): the parser
            prog (str): the command name

        Returns:
            (Command) information about the command from the parser
        """
        self.parser = parser

        split_prog = parser.prog.split(" ")
        split_prog[-1] = prog
        prog = " ".join(split_prog)
        description = parser.description
        epilog = getattr(parser, "epilog", None)

        fmt = parser._get_formatter()
        actions = parser._actions
        groups = parser._mutually_exclusive_groups
        usage = fmt._format_usage(None, actions, groups, "").strip()

        # Go through actions and split them into optionals, positionals,
        # and subcommands
        optionals = []
        positionals = []
        subcommands = []
        for action in actions:
            if action.help == argparse.SUPPRESS:
                continue
            if action.option_strings:
                flags = action.option_strings
                dest_flags = fmt._format_action_invocation(action)
                help = self._expand_help(action) if action.help else ""
                # Preserve paragraph breaks but handle line wraps more carefully
                help = help.replace("\n\n", "<...>")
                if self.fixed_width:
                    # If we have a fixed width, preserve newlines as they may be intentional
                    help = help.replace("<...>", "\n")
                else:
                    # Original behavior for terminal width
                    help = help.replace("\n", " ")
                    help = help.replace("<...>", "\n")
                optionals.append((flags, dest_flags, help))
            elif isinstance(action, argparse._SubParsersAction):
                for subaction in action._choices_actions:
                    subparser = action._name_parser_map[subaction.dest]
                    subcommands.append((subparser, subaction.dest))

                    # Look for aliases of the form 'name (alias, ...)'
                    if self.aliases:
                        match = re.match(r"(.*) \((.*)\)", subaction.metavar)
                        if match:
                            aliases = match.group(2).split(", ")
                        for alias in aliases:
                            subparser = action._name_parser_map[alias]
                            subcommands.append((subparser, alias))
            else:
                args = fmt._format_action_invocation(action)
                help = self._expand_help(action) if action.help else ""
                if self.fixed_width:
                    # Preserve newlines when using fixed width
                    pass  # Keep original newlines
                else:
                    help = help.replace("\n", " ")  # Original behavior for terminal width
                positionals.append((args, help))

        return Command(prog, description, usage, positionals, optionals, subcommands, epilog)

    def format(self, cmd):
        """Returns the string representation of a single node in the
        parser tree.

        Override this in subclasses to define how each subcommand
        should be displayed.

        Parameters:
            (Command): parsed information about a command or subcommand

        Returns:
            str: the string representation of this subcommand
        """
        raise NotImplementedError

    def _write(self, parser, prog, level=0):
        """Recursively writes a parser.

        Parameters:
            parser (argparse.ArgumentParser): the parser
            prog (str): the command name
            level (int): the current level
        """
        self.level = level

        cmd = self.parse(parser, prog)
        self.out.write(self.format(cmd))

        for subparser, prog in cmd.subcommands:
            self._write(subparser, prog, level=level + 1)

    def write(self, parser):
        """Write out details about an ArgumentParser.

        Args:
            parser (argparse.ArgumentParser): the parser
        """
        try:
            self._write(parser, self.prog)
        except IOError as e:
            # Swallow pipe errors
            # Raises IOError in Python 2 and BrokenPipeError in Python 3
            if e.errno != errno.EPIPE:
                raise


_rst_levels = ["=", "-", "~", "^", ":", "`"]


def literal_pad_paragraphs(text: str) -> str:
    """Make the indented paragraphs (``[pad]...`` or two spaces) one RST literal block."""
    paragraphs: list[str] = []
    for paragraph in text.split("\n\n"):
        if paragraph.startswith("[pad]"):
            literal = paragraph[len("[pad]") :]
        elif paragraph.startswith("  "):
            literal = textwrap.dedent(paragraph)
        else:
            paragraphs.append(paragraph)
            continue
        if not paragraphs or not paragraphs[-1].startswith("   "):
            if paragraphs and paragraphs[-1].endswith(":"):
                paragraphs[-1] += ":"
            else:
                paragraphs.append("::")
        paragraphs.append(textwrap.indent(literal, "   "))
    return "\n\n".join(paragraphs)


class ArgparseRstWriter(ArgparseWriter):
    """Write argparse output as rst sections."""

    def __init__(self, prog, out=None, aliases=False, rst_levels=_rst_levels, width=None):
        """Create a new ArgparseRstWriter.

        Parameters:
            prog (str): program name
            out (file object): file to write to
            aliases (bool): whether or not to include subparsers for aliases
            rst_levels (list of str): list of characters
                for rst section headings
            width (int): fixed width for formatting (default None for terminal width,
                       or from ARGPARSE_WRITER_WIDTH environment variable)
        """
        out = sys.stdout if out is None else out
        super(ArgparseRstWriter, self).__init__(prog, out, aliases, width)
        self.rst_levels = rst_levels

    def format(self, cmd):
        string = io.StringIO()
        string.write(self.begin_command(cmd.prog))

        if cmd.description:
            string.write(self.description(cmd.description))

        string.write(self.usage(cmd.usage))

        if cmd.positionals:
            string.write(self.begin_positionals())
            for args, help in cmd.positionals:
                string.write(self.positional(args, help))
            string.write(self.end_positionals())

        if cmd.optionals:
            string.write(self.begin_optionals())
            for flags, dest_flags, help in cmd.optionals:
                string.write(self.optional(dest_flags, help))
            string.write(self.end_optionals())

        if cmd.epilog:
            string.write(self.epilog(cmd.epilog))

        if cmd.subcommands:
            string.write(self.begin_subcommands(cmd.subcommands))

        return string.getvalue()

    def begin_command(self, prog):
        return """
----

.. _{0}:

{1}
{2}

""".format(prog.replace(" ", "-"), prog, self.rst_levels[self.level] * len(prog))

    def description(self, description):
        return description + "\n\n"

    def usage(self, usage):
        return """\
.. code-block:: console

    {0}

""".format(usage)

    def begin_positionals(self):
        return "\n**Positional arguments**\n\n"

    def positional(self, name, help):
        if "\n" in help:
            lines = help.split("\n")
            help = "\n  ".join(lines)
        return """\
{0}
  {1}

""".format(name, help)

    def end_positionals(self):
        return ""

    def begin_optionals(self):
        return "\n**Optional arguments**\n\n"

    def optional(self, opts, help):
        if "\n" in help:
            lines = help.split("\n")
            help = "\n  ".join(lines)
        return """\
``{0}``
  {1}

""".format(opts, help)

    def end_optionals(self):
        return ""

    def epilog(self, text):
        return """\

{0}

""".format(literal_pad_paragraphs(text))

    def begin_subcommands(self, subcommands):
        string = """
**Subcommands**

.. hlist::
   :columns: 4

"""

        for cmd, _ in subcommands:
            prog = re.sub(r"^[^ ]* ", "", cmd.prog)
            string += "   * :ref:`{0} <{1}>`\n".format(prog, cmd.prog.replace(" ", "-"))

        return string + "\n"


class ArgparseMultiRstWriter(ArgparseRstWriter):
    """Write argparse output as rst sections."""

    def __init__(self, prog, dest, aliases=False, rst_levels=_rst_levels, width=None):
        """Create a new ArgparseRstWriter.

        Parameters:
            prog (str): program name
            out (file object): file to write to
            aliases (bool): whether or not to include subparsers for aliases
            rst_levels (list of str): list of characters
                for rst section headings
            width (int): fixed width for formatting (default None for terminal width,
                       or from ARGPARSE_WRITER_WIDTH environment variable)
        """
        out = io.StringIO()
        super().__init__(prog, out, aliases, rst_levels=rst_levels, width=width)
        self.dest = dest

    def format(self, cmd, index=False):
        string = io.StringIO()
        if not index:
            string.write(self.begin_command(cmd.prog))

        if cmd.description:
            description = cmd.description.replace("Note: ", ".. note::\n   ")
            string.write(self.description(description))

        string.write(self.usage(cmd.usage))

        if cmd.positionals:
            string.write(self.begin_positionals())
            for args, help in cmd.positionals:
                string.write(self.positional(args, help))
            string.write(self.end_positionals())

        if cmd.optionals:
            string.write(self.begin_optionals())
            for flags, dest_flags, help in cmd.optionals:
                string.write(self.optional(dest_flags, help))
            string.write(self.end_optionals())

        if cmd.epilog:
            epilog = cmd.epilog.replace("Note: ", ".. note::\n   ")
            string.write(self.epilog(epilog))

        if not index and cmd.subcommands:
            string.write(self.begin_subcommands(cmd.subcommands))

        if index:
            string.write("\n.. toctree::\n   :caption: Subcommands\n   :maxdepth: 1\n\n")
            for _, prog in sorted(cmd.subcommands, key=lambda _: _[1]):
                string.write(f"   {prog}<{prog}>\n")

        return string.getvalue()

    def begin_command(self, prog):
        return """\
.. _{0}:

{1}
{2}

""".format(prog.replace(" ", "-"), prog, self.rst_levels[self.level] * len(prog))

    def _write(self, parser, prog, level=None):
        """Recursively writes a parser.

        Parameters:
            parser (argparse.ArgumentParser): the parser
            prog (str): the command name
            level (int): the current level
        """
        if level is not None:
            return super()._write(parser, prog, level=level)
        cmd = self.parse(parser, prog)
        with open(os.path.join(self.dest, "index.rst"), "w") as fh:
            fh.write(f".. _{prog}:\n\n")
            fh.write("Command Reference\n=================\n\n")
            fh.write(f'.. raw:: html\n\n   <font size="+3">{prog}</font>\n\n')
            fh.write(self.format(cmd, index=True))
        for subparser, prog in cmd.subcommands:
            with open(os.path.join(self.dest, f"{prog}.rst"), "w") as self.out:
                super()._write(subparser, prog)


class ArgparseCompletionWriter(ArgparseWriter):
    """Write argparse output as shell programmable tab completion functions."""

    def format(self, cmd):
        """Returns the string representation of a single node in the
        parser tree.

        Override this in subclasses to define how each subcommand
        should be displayed.

        Parameters:
            (Command): parsed information about a command or subcommand

        Returns:
            str: the string representation of this subcommand
        """

        assert cmd.optionals  # we should always at least have -h, --help
        assert not (cmd.positionals and cmd.subcommands)  # one or the other

        # We only care about the arguments/flags, not the help messages
        positionals = []
        if cmd.positionals:
            positionals, _ = zip(*cmd.positionals)
        optionals, _, _ = zip(*cmd.optionals)
        subcommands = []
        if cmd.subcommands:
            _, subcommands = zip(*cmd.subcommands)

        # Flatten lists of lists
        optionals = [x for xx in optionals for x in xx]

        return (
            self.start_function(cmd.prog)
            + self.body(positionals, optionals, subcommands)
            + self.end_function(cmd.prog)
        )

    def start_function(self, prog):
        """Returns the syntax needed to begin a function definition.

        Parameters:
            prog (str): the command name

        Returns:
            str: the function definition beginning
        """
        name = prog.replace("-", "_").replace(" ", "_")
        return "\n_{0}() {{".format(name)

    def end_function(self, prog=None):
        """Returns the syntax needed to end a function definition.

        Parameters:
            prog (str or None): the command name

        Returns:
            str: the function definition ending
        """
        return "}\n"

    def body(self, positionals, optionals, subcommands):
        """Returns the body of the function.

        Parameters:
            positionals (list): list of positional arguments
            optionals (list): list of optional arguments
            subcommands (list): list of subcommand parsers

        Returns:
            str: the function body
        """
        return ""

    def positionals(self, positionals):
        """Returns the syntax for reporting positional arguments.

        Parameters:
            positionals (list): list of positional arguments

        Returns:
            str: the syntax for positional arguments
        """
        return ""

    def optionals(self, optionals):
        """Returns the syntax for reporting optional flags.

        Parameters:
            optionals (list): list of optional arguments

        Returns:
            str: the syntax for optional flags
        """
        return ""

    def subcommands(self, subcommands):
        """Returns the syntax for reporting subcommands.

        Parameters:
            subcommands (list): list of subcommand parsers

        Returns:
            str: the syntax for subcommand parsers
        """
        return ""
