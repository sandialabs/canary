# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Filesystem utilities: path operations, temporary directories, file I/O helpers.

Key functions include ``which``, ``mkdirp``, ``working_dir``, ``tmpdir``,
``rmtree2``/``async_rmtree``, ``synctree``, ``touch``/``touchp``,
``atomic_write``, and ``file_lock``.
"""

import datetime
import errno
import getpass
import grp
import os
import pathlib
import re
import shlex
import shutil
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from typing import Any
from typing import BinaryIO
from typing import Generator
from typing import Literal
from typing import overload

__all__ = [
    "ancestor",
    "grep",
    "which",
    "copyfile",
    "movefile",
    "remove",
    "rmtree2",
    "async_rmtree",
    "synctree",
    "getuser",
    "gethome",
    "gettempdir",
    "tmpdir",
    "gethost",
    "getnode",
    "filesize",
    "filesystem_root",
    "force_copy",
    "force_remove",
    "max_name_length",
    "which",
    "touch",
    "touchp",
    "working_dir",
    "mkdirp",
    "set_executable",
    "is_exe",
    "force_symlink",
    "accessible",
    "samepath",
    "find_work_tree",
    "clean_out_folder",
]


def is_hidden(path: str) -> bool:
    """Return ``True`` if the basename of ``path`` starts with a dot."""
    return os.path.basename(path).startswith(".")


def max_name_length() -> int:
    """Return the maximum filename length supported by the filesystem."""
    if os.name == "nt":
        return 260
    return os.pathconf("/", "PC_NAME_MAX")


PathLike = pathlib.Path | str


@overload
def which(
    *args: str, path: str | list[str] | tuple[str, ...] | None = None, required: Literal[True]
) -> str: ...


@overload
def which(
    *args: str,
    path: str | list[str] | tuple[str, ...] | None = None,
    required: Literal[False] = False,
) -> str | None: ...


def which(
    *args: str, path: str | list[str] | tuple[str, ...] | None = None, required: bool = False
) -> str | None:
    """Finds an executable in the path like command-line which.

    If given multiple executables, returns the first one that is found.
    If no executables are found, returns None.

    Args:
      args: One or more executables to search for
      path: The path to search. Defaults to ``PATH``
      required (bool): If set to True, raise an error if executable not found

    Returns:
      exe: The first executable that is found in the path

    """
    if path is not None:
        if isinstance(path, (list, tuple)):
            path = os.pathsep.join(path)
    else:
        path = os.getenv("PATH") or []

    paths: list[str] = []
    if isinstance(path, str):
        paths.extend(path.split(os.pathsep))
    else:
        paths.extend(path)

    for name in args:
        if os.sep in name or (os.altsep and os.altsep in name):
            # A path names the file itself; a bare name is only looked up on the path,
            # never in the current directory, as with a shell.
            exe = os.path.abspath(name)
            if os.path.isfile(exe) and os.access(exe, os.X_OK):
                return exe
            continue
        for directory in paths:
            exe = os.path.join(directory, name)
            if os.path.isfile(exe) and os.access(exe, os.X_OK):
                return exe

    if required:
        raise FileNotFoundError(args[0])

    return None


def copyfile(src: str, dst: str) -> None:
    """Copy file `src` to `dst`"""
    if os.path.isdir(dst):
        basename = os.path.basename(src)
        dst = os.path.join(dst, basename)
    shutil.copy(src, dst)


def movefile(src: str, dst: str) -> None:
    """Move file `src` to `dst`"""
    shutil.move(src, dst)


def filesystem_root(root: str, sigil: str = "@") -> str:
    """Return the path after `sigil` if there is a partitioning"""
    return root if sigil not in root else root.partition(sigil)[-1]


def synctree(
    src: str,
    dst: str,
    ignore: str | list | tuple | None = None,
    delete: bool = False,
    verbose: bool = False,
    **kwargs: Any,
):
    """Sync source directory ``src`` with destination directory ``dst``"""
    from .executable import Executable

    f = which("rsync", required=True)
    assert isinstance(f, str)
    rsync = Executable(f)

    src = os.path.normpath(src)
    dst = os.path.normpath(dst)
    if os.path.exists(dst):
        src += os.path.sep
        dst += os.path.sep

    args = ["-arz"]
    if ignore is not None:
        if isinstance(ignore, str):
            ignore = shlex.split(ignore)
        for item in ignore:
            args.extend(["--exclude", item])
    if delete:
        args.append("--delete")
    if verbose:
        args.append("-v")
    args.extend([src, dst])
    rsync(*args, **kwargs)
    return rsync.returncode


def force_remove(file_or_dir: PathLike) -> None:
    """Remove ``file_or_dir`` forcefully"""
    try:
        remove(file_or_dir)
    except Exception:  # nosec B110
        pass


def force_copy(src: str, dst: str) -> None:
    """Forcefully copy ``src`` to ``dst``"""
    if os.path.isfile(src):
        remove(dst)
        copyfile(src, dst)
    elif os.path.isdir(src):
        remove(dst)
        shutil.copytree(src, dst)
    else:
        raise ValueError(f"force_copy: file not found: {src}")


def remove(file_or_dir: PathLike) -> None:
    """Removes file or directory ``file_or_dir``"""
    path = pathlib.Path(file_or_dir)
    if path.is_symlink():
        path.unlink()
    elif path.is_file():
        path.unlink()
    elif path.is_dir():
        rmtree2(path)


def rmtree2(path: PathLike, n: int = 5) -> None:
    """Wrapper around shutil.rmtree to make it more robust when used on NFS
    mounted file systems."""
    from . import logging

    logger = logging.get_logger(__name__)
    ok = False
    attempts = 1
    while not ok:
        try:
            shutil.rmtree(path)
            ok = True
        except OSError as e:
            if isinstance(e, (FileNotFoundError, NotADirectoryError)):
                raise
            if attempts >= n:
                raise
            logger.debug(f"Failed to remove {path} with shutil.rmtree at attempt {attempts}: {e}")
            time.sleep(0.2 * attempts)
        attempts += 1


def async_rmtree(path: PathLike) -> None:
    """Rename ``path`` to a tombstone name and delete it in a background thread.

    The rename is immediate (fast); the actual ``rmtree`` is performed
    asynchronously so callers are not blocked by slow NFS deletions.
    If the path does not exist, this is a no-op.

    Args:
        path: Directory (or file) to remove asynchronously.
    """
    path = pathlib.Path(path)
    if not path.exists():
        return
    tombstone = path.with_name(f"{path.name}.{int(time.time())}.{os.getpid()}")

    # Fast operation: rename/move
    path.rename(tombstone)

    # Slow operation: delete in background
    def _rm_rf(p):
        try:
            rmtree2(p)
        except Exception:  # nosec B110
            # Best-effort cleanup, same spirit as `rm -rf >/dev/null`
            pass

    t = threading.Thread(
        target=_rm_rf, args=(tombstone,), name=f"wipe-{tombstone.name}", daemon=True
    )
    t.start()


def getuser() -> str:
    """Return the name of the logged on user"""
    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover
        home = os.path.expanduser("~")
        if home != "~":
            return os.path.basename(home)
        return os.getenv("USER", os.getenv("LOGNAME"))  # type: ignore


def gethost() -> str:
    """Return the host name of the machine, as reported by os.uname().nodename"""
    return os.uname().nodename


getnode = gethost


def other_host(host: str | None) -> str | None:
    """*host*, if it names a host other than this one."""
    return host if host and host != gethost() else None


def gettempdir(user: bool = False, suffix: str | None = None) -> str:
    """Get the name of the system's preferred temporary directory. If `user`
    is given, postfix the directory with the user name"""
    tempdir = tempfile.gettempdir()
    if user:
        tempdir = os.path.join(tempdir, getuser())
    if suffix:
        tempdir = os.path.join(tempdir, suffix)
    return tempdir


@contextmanager
def tmpdir(remove: bool = True, suffix: str | None = None) -> Generator[str, None, None]:
    """Create a temporary directory and remove it when the context is exited

    Keyword Args:
      remove: remove the temporary directory when the context is exited
      suffix: added to the end of the directory name

    Examples:

      >>> with tmpdir():
      ...    # do work in temporary directory

    """
    dirname = gettempdir(user=True, suffix=suffix)
    try:
        mkdirp(dirname)
        yield dirname
    finally:
        if remove:
            rmtree2(dirname)


def gethome() -> str:
    """Return the home directory of the currently logged in user"""
    return os.path.expanduser("~")


def filesize(filename: str, *, units: str | None = None) -> int:
    r"""Return ``filename``\ 's size.  If ``units`` is ``None``, the size in bytes is returned.
    Valid ``units`` are ``kilobytes``, ``megabytes``, and ``gigabytes``.

    """
    size_in_bytes = os.path.getsize(filename)
    if units == "kilobytes":
        return int(size_in_bytes / 1024)
    elif units == "megabytes":
        return int(size_in_bytes / 1024 / 1024)
    elif units == "gigbytes":
        return int(size_in_bytes / 1024 / 1024 / 1024)
    else:
        return size_in_bytes


def git_revision(path: str) -> str:
    """Get the git revision at ``path``.  Equivalent to ``git -C path rev-parse HEAD``"""
    from .executable import Executable

    f = which("git", required=True)
    assert isinstance(f, str)
    git = Executable(f)
    with working_dir(path):
        result = git("rev-parse", "HEAD", output=str)
        return result.get_output()


def file_age_in_days(file: str) -> float:
    r"""Return the ``file``\ 's age in days"""
    now = datetime.datetime.now(datetime.timezone.utc)
    mtime = datetime.datetime.fromtimestamp(os.path.getmtime(file), datetime.timezone.utc)
    delta = now - mtime
    return delta.days


def sortby_mtime(files: list[str]) -> list[str]:
    """Sort the list of ``files`` by ``mtime``."""
    files.sort(key=os.path.getmtime)
    return files


def touch(path: PathLike) -> None:
    """Creates an empty file at the specified path."""
    path = pathlib.Path(path)
    path.touch(exist_ok=True, mode=0o666)


def touchp(path: PathLike) -> None:
    """Like ``touch``, but creates any parent directories needed for the file."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True, mode=0o666)


@contextmanager
def working_dir(dirname: str | pathlib.Path, create: bool = False) -> Generator[None, None, None]:
    """Context manager that changes the working directory to ``dirname`` and returns to the calling
    directory when the context is exited"""
    dirname = pathlib.Path(dirname)
    if create:
        dirname.mkdir(parents=True, exist_ok=True)

    orig_dir = os.getcwd()
    os.chdir(dirname)
    try:
        yield
    finally:
        os.chdir(orig_dir)


def mkdirp(*paths: PathLike, mode: int | None = None) -> None:
    """Creates a directory, as well as parent directories if needed.

    Arguments:
        paths (str): paths to create with mkdirp

    Keyword Arguments:
        mode (permission bits or None, optional): optional permissions to
            set on the created directory -- use OS default if not provided
    """
    for path in paths:
        path = pathlib.Path(path)
        if not path.exists():
            try:
                path.mkdir(parents=True, exist_ok=True)
                if mode is not None:
                    os.chmod(path, mode)
            except OSError as e:
                if e.errno != errno.EEXIST or not path.is_dir():
                    raise e
        elif not path.is_dir():
            raise OSError(errno.EEXIST, "File already exists", path)


def set_executable(path: PathLike) -> None:
    """Set executable bits on ``path``"""
    mode = os.stat(path).st_mode
    if mode & stat.S_IRUSR:
        mode |= stat.S_IXUSR
    if mode & stat.S_IRGRP:
        mode |= stat.S_IXGRP
    if mode & stat.S_IROTH:
        mode |= stat.S_IXOTH
    os.chmod(path, mode)


def is_exe(path: str) -> bool:
    """True if path is an executable file."""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def force_symlink(src: str, dest: str) -> None:
    """Forcefully create a symbolic link from ``src`` to ``dest``"""
    dest_path = pathlib.Path(dest)
    if dest_path.is_dir() and not dest_path.is_symlink():
        raise IsADirectoryError(dest)
    if dest_path.exists() or dest_path.is_symlink():
        remove(dest_path)
    tmp_link = dest_path.with_name(f".{dest_path.name}.tmp-{os.getpid()}-{int(time.time() * 1000)}")
    try:
        os.symlink(src, tmp_link)
        os.replace(tmp_link, dest_path)
    except Exception:
        try:
            tmp_link.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def accessible(file_name: str) -> bool:
    """True if we have read/write access to the file."""
    return os.access(file_name, os.R_OK | os.W_OK)


def readable(file_name: str) -> bool:
    """True if we have read access to the file."""
    return os.access(file_name, os.R_OK)


def writeable(file_name: str) -> bool:
    """True if we have write access to the file."""
    return os.access(file_name, os.W_OK)


def chgrp(path: str, group: str) -> None:
    """Implement the bash chgrp function on a single path"""
    if isinstance(group, str):
        gid = grp.getgrnam(group).gr_gid
    else:
        gid = group
    os.chown(path, -1, gid)


def chmod_x(entry: str, perms: int) -> None:
    """Implements chmod, treating all executable bits as set using the chmod
    utility's `+X` option.
    """
    mode = os.stat(entry).st_mode
    if os.path.isfile(entry):
        if not mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
            perms &= ~stat.S_IXUSR
            perms &= ~stat.S_IXGRP
            perms &= ~stat.S_IXOTH
    os.chmod(entry, perms)


def samepath(path1: str, path2: str) -> bool:
    """Does ``path1`` point to the same path as ``path2``?"""
    return os.path.normpath(path1) == os.path.normpath(path2)


def ancestor(dir: str, n: int = 1) -> str:
    """Get the nth ancestor of a directory."""
    parent = os.path.abspath(dir)
    for i in range(n):
        parent = os.path.dirname(parent)
    return parent


def grep(regex: str | re.Pattern, file: PathLike) -> bool:
    """Return ``True`` if any line in ``file`` matches ``regex``.

    Args:
        regex: A compiled pattern or a regex string.
        file: Path to the file to search.

    Returns:
        ``True`` if a match is found, ``False`` otherwise (including on decode errors).
    """
    rx: re.Pattern = re.compile(regex) if isinstance(regex, str) else regex
    try:
        for line in open(file):
            if rx.search(line):
                return True
    except UnicodeDecodeError:
        pass
    return False


def find_work_tree(start: str | None = None) -> str | None:
    """Walk up the directory tree to find the canary session work-tree root.

    Looks for either a ``SESSION.TAG`` file or a ``.canary/SESSION.TAG`` marker.

    Args:
        start: Starting directory for the search; defaults to the current directory.

    Returns:
        The work-tree root path, or ``None`` if not found.
    """
    path = os.path.abspath(start or os.getcwd())
    tagfile = "SESSION.TAG"
    while True:
        if os.path.exists(os.path.join(path, tagfile)):
            return os.path.dirname(path)
        elif os.path.exists(os.path.join(path, ".canary", tagfile)):
            return path
        path = os.path.dirname(path)
        if path == os.path.sep:
            break
    return None


def clean_out_folder(folder: str) -> None:
    """Remove all contents of ``folder`` without deleting the folder itself.

    Args:
        folder: Path to the directory to empty.
    """
    if os.path.isdir(folder):
        with working_dir(folder):
            for f in os.listdir("."):
                force_remove(f)


def write_directory_tag(file: PathLike) -> None:
    """Write a cache-directory tag file at ``file``.

    Args:
        file: Destination path for the tag file; parent directories are
            created if they do not exist.
    """
    file = pathlib.Path(file)
    file.parent.mkdir(exist_ok=True)
    file.write_text(
        "Signature: 8a477f597d28d172789f06886806bc55\n"
        "# This file is a directory tag automatically created by canary.\n"
        "# For information about cache directory tags see https://bford.info/cachedir/\n"
    )


def atomic_write(path: pathlib.Path, text: str, mode: int | None = None) -> None:
    """Write ``text`` to ``path`` atomically using a temp-file and ``os.replace``.

    Args:
        path: Destination file path.
        text: Text content to write.
        mode: Permissions of the file, set before it replaces ``path`` (``mkstemp``
            creates it ``0600``), so a reader never finds it with other permissions.
    """
    dir = path.parent
    fd, tmp_path = tempfile.mkstemp(dir=dir, prefix=".tmp-", suffix=".json")
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, str(path))
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


@contextmanager
def file_lock(path: pathlib.Path) -> Generator[None, None, None]:
    """Advisory exclusive lock guarding ``path`` for read-modify-write.

    Holds ``fcntl.flock`` on a hidden sidecar ``.<name>.flock`` beside ``path`` and removes
    the sidecar on release, so no lock files are left behind.  Safe for coordinating
    concurrent workers and concurrent HPC batches that share a cache file.  On platforms
    without ``fcntl`` the lock is a no-op.
    """
    lock_path = path.with_name(f".{path.name}.flock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:
        # Non-POSIX platform: best-effort, no cross-process locking available.
        yield
        return
    while True:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        # The holder before us removed the sidecar on release (and another process may
        # have created a new one since): a lock on the removed file excludes no one.
        try:
            current = os.stat(lock_path)
        except FileNotFoundError:
            current = None
        locked = os.fstat(fd)
        if current is not None and (current.st_dev, current.st_ino) == (
            locked.st_dev,
            locked.st_ino,
        ):
            break
        os.close(fd)
    try:
        yield
    finally:
        # Remove before unlocking, so a waiter that gets this lock sees it is stale.
        try:
            os.unlink(lock_path)
        except FileNotFoundError:
            pass
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def tail_start(fh: BinaryIO, n: int, *, chunk_size: int = 1 << 16) -> int:
    """The offset in the binary file *fh* where its last *n* lines begin, found by reading
    backwards from the end a chunk at a time.  A final newline ends the last line."""
    end = fh.seek(0, os.SEEK_END)
    if n <= 0:
        return end
    pos = end
    if end:
        fh.seek(end - 1)
        if fh.read(1) == b"\n":
            pos = end - 1
    found = 0
    while pos > 0:
        size = min(chunk_size, pos)
        pos -= size
        fh.seek(pos)
        block = fh.read(size)
        i = len(block)
        while (i := block.rfind(b"\n", 0, i)) >= 0:
            found += 1
            if found == n:
                return pos + i + 1
    return 0
