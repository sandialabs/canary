# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary/__init__.py`` lists each lazily imported name twice; the lists must agree.

The ``if TYPE_CHECKING:`` block is what editors and type checkers see, and ``_LAZY`` is
what ``canary.__getattr__`` imports at run time.
"""

import ast
import importlib
from pathlib import Path

import canary


def _type_checking_imports() -> dict[str, tuple[str, str | None]]:
    """name -> (module, attribute) for each import in the ``if TYPE_CHECKING:`` block."""
    tree = ast.parse(Path(canary.__file__).read_text())
    block = next(
        node
        for node in tree.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
    )
    names: dict[str, tuple[str, str | None]] = {}
    for node in block.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name] = (alias.name, None)
        elif isinstance(node, ast.ImportFrom):
            package = "canary" if node.level else node.module
            for alias in node.names:
                module = f"{package}.{alias.name}" if node.level else str(node.module)
                names[alias.asname or alias.name] = (module, None if node.level else alias.name)
    return names


def _resolve(module: str, attr: str | None) -> object:
    """What ``from module import attr`` (or ``import module``, if *attr* is None) binds."""
    value = importlib.import_module(module)
    if attr is None:
        return value
    if not hasattr(value, attr):  # a submodule not imported yet
        importlib.import_module(f"{module}.{attr}")
    return getattr(value, attr)


def test_type_checking_block_and_lazy_table_list_the_same_names():
    static = _type_checking_imports()
    assert set(static) == set(canary._LAZY), (
        f"only in TYPE_CHECKING: {sorted(set(static) - set(canary._LAZY))}; "
        f"only in _LAZY: {sorted(set(canary._LAZY) - set(static))}"
    )


def test_type_checking_block_and_lazy_table_name_the_same_objects():
    static = _type_checking_imports()
    for name, (module, attr) in canary._LAZY.items():
        assert _resolve(*static[name]) is _resolve(module, attr), name


def test_every_public_name_is_imported_or_lazy():
    defined = set(vars(canary)) - set(canary._LAZY)
    unknown = sorted(set(canary.__all__) - defined - set(canary._LAZY))
    assert not unknown, f"in __all__ but neither defined nor in _LAZY: {unknown}"


def test_lazy_names_are_cached_after_first_use():
    canary.Job
    assert "Job" in vars(canary)
