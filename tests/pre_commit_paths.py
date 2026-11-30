# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""CI runs ``testpaths``; ``canary pre-commit`` discovers its own.  They must agree."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parent.parent


def _discover_test_paths():
    spec = importlib.util.spec_from_file_location("_pre_commit", ROOT / "dev" / "pre_commit.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.discover_test_paths(ROOT)


def test_ci_testpaths_match_the_suites_pre_commit_runs(pytestconfig):
    testpaths = set(pytestconfig.getini("testpaths"))
    # Out-of-tree extensions (absolute paths) are pre-commit's alone.
    in_tree = {p for p in _discover_test_paths() if not Path(p).is_absolute()}
    assert in_tree == testpaths
