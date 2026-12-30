# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from typing import Any

from _canary.plugins.hookspec import hookimpl

from . import directives

# Every .pyt test imports this package (through ``canary.directives``), so it imports
# only what the directives need.  The hooks import the rest when canary calls them.

__all__ = ["directives", "FILE_SCANNING"]


class enums:
    """Backward-compatible names for ``parameterize(type=...)``; pass the strings instead.

    These were once members of an ``enum.Enum``.  ``parameterize`` now takes ``type="list"``,
    ``"centered"``, or ``"random"``, and these attributes are those strings.
    """

    list_parameter_space = "list"
    centered_parameter_space = "centered"
    random_parameter_space = "random"


# Constant that's True when file scanning, but False here.
FILE_SCANNING = False


def set_file_scanning(value: bool):
    global FILE_SCANNING
    FILE_SCANNING = value


def make_directives_docs(prefix: str) -> None:
    import types

    from _canary.util.rich import set_color_when

    set_color_when("never")
    dest = Path(prefix).resolve() / "directives"
    dest.mkdir(parents=True, exist_ok=True)
    all_directives = []
    for name in dir(directives):
        attr = getattr(directives, name)
        if isinstance(attr, types.FunctionType) and attr.__doc__ and attr not in all_directives:
            all_directives.append(attr)
    names = sorted([fun.__name__ for fun in all_directives])
    with open(dest / "index.rst", "w") as fh:
        fh.write(".. _test-directives:\n\n")
        fh.write("Test Directives\n===============\n\n")
        fh.write(".. automodule:: canary.directives\n\n")
        fh.write(".. toctree::\n   :maxdepth: 1\n\n")
        for name in names:
            fh.write(f"   {name}<{name}>\n")
    for name in names:
        with open(dest / f"{name}.rst", "w") as fh:
            fh.write(f".. _directive-{name.replace('_', '-')}:\n\n")
            fh.write(f"{name}\n{'=' * len(name)}\n\n")
            fh.write(f".. autofunction:: canary.directives.{name}\n")


@hookimpl
def canary_collect_start(collector) -> None:
    from .generator import PYTSpecGenerator

    collector.add_generator(PYTSpecGenerator)


@hookimpl
def canary_runtest_start(case: Any) -> None:
    """Run the file's ``@directives.setup`` function, if any, before the body."""
    _run_lifecycle(case, "__setup_fn__")


@hookimpl
def canary_runtest_finish(case: Any) -> None:
    """Run the file's ``@directives.teardown`` function, if any, after the body."""
    _run_lifecycle(case, "__teardown_fn__")


def _run_lifecycle(case: Any, attr: str) -> None:
    """Import the job's ``.pyt`` and call the recorded lifecycle function.

    ``attr`` is ``"__setup_fn__"`` or ``"__teardown_fn__"``.  The function name
    is read from ``case`` attributes (recorded during scanning) and the function
    is resolved by importing the job's source file in-process.  The live
    :class:`canary.Job` is passed as the sole argument.  No-op when the job has
    no such function.
    """
    fn_name = case.get_attribute(attr)
    if not fn_name:
        return

    source = Path(case.spec.file)
    module = _import_source(source)
    func = getattr(module, fn_name, None)
    if not callable(func):
        raise RuntimeError(
            f"{case}: {source} does not define a callable {fn_name!r} "
            f"named by @canary.directives.{attr.strip('_').removesuffix('_fn')}"
        )
    with case.workspace.enter():
        func(case)


def _import_source(path: Path) -> Any:
    """Import *path* as an anonymous module without polluting ``sys.modules``.

    Uses an explicit source-file loader so non-``.py`` suffixes (``.pyt``) are
    imported as Python source.
    """
    import importlib.util
    import sys
    from importlib.machinery import SourceFileLoader

    name = f"_canary_pyt_lifecycle_{abs(hash(str(path)))}"
    loader = SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    if spec is None:
        raise ImportError(f"cannot import test file {path!r}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


@hookimpl
def canary_capabilities() -> dict[str, Any] | None:
    from _canary.util.query_data import load_query_data

    return load_query_data("canary_pyt.data", "capabilities.json")


@hookimpl
def canary_skills() -> dict[str, Any] | None:
    from _canary.util.query_data import load_query_data

    return load_query_data("canary_pyt.data", "skills.json")
