# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary.directives`` and ``canary_pyt.directives`` are one module."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize("module", ["canary", "canary_pyt", "canary.directives"])
def test_directives_are_recorded_and_run_without_a_warning(tmp_path, module):
    package = module.removesuffix(".directives")
    (tmp_path / "a.pyt").write_text(
        f"import {module}\n{package}.directives.parameterize('n', [1, 2])\n"
        'if __name__ == "__main__":\n    pass\n'
    )
    run = subprocess.run(
        [sys.executable, "-m", "canary", "run", "."], cwd=tmp_path, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr
    assert "deprecated" not in run.stderr
    assert len(list((tmp_path / "TestResults").glob("a.n=*"))) == 2
