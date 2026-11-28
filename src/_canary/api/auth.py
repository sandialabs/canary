# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Who sent a request, and what they may do.

A transport *authenticates* a caller and hands :func:`~_canary.api.dispatch.accept` a
:class:`Principal`; ``accept`` *authorizes* it for the route.  The file binding
authenticates by the uid owning the inbox file (:func:`peer_principal`; the kernel
vouches for it); an HTTP binding will authenticate a bearer token into the same type.

Scopes: ``read`` (read routes), ``work`` (work routes: running tests, which are code, so
``work`` is the right to run code as the server's user; it includes ``read``) and
``admin`` (everything, including what the server's operator does).  The server's own user has every scope;
anyone else has the scopes ``server:principals`` grants them::

    server:
      principals:
        alice: [read, work]     # a user name
        "1002": [read]          # a uid
        "@team": [read]         # every member of a group

A caller with no scope is not admitted (``401``); one lacking the route's scope gets
``403``.  A caller who is not an admin names their requests in their own
:attr:`Principal.namespace` (``u1002~nightly-1``), so no caller can take another's ids.
"""

import dataclasses
import grp
import os
import pwd
import re
from typing import Literal

Scope = Literal["read", "work", "admin"]
SCOPES: tuple[Scope, ...] = ("read", "work", "admin")
ALL_SCOPES: frozenset[str] = frozenset(SCOPES)


@dataclasses.dataclass(frozen=True)
class Principal:
    """An authenticated caller."""

    #: How results and logs name the caller (a user name, or a uid without one).
    name: str
    scopes: frozenset[str] = frozenset()
    #: The caller's uid, when the transport knows it (the file binding).
    uid: int | None = None
    method: Literal["peer-uid", "token"] = "peer-uid"

    def may(self, scope: str) -> bool:
        """True if the principal holds *scope* (``admin`` holds them all, ``work`` ``read``)."""
        if scope in self.scopes or "admin" in self.scopes:
            return True
        return scope == "read" and "work" in self.scopes

    @property
    def admitted(self) -> bool:
        return bool(self.scopes)

    @property
    def namespace(self) -> str:
        """The prefix (before ``~``) of this caller's request ids, unless they are an admin."""
        if self.uid is not None:
            return f"u{self.uid}"
        return "p" + re.sub(r"[^A-Za-z0-9-]", "-", self.name)

    @property
    def key(self) -> str:
        """Identifies the caller across requests (who submitted a request it may cancel)."""
        return f"uid:{self.uid}" if self.uid is not None else f"{self.method}:{self.name}"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "scopes": sorted(self.scopes),
            "uid": self.uid,
            "method": self.method,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Principal":
        return cls(
            name=data["name"],
            scopes=frozenset(data.get("scopes", ())),
            uid=data.get("uid"),
            method=data.get("method", "peer-uid"),
        )


def server_uid() -> int:
    """The uid the server runs as: its user has every scope."""
    return os.geteuid()


def peer_principal(uid: int) -> Principal:
    """The principal owning uid *uid*, with the scopes the server's policy grants it."""
    try:
        entry: pwd.struct_passwd | None = pwd.getpwuid(uid)
    except KeyError:
        entry = None
    name = entry.pw_name if entry is not None else str(uid)
    if uid == server_uid():
        return Principal(name, ALL_SCOPES, uid)
    return Principal(name, frozenset(_granted(uid, entry)), uid)


def still_may(stored: dict | None, scope: str) -> bool:
    """True if the current policy still grants *scope* to a principal stored with a request.

    A request may wait in the queue while the policy changes: a uid is looked up again.
    A request stored without a principal may not.
    """
    if not stored:
        return False
    if stored.get("method") == "peer-uid" and stored.get("uid") is not None:
        return peer_principal(int(stored["uid"])).may(scope)
    return Principal.from_dict(stored).may(scope)


def _granted(uid: int, entry: "pwd.struct_passwd | None") -> set[str]:
    from .. import config

    scopes: set[str] = set()
    for key, granted in (config.get("server:principals") or {}).items():
        key = str(key)
        if key.startswith("@"):
            matches = entry is not None and _in_group(entry, key[1:])
        else:
            matches = key == str(uid) or (entry is not None and key == entry.pw_name)
        if matches:
            scopes.update(granted)
    return scopes


def _in_group(entry: "pwd.struct_passwd", group: str) -> bool:
    try:
        g = grp.getgrnam(group)
    except KeyError:
        return False
    return entry.pw_gid == g.gr_gid or entry.pw_name in g.gr_mem


def shared() -> bool:
    """True if the policy admits anyone besides the server's user (``server:principals``)."""
    from .. import config

    return bool(config.get("server:principals"))
