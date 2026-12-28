# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""JSON encoding/decoding helpers with custom type support and safe I/O.

Provides ``Encoder`` (handles ``Path``, ``tuple``, and ``__serialize__``
objects), ``object_hook`` for deserialization, and higher-level helpers
``safesave``/``safeload`` for atomic file I/O and race-condition resilience.
"""

import functools
import importlib
import json
import json.decoder
import math
import os
import time
import uuid
from pathlib import Path
from typing import Any

from .filesystem import mkdirp
from .string import pluralize

JSONDecodeError = json.decoder.JSONDecodeError

__all__ = ["JSONDecodeError", "dump", "dumps", "dumps_min", "finite", "load", "loads", "try_loads"]


class Encoder(json.JSONEncoder):
    """Custom JSON encoder that handles ``Path``, ``tuple``, NumPy scalars and arrays, and
    ``__serialize__`` objects.

    Objects with a ``__serialize__`` method are encoded as dicts with a
    ``__type__`` key so they can be reconstructed by ``object_hook``.
    """

    def default(self, o: Any):
        """Encode non-standard types to JSON-safe values.

        Args:
            o: Object to encode.

        Returns:
            A JSON-serializable representation of ``o``.
        """
        if isinstance(o, Path):
            return str(o.as_posix())
        elif type(o).__module__ == "numpy" and hasattr(o, "tolist"):
            # numpy.bool and numpy.int64 are not Python bool/int (numpy.float64 is a float);
            # tolist() gives the Python scalar, or a list for an array.  numpy is not imported.
            return o.tolist()
        elif isinstance(o, tuple):
            return list(o)
        elif hasattr(o, "__serialize__"):
            serialized = o.__serialize__()
            # If __serialize__ returns a plain scalar (str, int, etc.) emit it directly
            # without wrapping in a __type__ envelope.
            if not isinstance(serialized, dict):
                return serialized
            data = dict(serialized)
            data["__type__"] = f"{o.__class__.__module__}::{o.__class__.__qualname__}"
            return data
        return json.JSONEncoder.default(self, o)


# ``__type__`` tags of classes that moved, as written by older versions of Canary.
_RENAMED_TYPES = {
    "_canary.execution.testexec::ExecutionSpace": "_canary.core.execspace::ExecutionSpace",
    "_canary.view::ViewSettings": "_canary.workspace.view::ViewSettings",
    "_canary.view::ResultsView": "_canary.workspace.view::ResultsView",
}


@functools.cache
def _load_class(class_spec: str) -> Any:
    """Import and return a class given a ``module::QualName`` specifier."""
    class_spec = _RENAMED_TYPES.get(class_spec, class_spec)
    modulename, qualname = class_spec.split("::")
    module = importlib.import_module(modulename)
    obj = module
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj


def object_hook(d: dict):
    """Reconstruct typed objects from JSON dicts that contain a ``__type__`` key.

    Args:
        d: Raw decoded dict from the JSON parser.

    Returns:
        The original typed object if ``__type__`` is present, otherwise ``d``.
    """
    class_spec = d.get("__type__")
    if class_spec is None:
        return d
    payload = dict(d)
    payload.pop("__type__")
    cls = _load_class(class_spec=class_spec)
    return cls.__deserialize__(payload)


def dump(*args, **kwargs):
    """Serialize ``obj`` to a JSON-formatted stream using ``Encoder``.

    Forwards all arguments to :func:`json.dump` with ``cls=Encoder``.
    """
    return json.dump(*args, cls=Encoder, **kwargs)


def dumps(*args, **kwargs):
    """Serialize ``obj`` to a JSON-formatted string using ``Encoder``.

    Forwards all arguments to :func:`json.dumps` with ``cls=Encoder``.
    """
    return json.dumps(*args, cls=Encoder, **kwargs)


def dumps_min(*args, **kwargs):
    """Serialize ``obj`` to a compact (no whitespace) JSON string using ``Encoder``.

    Forwards all arguments to :func:`json.dumps` with minimal separators.
    """
    return json.dumps(*args, cls=Encoder, separators=(",", ":"), **kwargs)


def finite(obj: Any) -> Any:
    """*obj* with ``None`` for each NaN and infinity in it, which JSON cannot represent:
    Python writes them as ``NaN`` and ``Infinity``, which other readers refuse."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {key: finite(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [finite(value) for value in obj]
    return obj


def load(*args, **kwargs):
    """Deserialize JSON from a stream, reconstructing typed objects via ``object_hook``.

    Forwards all arguments to :func:`json.load`.
    """
    return json.load(*args, object_hook=object_hook, **kwargs)


def loads(*args, **kwargs):
    """Deserialize JSON from a string, reconstructing typed objects via ``object_hook``.

    Forwards all arguments to :func:`json.loads`.
    """
    return json.loads(*args, object_hook=object_hook, **kwargs)


def safesave(file: str | os.PathLike[str], state: Any, *, indent: int | None = 2) -> None:
    """Atomically write ``state`` as JSON to ``file``.

    Writes to a temporary sibling file first, then renames it into place to
    avoid partial writes.

    Args:
        file: Destination file path.
        state: JSON-serializable object to write.
        indent: Indentation level passed to :func:`dump`; default 2.
    """
    safewrite(file, dumps(state, indent=indent))


def safewrite(file: str | os.PathLike[str], text: str) -> None:
    """Atomically write *text* to ``file``, as :func:`safesave` does."""
    path = os.fspath(file)
    dirname, basename = os.path.split(path)
    mkdirp(dirname)
    # A unique temp file per call: concurrent writers, whether separate processes or
    # threads of one process, must not share (and truncate) each other's temp file.
    # (mkstemp would also do, but creates the file 0600 regardless of umask.)
    tmp = os.path.join(dirname, f".{basename}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")

    try:
        with open(tmp, "x") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except FileNotFoundError:
                # A concurrent directory wipe removed the temp file already.
                pass


#: Delay before the single retry of a missing file.  Covers a rename by another
#: process that has not yet become visible on a shared filesystem.
SAFELOAD_MISSING_RETRY_DELAY: float = 0.1

#: Initial and maximum back-off between retries of an unreadable file.
SAFELOAD_INITIAL_DELAY: float = 0.05
SAFELOAD_MAX_DELAY: float = 0.5


def safeload(file: str, attempts: int = 4) -> dict[str, Any]:
    """Load a JSON file, retrying briefly to guard against concurrent write races.

    Files written by :func:`safesave` are replaced atomically, so a reader sees
    either the previous or the new complete file.  Retries therefore only cover
    what atomic replacement does not:

    * A missing file is retried once, after ``SAFELOAD_MISSING_RETRY_DELAY``
      seconds, in case a rename on a shared filesystem is not yet visible.  If
      it is still missing, :class:`FileNotFoundError` is raised.
    * A file that cannot be read or parsed (``OSError``, e.g. a stale NFS
      handle, or :class:`json.JSONDecodeError`) is retried up to ``attempts``
      times with exponential back-off, starting at ``SAFELOAD_INITIAL_DELAY``
      and capped at ``SAFELOAD_MAX_DELAY`` seconds per wait.

    Any other error (e.g. the JSON decodes but cannot be deserialized) is not
    transient and is raised immediately as :class:`FailedToLoadError`.

    Args:
        file: Path to the JSON file to load.
        attempts: Maximum number of retries after the first read.

    Returns:
        Parsed JSON object.

    Raises:
        FileNotFoundError: If the file is still missing after one retry.
        FailedToLoadError: If the file cannot be read or decoded.
    """
    delay = SAFELOAD_INITIAL_DELAY
    retried_missing = False
    last_error: BaseException | None = None
    attempt = 0
    while attempt <= attempts:
        attempt += 1
        try:
            with open(file, "r") as fh:
                return load(fh)
        except FileNotFoundError:
            # The single missing-file retry is independent of ``attempts``.
            if retried_missing:
                raise
            retried_missing = True
            attempt -= 1
            time.sleep(SAFELOAD_MISSING_RETRY_DELAY)
        except (OSError, json.JSONDecodeError) as e:
            last_error = e
            if attempt > attempts:
                break
            time.sleep(delay)
            delay = min(2.0 * delay, SAFELOAD_MAX_DELAY)
        except Exception as e:
            raise FailedToLoadError(f"Failed to load {file}: {e}") from e
    raise FailedToLoadError(
        f"Failed to load {file} after {attempt} {pluralize('attempt', attempt)}"
    ) from last_error


def try_loads(arg):
    """Attempt to deserialize ``arg`` into a python object. If the deserialization fails,
    return ``arg`` unmodified.

    """
    try:
        return loads(arg)
    except json.decoder.JSONDecodeError:
        return arg


class FailedToLoadError(Exception):
    """Raised when ``safeload`` exhausts all retry attempts."""

    pass
