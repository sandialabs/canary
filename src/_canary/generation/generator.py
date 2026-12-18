# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import errno
import fnmatch
import functools
import gc
import hashlib
import importlib
import os
from abc import ABC
from abc import abstractmethod
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar
from typing import Self
from typing import Sequence
from typing import Type

from ..core.jobspec_ir import JobSpecIR
from ..util import json_helper as json
from ..util import reducer
from ..util.logging import get_logger
from ..util.reducer import unique
from ..util.schema import validate

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec


WhenType = str | dict[str, str]
logger = get_logger(__name__)


def flatten_unique(xss: list[list[str]]) -> list[str]:
    return unique(reducer.concat(xss))


def real_root(root: str) -> str:
    """*root* made absolute with its symlinks resolved, as a generator records it."""
    return _realpath(os.path.abspath(root))


@functools.lru_cache(maxsize=1024)
def _realpath(path: str) -> str:
    # Every file under a root resolves the same root: on a network filesystem the
    # lstat of each of its components, per file, was a third of collection time.
    return os.path.realpath(path)


def forget_real_roots() -> None:
    """Resolve each root anew: a long-lived process may see a root's link retargeted."""
    _realpath.cache_clear()


class AbstractSpecGenerator(ABC):
    """The AbstractTestGenerator is an abstract object representing a test file that
    can generate jobs

    Args:
      root: The base test directory, or file path if ``path`` is not given
      path: The file path, relative to root

    To create a test generator, simply subclass :class:`~AbstractTestGenerator` and register the
    containing file as an ``canary`` plugin.  The subclass will be added to the command registry
    and added to the set of available test generators.

    All ``canary`` builtin generators are implemented as plugins.

    Examples:

    .. code-block:: python

       from typing import Optional

       import canary

       class MyGenerator(canary.AbstractTestGenerator):
           file_patterns = ("*.suffix",)

           def describe(self, on_options: list[str] | None = None) -> str:
               ...

           def lock(self, on_options: list[str] | None = None) -> list[canary.JobSpecIR]:
               ...

    """

    file_patterns: ClassVar[tuple[str, ...]] = ()

    def __init__(self, root: str, path: str | None = None) -> None:
        if path is None:
            root, path = os.path.split(root)
        # The root with its symlinks resolved, as every generator records it: a tree
        # named through a link (./examples -> src/canary/examples) is one test root.
        self.root = real_root(root)
        self.path = path
        self.file = Path(self.root).joinpath(self.path)
        if not self.file.exists():
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), self.file)
        self.name = self.file.stem
        self.id: str = hashlib.sha256(self.file.as_posix().encode("utf-8")).hexdigest()[:20]

    @cached_property
    def sha256(self) -> str:
        """The sha256 of the file's contents."""
        # Computed on demand: reading every file twice (here and in the subclass's parser)
        # doubled collection time on network filesystems, where each open is a round trip.
        return hashlib.sha256(self.file.read_bytes()).hexdigest()

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(file={self.file.as_posix()!r})"

    @classmethod
    def factory(cls, root: str, path: str | None = None) -> Self | None:
        f = root if path is None else path
        if cls.matches(f):
            return cls(root, path=path)
        return None

    @classmethod
    def matches(cls, path: str) -> str | None:
        """Is the file at ``path`` a test file?"""
        name = os.path.basename(path)
        for pattern in cls.file_patterns:
            if fnmatch.fnmatchcase(name, pattern):
                return pattern
        return None

    def describe(self, on_options: list[str] | None = None) -> str:
        """Return a description of the test"""
        return repr(self)

    @abstractmethod
    def lock(self, on_options: list[str] | None = None) -> Sequence["JobSpecIR | JobSpec"]:
        """Expand parameters and instantiate concrete test jobs

        Args:
          on_options: User specified options used to filter tests.  Jobs not matching
            ``on_options`` should be masked.

        Notes:

          For further discussion on filtering tests see :ref:`usage-filter`.

        """

    def asdict(self) -> dict[str, Any]:
        state: dict[str, Any] = {}
        state["root"] = self.root
        state["path"] = self.path
        state["mtime"] = self.file.stat().st_mtime
        return state

    @staticmethod
    def validate(data) -> Any:
        schema = {
            "type": "object",
            "properties": {
                "module": {"type": "string"},
                "classname": {"type": "string"},
                "params": {"type": "object"},
            },
            "required": ["module", "classname", "params"],
            "additionalProperties": False,
        }
        validate(data, schema)
        return data

    @staticmethod
    def reconstruct(serialized: str) -> "AbstractTestGenerator":
        meta = json.loads(serialized)
        AbstractTestGenerator.validate(meta)
        module = importlib.import_module(meta["module"])
        cls: Type[AbstractTestGenerator] = getattr(module, meta["classname"])
        params = meta["params"]
        generator = cls(params["root"], params["path"])
        return generator

    @staticmethod
    def create(root: str, path: str | None = None) -> "AbstractTestGenerator":
        from .. import config

        if generator := config.pluginmanager.hook.canary_testcase_generator(root=root, path=path):
            return generator
        f = root if path is None else os.path.join(root, path)
        raise TypeError(f"{f} is not a test generator")

    def info(self) -> dict[str, Any]:
        return {}


AbstractTestGenerator = AbstractSpecGenerator


def worker_init(snapshot: dict[str, Any]) -> None:
    """Initialize a process of a collection or generation pool.

    The cyclic collector is off: a worker builds thousands of objects it keeps until it
    sends them back and exits, so collections would only re-traverse them (as
    :func:`~_canary.util.misc.paused_gc` avoids in the main process).
    """
    from .. import config

    gc.disable()
    config.load_snapshot(snapshot)
