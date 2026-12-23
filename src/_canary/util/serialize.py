# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Recursive serialization helper that expands objects using ``__serialize__``.

``serialize`` converts an object graph into JSON-serializable primitives,
following the same ``__serialize__``/``__type__`` protocol as ``json_helper``
but without emitting the type envelope.
"""

from pathlib import Path
from typing import Any

from .json_helper import finite


def serialize(obj: Any, *, strict: bool = False) -> Any:
    """
    Recursively expand an object into JSON-serializable primitives, by applying
    __serialize__() to objects that define it.

    Similar in spirit to dataclasses.asdict(), but uses the library's serialization
    protocol and preserves the "__type__" tag so the result can be round-tripped with
    object_hook/__deserialize__.  With *strict*, NaN and infinities, which JSON cannot
    represent, are None.

    Returns
    -------
    Any
        A structure composed only of:
          - dict[str, Any]
          - list[Any]
          - str/int/float/bool/None
    """
    if strict:
        return finite(serialize(obj))
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, Path):
        return obj.as_posix()
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [serialize(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): serialize(v) for k, v in obj.items()}
    if hasattr(obj, "__serialize__"):
        payload = dict(obj.__serialize__())
        return {k: serialize(v) for k, v in payload.items()}
    raise TypeError(f"Object of type {type(obj).__name__} is not serializable")
