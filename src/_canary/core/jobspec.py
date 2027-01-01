# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import dataclasses
import hashlib
import itertools
import math
import os
import re
import stat
import string
import sys
import threading
from functools import cached_property
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Iterable
from typing import Literal
from typing import MutableSequence
from typing import TextIO

from .. import config
from ..util import cpu_count
from ..util import layout
from ..util import logging
from ..util.string import stringify
from ..util.time import time_in_seconds

if TYPE_CHECKING:
    from .status import Status

logger = logging.get_logger(__name__)
select_sygil = "/"


@dataclasses.dataclass
class Asset:
    src: Path
    dst: str | None
    action: Literal["copy", "link", "none"]

    def __serialize__(self) -> dict[str, Any]:
        return {"src": self.src, "dst": self.dst, "action": self.action}

    @classmethod
    def __deserialize__(cls, d: dict) -> "Asset":
        src = Path(d.pop("src"))
        return cls(src=src, **d)


@dataclasses.dataclass(frozen=True, slots=True)
class BaselineCopyAction:
    src: Path
    dst: str
    kind: Literal["copy"] = dataclasses.field(default="copy", init=False)

    def __serialize__(self) -> dict[str, Any]:
        return {"src": self.src, "dst": self.dst}

    @classmethod
    def __deserialize__(cls, d: dict[str, Any]) -> "BaselineCopyAction":
        return cls(src=Path(d["src"]), dst=d["dst"])


@dataclasses.dataclass(frozen=True, slots=True)
class BaselineScriptAction:
    script: list[str] = dataclasses.field(default_factory=list)
    kind: Literal["script"] = dataclasses.field(default="script", init=False)

    def __post_init__(self) -> None:
        if not self.script:
            raise TypeError("BaselineScriptAction requires non-empty script")

    def __serialize__(self) -> dict[str, Any]:
        return {"script": self.script}

    @classmethod
    def __deserialize__(cls, d: dict[str, Any]) -> "BaselineScriptAction":
        return cls(script=list(d["script"]))


BaselineAction = BaselineCopyAction | BaselineScriptAction


@dataclasses.dataclass(frozen=True)
class Artifact:
    pattern: str
    when: Literal["always", "never", "on_failure", "on_success"] = "always"

    def __eq__(self, o):
        if isinstance(o, Artifact):
            return (o.pattern, o.when) == (self.pattern, self.when)
        return NotImplemented

    def active(self, status: "Status") -> bool:
        from .status import Category

        if self.when == "never":
            return False
        elif self.when == "always":
            return True
        elif self.when == "on_failure":
            return status.category is Category.FAIL
        elif self.when == "on_success":
            return status.category is Category.PASS
        return True

    def __serialize__(self) -> dict[str, Any]:
        return {"pattern": self.pattern, "when": self.when}

    @classmethod
    def __deserialize__(cls, d: dict) -> "Artifact":
        return cls(**d)


UPSTREAM_REASON = "Skip upstream specs"
#: The start of the mask reason of a job whose file no longer exists.
STALE_REASON = "stale"


@dataclasses.dataclass(frozen=True)
class Mask:
    value: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.value and not self.reason:
            raise TypeError("Mask(True) requires a reason")
        elif not self.value and self.reason:
            raise TypeError(f"Mask(False) not compatible with reason {self.reason!r}")

    def __bool__(self) -> bool:
        return self.value

    def __serialize__(self) -> dict[str, Any]:
        return {"value": self.value, "reason": self.reason}

    @classmethod
    def __deserialize__(cls, d: dict) -> "Mask":
        return cls(**d)

    @classmethod
    def masked(cls, reason: str) -> "Mask":
        return cls(True, reason)

    @classmethod
    def unmasked(cls) -> "Mask":
        return cls(False, None)

    @classmethod
    def upstream(cls) -> "Mask":
        """Not run, but its existing results feed the dependents that do run."""
        return cls(True, UPSTREAM_REASON)

    @property
    def is_upstream(self) -> bool:
        return self.value and self.reason == UPSTREAM_REASON

    @property
    def is_stale(self) -> bool:
        """Masked because the job's file no longer exists."""
        return self.value and (self.reason or "").startswith(STALE_REASON + ":")


@dataclasses.dataclass(slots=True)
class SpecDependency:
    spec: "JobSpec"
    when: str = "on_success"
    # What brought this edge, as KIND=VALUE (glob=PATTERN, job=NAME or tag=TAG), in
    # declaration order
    labels: list[str] = dataclasses.field(default_factory=list)

    def __serialize__(self) -> dict[str, Any]:
        # Store only the spec ID — the full spec object is stored separately in the
        # specs table and its edges in spec_deps.  _reconstruct_specs re-wires the
        # pointer after loading, so the full blob is never needed here.  A dependency
        # deserialized without that re-wiring (a job rewriting its own lock file) still
        # holds the ``{"id": ...}`` stub.
        spec_id = self.spec["id"] if isinstance(self.spec, dict) else self.spec.id
        d: dict[str, Any] = {"spec": {"id": spec_id}, "when": self.when}
        if self.labels:
            d["labels"] = list(self.labels)
        return d

    @classmethod
    def __deserialize__(cls, d: dict) -> "SpecDependency":
        return cls(**d)


NULL_PATH = Path("\0")


class UnsafeParameterError(ValueError):
    """Raised when a parameter name/value or job path could escape the session directory.

    Parameter names and values are embedded verbatim in job names, which become
    directory names under the session (``<family>.<name>=<value>``).  Values
    containing path separators, ``..`` components, or control characters would
    allow a job to run in -- and later recursively delete -- directories outside
    the workspace, so they are rejected when the spec is constructed.
    """


_UNSAFE_CHARS = re.compile(r"[\x00-\x1f\x7f/\\]")


def validate_parameter_component(
    what: str, text: str, *, family: str | None = None, standalone: bool = True
) -> None:
    """Raise :class:`UnsafeParameterError` if *text* is unsafe in a job directory name.

    Args:
        what: Description used in the error message.
        text: The string to check.
        family: Test family, for error context.
        standalone: *text* may form an entire path component by itself (e.g. the
            test family name), so ``''``, ``'.'`` and ``'..'`` are rejected too.
            Parameter values are always embedded as ``name=value`` and so only
            need the separator/control-character check.
    """
    where = f" (test {family!r})" if family else ""
    if standalone and text in ("", ".", ".."):
        raise UnsafeParameterError(
            f"Invalid {what} {text!r}{where}: must not be empty, '.' or '..'"
        )
    if m := _UNSAFE_CHARS.search(text):
        bad = m.group(0)
        desc = {"/": "'/'", "\\": "'\\'"}.get(bad, f"control character {bad!r}")
        raise UnsafeParameterError(
            f"Invalid {what} {text!r}{where}: {desc} is not allowed because parameter names "
            "and values are used to construct the job's execution directory"
        )


def validate_parameters(parameters: dict[str, Any], *, family: str | None = None) -> None:
    """Validate that parameter names and (stringified) values are safe path components."""
    for key, value in parameters.items():
        validate_parameter_component("parameter name", str(key), family=family)
        validate_parameter_component(
            f"value for parameter {key!r}", stringify(value), family=family, standalone=False
        )


def validate_relative_path(what: str, path: "Path | str", *, family: str | None = None) -> Path:
    """Ensure *path* is a relative path that stays within its parent directory."""
    p = path if isinstance(path, Path) else Path(path)
    where = f" (test {family!r})" if family else ""
    text = str(path)
    if p.is_absolute() or text.startswith(("/", "\\")):
        raise UnsafeParameterError(f"Invalid {what} {text!r}{where}: must be a relative path")
    parts = p.parts
    if ".." in parts or ("\\" in text and ".." in Path(text.replace("\\", "/")).parts):
        raise UnsafeParameterError(f"Invalid {what} {text!r}{where}: '..' is not allowed")
    if _UNSAFE_CHARS.search(text.replace("/", "")):
        raise UnsafeParameterError(f"Invalid {what} {text!r}{where}: contains control characters")
    if parts in ((), (".",)):
        raise UnsafeParameterError(f"Invalid {what} {text!r}{where}: must not be empty")
    return p


@dataclasses.dataclass
class JobSpec:
    # The scan root the job was first collected from in its workspace (kept by later
    # collections, see generation.generate.keep_stored_files); not the ID's anchor
    file_root: Path
    # The path to the test file relative to `file_root`
    file_path: Path
    id: str = ""
    family: str = ""
    stdout: str = "canary-out.txt"
    stderr: str | None = None  # combine stdout/stderr by default
    dependencies: MutableSequence[SpecDependency] = dataclasses.field(default_factory=list)
    parameters: dict[str, Any] = dataclasses.field(default_factory=dict)
    attributes: dict[str, Any] = dataclasses.field(default_factory=dict)
    keywords: list[str] = dataclasses.field(default_factory=list)
    assets: list[Asset] = dataclasses.field(default_factory=list)
    baseline: list[BaselineAction] = dataclasses.field(default_factory=list)
    artifacts: list[Artifact] = dataclasses.field(default_factory=list)
    exclusive: bool = False
    timeout: float = -1.0
    xstatus: int = 0
    preload: str | None = None
    modules: list[str] | None = None
    rcfiles: list[str] | None = None
    owners: list[str] | None = None
    environment: dict[str, str | None] = dataclasses.field(default_factory=dict)
    meta_parameters: dict[str, Any] = dataclasses.field(default_factory=dict)
    command: list[str] = dataclasses.field(default_factory=list)
    mask: Mask = dataclasses.field(default_factory=Mask.unmasked)
    options: list[str] | None = None
    #: A job canary makes to run others (a backend's batch), in sessions whose ``parent`` it
    #: is: it runs like any job, but is reported as the jobs of those sessions.
    launches: bool = False

    exec_path: Path = dataclasses.field(default=NULL_PATH)
    view_path: Path = dataclasses.field(default=NULL_PATH)

    def __post_init__(self) -> None:
        self.family = self.family or self.file.stem
        validate_parameter_component("test name", self.family)
        validate_parameters(self.parameters, family=self.family)
        self.options = normalize_options(self.options)
        validate_options(self.options, family=self.family)
        if not self.id:
            self.id = build_spec_id(self.family, self.file, **self.id_parameters())
        else:
            validate_spec_id(self.id)
        # Explicit exec/view paths (from generators or plugins) must be relative and
        # free of '..'.  Derived defaults come from the test file's location,
        # which is trusted; they are made relative to file_root when possible.
        if self.exec_path == NULL_PATH:
            self.exec_path = self._default_job_path()
        else:
            self.exec_path = validate_relative_path("exec_path", self.exec_path, family=self.family)
        if self.view_path == NULL_PATH:
            self.view_path = self._default_job_path()
        else:
            self.view_path = validate_relative_path("view_path", self.view_path, family=self.family)
        self.timeout = job_timeout(self.timeout, self.keywords)

    def with_file(self, file_root: Path, file_path: Path) -> "JobSpec":
        """This spec with its file named from *file_root*; default exec and view paths follow."""
        default = self._default_job_path()
        return dataclasses.replace(
            self,
            file_root=file_root,
            file_path=file_path,
            exec_path=NULL_PATH if self.exec_path == default else self.exec_path,
            view_path=NULL_PATH if self.view_path == default else self.view_path,
        )

    @property
    def short_id(self) -> str:
        return short_id(self.id)

    @property
    def exec_dir(self) -> Path:
        """The job's directory relative to its session.

        That is :attr:`exec_path` under the :func:`options_dirname` of the job's options.
        Names and reports use :attr:`exec_path`.
        """
        if variant := options_dirname(self.options):
            return Path(variant) / self.exec_path
        return self.exec_path

    @property
    def view_dir(self) -> Path:
        """The job's entry in the results view, :attr:`view_path` placed as :attr:`exec_dir` is."""
        if variant := options_dirname(self.options):
            return Path(variant) / self.view_path
        return self.view_path

    def _default_job_path(self) -> Path:
        parent = self.file_path.parent
        if parent.is_absolute():
            try:
                parent = parent.relative_to(self.file_root)
            except ValueError:
                pass
        return parent / self.name

    def __hash__(self) -> int:
        return hash(self.id)

    def __serialize__(self) -> dict[str, Any]:
        return {
            "file_root": self.file_root,
            "file_path": self.file_path,
            "id": self.id,
            "family": self.family,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "dependencies": list(self.dependencies),
            "parameters": self.parameters,
            "attributes": self.attributes,
            "keywords": self.keywords,
            "assets": self.assets,
            "baseline": self.baseline,
            "artifacts": self.artifacts,
            "exclusive": self.exclusive,
            "timeout": self.timeout,
            "xstatus": self.xstatus,
            "preload": self.preload,
            "modules": self.modules,
            "rcfiles": self.rcfiles,
            "owners": self.owners,
            "environment": self.environment,
            "meta_parameters": self.meta_parameters,
            "command": self.command,
            "mask": self.mask,
            "options": self.options,
            # Only where set, so that other specs serialize, and hash, as before.
            **({"launches": True} if self.launches else {}),
            "exec_path": self.exec_path,
            "view_path": self.view_path,
        }

    @classmethod
    def __deserialize__(cls, d: dict) -> "JobSpec":
        root = Path(d.pop("file_root"))
        path = Path(d.pop("file_path"))
        exec_path = Path(d.pop("exec_path"))
        view_path = Path(d.pop("view_path"))
        return cls(file_root=root, file_path=path, exec_path=exec_path, view_path=view_path, **d)

    def compute_resource_parameters(self) -> dict[str, int]:
        resource_types: set[str] = set(config.resource_manager.types())
        p = self.parameters | self.meta_parameters
        rparameters: dict[str, int] = {}
        for key in p.keys() & (resource_types | {"nodes"}):
            value = p[key]
            if not isinstance(value, int):
                raise InvalidTypeError(key, value)
            rparameters[key] = value
        nodes = rparameters.get("nodes")
        if nodes is not None:  # nodes(N): N nodes' worth of every resource in the pool
            for rtype in resource_types:
                if (per_node := config.resource_manager.slots_per_node(rtype)) > 0:
                    rparameters[rtype] = nodes * per_node
        else:
            nodes = 1
            for rtype, count in rparameters.items():
                if rtype == "nodes":
                    continue
                if count <= 0:
                    continue
                slots_per_node = config.resource_manager.slots_per_node(rtype)
                # CPU fallback for normal local cases.
                if slots_per_node <= 0 and rtype in ("cpu", "cpus"):
                    slots_per_node = cpu_count()
                # If the resource is unknown/unavailable, leave node count alone.
                # ResourceCapacityRule / ResourcePool.accommodates() will report
                # the actual insufficiency later.
                if slots_per_node <= 0:
                    continue
                nodes = max(nodes, ceil_div(count, slots_per_node))
        rparameters["nodes"] = nodes
        # Preserve default CPU/GPU resource parameters.
        rparameters.setdefault("cpus", 1)
        rparameters.setdefault("gpus", 0)
        return rparameters

    def print(
        self,
        level: int = -1,
        file: TextIO = sys.stdout,
        indent: str = "",
        style: str = "none",
        end: bool = False,
    ):
        """Given a list of test specs, print a visual tree structure"""
        space = "    "
        branch = "│   "
        tee = "├── "
        last = "└── "

        def inner(spec: "JobSpec", prefix: str = "", level=-1):
            if not level:
                return  # 0, stop iterating
            dependencies = spec.dependencies
            pointers = [tee] * (len(dependencies) - 1) + [last]
            for pointer, dependency in zip(pointers, dependencies):
                if dependency.spec.dependencies:
                    yield prefix + pointer + dependency.spec.display_name(style=style)
                    extension = branch if pointer == tee else space
                    yield from inner(dependency.spec, prefix=prefix + extension, level=level - 1)
                else:
                    yield prefix + pointer + dependency.spec.display_name(style=style)

        file.write(f"{tee if not end else last}{indent}{self.display_name(style=style)}\n")
        stem = space if end else branch
        for line in inner(self, level=level):
            file.write(f"{stem}{indent}{line}\n")

    def id_parameters(self) -> dict[str, Any]:
        """What the ID hashes besides the family and the file: the parameters, but not the
        runtime, and the ``-o`` options the job consumed."""
        kwds = self.parameters | self.meta_parameters
        kwds.pop("runtime", None)
        if self.options:
            kwds["__consumed_options__"] = self.options
        return kwds

    def add_artifact(
        self, pattern: str, when: Literal["always", "never", "on_failure", "on_success"] = "always"
    ) -> None:
        a = Artifact(pattern=pattern, when=when)
        if a not in self.artifacts:
            self.artifacts.append(a)

    @cached_property
    def rparameters(self) -> dict[str, int]:
        return self.compute_resource_parameters()

    @cached_property
    def file(self) -> Path:
        """Path to the test specification file"""
        return self.file_root / self.file_path

    @property
    def mtime(self) -> float:
        return self.file.stat().st_mtime

    @cached_property
    def name(self) -> str:
        name = self.family
        if p := self.s_params(sep="."):
            name = f"{name}.{p}"
        return name

    @cached_property
    def fullname(self) -> str:
        return str(self.file_path.parent / self.name)

    @lru_cache
    def display_name(
        self, style: Literal["none", "rich", "legacy-color", "ansi"] = "none", resolve: bool = False
    ) -> str:
        if style == "none":
            return self.name if not resolve else self.fullname
        # In rich markup a "[" opens a tag: escape the ones in names, values and paths.
        esc = (lambda s: str(s).replace("[", "\\[")) if style == "rich" else str
        name = esc(self.family)
        if self.parameters:
            colors = ["blue", "magenta", "green", "yellow", "cyan", "red"]
            ansi = {"blue": 34, "magenta": 35, "green": 32, "yellow": 33, "cyan": 36, "red": 31}
            parts = []
            for key, color in zip(sorted(self.parameters), itertools.cycle(colors)):
                value = stringify(self.parameters[key])
                if style == "legacy-color":
                    part = f"@{color[0]}{{{key}={value}}}"
                elif style == "ansi":
                    part = f"\033[{ansi[color]}m{key}={value}\033[0m"
                else:
                    part = f"[{color}]{esc(key)}={esc(value)}[/{color}]"
                parts.append(part)
            name = f"{name}.{'.'.join(parts)}"
        if resolve:
            name = f"{esc(self.file_path.parent)}/{name}"
        return name

    def s_params(self, sep: str = ",") -> str | None:
        if self.parameters:
            parts = [f"{p}={stringify(self.parameters[p])}" for p in sorted(self.parameters.keys())]
            return sep.join(parts)
        return None

    @property
    def implicit_keywords(self) -> set[str]:
        """Implicit keywords, used for some filtering operations"""
        return {self.name, self.family, str(self.file)}

    def set_attribute(self, name: str, value: Any) -> None:
        self.attributes[name] = value

    def set_attributes(self, **kwds: Any) -> None:
        self.attributes.update(**kwds)

    def matches(self, arg: str, *, fuzzy: bool = False) -> bool:
        s = arg.strip()
        if not s:
            return False

        # Legacy: leading "/" indicates an ID prefix, but "/" is also a Unix root anchor.
        # We therefore:
        #   1) always attempt ID-prefix matching (with "/" stripped if present)
        #   2) only treat paths as matching if they resolve to *this* spec's file
        id_query = s[1:] if s.startswith(select_sygil) else s
        if id_query and self.id.startswith(id_query):
            return True

        # If arg looks like a path, allow matching by file identity
        # - absolute paths (Unix "/" anchor included)
        # - any string containing a path separator
        looks_like_path = (Path(s).is_absolute()) or ("/" in s) or ("\\" in s)
        if looks_like_path:
            p = Path(s)
            try:
                if p.exists() and p.resolve() == self.file.resolve():
                    return True
            except OSError:
                pass
            try:
                pr = self.file_root / p
                if pr.exists() and pr.resolve() == self.file.resolve():
                    return True
            except OSError:
                pass

        if s == self.fullname:
            return True

        if not fuzzy:
            return False

        if s == self.name:
            return True

        if s == self.family:
            return True

        # Suffix match on the spec file path (normalize separators for cross-platform use)
        s_posix = s.replace("\\", "/")
        if "/" in s_posix and self.file.as_posix().endswith(s_posix):
            return True

        return False


ANCHOR_MARKERS = (
    ".git",
    ".hg",
    ".jj",
    ".sl",
    ".bzr",
    "_darcs",
    ".pijul",
    ".fslckout",
    "_FOSSIL_",
    ".repo",
    ".canary-root",  # undocumented; kept so IDs anchored by it do not change
)
"""Entries marking a directory as a job ID's anchor: distributed VCS checkout roots."""


class _GlobalSpecCache:
    """Simple cache for storing reused data feeding the spec ID"""

    _key: dict[Path, Path] = {}
    """Maps the input file path to a key index (absolute path)"""

    _file_hash: dict[Path, bytes] = {}
    _repo_root: dict[Path, bytes] = {}
    _rel_repo: dict[Path, bytes] = {}
    _dir_root: dict[Path, Path] = {}
    """Maps a directory to its nearest anchor"""
    _dir_outer: dict[Path, Path | None] = {}
    """Maps a directory to its outermost anchor below the climb stops, if any"""
    _dir_workspace: dict[Path, Path | None] = {}
    """Maps a directory to the workspace root around it, if any"""
    _home: frozenset[Path] | None = None
    _lstat: dict[Path, os.stat_result | None] = {}
    _marked: dict[Path, bool] = {}
    _lock = threading.Lock()

    @classmethod
    def clear(cls) -> None:
        caches = (cls._key, cls._file_hash, cls._repo_root, cls._rel_repo, cls._dir_root)
        for cache in (*caches, cls._dir_outer, cls._dir_workspace, cls._lstat, cls._marked):
            cache.clear()
        cls._home = None

    @classmethod
    def _compute_repo_root(cls, path: Path) -> Path:
        d = path.parent
        return cls._dir_outer_root(d) or cls._dir_workspace_root(d) or cls._dir_repo_root(d)

    @classmethod
    def _dir_workspace_root(cls, d: Path) -> Path | None:
        """Nearest of *d* and its ancestors that is a workspace root (holds a ``.canary``
        workspace), or ``None``.

        A tree with no checkout is anchored at the workspace around it, so the same file has
        the same ID wherever the workspace is mounted.  Cached per directory.
        """
        try:
            return cls._dir_workspace[d]
        except KeyError:
            pass
        root: Path | None
        if (d / layout.DIRECTORY / layout.TAG).exists():
            root = d
        elif d.parent == d:
            root = None
        else:
            root = cls._dir_workspace_root(d.parent)
        cls._dir_workspace[d] = root
        return root

    @classmethod
    def _home_dirs(cls) -> frozenset[Path]:
        if cls._home is None:
            home = os.environ.get("HOME")
            cls._home = frozenset({Path(home), Path(home).resolve()}) if home else frozenset()
        return cls._home

    @classmethod
    def _dir_outer_root(cls, d: Path) -> Path | None:
        """Outermost of *d* and its ancestors holding one of :data:`ANCHOR_MARKERS`.

        Checkouts nest (a ``repo`` workspace's projects, submodules, vendored trees), and two
        nested checkouts can hold files at the same checkout-relative path; anchoring at the
        outermost one keeps their IDs apart.  The climb stops below ``$HOME`` and at mount
        points so that an unrelated checkout around the tree (a dotfiles ``.git`` in
        ``$HOME``) does not become the anchor.  ``None`` if no marker is found below the stops.
        """
        try:
            return cls._dir_outer[d]
        except KeyError:
            pass
        root: Path | None = None
        parent = d.parent
        if parent != d and parent not in cls._home_dirs() and not cls._is_mount(d):
            root = cls._dir_outer_root(parent)
        if root is None and cls._has_marker(d):
            root = d
        cls._dir_outer[d] = root
        return root

    @classmethod
    def _has_marker(cls, d: Path) -> bool:
        """Does *d* hold one of :data:`ANCHOR_MARKERS`?  From one listing of *d*, cached.

        Testing each marker is a lookup apiece, and both climbs above test the same
        directories; on a network filesystem each lookup is a round trip.
        """
        try:
            return cls._marked[d]
        except KeyError:
            pass
        try:
            names = set(os.listdir(d))
        except OSError:
            names = set()
        marked = cls._marked[d] = not names.isdisjoint(ANCHOR_MARKERS)
        return marked

    @classmethod
    def _is_mount(cls, d: Path) -> bool:
        """``os.path.ismount(d)``, from one cached ``lstat`` per directory.

        ``ismount`` stats *d* and its parent, and the climb then stats that parent again as
        the next *d*; on a network filesystem each stat is a round trip.
        """
        st, pst = cls._cached_lstat(d), cls._cached_lstat(d.parent)
        if st is None or pst is None or stat.S_ISLNK(st.st_mode):
            return False
        return st.st_dev != pst.st_dev or st.st_ino == pst.st_ino

    @classmethod
    def _cached_lstat(cls, d: Path) -> os.stat_result | None:
        try:
            return cls._lstat[d]
        except KeyError:
            pass
        try:
            st: os.stat_result | None = os.lstat(d)
        except OSError:
            st = None
        cls._lstat[d] = st
        return st

    @classmethod
    def _dir_repo_root(cls, d: Path) -> Path:
        """Nearest of *d* and its ancestors holding one of :data:`ANCHOR_MARKERS`, or ``/``.

        Cached per directory: every file in a tree would otherwise stat its way up to ``/``.
        """
        if (root := cls._dir_root.get(d)) is not None:
            return root
        if d.parent == d:
            root = d
        elif cls._has_marker(d):
            root = d
        else:
            root = cls._dir_repo_root(d.parent)
        cls._dir_root[d] = root
        return root

    @classmethod
    def populate_cache(cls, path: Path) -> Path:
        try:
            return cls._key[path]
        except KeyError:
            pass

        key = path.absolute()
        root = cls._compute_repo_root(key)
        rel = key.relative_to(root)

        with cls._lock:
            cls._repo_root[key] = str(root).encode()
            cls._rel_repo[key] = str(rel).encode()
            return cls._key.setdefault(path, key)

    @classmethod
    def file_hash(cls, path: Path) -> bytes:
        # Hashed on demand, not with the ID: only jobs that are recorded need it, and reading
        # every collected file again was seconds of collection on network filesystems.
        key = cls.populate_cache(path)
        if (digest := cls._file_hash.get(key)) is None:
            digest = hashlib.sha256(key.read_bytes()).digest()[:16].hex().encode()
            with cls._lock:
                digest = cls._file_hash.setdefault(key, digest)
        return digest

    @classmethod
    def content_hash(cls, path: Path) -> str:
        """Return the hex content hash of ``path``.

        This is no longer part of the spec ID (see ``build_spec_id``) but is
        exposed so callers can record it for staleness detection: a test whose
        ID is unchanged but whose ``content_hash`` differs has been edited since
        a cached result/runtime was recorded.
        """
        return cls.file_hash(path).decode()

    @classmethod
    def rel_repo(cls, path: Path) -> bytes:
        key = cls.populate_cache(path)
        return cls._rel_repo[key]


def build_spec_id(*args: Any, **kwargs: Any) -> str:
    # Hasher is used to build ID.
    #
    # The ID identifies a *logical* test: its family, its repo-relative location,
    # and its parameter set.  It intentionally does NOT depend on the file's
    # contents, so incidental edits (comments, formatting, tolerance tweaks) do
    # not change a test's identity.  This keeps historical results and the
    # per-job runtime cache associated with a test across such edits.  The file
    # content hash is still available separately (see
    # ``_GlobalSpecCache.content_hash``) for staleness detection.
    float_fmt = "%.16e"
    hasher = hashlib.sha256()
    for arg in args:
        if isinstance(arg, Path):
            hasher.update(_GlobalSpecCache.rel_repo(arg))
        else:
            hasher.update(stringify(arg, float_fmt=float_fmt).encode())
    for key in sorted(kwargs):
        hasher.update(f"{key}={stringify(kwargs[key], float_fmt=float_fmt)}".encode())
    return hasher.hexdigest()


def ambiguous(name: str, jobs: list[tuple[str, str, Any]]) -> str:
    """The error for a *name* that names more than one of *jobs* (``(id, name, file)``):
    each is listed by ID and file, which tell apart jobs of one name."""
    shown = [f"{short_id(id)} {job} ({file})" for id, job, file in jobs[:5]]
    if len(jobs) > 5:
        shown.append("...")
    return (
        f"{name.strip()}: ambiguous, names {len(jobs)} jobs: {', '.join(shown)}; name one by "
        f"its ID, or all with a pattern ('{name.strip()}*')"
    )


def short_id(id: str) -> str:
    """*id* as shown: its first 7 characters or, for an id ``<name>-<sha256>`` (a batch's),
    the name and the first 7 characters of the hash (``slurm-3f2a91c``)."""
    head, sep, tail = id.rpartition("-")
    if sep and len(tail) == 64 and all(c in string.hexdigits for c in tail):
        return f"{head}-{tail[:7]}"
    return id[:7]


def normalize_options(options: Iterable[str] | None) -> list[str] | None:
    """Return *options* sorted and de-duplicated, or ``None`` if empty."""
    return sorted(set(options)) if options else None


def options_dirname(options: Iterable[str] | None) -> str | None:
    """The directory a job generated with ``-o`` *options* runs under: ``+a+b``, or ``None``.

    A test collected with and without ``-o`` options is two jobs with one name and one
    ``exec_path``; this directory, in front of the ``exec_path``, keeps their directories
    apart (in a session and in the results view) while names and dependencies are unchanged.
    """
    names = normalize_options(options)
    return "".join(f"+{name}" for name in names) if names else None


def validate_options(options: Iterable[str] | None, *, family: str | None = None) -> None:
    """Raise :class:`UnsafeParameterError` if an option cannot be part of a directory name."""
    for option in options or ():
        validate_parameter_component("option", option, family=family)
        if "+" in option:
            where = f" (test {family!r})" if family else ""
            raise UnsafeParameterError(
                f"Invalid option {option!r}{where}: '+' is not allowed because options "
                "name the directory the job runs under (+a+b)"
            )


#: The timeout, in seconds, of a job whose timeout is ``inf``: a week.  The batch or Flux job
#: that runs it must ask for a finite time.
NO_TIMEOUT = 7 * 86400.0


def job_timeout(timeout: float, keywords: list[str]) -> float:
    """*timeout*, or the default for *keywords* if it is negative; ``inf`` is a week."""
    timeout = time_in_seconds(timeout)
    if timeout < 0:
        timeout = default_timeout(keywords)
    return NO_TIMEOUT if timeout == math.inf else timeout


def default_timeout(keywords: list[str]) -> float:
    """The timeout of a test with *keywords*: ``timeout:all``, else that of its first
    keyword with one, else ``timeout:default``."""
    if t := config.get_timeout("all"):
        return t
    for keyword in keywords:
        if t := config.get_timeout(keyword):
            return t
    return config.get_timeout("default") or 300.0


def ceil_div(a: int, b: int) -> int:
    assert b != 0, "denominator must not be 0"
    return (a + b - 1) // b


def validate_spec_id(id: str) -> str:
    _spec_id_regex = re.compile(r"^[A-Za-z0-9_.:=+/\-]+$")
    if not isinstance(id, str):
        raise TypeError(f"JobSpec id expected str, got {type(id).__name__}")
    value = id.strip()
    if not value:
        raise ValueError("JobSpec id must be non-empty")
    if not _spec_id_regex.fullmatch(value):
        raise ValueError(
            "JobSpec id may only contain letters, digits, and these characters: "
            "_.:=+/-; got {!r}".format(id)
        )
    return value


class InvalidTypeError(Exception):
    def __init__(self, name, value):
        class_name = value.__class__.__name__
        super().__init__(f"expected type({name})=type({value!r})=int, not {class_name}")
