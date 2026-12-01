# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job rerun without its upstreams still reaches them as siblings (``../NAME.p=1``)."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from _canary.core.execspace import ExecutionSpace
from _canary.execution.runtest import link_upstreams_from_earlier_sessions

ROD = """\
#!/usr/bin/env python
#VVT: parameterize : N = 1 2
#VVT: analyze : --analyze
import os, sys
import vvtest_util as vvt

def main():
    if "--analyze" in sys.argv:
        if os.path.exists(os.environ["FAIL_ONCE"]):
            os.remove(os.environ["FAIL_ONCE"])
            return 1
        for n in (1, 2):
            if open(f"../{vvt.NAME}.N={n}/out.txt").read() != f"N={n}\\n":
                return 1
        return 0
    open("out.txt", "w").write(f"N={vvt.N}\\n")
    return 0

sys.exit(main())
"""


def canary(cwd, *args, env):
    return subprocess.run(
        [sys.executable, "-m", "canary", *args], cwd=cwd, capture_output=True, text=True, env=env
    )


def test_rerun_analyze_job_reaches_upstreams_from_an_earlier_session(tmp_path):
    root = tmp_path / "src"
    (root / "rod").mkdir(parents=True)
    (root / "rod" / "rod.vvt").write_text(ROD)
    flag = tmp_path / "fail-once"
    flag.touch()
    env = {**os.environ, "FAIL_ONCE": str(flag)}

    assert canary(root, "run", "-w", ".", env=env).returncode != 0  # the analyze job failed
    rerun = canary(root, "run", env=env)  # reruns only what did not pass
    assert rerun.returncode == 0, rerun.stdout + rerun.stderr

    first, second = sorted((root / ".canary" / "sessions").iterdir())
    assert (second / "rod" / "rod").is_dir()
    for n in (1, 2):
        link = second / "rod" / f"rod.N={n}"
        assert link.is_symlink()
        assert not os.readlink(link).startswith("/")  # relative: the workspace can move
        assert link.resolve() == (first / "rod" / f"rod.N={n}").resolve()
    assert not any(p.is_symlink() for p in (first / "rod").iterdir())


def job(session_root: Path, path: str, deps=()):
    space = ExecutionSpace(root=session_root, path=Path(path), session=session_root.name)
    dependencies = [SimpleNamespace(job=d) for d in deps]
    return SimpleNamespace(workspace=space, dependencies=dependencies, display_name=lambda: path)


def test_no_link_where_a_job_of_this_session_lives(tmp_path):
    old, new = tmp_path / "s1", tmp_path / "s2"
    upstream = job(old, "a")
    sibling = job(old, "b")
    for j in (upstream, sibling):
        j.workspace.dir.mkdir(parents=True)
    nested = job(new, "a/inner", deps=[upstream])  # lives below the upstream's path
    downstream = job(new, "c", deps=[upstream, sibling])

    made = link_upstreams_from_earlier_sessions([nested, downstream])

    assert made == [new / "b"]
    assert not (new / "a").is_symlink()
