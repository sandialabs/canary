# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys
from pathlib import Path

import pytest

from canary_pyt import stubimport
from canary_pyt.pyt import PYTLoader

HEAVY = """\
import os
RAN = os.environ.setdefault("HEAVYPKG_IMPORTS", "")
os.environ["HEAVYPKG_IMPORTS"] = RAN + "x"
VALUES = [1, 2, 3]
def helper(x):
    return x
"""


@pytest.fixture
def installed_heavypkg(tmp_path, monkeypatch):
    """A package that looks installed (under a site-packages directory) and counts its
    real imports in $HEAVYPKG_IMPORTS."""
    site = tmp_path / "lib" / "site-packages"
    (site / "heavypkg" / "sub").mkdir(parents=True)
    (site / "heavypkg" / "__init__.py").write_text(HEAVY)
    (site / "heavypkg" / "sub" / "__init__.py").write_text("from heavypkg import VALUES\n")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv("HEAVYPKG_IMPORTS", "")
    stubimport._is_installed.cache_clear()
    yield site
    for name in [
        m for m in sys.modules if m == "heavypkg" or m.startswith(("heavypkg.", "localhelp"))
    ]:
        sys.modules.pop(name)
    stubimport._is_installed.cache_clear()


def imports_of_heavypkg() -> int:
    import os

    return len(os.environ.get("HEAVYPKG_IMPORTS", ""))


def parse(path: Path, text: str):
    path.write_text("import canary_pyt\n" + text)
    return {call.name: (call.args, call.kwargs) for call in PYTLoader(file=path).parse()}


@pytest.mark.usefixtures("installed_heavypkg")
def test_installed_imports_used_only_in_the_body_are_stubbed(tmp_path):
    text = (
        "import heavypkg\nfrom heavypkg.sub import VALUES\nimport heavypkg.sub as hs\n"
        "canary_pyt.directives.keywords('fast')\n"
        "canary_pyt.directives.parameterize('np', (1, 2))\n"
        "def test():\n    return heavypkg.helper(VALUES)\n"
    )
    calls = parse(tmp_path / "a.pyt", text)
    assert calls["keywords"] == (("fast",), {})
    assert calls["parameterize"][0] == ("np", (1, 2))
    assert imports_of_heavypkg() == 0
    assert "heavypkg" not in sys.modules


@pytest.mark.parametrize(
    "use",
    [
        "canary_pyt.directives.parameterize('np', heavypkg.VALUES)",  # passed to a directive
        "canary_pyt.directives.parameterize('np', list(heavypkg.VALUES))",  # iterated
        "canary_pyt.directives.keywords('k') if heavypkg.VALUES else None",  # truth value
        "canary_pyt.directives.keywords(f'n{len(heavypkg.VALUES)}')",  # len, format
    ],
)
@pytest.mark.usefixtures("installed_heavypkg")
def test_installed_imports_used_by_directives_are_imported_for_real(tmp_path, use):
    calls = parse(tmp_path / "a.pyt", f"import heavypkg\n{use}\n")
    assert imports_of_heavypkg() == 1
    assert calls  # recorded from the real values
    if "parameterize" in calls:
        assert list(calls["parameterize"][0][1]) == [1, 2, 3]


@pytest.mark.usefixtures("installed_heavypkg")
def test_local_module_holding_a_stub_does_not_outlive_the_scan(tmp_path):
    (tmp_path / "localhelp.py").write_text("import heavypkg\nCASES = (1, 2)\n")
    sys.path.insert(0, str(tmp_path))
    try:
        parse(
            tmp_path / "a.pyt",
            "import localhelp\ncanary_pyt.directives.parameterize('n', localhelp.CASES)\n",
        )
        assert "localhelp" not in sys.modules  # it held the stub heavypkg
        import localhelp

        assert localhelp.heavypkg.VALUES == [1, 2, 3]  # a real import afterwards is real
    finally:
        sys.path.remove(str(tmp_path))


@pytest.mark.usefixtures("installed_heavypkg")
def test_stubbing_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv("CANARY_PYT_STUB_IMPORTS", "0")
    parse(tmp_path / "a.pyt", "import heavypkg\ncanary_pyt.directives.keywords('k')\n")
    assert imports_of_heavypkg() == 1


def test_stdlib_and_canary_are_never_stubbed():
    assert not stubimport._is_installed("json")
    assert not stubimport._is_installed("canary_pyt")
    assert not stubimport._is_installed("no_such_module_anywhere")


@pytest.mark.usefixtures("installed_heavypkg")
@pytest.mark.parametrize(
    "guarded",
    [
        "try:\n    import heavypkg\nexcept ImportError:\n    SKIP = True\n",
        "import contextlib\nwith contextlib.suppress(ImportError):\n    import heavypkg\n",
        "import importlib\ntry:\n    importlib.import_module('heavypkg')\nexcept Exception:\n    pass\n",
    ],
)
def test_imports_a_handler_may_act_on_are_imported_for_real(tmp_path, guarded):
    parse(tmp_path / "a.pyt", guarded + "canary_pyt.directives.keywords('k')\n")
    assert imports_of_heavypkg() == 1


@pytest.mark.usefixtures("installed_heavypkg")
def test_stub_use_caught_by_the_file_still_scans_again(tmp_path):
    text = (
        "import heavypkg\n"
        "def version():\n"
        "    try:\n        return float(heavypkg.VERSION)\n"
        "    except BaseException:\n        return 0.0\n"
        "if version() < 1:\n    canary_pyt.directives.keywords('old')\n"
        "else:\n    canary_pyt.directives.keywords('new')\n"
    )
    calls = parse(tmp_path / "a.pyt", text)
    assert imports_of_heavypkg() == 1
    assert calls["keywords"] == (("old",), {})  # heavypkg has no VERSION: the real answer


def test_guards_imports():
    import ast

    assert stubimport.guards_imports(ast.parse("try:\n  import x\nexcept: pass"))
    # A function body runs with the test, not when the file is scanned.
    guarded_in_function = "def f(p):\n  try:\n    from a import b\n  finally: pass"
    assert not stubimport.guards_imports(ast.parse(guarded_in_function))
    assert not stubimport.guards_imports(ast.parse("def f(p):\n  with open(p):\n    import json"))
    assert stubimport.guards_imports(ast.parse("if X:\n  try:\n    import a\n  except: pass"))
    assert stubimport.guards_imports(ast.parse("class C:\n  try:\n    import a\n  except: pass"))
    assert not stubimport.guards_imports(ast.parse("import x\ntry:\n  y = 1\nexcept: pass"))


@pytest.mark.usefixtures("installed_heavypkg")
def test_type_annotations_on_stubs_do_not_force_real_imports(tmp_path):
    text = (
        "import heavypkg\nimport heavypkg.sub as hs\n"
        "Array = heavypkg.NDArray[heavypkg.float64]\n"
        "Maybe = heavypkg.ndarray | None\n"
        "SCALE = 2 * heavypkg.pi + hs.offset[0]\n"
        "def f(x: heavypkg.NDArray[heavypkg.float64]) -> Maybe:\n    return x\n"
        "canary_pyt.directives.keywords('k')\n"
    )
    calls = parse(tmp_path / "a.pyt", text)
    assert calls["keywords"] == (("k",), {})
    assert imports_of_heavypkg() == 0


@pytest.mark.usefixtures("installed_heavypkg")
def test_derived_stub_values_used_by_directives_are_imported_for_real(tmp_path):
    parse(
        tmp_path / "a.pyt",
        "import heavypkg\nn = heavypkg.VALUES[0] + 1\ncanary_pyt.directives.parameterize('n', (n,))\n",
    )
    assert imports_of_heavypkg() == 1


def test_a_package_linked_into_site_packages_from_elsewhere_counts_as_installed(tmp_path):
    real = tmp_path / "store" / "py-thing" / "lib" / "thing"
    real.mkdir(parents=True)
    site = tmp_path / "view" / "lib" / "site-packages"
    site.mkdir(parents=True)
    (site / "thing").symlink_to(real, target_is_directory=True)
    assert stubimport._from_installed_dir(str(site / "thing"))
    assert not stubimport._from_installed_dir(str(real))
    assert stubimport._from_installed_dir("/opt/py/lib/python3/dist-packages/x/__init__.py")
