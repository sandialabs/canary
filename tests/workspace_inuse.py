# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The workspace in-use lock: removal refuses while a canary command or server uses it."""

import json
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest

import canary
from _canary import app
from _canary.workspace import inuse
from _canary.workspace.workspace import Workspace

PASSING = (
    'import sys\ndef test():\n    return 0\nif __name__ == "__main__":\n    sys.exit(test())\n'
)


def _holder(root):
    """A separate process holding the shared lock until killed; returns once it holds it."""
    code = textwrap.dedent(
        f"""
        import sys, time
        from _canary.workspace import inuse
        with inuse.using({str(root)!r}):
            print("holding", flush=True)
            time.sleep(600)
        """
    )
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None and proc.stdout.readline().strip() == "holding"
    return proc


def test_removal_refuses_while_another_process_uses_the_workspace(tmp_path):
    root = Workspace.create(tmp_path).root
    holder = _holder(root)
    try:
        with pytest.raises(inuse.WorkspaceInUseError, match="stop it first"):
            Workspace.detach(tmp_path)
        assert root.exists()
    finally:
        holder.kill()
        holder.wait()
    assert Workspace.detach(tmp_path) is not None
    assert not root.exists()


def test_a_killed_holder_leaves_no_stale_lock(tmp_path):
    root = Workspace.create(tmp_path).root
    holder = _holder(root)
    holder.send_signal(signal.SIGKILL)  # no finally, no atexit
    holder.wait()
    assert Workspace.detach(tmp_path) is not None


def test_many_may_use_a_workspace_at_once(tmp_path):
    root = Workspace.create(tmp_path).root
    holders = [_holder(root) for _ in range(3)]
    try:
        with inuse.using(root):  # a fourth, in this process
            with pytest.raises(inuse.WorkspaceInUseError):
                Workspace.remove(tmp_path)
    finally:
        for holder in holders:
            holder.kill()
            holder.wait()
    assert Workspace.remove(tmp_path) is not None


def test_run_w_refuses_while_the_workspace_is_in_use(tmp_path, monkeypatch):
    """Through app.run, not only the command line (the old CLI hook missed this)."""
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "ok.pyt").write_text(PASSING)
    root = Workspace.create(tmp_path).root
    monkeypatch.chdir(tmp_path)
    holder = _holder(root)
    try:
        with canary.config.override(), pytest.raises(inuse.WorkspaceInUseError):
            app.run(app.RunOptions(pathspec=[str(tmp_path / "ok")], wipe=True))
        assert root.exists()
    finally:
        holder.kill()
        holder.wait()


def test_reindex_refuses_while_the_workspace_is_in_use(tmp_path):
    workspace = Workspace.create(tmp_path)
    holder = _holder(workspace.root)
    try:
        with pytest.raises(inuse.WorkspaceInUseError, match="cannot reindex"):
            workspace.reindex()
    finally:
        holder.kill()
        holder.wait()
    assert workspace.reindex().records == 1  # its own op.begin
    assert [op["command"] for op in workspace.db.get_operations()] == ["reindex"]


def test_a_running_canary_run_holds_the_workspace(tmp_path):
    (tmp_path / "slow").mkdir()
    (tmp_path / "slow" / "slow.pyt").write_text(
        'import sys, time\nif __name__ == "__main__":\n    time.sleep(30)\n    sys.exit(0)\n'
    )

    def canary_(*args):
        return subprocess.run(
            [sys.executable, "-m", "canary", *args], cwd=tmp_path, capture_output=True, text=True
        )

    assert canary_("init", ".").returncode == 0
    run = subprocess.Popen(
        [sys.executable, "-m", "canary", "run", "slow"],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.time() + 60
        while not list((tmp_path / ".canary").glob("sessions/*/slow")):
            assert time.time() < deadline and run.poll() is None, "the run never started"
            time.sleep(0.1)
        refused = canary_("rm")
        assert refused.returncode != 0 and "stop it first" in refused.stderr, refused.stderr
        assert (tmp_path / ".canary").exists()
    finally:
        os.killpg(run.pid, signal.SIGKILL)
        run.wait()
    assert canary_("rm").returncode == 0


@pytest.mark.parametrize("command", [["reindex"], ["run", "ok"]], ids=["reindex", "run"])
def test_a_session_whose_canary_was_killed_is_closed_by_the_next_command(tmp_path, command):
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "ok.pyt").write_text(PASSING)
    (tmp_path / "slow").mkdir()
    (tmp_path / "slow" / "slow.pyt").write_text(
        'import time\nif __name__ == "__main__":\n    time.sleep(10)\n'
    )

    def canary_(*args):
        return subprocess.run(
            [sys.executable, "-m", "canary", *args], cwd=tmp_path, capture_output=True, text=True
        )

    run = subprocess.Popen(
        [sys.executable, "-m", "canary", "run", "-w", "slow"],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.time() + 60
    while not list((tmp_path / ".canary").glob("sessions/*/slow/testcase.lock")):
        assert time.time() < deadline and run.poll() is None, "the run never started"
        time.sleep(0.1)
    time.sleep(1.0)
    os.killpg(run.pid, signal.SIGKILL)
    run.wait()
    (session,) = (tmp_path / ".canary" / "sessions").iterdir()
    inflight = tmp_path / ".canary" / "var/lib/journal/inflight"
    assert (inflight / session.name).exists()

    cp = canary_(*command)
    assert cp.returncode == 0, cp.stderr
    assert f"Closed session {session.name}" in cp.stdout + cp.stderr
    lock = json.loads((session / "session.lock").read_text())
    assert lock["state"] == "crashed"
    assert not (inflight / session.name).exists()
    assert lock["finished_on"] is not None
    status = json.loads(canary_("status", "--json", "--outcome", "all").stdout)
    assert {job["name"]: job["status"]["outcome"] for job in status}["slow"] == "INTERRUPTED"
    killed, closer = json.loads(canary_("log", "--json").stdout)
    assert (killed["state"], killed["returncode"]) == ("interrupted", None)
    assert [s["name"] for s in killed["sessions"]] == [session.name]
    assert (closer["command"], closer["state"]) == (command[0], "finished")
    assert list(inflight.iterdir()) == []
    verified = canary_("verify")  # the closer sealed what it closed
    assert verified.returncode == 0 and "note: session" not in verified.stdout, verified.stdout


def _session(workspace, name, *, parent=None, writer=None, phase="running", host=None):
    """A session at *phase*, journaled in a file named for *writer*'s pid (this process's
    by default, which is alive) on *host* (this one by default)."""
    from _canary.core import jobrecords
    from _canary.util import journal
    from _canary.util.filesystem import gethost

    (workspace.sessions_dir / name).mkdir(parents=True, exist_ok=True)
    lock = {"name": name, "state": "running", "parent": parent}
    (workspace.sessions_dir / name / "session.lock").write_text(json.dumps(lock))
    state = dict(started_on=None, finished_on=None, returncode=None, error=None)
    records = [
        jobrecords.session_created(
            name,
            parent=parent,
            root=str(workspace.root.parent),
            environment={"host": host or gethost()},
        ),
        jobrecords.session_state(name, phase=phase, authority=jobrecords.OBSERVER, **state),
    ]
    folder = workspace.journal_dir / "inflight" / name
    folder.mkdir(parents=True, exist_ok=True)
    text = "".join(journal.dumps(record) + "\n" for record in records)
    pid = os.getpid() if writer is None else writer
    writer_host = journal.host_id() if host is None else f"{host}+1"
    (folder / f"{writer_host}~{pid}~{phase}.jsonl").write_text(text)


def _dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def test_only_sessions_whose_writers_on_this_host_all_exited_are_closed(tmp_path):
    workspace = Workspace.create(tmp_path)
    _session(workspace, "2026-01-01T00-00-00.000001", writer=os.getpid())
    _session(workspace, "2026-01-01T00-00-00.000002", writer=_dead_pid())
    assert workspace.close_dead_sessions() == ["2026-01-01T00-00-00.000002"]
    states = {
        p.name: json.loads((p / "session.lock").read_text())["state"]
        for p in workspace.sessions_dir.iterdir()
    }
    assert states == {
        "2026-01-01T00-00-00.000001": "running",
        "2026-01-01T00-00-00.000002": "crashed",
    }


def test_a_session_a_batch_launched_is_left_while_its_parent_runs(tmp_path):
    workspace = Workspace.create(tmp_path)
    parent, child = "2026-01-01T00-00-00.000001", "2026-01-01T00-00-00.000002"
    _session(workspace, parent)
    _session(workspace, child, parent={"session": parent, "job": "b"}, writer=_dead_pid())
    assert workspace.close_dead_sessions() == []
    (workspace.sessions_dir / parent / "session.lock").unlink()
    _session(workspace, parent, phase="crashed")
    assert workspace.close_dead_sessions() == [child]


def test_a_session_left_running_on_another_host_is_closed_when_asked(tmp_path):
    workspace = Workspace.create(tmp_path)
    parent, child, here = (f"2026-01-01T00-00-00.00000{i}" for i in (1, 2, 3))
    _session(workspace, parent, host="elsewhere")
    _session(workspace, child, parent={"session": parent, "job": "b"}, host="node7")
    _session(workspace, here)
    assert workspace.close_dead_sessions() == []
    with pytest.raises(ValueError, match="a canary on this host is writing it"):
        workspace.close_session(here)
    assert workspace.close_session(parent) == [parent, child]
    states = {
        p.name: json.loads((p / "session.lock").read_text())["state"]
        for p in workspace.sessions_dir.iterdir()
    }
    assert states == {parent: "crashed", child: "crashed", here: "running"}
    inflight = workspace.journal_dir / "inflight"
    assert sorted(p.name for p in inflight.iterdir()) == [here]
    with pytest.raises(ValueError, match="not running"):
        workspace.close_session(parent)


def test_log_and_status_name_the_host_a_session_runs_on(tmp_path):
    from _canary.app.queries import operation_history
    from _canary.cli.log import format_operation_history

    workspace = Workspace.create(tmp_path)
    parent, child = "2026-01-01T00-00-00.000001", "2026-01-01T00-00-00.000002"
    _session(workspace, parent, host="elsewhere")
    _session(workspace, child, parent={"session": parent, "job": "slurm-" + "a" * 64})
    lines = format_operation_history(operation_history(workspace), tmp_path).splitlines()
    assert "running on elsewhere" in lines[1]
    assert lines[2].split()[2:4] == ["└─", "slurm-aaaaaaa"]
    assert "running on" not in lines[2] and child in lines[2]
    from _canary.cli.status import get_attribute
    from _canary.core.job import JobPhase
    from _canary.core.job import JobState
    from _canary.core.status import Status

    row = {"state": JobState(JobPhase.RUNNING), "status": Status(), "host": "elsewhere"}
    assert get_attribute(row, "status_name") == "[cyan]RUNNING on elsewhere[/cyan]"


def test_reindex_close_ends_the_session_named(tmp_path):
    workspace = Workspace.create(tmp_path)
    name = "2026-01-01T00-00-00.000001"
    _session(workspace, name, host="elsewhere")
    cp = subprocess.run(
        [sys.executable, "-m", "canary", "reindex", "--close", name],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert cp.returncode == 0, cp.stderr
    assert f"Closed {name}" in cp.stdout
    lock = json.loads((workspace.sessions_dir / name / "session.lock").read_text())
    assert lock["state"] == "crashed" and "canary on elsewhere exited" in lock["error"]


def test_rm_session_says_it_was_removed(tmp_path):
    Workspace.create(tmp_path)
    cp = subprocess.run(
        [sys.executable, "-m", "canary", "rm", "--session", "latest"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert cp.returncode == 1 and "canary rm --session was removed" in cp.stderr
    assert (tmp_path / ".canary").exists()
