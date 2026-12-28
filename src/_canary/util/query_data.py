# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Utilities for Canary query/learn data.

This module contains generic helpers for:

- loading JSON resources from importable packages;
- evaluating Canary's lightweight query-path syntax;
- listing queryable object paths;
- identifying and exporting skill objects.

It intentionally does not depend on Canary configuration or the plugin manager.
"""

import json
import re
import sys
from importlib import resources
from itertools import takewhile
from pathlib import Path
from typing import Any
from typing import Iterator

from . import yaml_helper as yaml
from .json_helper import finite


def load_query_data(package: str, filename: str) -> dict[str, Any] | None:
    """Load an optional JSON query-data resource from an importable package.

    Args:
        package: Importable package containing the JSON resource, e.g.
            ``"canary.data"`` or ``"canary_pyt.data"``.
        filename: JSON resource filename, e.g. ``"capabilities.json"`` or
            ``"skills.json"``.

    Returns:
        Parsed JSON object, or ``None`` if the package/resource does not exist.
    """
    try:
        path = resources.files(package).joinpath(filename)
    except ModuleNotFoundError:
        return None

    if not path.is_file():
        return None

    return json.loads(path.read_text(encoding="utf-8"))


def require_query_data(package: str, filename: str) -> dict[str, Any]:
    """Load a required JSON query-data resource from an importable package.

    Raises:
        FileNotFoundError: If the resource does not exist.
    """
    data = load_query_data(package, filename)

    if data is None:
        raise FileNotFoundError(f"{package}:{filename}")

    return data


# -------------------------------------------------------------------------
# Query path evaluator
# -------------------------------------------------------------------------


def query_json(data: Any, query: str) -> Any:
    """Evaluate a lightweight query path against JSON-like data.

    Supported syntax:

    - ``.`` for the selected root object;
    - ``foo.bar`` for nested object keys;
    - ``.foo.bar`` with optional leading dot;
    - ``array[0]`` for list indexes;
    - ``object.key.with.dots`` for a key containing dots, if the object has it;
    - ``object."key.with.dots"`` (as in jq) or ``object["key.with.dots"]`` for
      keys containing spaces or other special characters.

    This is intentionally not jq.
    """
    query = query.strip()

    if not query or query == ".":
        return data

    if not query.startswith("."):
        query = "." + query

    current = data

    tokens = parse_query(query)
    while tokens:
        token = tokens.pop(0)
        if isinstance(token, str):
            if isinstance(current, dict):
                token = _dotted_key(current, token, tokens)
            else:
                raise TypeError(
                    f"Cannot access key {token!r} on {type(current).__name__}; "
                    f"current value is not an object"
                )

            try:
                current = current[token]
            except KeyError:
                raise KeyError(format_missing_key_message(token, current)) from None

        elif isinstance(token, int):
            if not isinstance(current, list):
                raise TypeError(
                    f"Cannot access index {token} on {type(current).__name__}; "
                    f"current value is not an array"
                )

            try:
                current = current[token]
            except IndexError:
                n = len(current)
                raise IndexError(f"No such index: {token}. Array length is {n}.") from None

        else:
            raise TypeError(f"Unsupported query token: {token!r}")

    return current


def _dotted_key(current: dict[str, Any], token: str, rest: list[str | int]) -> str:
    """The longest key of *current* made of *token* and the names that follow it in *rest*, joined
    by dots, else *token*.  The names used are removed from *rest*."""
    names = [token, *takewhile(lambda t: isinstance(t, str), rest)]
    for n in range(len(names), 1, -1):
        if (key := ".".join(map(str, names[:n]))) in current:
            del rest[: n - 1]
            return key
    return token


def format_missing_key_message(key: str, current: dict[str, Any]) -> str:
    """Build a helpful error message listing available keys when ``key`` is missing.

    Args:
        key: The missing key that was requested.
        current: The dict that was searched.

    Returns:
        A human-readable error string.
    """
    keys = sorted(str(k) for k in current.keys())

    if not keys:
        return f"No such key: {key!r}. Current object has no keys."

    preview = ", ".join(keys[:24])
    if len(keys) > 24:
        preview += ", ..."

    return f"No such key: {key!r}. Available keys: {preview}"


def parse_query(query: str) -> list[str | int]:
    """Parse a query string into a sequence of string (key) and integer (index) tokens.

    Args:
        query: A query path starting with ``"."``.

    Returns:
        Ordered list of tokens to traverse.

    Raises:
        ValueError: On invalid query syntax.
    """
    tokens: list[str | int] = []
    i = 0

    while i < len(query):
        ch = query[i]

        if ch == ".":
            i += 1

            if i < len(query) and query[i] in ("'", '"'):
                key, i = parse_quoted(query, i)
                tokens.append(key)
                continue

            start = i

            while i < len(query) and query[i] not in ".[":
                i += 1

            if i > start:
                tokens.append(query[start:i])

            continue

        if ch == "[":
            token, i = parse_bracket(query, i)
            tokens.append(token)
            continue

        raise ValueError(f"Invalid query syntax at column {i + 1}: {query!r}")

    return tokens


def parse_bracket(query: str, i: int) -> tuple[str | int, int]:
    """Parse a bracket expression ``[...]`` starting at position ``i``.

    Args:
        query: The full query string.
        i: Index of the opening ``[``.

    Returns:
        A ``(token, next_index)`` pair where ``token`` is a string key or integer index.

    Raises:
        ValueError: On malformed bracket expressions.
    """
    assert query[i] == "["
    j = i + 1

    if j >= len(query):
        raise ValueError(f"Unclosed bracket in query: {query!r}")

    if query[j] in ("'", '"'):
        key, j = parse_quoted(query, j)
        if j >= len(query) or query[j] != "]":
            raise ValueError(f"Expected closing bracket in query: {query!r}")
        return key, j + 1

    match = re.match(r"-?\d+", query[j:])
    if match:
        value = int(match.group(0))
        j += len(match.group(0))

        if j >= len(query) or query[j] != "]":
            raise ValueError(f"Expected closing bracket in query: {query!r}")

        return value, j + 1

    raise ValueError(f"Invalid bracket expression in query: {query!r}")


def parse_quoted(query: str, i: int) -> tuple[str, int]:
    """Parse a quoted key starting at the quote character at position ``i``.

    Backslash escapes the next character.

    Returns:
        A ``(key, next_index)`` pair, ``next_index`` pointing past the closing quote.

    Raises:
        ValueError: On an unterminated key or trailing backslash.
    """
    quote = query[i]
    j = i + 1
    chars: list[str] = []

    while j < len(query):
        ch = query[j]

        if ch == "\\":
            if j + 1 >= len(query):
                raise ValueError(f"Invalid escape in query: {query!r}")
            chars.append(query[j + 1])
            j += 2
            continue

        if ch == quote:
            return "".join(chars), j + 1

        chars.append(ch)
        j += 1

    raise ValueError(f"Unclosed quoted key in query: {query!r}")


# -------------------------------------------------------------------------
# Query path formatting / listing
# -------------------------------------------------------------------------


def display_query_prefix(query: str) -> str:
    """Strip the leading dot from a query string for display purposes.

    Args:
        query: A query path (may start with ``"."``).

    Returns:
        The query without its leading dot, or ``""`` for the root.
    """
    query = query.strip()

    if not query or query == ".":
        return ""

    return query[1:] if query.startswith(".") else query


def join_query_path(prefix: str, key: str) -> str:
    """Append ``key`` to ``prefix`` using the appropriate separator.

    Simple alphanumeric keys use dot notation; others are quoted jq-style
    (``prefix."key.with.dots"``).

    Args:
        prefix: Existing query path prefix.
        key: Key to append.

    Returns:
        Combined query path string.
    """
    if not is_simple_query_key(key):
        escaped = key.replace("\\", "\\\\").replace('"', '\\"')
        key = f'"{escaped}"'

    return f"{prefix}.{key}" if prefix else key


def is_simple_query_key(key: str) -> bool:
    """Return ``True`` if ``key`` can be written with dot notation (no brackets needed).

    Args:
        key: Key to test.

    Returns:
        ``True`` for identifiers matching ``[A-Za-z_][A-Za-z0-9_-]*``.
    """
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key))


def list_json_object_paths(data: Any, query: str) -> list[str]:
    """List immediate child object paths below a JSON query point.

    Scalar children are intentionally omitted. This is intended as a discovery
    helper, not a complete JSON path enumerator.
    """
    selected = query_json(data, query)

    if not isinstance(selected, dict):
        return []

    prefix = display_query_prefix(query)

    rows: list[str] = []
    for key, value in sorted(selected.items(), key=lambda item: str(item[0])):
        if isinstance(value, dict):
            rows.append(join_query_path(prefix, str(key)))

    return rows


def print_query_paths(paths: list[str]) -> None:
    """Print each path in ``paths`` on its own line.

    Args:
        paths: List of query path strings to print.
    """
    for path in paths:
        print(path)


def print_json(data: Any, *, terse: bool = False) -> None:
    """Print ``data`` as JSON to stdout.

    Args:
        data: JSON-serializable object.
        terse: If ``True``, use compact separators; otherwise indent with 2 spaces.
    """
    data = finite(data)
    if terse:
        json.dump(data, sys.stdout, separators=(",", ":"))
    else:
        json.dump(data, sys.stdout, indent=2)
    sys.stdout.write("\n")


# -------------------------------------------------------------------------
# Skill helpers
# -------------------------------------------------------------------------


def is_skill_object(data: Any) -> bool:
    """Return ``True`` if ``data`` looks like a skill JSON object.

    A skill object is a dict with string fields ``name``, ``description``,
    and ``body``.

    Args:
        data: Value to test.

    Returns:
        ``True`` if ``data`` matches the skill object schema.
    """
    return (
        isinstance(data, dict)
        and isinstance(data.get("name"), str)
        and isinstance(data.get("description"), str)
        and isinstance(data.get("body"), str)
    )


def iter_skill_objects(data: Any, *, prefix: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(query_path, skill_object)`` pairs below ``data``."""
    if is_skill_object(data):
        yield prefix, data
        return

    if not isinstance(data, dict):
        return

    for key, value in data.items():
        child_prefix = join_query_path(prefix, str(key))
        yield from iter_skill_objects(value, prefix=child_prefix)


def skill_to_markdown(skill: dict[str, Any]) -> str:
    """Convert a skill JSON object back to SKILL.md-style Markdown."""
    body = skill.get("body", "")

    if not isinstance(body, str):
        raise ValueError("Skill object must contain a string field: body")

    frontmatter = {key: value for key, value in skill.items() if key != "body"}

    name = frontmatter.get("name")
    description = frontmatter.get("description")

    if not isinstance(name, str) or not name:
        raise ValueError("Skill object must contain a non-empty string field: name")

    if not isinstance(description, str):
        raise ValueError("Skill object must contain a string field: description")

    frontmatter_text = yaml.safe_dump(
        frontmatter, sort_keys=False, allow_unicode=True, default_flow_style=False
    ).rstrip()

    markdown = f"---\n{frontmatter_text}\n---\n\n{body}"

    if not markdown.endswith("\n"):
        markdown += "\n"

    return markdown


def write_skill_markdown(selector: str, data: Any, path: Path) -> None:
    """Write selected skill data as Markdown.

    If ``data`` is a single skill object, ``path`` is treated as a file unless it
    already exists as a directory.

    If ``data`` is a subtree containing multiple skill objects, ``path`` is
    treated as an output directory and namespace directories are preserved.
    """
    if is_skill_object(data):
        output = path

        if output.exists() and output.is_dir():
            output = output / f"{data['name']}.md"

        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(skill_to_markdown(data), encoding="utf-8")
        return

    skills = list(iter_skill_objects(data, prefix=display_query_prefix(selector)))

    if not skills:
        raise ValueError("Selected skill query does not contain any skill objects")

    if path.exists() and not path.is_dir():
        raise ValueError(
            "Selected skill query resolved to a subtree, so --markdown PATH must be a directory"
        )

    path.mkdir(parents=True, exist_ok=True)

    for query_path, skill in skills:
        parts = [str(part) for part in parse_query("." + query_path)] if query_path else []
        if not parts:
            parts = [skill["name"]]

        output_dir = path.joinpath(*parts[:-1])
        output_dir.mkdir(parents=True, exist_ok=True)

        output = output_dir / f"{skill['name']}.md"
        output.write_text(skill_to_markdown(skill), encoding="utf-8")
