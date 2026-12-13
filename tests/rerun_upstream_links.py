# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job rerun without its upstreams still reaches them as siblings (``../NAME.p=1``), and
the workspace commands that met such reruns work."""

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


def rerun_workspace(tmp_path):
    """The analyze job failed in a first session and passed alone in a second."""
    root = tmp_path / "src"
    (root / "rod").mkdir(parents=True)
    (root / "rod" / "rod.vvt").write_text(ROD)
    flag = tmp_path / "fail-once"
    flag.touch()
    env = {**os.environ, "FAIL_ONCE": str(flag)}
    assert canary(root, "run", "-w", ".", env=env).returncode != 0  # the analyze job failed
    rerun = canary(root, "run", env=env)  # reruns only what did not pass
    assert rerun.returncode == 0, rerun.stdout + rerun.stderr
    return root, env


def test_rerun_analyze_job_reaches_upstreams_from_an_earlier_session(tmp_path):
    root, _ = rerun_workspace(tmp_path)
    first, second = sorted((root / ".canary" / "sessions").iterdir())
    assert (second / "rod" / "rod").is_dir()
    for n in (1, 2):
        link = second / "rod" / f"rod.N={n}"
        assert link.is_symlink()
        assert not os.readlink(link).startswith("/")  # relative: the workspace can move
        assert link.resolve() == (first / "rod" / f"rod.N={n}").resolve()
    assert not any(p.is_symlink() for p in (first / "rod").iterdir())


def job(session_root: Path, path: str, deps=(), options=None):
    """A job at *path* (its exec_path) of *session_root*, under ``+a+b`` with *options*."""
    exec_dir = Path("".join(f"+{o}" for o in sorted(options or ()))) / path
    space = ExecutionSpace(root=session_root, path=exec_dir, session=session_root.name)
    spec = SimpleNamespace(options=options, exec_path=Path(path))
    dependencies = [SimpleNamespace(job=d) for d in deps]
    return SimpleNamespace(
        spec=spec, workspace=space, dependencies=dependencies, display_name=lambda: path
    )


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


def test_a_job_with_options_finds_its_upstreams_beside_it(tmp_path):
    """A job under +big reaches ../solve: its upstream is linked under +big, even one
    without options and one that ran in this same session."""
    old, new = tmp_path / "s1", tmp_path / "s2"
    solve = job(old, "solve", options=["big"])
    mesh = job(new, "mesh")  # no options, this session
    for j in (solve, mesh):
        j.workspace.dir.mkdir(parents=True)
    check = job(new, "check", deps=[solve, mesh], options=["big"])

    made = link_upstreams_from_earlier_sessions([mesh, check])

    assert sorted(made) == [new / "+big" / "mesh", new / "+big" / "solve"]
    assert (new / "+big" / "solve").resolve() == solve.workspace.dir.resolve()
    assert (new / "+big" / "mesh").resolve() == mesh.workspace.dir.resolve()


def test_a_name_finds_the_job_of_that_name_not_one_of_its_family(tmp_path):
    root, env = rerun_workspace(tmp_path)
    path = Path(canary(root, "location", "-x", "rod", env=env).stdout.strip())
    assert path.name == "rod"  # the analyze job, not rod.N=1 (also of family "rod")


def test_removing_the_upstreams_session_removes_the_links_to_it(tmp_path):
    root, env = rerun_workspace(tmp_path)
    first, second = sorted((root / ".canary" / "sessions").iterdir())
    run = canary(root, "rm", "--session", first.name, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
    assert not first.exists()
    assert sorted(p.name for p in (second / "rod").iterdir()) == ["rod"]
    status = canary(root, "status", env=env)
    assert status.returncode == 0 and "1 passed" in status.stdout


def test_rebaseline_the_sessions_directory(tmp_path):
    root, env = rerun_workspace(tmp_path)
    run = canary(root, "rebaseline", ".canary/sessions", env=env)
    assert run.returncode == 0, run.stdout + run.stderr


def test_a_job_sees_its_own_directory_as_pwd(tmp_path):
    test = 'import os\nif __name__ == "__main__":\n    assert os.environ["PWD"] == os.getcwd()\n'
    (tmp_path / "pwd.pyt").write_text(test)
    run = canary(tmp_path, "run", "-w", ".", env=dict(os.environ, PWD=str(tmp_path)))
    assert run.returncode == 0, run.stdout + run.stderr
