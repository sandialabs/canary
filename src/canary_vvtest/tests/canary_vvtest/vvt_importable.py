# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

from canary_vvtest.vvt import importable


def test_importable_finds_submodules_without_importing_the_package(tmp_path, monkeypatch):
    pkg = tmp_path / "noisypkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("raise RuntimeError('imported')\n")
    (pkg / "sub" / "__init__.py").write_text("")
    (pkg / "leaf.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert importable("noisypkg")
    assert importable("noisypkg.sub")
    assert importable("noisypkg.leaf")
    assert not importable("noisypkg.missing")
    assert not importable("noisypkg.leaf.deeper")
    assert not importable("no_such_top_level_module")
    assert "noisypkg" not in sys.modules


def test_importable_agrees_with_find_spec_for_stdlib_and_builtins():
    for name in ("sys", "os", "json", "json.decoder", "xml.etree.ElementTree", "itertools"):
        assert importable(name), name
    assert not importable("json.no_such_submodule")
