# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Rich-based terminal colorization helpers.

Provides ``colorize`` (renders Rich markup to ANSI or plain text),
``set_color_when`` (global color policy), and small utilities
``clen``/``cstrip``/``cextra`` for working with ANSI-colored strings.
Also exports ``bold`` and ``code`` convenience formatters.
"""

import functools
import os
import re
import sys
from io import StringIO
from typing import IO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from rich.console import Console
    from rich.text import Text

# Mapping from color arguments to values for logging.set_color
color_when_values = {"always": True, "auto": None, "never": False}
_force_color: bool | None = color_when_values.get(os.getenv("COLOR_WHEN", "auto"))

# Rich Console instances are created lazily on first use to avoid the ~38 ms
# import cost of ``rich.console`` in every test subprocess that imports canary.
_COLOR_CONSOLE: "Console | None" = None
_PLAIN_CONSOLE: "Console | None" = None


def _get_consoles() -> "tuple[Console, Console]":
    """Return (color_console, plain_console), creating them on first call."""
    global _COLOR_CONSOLE, _PLAIN_CONSOLE
    if _COLOR_CONSOLE is None:
        from rich.console import Console

        _COLOR_CONSOLE = Console(
            file=StringIO(),
            force_terminal=True,
            color_system="truecolor",
            width=10_000,
            legacy_windows=False,
        )
        _PLAIN_CONSOLE = Console(
            file=StringIO(), force_terminal=False, color_system=None, width=10_000
        )
    assert _PLAIN_CONSOLE is not None
    return _COLOR_CONSOLE, _PLAIN_CONSOLE


def set_color_when(when):
    """Set when color should be applied.  Options are:

    * True or 'always': always print color
    * False or 'never': never print color
    * None or 'auto': only print color if sys.stderr is a tty.
    """
    global _force_color
    if when in (True, "always"):
        os.environ["COLOR_WHEN"] = "always"
    elif when in (False, "never"):
        os.environ["COLOR_WHEN"] = "never"
    elif when in (None, "auto"):
        os.environ["COLOR_WHEN"] = "auto"
    _force_color = _color_when_value(when)


def _color_when_value(when) -> bool | None:
    """Raise a ValueError for an invalid color setting.

    Valid values are 'always', 'never', and 'auto', or equivalently,
    True, False, and None.
    """
    if when in color_when_values:
        return color_when_values[when]
    elif when not in color_when_values.values():
        raise ValueError("Invalid color setting: %s" % when)
    return when


def color_enabled(stream: IO[str] | None = None) -> bool:
    """Return whether output written to *stream* (default: stdout) should be colored:
    as ``--color`` says, or, for ``auto``, if *stream* is a terminal."""
    if _force_color is not None:
        return _force_color
    stream = sys.stdout if stream is None else stream
    return hasattr(stream, "isatty") and stream.isatty()


def colorize(message: str, *, color: bool | None = None) -> str:
    """
    Render a Rich-markup string to:
      - ANSI-colored text if color=True
      - Plain text if color=False

    The returned value is a string suitable for logging or file output.
    """
    if not message:
        return message
    if "[" not in message and "\t" not in message:
        # No markup to style and no tabs to expand: rendering would only replace emoji
        # codes, at about 0.3 ms a line.
        from rich.emoji import Emoji

        return Emoji.replace(message)

    use_color: bool
    if color is not None:
        use_color = color
    elif _force_color is not None:
        use_color = _force_color
    else:
        use_color = sys.stdin.isatty() and sys.stderr.isatty()

    # Lazily initialise consoles on first use
    color_console, plain_console = _get_consoles()
    # Reset buffers
    console = color_console if use_color else plain_console
    buffer = console.file
    buffer.seek(0)
    buffer.truncate(0)

    console.print(markup(message), end="")
    return buffer.getvalue()  # type: ignore


def markup(message: str) -> "Text":
    """*message* styled by its Rich markup; a bracketed part that is no style is text."""
    from rich.errors import MarkupError
    from rich.text import Text

    try:
        return Text.from_markup(_literal_unknown_tags(message))
    except MarkupError:
        return Text(message)


def _literal_unknown_tags(message: str) -> str:
    """*message* with every bracketed part that is not a Rich style escaped.

    Messages interpolate paths, names and error text, so ``[abc]`` or ``[/tmp/x.log]`` in
    one is data: Rich would drop the first and refuse the second.
    """
    from rich.markup import RE_TAGS

    def literal(match: re.Match) -> str:
        whole, backslashes, tag = match.groups()
        if len(backslashes) % 2 or _is_style(tag):
            return whole
        return f"{backslashes}\\[{tag}]"

    return RE_TAGS.sub(literal, message)


@functools.cache
def _is_style(tag: str) -> bool:
    from rich.style import Style

    name = tag[1:] if tag.startswith("/") else tag
    if not name.strip():
        return tag == "/"
    if name.startswith("@") or "=" in name:
        return False
    try:
        Style.parse(name)
    except Exception:
        return False
    return True


def clen(string):
    """Return the length of a string, excluding ansi color sequences."""
    return len(re.sub(r"\033[^m]*m", "", string))


def cstrip(string):
    """Strip ansi color sequences from string"""
    return re.sub(r"\033[^m]*m", "", string)


def cextra(string):
    """Length of extra color characters in a string"""
    return len("".join(re.findall(r"\033[^m]*m", string)))


def bold(arg: str) -> str:
    """Return ``arg`` formatted as bold text (or ``**arg**`` when color is disabled).

    Args:
        arg: Text to bold.

    Returns:
        ANSI bold string, or ``**arg**`` in no-color mode.
    """
    if os.getenv("COLOR_WHEN", "auto") == "never":
        return f"**{arg}**"
    return colorize("[bold]%s[/]" % arg)


def code(arg: str) -> str:
    """Return ``arg`` formatted as inline code (bold; or ````arg```` when color is disabled).

    Args:
        arg: Text to format as code.

    Returns:
        ANSI bold string, or backtick-quoted text in no-color mode.
    """
    if os.getenv("COLOR_WHEN", "auto") == "never":
        return f"``{arg}``"
    return colorize("[bold]%s[/]" % arg)
