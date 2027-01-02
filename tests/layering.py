# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Guard rail for the package layering of ``_canary``.

Higher layers may import lower ones, never the reverse::

    cli, tui, api, service  ->  app  ->  engine  ->  execution, workspace
                                                    ->  persistence, generation  ->  core, util

``execution`` and ``workspace`` are siblings that must not import each other.
``config`` may import only ``workspace.locator`` (plus ``util`` and the free
packages).  ``events`` may import only ``core`` and ``util``.  ``util`` stands alone: it
may import ``core`` and the free packages but ``config`` and ``plugins``; what a utility
needs from the configuration, its caller passes.  Free packages
(``events``, ``config``, ``plugins``, ``stop``, ``version``, ``third_party``) may be
imported from anywhere.

The interfaces (``cli``, ``tui``, ``api``, ``service``, ``agent``) import each other
only as ``INTERFACE_IMPORTS`` allows: the CLI starts the others and the file server is the
API's transport.  Below the interfaces nothing imports ``argparse`` or ``_canary.cli``,
except ``plugins`` and the hook modules, whose hooks take the parser.  A package reads
with ``config.getoption`` only the options it declares; in ``_canary`` an option is read
only in a hook of the module that adds it.  Only ``config`` touches ``config.options``.

``KNOWN_VIOLATIONS`` records the violations that exist today, keyed by
``(importer_module, imported_module)`` with the import kind (``module``, ``function``
or ``type``, for ``TYPE_CHECKING`` blocks) as value.  The test fails on a new
violation and on an entry that no longer occurs, so the set can only shrink.

Run ``python tests/layering.py`` to print the current violations in that format.
"""

import ast
import pathlib

import pytest

ROOT = pathlib.Path(__file__).parent.parent / "src" / "_canary"

# Rank of each top-level package.  A module may import a package of lower rank, or of
# equal rank unless the rank is in ISOLATED.  Packages the plan does not name are
# placed by role: agent/main are edges; generation, history and resource_pool are
# domain services between core and the data layers.
RANK = {
    "cli": 6,
    "tui": 6,
    "api": 6,
    "service": 6,
    "agent": 6,
    "main": 6,
    "testing": 6,
    "<root>": 6,
    "app": 5,
    "engine": 4,
    "execution": 3,
    "workspace": 3,
    "persistence": 2,
    "generation": 2,
    "history": 2,
    "resource_pool": 2,
    "core": 1,
    "util": 1,
}
ISOLATED = {3}
# Importable from anywhere; their own imports are limited by OUTGOING (if listed).
FREE = {"events", "config", "plugins", "stop", "version", "third_party"}
# Built-in plugin modules inside a package: like ``plugins``, they may import anything
# (the command-line parser their ``canary_addoption`` takes, say).
HOOK_MODULES = {"_canary.history.hooks", "_canary.resource_pool.hooks"}
# Allowed targets for restricted packages: a package name or an exact module.
OUTGOING = {
    "config": {"util", "_canary.workspace.locator"} | FREE,
    "events": {"core", "util"} | FREE,
    "util": {"util", "core"} | (FREE - {"config", "plugins"}),
}
KIND_ORDER = {"module": 0, "function": 1, "type": 2}


def _module_name(path: pathlib.Path) -> str:
    parts = list(path.relative_to(ROOT.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 else "<root>"


def _is_module(name: str) -> bool:
    path = ROOT.parent.joinpath(*name.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _imports(path: pathlib.Path):
    """Yield ``(imported_module, kind)`` for every ``_canary`` import in ``path``."""
    module = _module_name(path)
    package = module.split(".") if path.name == "__init__.py" else module.split(".")[:-1]

    def targets(node):
        if isinstance(node, ast.Import):
            return [alias.name for alias in node.names]
        if node.level == 0:
            source = node.module
        else:
            base = package[: len(package) - (node.level - 1)]
            source = ".".join(base + ([node.module] if node.module else []))
        # ``from pkg import name`` imports the submodule ``pkg.name`` when one exists.
        return [
            f"{source}.{alias.name}" if _is_module(f"{source}.{alias.name}") else source
            for alias in node.names
        ]

    def visit(node, kind):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                for target in targets(child):
                    if target and target.split(".")[0] == "_canary":
                        yield target, kind
            elif isinstance(child, ast.If) and _is_type_checking(child.test):
                for stmt in child.body:
                    yield from visit(ast.Module(body=[stmt], type_ignores=[]), "type")
                for stmt in child.orelse:
                    yield from visit(ast.Module(body=[stmt], type_ignores=[]), kind)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                yield from visit(child, "type" if kind == "type" else "function")
            else:
                yield from visit(child, kind)

    yield from visit(ast.parse(path.read_text(), str(path)), "module")


def _allowed(importer: str, imported: str) -> bool:
    src, dst = _package(importer), _package(imported)
    if src == dst or importer in HOOK_MODULES:
        return True
    if src in OUTGOING:
        allowed = OUTGOING[src]
        return dst in allowed or any(
            imported == m or imported.startswith(m + ".") for m in allowed if "." in m
        )
    if dst in FREE or src in FREE:
        return True
    if src not in RANK or dst not in RANK:
        raise ValueError(f"unranked package in {importer} -> {imported}; add it to RANK")
    if RANK[dst] < RANK[src]:
        return True
    return RANK[dst] == RANK[src] and RANK[src] not in ISOLATED


def find_violations() -> dict[tuple[str, str], str]:
    found: dict[tuple[str, str], str] = {}
    for path in sorted(ROOT.rglob("*.py")):
        if "third_party" in path.parts:
            continue
        importer = _module_name(path)
        for imported, kind in _imports(path):
            if _allowed(importer, imported):
                continue
            key = (importer, imported)
            if key not in found or KIND_ORDER[kind] < KIND_ORDER[found[key]]:
                found[key] = kind
    return found


# The workspace refactor removed every violation in its scope.  These remain outside it
# (plan section 6) and each has a reason:
KNOWN_VIOLATIONS: dict[tuple[str, str], str] = {
    # Config is the process-wide holder of the ResourceManager (config.resource_manager).
    ("_canary.config.config", "_canary.resource_pool.manager"): "module",
    # Jobs and rules state their resource needs as resource_pool.NodeRequests, and the
    # launcher hook's return type; moving those types into core is a separate change.
    ("_canary.core.job", "_canary.execution.launcher"): "type",
    ("_canary.core.job", "_canary.resource_pool.rpool"): "function",
    ("_canary.core.rules", "_canary.resource_pool.rpool"): "type",
    # Test helpers that generate and collect random test files.
}


def test_no_new_layering_violations():
    found = find_violations()
    new = {k: v for k, v in found.items() if KNOWN_VIOLATIONS.get(k) != v}
    assert not new, "new or changed layering violations:\n" + "\n".join(
        f"    {k!r}: {v!r}," for k, v in sorted(new.items())
    )


def test_known_violations_still_occur():
    found = find_violations()
    gone = {k: v for k, v in KNOWN_VIOLATIONS.items() if found.get(k) != v}
    assert not gone, "remove fixed entries from KNOWN_VIOLATIONS:\n" + "\n".join(
        f"    {k!r}: {v!r}," for k, v in sorted(gone.items())
    )


EDGES = {"cli", "tui", "api", "agent", "main", "<root>"}


def test_edges_use_the_engine_class_not_its_internals():
    """Interfaces call ``app`` or ``Engine``, never ``engine.collection``/``selection``/``jobs``."""
    found = set()
    for path in sorted(ROOT.rglob("*.py")):
        importer = _module_name(path)
        if _package(importer) not in EDGES:
            continue
        for imported, _ in _imports(path):
            if _package(imported) == "engine" and imported != "_canary.engine.engine":
                found.add((importer, imported))
    assert not found, sorted(found)


def test_locator_imports_only_util():
    """``config`` imports ``workspace.locator``, so the locator must stay a leaf."""
    imported = {target for target, _ in _imports(ROOT / "workspace" / "locator.py")}
    assert all(_package(target) == "util" for target in imported), imported


def test_the_broker_knows_nothing_of_scheduling():
    """It starts, watches and stops processes; the queue, the pool and the results are canary's."""
    imported = {target for target, _ in _imports(ROOT / "execution" / "broker.py")}
    assert {_package(target) for target in imported} <= {"config", "core", "util"}, imported


# ---- INTERFACES

#: The interfaces each interface may import.  The CLI's commands start the others
#: (``canary tui``, ``canary server``, ``canary agent``), and the file server is a
#: transport for the API.  Nothing else crosses between interfaces.
INTERFACE_IMPORTS = {
    "cli": {"tui", "service", "agent", "api"},
    "service": {"api"},
    "api": set(),
    "tui": set(),
    "agent": set(),
}


def _crosses_interfaces(importer: str, imported: str) -> bool:
    src, dst = _package(importer), _package(imported)
    if src not in INTERFACE_IMPORTS or dst not in INTERFACE_IMPORTS or src == dst:
        return False
    return dst not in INTERFACE_IMPORTS[src]


def test_interfaces_import_another_only_to_start_it():
    found = set()
    for path in sorted(ROOT.rglob("*.py")):
        importer = _module_name(path)
        for imported, _ in _imports(path):
            if _crosses_interfaces(importer, imported):
                found.add((importer, imported))
    assert not found, sorted(found)


def test_interface_check_flags_a_crossing():
    assert _crosses_interfaces("_canary.tui.app", "_canary.cli.run")
    assert _crosses_interfaces("_canary.api.work", "_canary.service.fs.server")
    assert not _crosses_interfaces("_canary.cli.tui", "_canary.tui.app")
    assert not _crosses_interfaces("_canary.service.fs.inbox", "_canary.api.dispatch")


# ---- THE COMMAND LINE STAYS IN THE INTERFACES

#: Modules below the interfaces that may import argparse: ``config.options`` is the parsed
#: command line, an ``argparse.Namespace``.
ARGPARSE_ALLOWED = {"_canary.config.config"}


def _below_the_interfaces(module: str) -> bool:
    """Whether *module* must not know the command line.  ``plugins`` and the hook modules
    implement ``canary_addoption`` and ``canary_addcommand``, which take the parser."""
    package = _package(module)
    if package in ("plugins", "third_party") or module in HOOK_MODULES:
        return False
    return package in FREE or RANK[package] < RANK["cli"]


def _imports_argparse(source: str) -> bool:
    """Whether *source* imports ``argparse``, at any depth."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        if any(name.split(".")[0] == "argparse" for name in names):
            return True
    return False


def _knows_the_command_line(path: pathlib.Path) -> set[str]:
    """What *path* imports of ``argparse`` and ``_canary.cli``."""
    found = {imported for imported, _ in _imports(path) if _package(imported) == "cli"}
    if _imports_argparse(path.read_text()):
        found.add("argparse")
    return found


def test_no_argparse_below_the_interfaces():
    found = {}
    for path in sorted(ROOT.rglob("*.py")):
        module = _module_name(path)
        if _below_the_interfaces(module) and module not in ARGPARSE_ALLOWED:
            if imported := _knows_the_command_line(path):
                found[module] = sorted(imported)
    assert not found, found


def test_command_line_check_sees_argparse_and_the_parser():
    assert _imports_argparse("def f():\n    from argparse import Namespace\n")
    assert not _imports_argparse("import argparsing\n")
    assert _knows_the_command_line(ROOT / "history" / "hooks.py") == {"_canary.cli.argparsing"}
    assert not _below_the_interfaces("_canary.history.hooks")
    assert _below_the_interfaces("_canary.app.run")


# ---- OPTIONS

SRC = ROOT.parent


def _source_files():
    """Canary's and its plugins' modules, without their tests and the docs."""
    for path in sorted(SRC.rglob("*.py")):
        parts = path.relative_to(SRC).parts
        if not {"tests", "docs", "third_party"} & set(parts):
            yield path


def _source_package(path: pathlib.Path) -> str:
    """``_canary.<package>``, or the plugin package (``canary_hpc``) *path* is in."""
    parts = path.relative_to(SRC).with_suffix("").parts
    return ".".join(parts[:2]) if parts[0] == "_canary" else parts[0]


def _dest(method: str, call: ast.Call) -> str | None:
    """The dest of an ``add_argument``, ``add_subparsers`` or ``add_parser`` call."""
    for keyword in call.keywords:
        if keyword.arg == "dest" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    flags = [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    if method != "add_argument" or not flags:
        return None
    long = [flag for flag in flags if flag.startswith("--")]
    return (long or flags)[0].lstrip("-").replace("-", "_")


def _options_by_package():
    """Each package's ``getoption`` reads ``(path, line, name)`` and the names it declares:
    the dests of its arguments and the fields of its classes, inherited ones included
    (``install(options)`` makes a plugin command's fields options)."""
    reads: dict[str, list] = {}
    declared: dict[str, set[str]] = {}
    classes: dict[str, tuple[set[str], list[str]]] = {}
    classes_of: dict[str, list[str]] = {}
    for path in _source_files():
        package = _source_package(path)
        reads.setdefault(package, [])
        names = declared.setdefault(package, set())
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.ClassDef):
                own = {
                    stmt.target.id
                    for stmt in node.body
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
                }
                bases = [ast.unparse(base).split(".")[-1] for base in node.bases]
                classes[node.name] = (own, bases)
                classes_of.setdefault(package, []).append(node.name)
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            method = node.func.attr
            if method in ("add_argument", "add_subparsers", "add_parser", "set_defaults"):
                if dest := _dest(method, node):
                    names.add(dest)
                if method == "set_defaults":
                    names.update(keyword.arg for keyword in node.keywords if keyword.arg)
            elif method == "getoption":
                arg = node.args[0] if node.args else None
                name = arg.value if isinstance(arg, ast.Constant) else None
                reads[package].append((path, node.lineno, name))

    def fields_of(name: str, seen: set[str]) -> set[str]:
        if name in seen or name not in classes:
            return set()
        seen.add(name)
        own, bases = classes[name]
        return own.union(*(fields_of(base, seen) for base in bases))

    for package, names in classes_of.items():
        for name in names:
            declared[package] |= fields_of(name, set())
    return reads, declared


def test_a_package_reads_only_the_options_it_declares():
    """``config.getoption(NAME)`` only where NAME is registered: no package reads another's
    options.  The name is a literal, so this can be checked."""
    reads, declared = _options_by_package()
    found = [
        f"{path.relative_to(SRC)}:{line}: getoption({name!r})"
        for package, calls in reads.items()
        for path, line, name in calls
        if name is None or name not in declared[package]
    ]
    assert not found, "\n".join(found)


def _misplaced_option_reads(source: str) -> list[tuple[int, str | None]]:
    """The ``(line, name)`` of each ``config.getoption(name)`` in core module *source* that
    is not in a hook of that module reading an option the module adds."""
    tree = ast.parse(source)
    added = {
        dest
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        if (dest := _dest(node.func.attr, node))
    }
    found: list[tuple[int, str | None]] = []

    def visit(node: ast.AST, in_hook: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            in_hook = any("hookimpl" in ast.unparse(d) for d in node.decorator_list)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "getoption":
                arg = node.args[0] if node.args else None
                name = arg.value if isinstance(arg, ast.Constant) else None
                if not in_hook or name not in added:
                    found.append((node.lineno, name))
        for child in ast.iter_child_nodes(node):
            visit(child, in_hook)

    visit(tree, False)
    return found


def test_core_reads_an_option_only_in_a_hook_of_the_module_that_adds_it():
    """Core never reads an option: a hook module of ``_canary`` (a plugin canary ships)
    reads the options it adds, in its hooks.  Anything else gets what it needs from the
    hook, so one plugin does not read another's option through core."""
    found = [
        f"{path.relative_to(SRC)}:{line}: getoption({name!r})"
        for path in _source_files()
        if path.relative_to(SRC).parts[0] == "_canary"
        for line, name in _misplaced_option_reads(path.read_text())
    ]
    assert not found, "\n".join(found)


def test_core_option_check_flags_a_read_outside_its_hooks():
    adds = 'def add(parser):\n    parser.add_argument("--flag")\n'
    hook = "@hookimpl\ndef canary_configure(config):\n    config.getoption({!r})\n"
    helper = "def helper():\n    return config.getoption('flag')\n"
    assert _misplaced_option_reads(adds + hook.format("flag")) == []
    assert _misplaced_option_reads(adds + hook.format("other")) == [(5, "other")]
    assert _misplaced_option_reads(adds + helper) == [(4, "flag")]
    assert _misplaced_option_reads(hook.format("flag")) == [(3, "flag")]


def test_options_check_knows_a_plugins_options():
    reads, declared = _options_by_package()
    assert {"durations", "show_capture"} <= declared["_canary.plugins"]
    assert "workers" in declared["canary_flux"]  # FluxRunOptions inherits RunOptions'
    assert "hpc_backend" not in declared["canary_flux"]
    assert any(name == "dist_tags" for _, _, name in reads["canary_dist"])


def test_only_config_touches_the_options_record():
    """Options are read with ``config.getoption``; ``config.options`` is config's own."""
    found = []
    for path in _source_files():
        if _source_package(path) == "_canary.config":
            continue
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Attribute) and node.attr == "options":
                owner = ast.unparse(node.value).split(".")[-1]
                if owner in ("config", "_config"):
                    found.append(f"{path.relative_to(SRC)}:{node.lineno}: {ast.unparse(node)}")
    assert not found, "\n".join(found)


REPORT_PACKAGES = ("canary_html", "canary_json", "canary_junit", "canary_markdown")


@pytest.mark.parametrize("package", REPORT_PACKAGES)
def test_report_packages_use_only_the_public_api(package):
    """Report plugins import ``canary``, never ``_canary``."""
    found = set()
    for path in sorted((ROOT.parent / package).rglob("*.py")):
        tree = ast.parse(path.read_text(), str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            found.update((path.name, n) for n in names if n.split(".")[0] == "_canary")
    assert not found, sorted(found)


def test_checker_sees_type_checking_and_function_imports():
    kinds = {kind for _, kind in _imports(ROOT / "core" / "job.py")}
    assert kinds == {"module", "function", "type"}


if __name__ == "__main__":
    for key, kind in sorted(find_violations().items()):
        importer, imported = key
        print(f'    ("{importer}", "{imported}"): "{kind}",')
