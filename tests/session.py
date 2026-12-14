# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import datetime
import types
from pathlib import Path
from typing import Any
from typing import cast

from _canary.core.status import Status
from _canary.workspace.session import Session


class DummyJob:
    def __init__(self, id: str, *, mask: Any = None, outcome: str = "SUCCESS") -> None:
        self.id = id
        self.name = id[0]
        self.mask = mask
        self.status = Status()
        self.status.set(outcome=outcome, reason=None if outcome == "SUCCESS" else "it broke")
        self.workspace = types.SimpleNamespace(path=Path(self.name))


def make_session(tmp_path: Path) -> Session:
    jobs = [DummyJob("a" * 64), DummyJob("b" * 64, outcome="FAILED")]
    session = Session(
        name="session-1", jobs=cast(Any, jobs), prefix=tmp_path / "sessions" / "session-1"
    )
    return session


def test_session_post_init_records_job_ids(tmp_path: Path) -> None:
    session = make_session(tmp_path)

    assert session.job_ids == ["a" * 64, "b" * 64]


def test_session_add_measurement(tmp_path: Path) -> None:
    session = make_session(tmp_path)

    session.add_measurement("agent", {"name": "planner", "version": "1"})
    session.add_measurement("score", 42)

    assert session.measurements.data["agent"] == {"name": "planner", "version": "1"}
    assert session.measurements.data["score"] == 42


def finish(session: Session, returncode: int) -> None:
    session.returncode = returncode
    session.started_on = datetime.datetime(2026, 8, 20, 12, 0, 0)
    session.finished_on = datetime.datetime(2026, 8, 20, 12, 1, 30)


def test_unfinished_session_is_running_with_no_results_yet(tmp_path: Path) -> None:
    data = make_session(tmp_path).to_lock_data()

    assert data["state"] == "running"
    assert data["returncode"] is None
    assert data["started_on"] is None and data["finished_on"] is None
    assert data["duration"] is None and data["summary"] is None


def test_finished_session_summarizes_outcomes_and_what_did_not_pass(tmp_path: Path) -> None:
    session = make_session(tmp_path)
    session.excluded = {"previous result = SUCCESS": 3}
    finish(session, 1)

    data = session.to_lock_data()

    assert data["state"] == "finished"
    assert data["duration"] == 90.0
    assert data["summary"]["total"] == 2
    assert data["summary"]["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
    [failed] = data["summary"]["not_passed"]
    assert failed["name"] == "b" and failed["outcome"] == "FAILED"
    assert failed["reason"] == "it broke" and failed["exec_path"] == "b"
    assert data["excluded"] == {"previous result = SUCCESS": 3}
    assert data["environment"]["pid"] > 0 and data["environment"]["canary_version"]


def test_crashed_session_says_so(tmp_path: Path) -> None:
    session = make_session(tmp_path)
    finish(session, 1)
    session.error = "RuntimeError: boom"

    assert session.to_lock_data()["state"] == "crashed"


def test_session_to_lock_data_lists_jobs_by_id_and_name(tmp_path: Path) -> None:
    session = make_session(tmp_path)
    session.returncode = 0
    session.started_on = datetime.datetime(2026, 8, 20, 12, 0, 0)
    session.finished_on = datetime.datetime(2026, 8, 20, 12, 1, 30)
    session.add_measurement("workflow", "agentic")

    data = session.to_lock_data()

    assert data["name"] == "session-1"
    assert "prefix" not in data  # a session never names its own directory
    assert data["jobs"] == [{"id": "a" * 64, "name": "a"}, {"id": "b" * 64, "name": "b"}]
    assert "job_ids" not in data

    assert data["returncode"] == 0
    assert data["started_on"] == "2026-08-20T12:00:00"
    assert data["finished_on"] == "2026-08-20T12:01:30"
    assert data["measurements"] == {"workflow": "agentic"}


def test_session_to_lock_data_includes_argv_and_config(tmp_path: Path, monkeypatch) -> None:
    session = make_session(tmp_path)

    monkeypatch.setattr("sys.argv", ["canary", "run", "default"])

    data = session.to_lock_data()

    assert data["argv"] == ["canary", "run", "default"]
    assert data["config"] == "config.json"  # the session's configuration file, not a copy


def test_session_save_writes_its_configuration_once(tmp_path: Path) -> None:
    import json

    from _canary import config

    session = make_session(tmp_path)
    with config.override():
        session.save()
        assert config.file == str(session.config_file)
        written = session.config_file.read_text()
        config.set("debug", True)
        session.save()
    assert session.config_file.read_text() == written
    assert "file" not in json.loads(written)


def test_session_save_writes_plain_json_manifest(tmp_path: Path) -> None:
    import json

    session = make_session(tmp_path)
    session.returncode = 3
    session.started_on = datetime.datetime(2026, 8, 20, 12, 0, 0)
    session.finished_on = datetime.datetime(2026, 8, 20, 12, 1, 30)
    session.add_measurement("scheduler", {"queue_wait": 12.5})

    session.save()

    lockfile = session.prefix / "session.lock"
    assert lockfile.exists()

    data = json.loads(lockfile.read_text())

    assert data["name"] == "session-1"
    assert [job["id"] for job in data["jobs"]] == ["a" * 64, "b" * 64]
    assert data["returncode"] == 3
    assert data["started_on"] == "2026-08-20T12:00:00"
    assert data["finished_on"] == "2026-08-20T12:01:30"
    assert data["measurements"]["scheduler"] == {"queue_wait": 12.5}
    assert "config" in data
    assert "argv" in data
    assert "__type__" not in data


def test_session_save_creates_prefix_directory(tmp_path: Path) -> None:
    session = make_session(tmp_path)

    assert not session.prefix.exists()

    session.save()

    assert session.prefix.exists()
    assert (session.prefix / "session.lock").exists()


def test_session_load_lock_data_from_file(tmp_path: Path) -> None:
    session = make_session(tmp_path)
    finish(session, 9)
    session.add_measurement("agent", "sandi")
    session.save()

    data = Session.load_lock_data(session.prefix / "session.lock")

    assert data["name"] == "session-1"
    assert data["returncode"] == 9
    assert data["measurements"]["agent"] == "sandi"


def test_session_load_lock_data_from_directory(tmp_path: Path) -> None:
    session = make_session(tmp_path)
    finish(session, 4)
    session.save()

    data = Session.load_lock_data(session.prefix)

    assert data["name"] == "session-1"
    assert data["returncode"] == 4


def _journaled_session(tmp_path: Path, name: str, *states: dict[str, Any]):
    import json

    from _canary.core import jobjournal
    from _canary.core import jobrecords
    from _canary.workspace.workspace import Workspace

    workspace = Workspace.create(tmp_path)
    prefix = workspace.sessions_dir / name
    prefix.mkdir(parents=True)
    (prefix / "session.lock").write_text(json.dumps({"name": name, "state": "running"}))
    records = [jobrecords.session_created(name, parent=None, root=str(tmp_path))]
    for state in states:
        records.append(jobrecords.session_state(name, authority=jobrecords.OBSERVER, **state))
    jobjournal.append(jobjournal.writer(workspace.journal_dir), records)
    return workspace, prefix


def test_crash_closes_a_session_whose_canary_died_before_its_first_state(tmp_path: Path):
    from _canary.workspace.session import crash
    from _canary.workspace.session import read_lock

    workspace, prefix = _journaled_session(tmp_path, "2026-01-01T00-00-00.000001")
    assert crash(workspace.db, prefix, "gone")
    lock = read_lock(prefix) or {}
    assert (lock["state"], lock["error"]) == ("crashed", "gone") and lock["finished_on"]


def test_crash_renders_again_a_lock_left_running_by_a_session_that_ended(tmp_path: Path):
    from _canary.workspace.session import crash
    from _canary.workspace.session import read_lock

    times = {"started_on": "2026-01-01T00:00:00", "finished_on": "2026-01-01T00:00:05"}
    ended = {"phase": "finished", "returncode": 0, "error": None, **times}
    workspace, prefix = _journaled_session(tmp_path, "2026-01-01T00-00-00.000002", ended)
    assert not crash(workspace.db, prefix, "gone")
    lock = read_lock(prefix) or {}
    assert (lock["state"], lock["returncode"], lock["duration"]) == ("finished", 0, 5.0)
