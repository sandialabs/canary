# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The JSON Schemas of canary's configuration, and of the data it reads from plugins.

A configuration section is a :class:`Section`: its schema, and the conversion of a valid
value (durations to seconds, defaults filled in) that :func:`validate_config` applies.
:data:`sections` holds canary's own; ``config.add_section`` adds a plugin's.
"""

import copy
import dataclasses
import math
import os
import re
from collections.abc import Callable
from typing import Any

from ..util import logging
from ..util.schema import BOOLEAN
from ..util.schema import DURATION
from ..util.schema import LOG_LEVEL
from ..util.schema import SchemaError
from ..util.schema import boolean
from ..util.schema import duration
from ..util.schema import log_level
from ..util.schema import validate

logger = logging.get_logger(__name__)


@dataclasses.dataclass(frozen=True)
class Section:
    """A configuration section: the JSON Schema of its value, and the value's conversion.

    *normalize* takes a valid value (a copy) and returns the setting's; without it, the
    setting is the value.
    """

    schema: dict[str, Any]
    normalize: Callable[[Any], Any] | None = None


def strict_object(properties: dict[str, Any], **keywords: Any) -> dict[str, Any]:
    """The schema of a mapping with only the keys of *properties*."""
    return {"type": "object", "properties": properties, "additionalProperties": False, **keywords}


ANY_MAPPING: dict[str, Any] = {"type": "object"}
STRING_MAP: dict[str, Any] = {"type": "object", "additionalProperties": {"type": "string"}}

# -------------------------------------------------------------------------
# The configuration sections
# -------------------------------------------------------------------------

ENVIRONMENT = strict_object(
    {
        "set": {"type": ["object", "null"], "additionalProperties": {"type": "string"}},
        "unset": {"type": "array", "items": {"type": "string"}},
        "prepend-path": {"type": ["object", "null"], "additionalProperties": {"type": "string"}},
        "append-path": {"type": ["object", "null"], "additionalProperties": {"type": "string"}},
    }
)

default_view = {"name": "TestResults", "mode": "symlink", "when": "auto", "only": "all"}
view_choices = {
    "mode": ["symlink", "hardlink", "copy"],
    "when": ["auto", "live", "always", "on_success", "on_failure", "never"],
    "only": ["failed", "passed", "not_pass", "all"],
}

WORKSPACE = strict_object(
    {
        "view": strict_object(
            {
                "name": {
                    "type": "string",
                    "pattern": f"^[^{re.escape(os.pathsep)}]*$",
                    "default": default_view["name"],
                },
                **{
                    key: {"enum": choices, "default": default_view[key]}
                    for key, choices in view_choices.items()
                },
            },
            default=default_view,
        )
    }
)


def _workspace(value: dict[str, Any]) -> dict[str, Any]:
    return {**value, "view": {**default_view, **value.get("view", {})}}


PLUGIN = strict_object({"name": {"type": "string"}, "path": {"type": "string"}}, required=["name"])
PLUGINS: dict[str, Any] = {"type": "array", "items": {"anyOf": [{"type": "string"}, PLUGIN]}}

CONSOLE_STYLE = strict_object(
    {
        "name": {"enum": ["short", "long"]},
        "live": BOOLEAN,
        "live_columns": {"type": "string"},
        "progress_interval": DURATION,
    }
)


def _console_style(value: dict[str, Any]) -> dict[str, Any]:
    if "live" in value:
        value["live"] = boolean(value["live"])
    if "progress_interval" in value:
        value["progress_interval"] = duration(value["progress_interval"])
    return value


def _timeout(value: dict[str, Any]) -> dict[str, float]:
    timeouts = {key: duration(t) for key, t in value.items()}
    for key, t in timeouts.items():
        if t <= 0 and not (key == "session" and t == -1):
            raise ValueError(f"{key} must be > 0, got {value[key]}")
    if timeouts.get("multiplier") == math.inf:
        raise ValueError("multiplier must be finite")
    return timeouts


sections: dict[str, Section] = {
    "debug": Section(BOOLEAN, boolean),
    "log_level": Section(LOG_LEVEL, log_level),
    "no_pager": Section(BOOLEAN, boolean),
    "workspace": Section(WORKSPACE, _workspace),
    "plugins": Section(PLUGINS),
    "environment": Section(ENVIRONMENT),
    "timeout": Section({"type": "object", "additionalProperties": DURATION}, _timeout),
    "cache": Section(strict_object({"dir": {"type": ["string", "null"]}})),
    "console_style": Section(CONSOLE_STYLE, _console_style),
    "copy_all_resources": Section(BOOLEAN, boolean),
    "parsing_policy": Section({"enum": ["pedantic", "permissive", None]}),
    "paths": Section(
        strict_object(
            {
                "remap": {
                    "type": "array",
                    "items": strict_object(
                        {"from": {"type": "string"}, "to": {"type": "string"}},
                        required=["from", "to"],
                    ),
                }
            }
        )
    ),
    "system": Section(ANY_MAPPING),
    "aliases": Section(STRING_MAP),
}


def validate_config(data: Any) -> dict[str, Any]:
    """The settings *data* gives, valid and converted; raises :class:`SchemaError`.

    A ``run`` section is read at its settings' new paths.  A section no one has added is
    left out: it may be that of a plugin not loaded (yet).
    """
    data = migrate_run_section(data)
    if not isinstance(data, dict):
        raise SchemaError(f"the configuration must be a mapping, not {data!r}")
    settings: dict[str, Any] = {}
    for name, value in data.items():
        if (section := sections.get(name)) is None:
            continue
        validate(value, section.schema, where=name)
        value = copy.deepcopy(value)
        if section.normalize is not None:
            try:
                value = section.normalize(value)
            except ValueError as e:
                raise SchemaError(f"{name}: {e}") from None
        settings[name] = value
    return settings


#: Paths of the dissolved ``run`` section and the paths that replace them.
MOVED_PATHS = {"run:timeout": "timeout", "run:cache": "cache"}

_warned: set[str] = set()


def _deprecated(old: str, message: str) -> None:
    if old not in _warned:
        _warned.add(old)
        from ..util.deprecation import deprecated

        deprecated(old, message)


def moved_path(path: str) -> str:
    """*path*, with a prefix in :data:`MOVED_PATHS` replaced (with a warning) by its new one."""
    for old, new in MOVED_PATHS.items():
        if path == old or path.startswith(f"{old}:"):
            _deprecated(old, f"use {new}")
            return new + path[len(old) :]
    return path


def migrate_run_section(data: Any) -> Any:
    """*data*, with the settings of a ``run`` section moved to where they now live.

    ``run:timeout`` and ``run:cache`` become ``timeout`` and ``cache``; a setting given at
    both paths keeps the new path's value.  ``run:default_tag`` is dropped.
    """
    if not isinstance(data, dict) or "run" not in data:
        return data
    data = dict(data)
    run = data.pop("run")
    if not isinstance(run, dict):
        raise SchemaError(f"run: expected a mapping, got {run!r}")
    for key, value in run.items():
        if key in ("timeout", "cache"):
            _deprecated(f"run:{key}", f"use {key}")
            current = data.get(key)
            if isinstance(value, dict) and isinstance(current, dict):
                value = {**value, **current}
            elif current is not None:
                value = current
            data[key] = value
        elif key == "default_tag":
            _deprecated("run:default_tag", "it is ignored; a run without a path runs every test")
        else:
            raise SchemaError(f"run:{key} is not a configuration setting")
    return data


TESTPATHS = strict_object(
    {
        "description": {"type": "string"},
        "testpaths": {
            "type": "array",
            "items": strict_object(
                {
                    "root": {"type": "string"},
                    "paths": {"type": ["array", "null"], "items": {"type": "string"}},
                },
                required=["root"],
            ),
        },
    },
    required=["testpaths"],
)


# -------------------------------------------------------------------------
# CANARY_* environment variables
# -------------------------------------------------------------------------

ENVIRONMENT_VARIABLES: dict[str, Any] = {
    "type": "object",
    "properties": {
        "CANARY_DEBUG": BOOLEAN,
        "CANARY_LOG_LEVEL": LOG_LEVEL,
        "CANARY_PLUGINS": {"type": "string"},
    },
    "patternProperties": {r"^CANARY_TIMEOUT_\w+$": DURATION},
}


def environment_settings(variables: dict[str, str]) -> dict[str, Any]:
    """The settings the ``CANARY_*`` *variables* give; raises :class:`SchemaError`.

    ``CANARY_TIMEOUT_<KEY>`` sets ``timeout:<key>`` and ``CANARY_<NAME>`` sets ``<name>``.
    Variables that set nothing are left out.
    """
    validate(variables, ENVIRONMENT_VARIABLES)
    settings: dict[str, Any] = {}
    for var, value in variables.items():
        name = var[len("CANARY_") :].lower()
        if var == "CANARY_DEBUG":
            settings["debug"] = boolean(value)
        elif var == "CANARY_LOG_LEVEL":
            settings["log_level"] = log_level(value)
        elif var == "CANARY_PLUGINS":
            settings["plugins"] = [p.strip() for p in value.split(",") if p.strip()]
        elif re.match(r"^CANARY_TIMEOUT_\w+$", var):
            settings.setdefault("timeout", {})[name.partition("_")[2]] = duration(value)
    return settings


# -------------------------------------------------------------------------
# Learn capability / skill provider schemas
# -------------------------------------------------------------------------

NON_EMPTY_STRING: dict[str, Any] = {"type": "string", "pattern": r"\S"}

#: Provider namespaces are top-level query path components (``core.overview``,
#: ``hpc.batching``), so their characters are kept to those that keep selectors plain.
LEARN_NAMESPACE: dict[str, Any] = {"type": "string", "pattern": r"^\s*[A-Za-z0-9_-]+\s*$"}

SKILL: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": NON_EMPTY_STRING,
        "description": NON_EMPTY_STRING,
        "body": {"type": "string"},
    },
    "required": ["name", "description", "body"],
}

CAPABILITIES_PROVIDER = strict_object(
    {"schema_version": NON_EMPTY_STRING, "namespace": LEARN_NAMESPACE, "capabilities": ANY_MAPPING},
    required=["schema_version", "namespace", "capabilities"],
)

SKILLS_PROVIDER = strict_object(
    {
        "schema_version": NON_EMPTY_STRING,
        "namespace": LEARN_NAMESPACE,
        "skills": {"type": "object", "additionalProperties": SKILL},
    },
    required=["schema_version", "namespace", "skills"],
)
