# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Collector module for discovering and instantiating test generators.

This module provides the infrastructure to scan various sources—including local filesystem paths
and version control systems (Git and Google Repo)—to find files that match registered test
generator patterns. Once discovered, each file is instantiated as an AbstractTestGenerator in this
process (a worker pool costs more in startup and pickling than it saves).

Usage patterns:
    1. Programmatic usage: Use `find_generators_in_path(path)` for a simple way to retrieve all
       generators within a specific directory.
    2. Plugin-based extension: The module uses hooks (e.g., `canary_collectstart`) to allow plugins
       to modify the collection behavior or exclude specific directories.

"""

import fnmatch
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Callable
from typing import Iterable
from typing import Iterator
from typing import Literal
from typing import Type

from .. import config
from ..core.jobspec import Mask
from ..core.jobspec_ir import JobSpecIR
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.filesystem import working_dir
from ..util.multiprocessing import starmap
from .generator import AbstractTestGenerator
from .generator import worker_init
from .scanpaths import split_case_selector

logger = logging.get_logger(__name__)

vc_prefixes = ("git@", "repo@")


class Collector:
    """Collects and instantiates test generators from various sources."""

    def __init__(self) -> None:
        self.skip_dirs: list[str] = []
        self.scanpaths: dict[str, list[str]] = {}
        self.files: dict[str, list[str]] = {}  # root: paths
        self.generators: list["AbstractTestGenerator"] = []
        self.types: set[Type["AbstractTestGenerator"]] = set()
        self.parsing_policy: Literal["pedantic", "permissive"] = "pedantic"

    def run(self) -> list["AbstractTestGenerator"]:
        """Executes the collection process.

        Returns:
            A list of instantiated test generators.
        """
        config.pluginmanager.hook.canary_collectstart(collector=self)
        for root, paths in self.scanpaths.items():
            if root.startswith(vc_prefixes):
                self.collect_from_vc(root)
            elif os.path.exists(root):
                self.collect_from_root(root, paths)
            else:
                logger.warning(f"Skipping non-existent path {root}")
        config.pluginmanager.hook.canary_collect_modifyitems(collector=self)
        self.finalize()
        config.pluginmanager.hook.canary_collect_report(collector=self)
        return self.generators

    def finalize(self) -> None:
        """Instantiates generators from the collected files."""
        pm = logger.progress_monitor("[bold]Instantiating[/] generators from collected files")
        errors = 0
        self.generators.clear()
        args = [
            (self.types, root, p, self.parsing_policy)
            for root, paths in self.files.items()
            for p in paths
        ]
        # Parsing is I/O- and CPU-bound per file; on a network filesystem the serial opens
        # alone took seconds for ~10k files.  The pool only pays off past ~1000 files.
        if config.get("debug") or len(args) < 1000:
            results = [generate_one(*arg) for arg in args]
        else:
            results = starmap(
                generate_one, args, initializer=worker_init, initargs=(config.snapshot(),)
            )
        for success, result in results:
            if not success:
                errors += 1
            elif result is not None:
                self.generators.append(result)
        if errors and self.parsing_policy != "permissive":
            raise ValueError("Stopping due to previous errors")
        pm.done()
        return

    def collect_from_root(self, root: str, paths: list[str]) -> None:
        """Collects generator files under one local root.

        Listed files are taken as given; listed directories (or the whole root,
        when *paths* is empty) are searched recursively.  One progress line is
        reported per root, however many paths are listed under it.

        Args:
            root: Absolute root directory.
            paths: Paths relative to *root*; empty means scan all of *root*.
        """
        root_path = Path(root)
        assert root_path.exists()
        cwd = Path.cwd()
        sp = root_path if not root_path.is_relative_to(cwd) else root_path.relative_to(cwd)
        pm = logger.progress_monitor(f"[bold]Collecting[/] generator files in {sp}")
        found: list[str] = []
        for full_path in [root_path / path for path in paths] or [root_path]:
            if full_path.is_file():
                if self.matches(full_path.name):
                    found.append(os.path.relpath(full_path, root))
            elif full_path.is_dir():
                found.extend(self._walk_for_generators(full_path, root))
        if found:
            self.add_files(root, found)
        pm.done()

    def _walk_for_generators(self, directory: Path, root: str) -> list[str]:
        """Return generator files under *directory*, relative to *root*, honoring skip dirs."""
        found: list[str] = []
        matches = self._name_matcher()
        for dirname, files in walk_tree(str(directory), self.skip):
            for f in files:
                if matches(f):
                    found.append(os.path.relpath(os.path.join(dirname, f), root))
        return found

    def _name_matcher(self) -> Callable[[str], bool]:
        """:meth:`matches`, with every type's default glob matching folded into one regex.

        The walk tests every file in the tree (hundreds of thousands in large suites) against
        every pattern of every type; one compiled regex does that in a single call.  Types that
        override ``matches`` are still asked themselves.
        """
        default = getattr(AbstractTestGenerator.matches, "__func__")
        globbed = [t for t in self.types if getattr(t.matches, "__func__", None) is default]
        custom = [t for t in self.types if t not in globbed]
        patterns = [fnmatch.translate(pat) for t in globbed for pat in t.file_patterns]
        regex = re.compile("|".join(patterns)) if patterns else None

        def matches(name: str) -> bool:
            if regex is not None and regex.match(name):
                return True
            return any(t.matches(name) for t in custom)

        return matches

    def collect_from_vc(self, root: str) -> None:
        """Collects generator files from a version control system.

        Args:
            root: The VC root string (e.g., 'git@path').
        """
        assert root.startswith(vc_prefixes)
        type, _, vcroot = root.partition("@")
        pm = logger.progress_monitor(
            f"[bold]Collecting[/] generator files from {vcroot} using {type}"
        )
        files = _from_version_control(type, vcroot, self.file_patterns)
        self.add_files(vcroot, files)
        pm.done()

    def add_generator(self, generator: Type[AbstractTestGenerator]) -> None:
        """Adds a generator type to the collection criteria.

        Args:
            generator: The generator class to add.
        """
        self.types.add(generator)

    @property
    def file_patterns(self) -> set[str]:
        """Returns the set of all file patterns associated with registered generator types."""
        return {pat for type in self.types for pat in type.file_patterns}

    def add_skip_dirs(self, dirs: list[str]) -> None:
        """Adds directories to be skipped during collection.

        Args:
            dirs: A list of directory names or patterns to skip.
        """
        for dir in dirs:
            if dir not in self.skip_dirs:
                self.skip_dirs.append(dir)

    @lru_cache
    def skip(self, dirname: str) -> bool:
        name = os.path.basename(dirname)
        for pat in self.skip_dirs:
            if fnmatch.fnmatchcase(name, pat):
                return True
        return False

    def add_scanpaths(self, scanpaths: dict[str, list[str]]) -> None:
        """Adds multiple scan paths to the collector.

        Args:
            scanpaths: A dictionary of root paths and their associated relative paths.
        """
        for root, paths in scanpaths.items():
            self.add_scanpath(root, paths)

    def add_scanpath(self, root: str, paths: list[str]) -> None:
        """Adds a single scan path to the collector.

        Args:
            root: The root directory of the scan path.
            paths: A list of relative paths to include.
        """
        if not root.startswith(vc_prefixes):
            root = os.path.abspath(root)
        if os.path.isfile(root):
            if paths:
                raise ValueError(f"Scan paths for file {root} cannot have subpaths")
            root, tail = os.path.split(root)
            paths = [tail]
        my_paths = set(self.scanpaths.get(root, []))
        for path in paths:
            # ``file::case`` selectors restrict spec selection, not collection
            path, _ = split_case_selector(path)
            relpath = os.path.relpath(path, root) if os.path.isabs(path) else path
            if relpath.startswith(".."):
                raise ValueError(f"Subpath {relpath} must be child of {root}.")
            my_paths.add(os.path.normpath(relpath))
        self.scanpaths[root] = sorted(my_paths, key=lambda p: (len(p.split(os.sep)), p))

    def add_file(self, root: str, path: str) -> None:
        """Adds a single file to the collection.

        Args:
            root: The root directory.
            path: The relative path to the file.
        """
        self.add_files(root, [path])

    def add_files(self, root: str, paths: list[str]) -> None:
        """Adds multiple files to the collection.

        Args:
            root: The root directory.
            paths: A list of relative paths to the files.
        """
        root = os.path.abspath(root)
        my_files: set[str] = set(self.files.get(root, []))
        for path in paths:
            # ``file::case`` selectors restrict spec selection, not collection
            path, _ = split_case_selector(path)
            relpath = os.path.relpath(path, root) if os.path.isabs(path) else path
            if relpath.startswith(".."):
                raise ValueError(f"Subpath {relpath} must be child of {root}.")
            if not os.path.exists(os.path.join(root, relpath)):
                logger.warning(f"{root}/{relpath}: path does not exist")
            else:
                my_files.add(os.path.normpath(relpath))
        self.files[root] = sorted(my_files, key=lambda p: (len(p.split(os.sep)), p))

    def remove_file(self, root: str, path: str) -> None:
        """Removes a file from the collection.

        Args:
            root: The root directory.
            path: The relative path to the file.
        """
        paths = self.files.pop(root, [])
        relpath = os.path.relpath(path, root) if os.path.isabs(path) else path
        if relpath in paths:
            paths.remove(relpath)
        if paths:
            self.files[root] = paths

    def iter_files(self) -> Iterator[tuple[str, str]]:
        """Iterates over all collected files.

        Returns:
            An iterator of (root, path) tuples.
        """
        for root, paths in self.files.items():
            for path in paths:
                yield root, path

    def matches(self, f: str) -> bool:
        """Checks if a filename matches any of the registered generator types.

        Args:
            f: The filename to check.
        Returns:
            True if it matches any generator type, False otherwise.
        """
        for type in self.types:
            if type.matches(f):
                return True
        return False


@hookimpl
def canary_collectstart(collector: "Collector") -> None:
    """Hook to configure the collector at the start of collection.

    Args:
        collector: The Collector instance.
    """
    dirs = [
        "__pycache__",
        ".git",
        ".svn",
        ".hg",
        ".canary",
        ".canary.*",
        config.get("workspace:view:name") or "TestResults",
    ]
    collector.add_skip_dirs(dirs)


def _from_version_control(type: str, root: str, file_patterns: Iterable[str]) -> list[str]:
    """Dispatch to the appropriate version control listing function.

    Args:
        type: The VC type ('git' or 'repo').
        root: The root of the repository.
        file_patterns: Patterns to match files.

    Returns:
        A list of matching file paths.
    """
    """Find files in version control repository"""
    if type == "git":
        return git_ls(root, file_patterns)
    elif type == "repo":
        return repo_ls(root, file_patterns)
    else:
        raise TypeError(f"Unknown vc type {type!r}, choose from git, repo")


def git_ls(root: str, patterns: Iterable[str]) -> list[str]:
    """Lists files in a git repository matching specific patterns.

    Args:
        root: Path to the git repository.
        patterns: File patterns to match.

    Returns:
        A list of matching file paths.
    """
    gitified_patterns = [f"**/{p}" for p in patterns]
    args = ["git", "-C", root, "ls-files", "--recurse-submodules", "--", *gitified_patterns]
    cp = subprocess.run(args, capture_output=True, text=True)
    return [f.strip() for f in cp.stdout.split("\n") if f.split()]


def repo_ls(root: str, patterns: Iterable[str]) -> list[str]:
    """Lists files across all projects in a Google repo manifest.

    Args:
        root: Path to the repo root.
        patterns: File patterns to match.

    Returns:
        A list of matching file paths across all projects.
    """
    files: list[str] = []
    with working_dir(root):
        cp = subprocess.run(["repo", "list"], capture_output=True, text=True)
        paths = [line.split(":")[0].strip() for line in cp.stdout.splitlines()]
        for p in paths:
            proj_files = git_ls(p, patterns)
            if p == ".":
                files.extend(proj_files)
            else:
                files.extend([os.path.join(p, f) for f in proj_files])
    return files


def walk_tree(top: str, skip: Callable[[str], bool]) -> Iterator[tuple[str, list[str]]]:
    """Yield ``(dirname, filenames)`` for *top* and every directory below it.

    Like :func:`os.walk` without following symlinks to directories: directories for which
    *skip* is true are pruned, and unreadable ones are passed over.  Each depth level is
    listed by a few threads, because on network filesystems a listing is mostly waiting on
    the server (a 12k-directory NFS tree took 2.8s with ``os.walk``, 0.8s this way).
    Directories are yielded level by level, not depth first.
    """
    level = [] if skip(top) else [top]
    with ThreadPoolExecutor(max_workers=8) as executor:
        while level:
            next_level: list[str] = []
            for dirname, files, subdirs in executor.map(_list_dir, level):
                yield dirname, files
                next_level.extend(d for d in subdirs if not skip(d))
            level = next_level


def _list_dir(dirname: str) -> tuple[str, list[str], list[str]]:
    files: list[str] = []
    subdirs: list[str] = []
    try:
        with os.scandir(dirname) as entries:
            for entry in entries:
                try:
                    is_dir = entry.is_dir()
                except OSError:
                    is_dir = False
                if not is_dir:
                    files.append(entry.name)
                elif not entry.is_symlink():
                    subdirs.append(entry.path)
    except OSError:
        pass
    return dirname, files, subdirs


def generate_one(
    types: Iterable[Type["AbstractTestGenerator"]],
    root: str,
    f: str,
    parsing_policy: Literal["pedantic", "permissive"],
) -> tuple[bool, "AbstractTestGenerator | None"]:
    """Attempts to create a generator for the file *f* under *root*.

    Returns:
        A tuple of (success_boolean, generator_instance_or_none).
    """
    try:
        for type in types:
            if gen := type.factory(root=root, path=f):
                return True, gen
        logger.error(f"{f}: no matching generator found")
        return False, None
    except Exception as exc:
        logger.exception(f"Failed to parse test from {root}/{f}")
        if parsing_policy == "permissive":
            return True, ParseFailureGenerator(root=root, path=f, error=_format_parse_error(exc))
        return False, None


def _format_parse_error(exc: Exception) -> str:
    """Return the most useful parse-failure message from an exception chain."""
    cause = exc
    while True:
        next_cause = cause.__cause__
        if next_cause is None:
            break
        cause = next_cause
    message = str(cause) or str(exc)
    return message or cause.__class__.__name__


class ParseFailureGenerator(AbstractTestGenerator):
    """Fallback generator that turns parse failures into masked specs."""

    def __init__(self, root: str, path: str, error: Exception | str) -> None:
        super().__init__(root, path=path)
        self.error = str(error)

    def lock(self, on_options: list[str] | None = None) -> list[JobSpecIR]:
        del on_options
        reason = f"Failed to parse test from {self.file}: {self.error}"
        return [
            JobSpecIR(
                file_root=Path(self.root),
                file_path=Path(self.path),
                family=self.name,
                mask=Mask.masked(reason),
                attributes={"parse_error": self.error},
            )
        ]


def find_generators_in_path(path: str | Path) -> list[AbstractTestGenerator]:
    """Convenience function to find and instantiate generators in a given path.

    Args:
        path: The path to scan.

    Returns:
        A list of instantiated AbstractTestGenerator objects.
    """
    collector = Collector()
    collector.add_scanpath(str(path), [])
    generators = collector.run()
    return generators
