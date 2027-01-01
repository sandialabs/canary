# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import dataclasses
import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import IO
from typing import TYPE_CHECKING
from typing import Any
from typing import Generator

from ..util import layout
from ..util import logging
from ..util.filesystem import force_remove

if TYPE_CHECKING:
    pass

logger = logging.get_logger(__name__)

key_type = tuple[str, ...] | str
index_type = tuple[int, ...] | int


def workspaces_and_views(directory: str, names: list[str]) -> list[str]:
    """Those of *names*, in *directory*, that are canary workspaces or results views."""
    tags = (layout.TAG, layout.VIEW_TAG)
    return [n for n in names if any(os.path.exists(os.path.join(directory, n, t)) for t in tags)]


@dataclasses.dataclass
class ExecutionSpace:
    root: Path
    path: Path
    session: str | None = None
    #: The job that launched the session, ``{"session": ..., "job": ...}``, if one did.
    parent: dict[str, str] | None = None

    def __str__(self) -> str:
        return str(self.dir)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.path = Path(self.path)

    def __serialize__(self) -> dict[str, Any]:
        """``path`` and ``session`` only: a session's directory is found from its name, never
        stored, so a workspace can move.  A space outside any session keeps its ``root``."""
        if self.session is None:
            return {"root": self.root, "path": self.path, "session": None}
        if self.parent is None:
            return {"path": self.path, "session": self.session}
        return {"path": self.path, "session": self.session, "parent": self.parent}

    @classmethod
    def __deserialize__(cls, d: dict) -> "ExecutionSpace":
        """Without a stored ``root`` the space is unresolved until :meth:`rebase` is called;
        a ``root`` stored by older canary is kept until then."""
        root = d.get("root") or Path()
        return cls(root=root, path=d["path"], session=d.get("session"), parent=d.get("parent"))

    def rebase(self, sessions_dir: Path) -> None:
        """Put this space's session under *sessions_dir* (a workspace's ``sessions``)."""
        if self.session is not None:
            self.root = sessions_dir / self.session

    @classmethod
    def from_dict(cls, state: dict[str, Any]) -> "ExecutionSpace":
        root, path = Path(state["root"]), Path(state["path"])
        return cls(root=root, path=path, session=state["session"], parent=state.get("parent"))

    @property
    def dir(self) -> Path:
        return self.root / self.path

    def _check_contained(self) -> None:
        """Refuse to operate on a directory that resolves outside :attr:`root`.

        Guards destructive operations (create/remove) against job paths that
        escape the session directory via ``..``, absolute paths, or symlinks.
        """
        if self.path.is_absolute():
            raise ValueError(f"Execution path {self.path} must be relative to {self.root}")
        root = self.root.resolve()
        target = self.dir.resolve()
        if target != root and not target.is_relative_to(root):
            raise ValueError(f"Execution directory {self.dir} resolves outside of {self.root}")

    def create(self, exist_ok: bool = False) -> None:
        self._check_contained()
        self.dir.mkdir(parents=True, exist_ok=exist_ok)

    def remove(self, missing_ok: bool = False) -> None:
        if self.exists():
            self._check_contained()
            force_remove(self.dir)
        elif not missing_ok:
            raise FileNotFoundError(self.dir)

    @contextmanager
    def enter(self) -> Generator[None, None, None]:
        current_cwd = Path.cwd()
        try:
            os.chdir(self.dir)
            yield
        finally:
            os.chdir(current_cwd)

    def exists(self) -> bool:
        return self.dir.exists()

    def touch(self, name: Path | str, exist_ok: bool = False) -> None:
        (self.dir / name).touch(exist_ok=exist_ok)

    def unlink(self, name: Path | str, missing_ok: bool = False) -> None:
        (self.dir / name).unlink(missing_ok=missing_ok)

    def _destination(self, src: Path, dst: Path | str | None) -> Path:
        """Where ``src`` goes, its parent directory created: ``dst``, relative to this space."""
        path = Path(os.path.normpath(dst or src.name))
        if path.is_absolute() or path.parts[:1] == ("..",) or not path.name:
            raise ValueError(f"{dst}: the destination of {src} must be inside the job's directory")
        if path.parent != Path():
            # Resolved, so that a directory linked here is not written through.
            root, parent = self.dir.resolve(), (self.dir / path.parent).resolve()
            if not parent.is_relative_to(root):
                raise ValueError(f"{dst}: resolves outside of the job's directory")
            parent.mkdir(parents=True, exist_ok=True)
        return self.dir / path

    def copy(self, src: Path, dst: Path | str | None = None) -> None:
        """Copy the file at ``src`` to ``dst`` in this workspace (default: its name)"""
        if src.is_dir():
            return self.copytree(src, dst)
        target = self._destination(src, dst)
        target.unlink(missing_ok=True)
        shutil.copy(src, target)

    def copytree(self, src: Path, dst: Path | str | None = None) -> None:
        """Copy the directory at ``src`` to ``dst`` in this workspace (default: its name).

        Canary workspaces and results views in ``src`` are left out, as the copy
        could be inside one.
        """
        target = self._destination(src, dst)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)
        shutil.copytree(src, target, ignore=workspaces_and_views)

    def link(self, src: Path, dst: Path | str | None = None) -> None:
        """Symlink the file at ``src`` to ``dst`` in this workspace (default: its name)"""
        target = self._destination(src, dst)
        target.unlink(missing_ok=True)
        target.symlink_to(src)

    def joinpath(self, *parts: Path | str) -> Path:
        base = self.dir.resolve()
        p = base
        for part in parts:
            part = Path(part)
            if part.is_absolute():
                raise ValueError(f"absolute paths not allowed: {part}")
            p = p / part
        resolved = p.resolve()
        if resolved != base and base not in resolved.parents:
            raise ValueError(f"path escapes base directory: {resolved}")
        return resolved

    @contextmanager
    def openfile(self, name: Path | str, mode: str = "r") -> Generator[IO[Any], None, None]:
        path = self.joinpath(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open(mode) as fh:
            yield fh
