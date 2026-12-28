# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Deprecated forms in job files and plugins warn and still work."""

import os
import subprocess
import sys

REMOVED = "is deprecated and will be removed in January 2028"


def canary(cwd, *args, env=None):
    return subprocess.run(
        [sys.executable, "-m", "canary", *args], cwd=cwd, capture_output=True, text=True, env=env
    )


def test_canary_directives_warn_once_per_file(tmp_path):
    (tmp_path / "a.pyt").write_text(
        "import canary\n"
        'canary.directives.keywords("fast")\n'
        "canary.directives.timeout(10)\n"
        'if __name__ == "__main__":\n    pass\n'
    )
    run = canary(tmp_path, "run", ".")
    assert run.returncode == 0, run.stderr
    assert run.stderr.count(f"canary.directives (in {tmp_path / 'a.pyt'}) {REMOVED}") == 1


def test_depends_on_result_and_expect_warn(tmp_path):
    (tmp_path / "a.pyt").write_text('if __name__ == "__main__":\n    pass\n')
    (tmp_path / "b.pyt").write_text(
        "import canary_pyt\n"
        'canary_pyt.directives.depends_on("a", result="success", expect=1)\n'
        'if __name__ == "__main__":\n    pass\n'
    )
    run = canary(tmp_path, "run", ".")
    assert run.returncode == 0, run.stderr
    assert f"depends_on('a', result=...) {REMOVED}" in run.stderr
    assert f"depends_on('a', expect=...) {REMOVED}" in run.stderr


def test_a_plugin_with_an_old_hook_warns(tmp_path):
    (tmp_path / "oldhooks.py").write_text(
        "import canary\n\n@canary.hookimpl\ndef canary_generator(root, path):\n    return None\n"
    )
    (tmp_path / "a.pyt").write_text('if __name__ == "__main__":\n    pass\n')
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    run = canary(tmp_path, "-p", "oldhooks", "find", ".", env=env)
    assert run.returncode == 0, run.stderr
    assert f"the canary_generator hook (in plugin oldhooks) {REMOVED}" in run.stderr


def test_run_s_is_a_deprecated_spelling_of_style(tmp_path):
    (tmp_path / "a.pyt").write_text('if __name__ == "__main__":\n    pass\n')
    run = canary(tmp_path, "run", "-s", "live=no", ".")
    assert run.returncode == 0 and f"-s {REMOVED}: use --style" in run.stderr, run.stderr
    assert canary(tmp_path, "run", "-h").stdout.count("live={yes,no}") == 1


def test_query_prints_no_type_keys_with_or_without_clean(tmp_path):
    (tmp_path / "a.pyt").write_text('if __name__ == "__main__":\n    pass\n')
    canary(tmp_path, "run", ".")
    record = canary(tmp_path, "query", "-j", "a")
    assert '"outcome": "SUCCESS"' in record.stdout and "__type__" not in record.stdout
    assert "__type__" not in canary(tmp_path, "query", "-j", "a", "--list").stdout
    cleaned = canary(tmp_path, "query", "-j", "a", "--clean")
    assert cleaned.stdout == record.stdout and f"--clean {REMOVED}" in cleaned.stderr
