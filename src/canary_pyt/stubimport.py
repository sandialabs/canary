# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Scan a ``.pyt`` file without importing the installed packages it imports.

A ``.pyt`` file is executed to record its directives, so its top-level imports run during
collection.  Test files often import heavy installed packages (scipy, matplotlib) for the
test body alone; on a network filesystem one cold ``import scipy.interpolate`` took 6.5 s,
and every collection worker paid it again.

While :func:`stubbed_imports` is active, an import of a module from an installed
distribution (under ``site-packages`` or ``dist-packages``) gives an inert stub.  Using a
stub in any way that could change what is recorded (truth value, length, iteration,
comparison, ``str``/``format``, numeric conversion, subclassing) raises :class:`StubUsed`;
attributes, calls, indexing and arithmetic give further stubs, and so
does recording a directive whose arguments hold a stub (:func:`check_no_stubs`); the caller
then scans the file again with real imports, also when the file caught the error.  A file
that imports inside a ``try`` or ``with`` is always scanned with real imports
(:func:`guards_imports`): only a real import fails the way a broken package does.  Stdlib, canary, and local modules (not from
an installed distribution) import for real.  Modules that end up holding a stub are taken
out of ``sys.modules`` afterwards, so nothing stubbed outlives the scan.

Disabled with ``CANARY_PYT_STUB_IMPORTS=0``.
"""

import ast
import contextlib
import importlib.abc
import importlib.machinery
import os
import sys
import types
from functools import lru_cache
from typing import Any
from typing import Generator
from typing import Iterator


class StubUsed(BaseException):
    """A stubbed module's value was used; the file must be scanned with real imports.

    A ``BaseException``, so that a file's ``except Exception`` does not take it for the
    package failing and carry on down the wrong branch.  A use is also remembered
    (:data:`_uses`), so a scan is redone even if the file catches it anyway.
    """


#: Uses of a stub during the current :func:`stubbed_imports`.
_uses: list[str] = []


def _stub_used(what: str) -> StubUsed:
    _uses.append(what)
    return StubUsed(what)


def enabled() -> bool:
    return os.getenv("CANARY_PYT_STUB_IMPORTS", "1").strip().lower() not in ("0", "no", "false")


class _Stub:
    """Stands for anything reached from a stubbed module: attributes and calls give stubs,
    every other use raises :class:`StubUsed`."""

    __slots__ = ("_stub_name",)

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_stub_name", name)

    def __getattr__(self, name: str) -> "_Stub":
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _Stub(f"{self._stub_name}.{name}")

    def __setattr__(self, name: str, value: Any) -> None:
        pass

    def __call__(self, *args: Any, **kwargs: Any) -> "_Stub":
        return _Stub(f"{self._stub_name}()")

    def __repr__(self) -> str:
        return f"<stub {self._stub_name}>"

    def __mro_entries__(self, bases: tuple) -> tuple:
        del bases
        raise _stub_used(f"subclassed {self._stub_name}")


def _used(op: str):
    def method(self, *args: Any, **kwargs: Any) -> Any:
        raise _stub_used(f"{op} of {object.__getattribute__(self, '_stub_name')}")

    return method


def _derived(op: str):
    def method(self, *args: Any, **kwargs: Any) -> "_Stub":
        return _Stub(f"{object.__getattribute__(self, '_stub_name')}.{op}")

    return method


# Operations giving a real Python value (a truth value, a length, a string, a number, an
# iteration) could change what is recorded: they raise.
for _op in (
    "__bool__ __len__ __iter__ __next__ __contains__ "
    "__str__ __format__ __bytes__ __hash__ __index__ __int__ __float__ __complex__ "
    "__round__ __trunc__ __floor__ __ceil__ __fspath__ __enter__ __exit__ __await__ "
    "__eq__ __ne__ __lt__ __le__ __gt__ __ge__ __instancecheck__ __subclasscheck__"
).split():
    setattr(_Stub, _op, _used(_op))

# Operations giving another stub are harmless until that stub is used as above, or passed
# to a directive; type annotations (``NDArray[np.float64]``, ``np.ndarray | None``) need them.
for _op in (
    "__getitem__ __neg__ __pos__ __abs__ __invert__ "
    "__add__ __radd__ __sub__ __rsub__ __mul__ __rmul__ __matmul__ __rmatmul__ "
    "__truediv__ __rtruediv__ __floordiv__ __rfloordiv__ __mod__ __rmod__ __pow__ __rpow__ "
    "__lshift__ __rlshift__ __rshift__ __rrshift__ __and__ __rand__ __or__ __ror__ "
    "__xor__ __rxor__ __divmod__ __rdivmod__"
).split():
    setattr(_Stub, _op, _derived(_op))
for _op in ("__setitem__", "__delitem__"):
    setattr(_Stub, _op, lambda self, *args: None)


class _StubModule(types.ModuleType):
    def __getattr__(self, name: str) -> _Stub:
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _Stub(f"{self.__name__}.{name}")


class _StubLoader(importlib.abc.Loader):
    def create_module(self, spec: importlib.machinery.ModuleSpec) -> types.ModuleType:
        module = _StubModule(spec.name)
        module.__path__ = []  # a package, so that its submodules can be imported
        return module

    def exec_module(self, module: types.ModuleType) -> None:
        pass


_INSTALLED_DIR_NAMES = frozenset(("site-packages", "dist-packages"))


def _from_installed_dir(location: str) -> bool:
    """Is *location* inside a ``site-packages`` or ``dist-packages`` directory?  Asked of
    the path and of its resolved path: an environment may link its packages into
    ``site-packages`` from elsewhere (a spack view), or be linked to from elsewhere."""
    for path in (os.path.normpath(location), os.path.realpath(location)):
        if not _INSTALLED_DIR_NAMES.isdisjoint(path.split(os.sep)):
            return True
    return False


@lru_cache(maxsize=None)
def _is_installed(top: str) -> bool:
    """Is the top-level module *top* from an installed distribution (and not canary's)?"""
    if top in sys.stdlib_module_names or top.startswith(("canary", "_canary")):
        return False
    try:
        spec = importlib.machinery.PathFinder.find_spec(top)
    except (ImportError, ValueError):
        return False
    if spec is None:
        return False
    locations = list(spec.submodule_search_locations or []) or [spec.origin or ""]
    return all(loc and _from_installed_dir(loc) for loc in locations)


class _StubFinder(importlib.abc.MetaPathFinder):
    def __init__(self) -> None:
        self.stubbed: set[str] = set()
        self._deciding = False

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
        if self._deciding:  # deciding must not recurse into this finder
            return None
        parent = fullname.rpartition(".")[0]
        self._deciding = True
        try:
            stub = parent in self.stubbed or (not parent and _is_installed(fullname))
        finally:
            self._deciding = False
        if stub:
            self.stubbed.add(fullname)
            return importlib.machinery.ModuleSpec(fullname, _StubLoader(), is_package=True)
        return None


def _holds_stub(value: Any, depth: int = 0) -> bool:
    if isinstance(value, (_Stub, _StubModule)):
        return True
    if depth > 6:
        return False
    if isinstance(value, dict):
        return any(_holds_stub(k, depth + 1) or _holds_stub(v, depth + 1) for k, v in value.items())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_holds_stub(v, depth + 1) for v in value)
    return False


_IMPORT_CALLS = {
    "import_module",
    "__import__",
    "find_spec",
    "find_module",
    "spec_from_file_location",
}


def guards_imports(tree: ast.Module) -> bool:
    """Does the code that runs when the file is scanned import inside a ``try`` or
    ``with``?  Its handler may decide what is recorded from whether the import fails, so
    the file must be scanned with real imports: a stub cannot fail the way a broken
    installed package does.  Function bodies are not looked in: they run with the test,
    not when the file is scanned.
    """
    for node in _scan_time_nodes(tree.body):
        if isinstance(node, (ast.Try, ast.TryStar, ast.With, ast.AsyncWith)):
            for child in _scan_time_nodes(node.body):
                if isinstance(child, (ast.Import, ast.ImportFrom)):
                    return True
                if isinstance(child, ast.Call):
                    func = child.func
                    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                    if name in _IMPORT_CALLS:
                        return True
    return False


def _scan_time_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """The nodes of *body* that run when it does: not those inside function bodies."""
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            # Decorators and defaults are evaluated at definition; the body is not.
            stack.extend(getattr(node, "decorator_list", []))
            stack.extend(d for d in [*node.args.defaults, *node.args.kw_defaults] if d)
            continue
        stack.extend(ast.iter_child_nodes(node))


def check_no_stubs(calls: list[Any]) -> None:
    """Raise :class:`StubUsed` if a recorded directive call's arguments hold a stub."""
    for call in calls:
        if _holds_stub(call.args) or _holds_stub(call.kwargs):
            raise StubUsed(f"a stub was passed to directive {call.name}")


@contextlib.contextmanager
def stubbed_imports() -> Generator[None, None, None]:
    """Give stubs for imports of installed packages while active (see the module doc)."""
    before = set(sys.modules)
    finder = _StubFinder()
    _uses.clear()
    sys.meta_path.insert(0, finder)
    try:
        yield
        if _uses:
            raise StubUsed(f"{_uses[0]} (caught by the file)")
    finally:
        _uses.clear()
        sys.meta_path.remove(finder)
        _drop_poisoned(before, finder.stubbed)


def _drop_poisoned(before: set[str], stubbed: set[str]) -> None:
    """Take out of ``sys.modules`` the stubs and every new module that refers to one."""
    new = {name: sys.modules[name] for name in set(sys.modules) - before}
    poisoned = {name for name in new if name in stubbed}
    changed = True
    while changed:
        changed = False
        for name, module in new.items():
            if name in poisoned:
                continue
            values = list(getattr(module, "__dict__", {}).values())
            if any(
                isinstance(v, (_Stub, _StubModule))
                or (isinstance(v, types.ModuleType) and v.__name__ in poisoned)
                or getattr(v, "__module__", None) in poisoned
                for v in values
            ):
                poisoned.add(name)
                changed = True
    for name in poisoned:
        sys.modules.pop(name, None)
