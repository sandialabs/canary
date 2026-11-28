# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The read side every interface shares: ``app.queries``.

Listings (``canary status``, ``/canary/status``, the TUI) and failure summaries must stay
fast on large workspaces: they answer from the database's result rows and never rebuild
a job or a spec per row.
"""

import pytest

import canary
from _canary import app
from _canary.app import queries
from _canary.app import query_helpers
from _canary.persistence.database import WorkspaceDatabase
from _canary.workspace.session import Session
from _canary.workspace.workspace import Workspace

PASSES = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""

FAILS = """\
import sys
def test():
    raise ValueError("boom")
if __name__ == "__main__":
    sys.exit(test())
"""


@pytest.fixture
def ran(tmp_path, monkeypatch):
    """A workspace that ran two failing jobs and a passing one, and collected one more."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "ok.pyt").write_text(PASSES)
    (tmp_path / "run" / "bad1.pyt").write_text(FAILS)
    (tmp_path / "run" / "bad2.pyt").write_text(FAILS)
    (tmp_path / "later.pyt").write_text(PASSES)
    with canary.config.override():
        app.run(app.RunOptions(pathspec=["run"], only="all"))
        app.collect(app.CollectOptions(pathspec=["later.pyt"]))
        yield tmp_path


def refuse_rebuilding_jobs(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a listing rebuilt a spec or a job, or read a lock file")

    monkeypatch.setattr(WorkspaceDatabase, "load_specs", refuse)
    monkeypatch.setattr(Workspace, "find_job", refuse)
    monkeypatch.setattr(Workspace, "find_jobspec", refuse)
    monkeypatch.setattr(query_helpers, "_batch_locks", refuse)
    monkeypatch.setattr(Session, "load_lock_data", refuse)


def test_job_listing_comes_from_the_database_alone(ran, monkeypatch):
    refuse_rebuilding_jobs(monkeypatch)
    records = {r["name"]: r for r in queries.list_jobs()}
    assert {name: r["status"]["category"] for name, r in records.items()} == {
        "bad1": "FAIL",
        "bad2": "FAIL",
        "later": "NOTRUN",
        "ok": "PASS",
    }
    assert records["ok"]["last_activity"] is None
    assert queries.workspace_summary()["spec_count"] == 4


def test_failure_groups_read_logs_but_rebuild_no_job(ran, monkeypatch):
    refuse_rebuilding_jobs(monkeypatch)
    (group,) = queries.failure_groups(session="latest")
    assert group["count"] == 2
    assert group["exception_type"] == "ValueError"
    assert sorted(job["name"] for job in group["jobs"]) == ["bad1", "bad2"]


def test_sessions_and_jobs_resolve_latest_and_prefixes(ran):
    latest = Workspace.load().latest_session()
    assert latest is not None
    assert queries.session_document("latest")["session_id"] == latest
    assert queries.session_document(latest[:-1])["session_id"] == latest
    assert {r["name"] for r in queries.session_jobs("latest")} == {"ok", "bad1", "bad2"}
    (ok,) = [r for r in queries.session_jobs("latest") if r["name"] == "ok"]
    assert queries.job_document("ok", session="latest")["id"] == ok["id"]
    assert [r["id"] for r in queries.job_history(ok["id"][:7])] == [ok["id"]]
