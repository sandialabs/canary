# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""ViewManager takes its inputs and never calls back into the workspace."""

import json
import time
from types import SimpleNamespace
from typing import Any

from _canary.testing import CanaryCommand
from _canary.workspace.view import ResultsView
from _canary.workspace.view import ViewManager
from _canary.workspace.view import ViewSettings


def _manager(tmp_path, when: str, **kwargs: Any) -> ViewManager:
    settings = ViewSettings(when=when)  # type: ignore[arg-type]
    return ViewManager(root=tmp_path, run_dir=tmp_path / "run", settings=settings, **kwargs)


def test_live_view_is_returned_by_start_for_the_caller_to_register(tmp_path):
    manager = _manager(tmp_path, "always")
    view = manager.start()
    assert isinstance(view, ResultsView)
    assert view.dir.exists()
    assert manager.start() is None  # idempotent


def test_disabled_and_deferred_views_are_not_returned_by_start(tmp_path):
    assert _manager(tmp_path, "never").start() is None
    assert _manager(tmp_path, "on_success").start() is None


def test_deferred_finish_falls_back_to_session_jobs_then_load_jobs(tmp_path):
    passing = SimpleNamespace(status=SimpleNamespace(is_failure=lambda: False))
    calls: list[int] = []

    def load_jobs() -> list[Any]:
        calls.append(1)
        return [passing]

    with_jobs = _manager(tmp_path, "on_failure", jobs=[passing], load_jobs=load_jobs)
    with_jobs.start()
    assert with_jobs.finish() is None  # nothing failed: no view
    assert calls == []

    without_jobs = _manager(tmp_path, "on_failure", load_jobs=load_jobs)
    without_jobs.start()
    assert without_jobs.finish() is None
    assert calls == [1]


def _job(tmp_path, job_id: str, outcome: str = "NONE") -> Any:
    source = tmp_path / "sessions" / job_id
    source.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(
        id=job_id,
        view_path=f"tests/{job_id}",
        workspace=SimpleNamespace(dir=source, session="s1"),
        status=SimpleNamespace(outcome=SimpleNamespace(name=outcome), is_skipped=lambda: False),
    )


def _entries(view: ResultsView) -> dict[str, Any]:
    return json.loads(view.manifest_file.read_text())["entries"]


def test_live_view_links_jobs_at_once_and_batches_manifest_writes(tmp_path):
    manager = _manager(tmp_path, "always", flush_interval=3600)
    view = manager.start()
    assert view is not None
    a, b = _job(tmp_path, "a"), _job(tmp_path, "b")
    manager.sync(a)
    manager.sync(b)
    assert (view.dir / "tests/a").is_symlink() and (view.dir / "tests/b").is_symlink()
    assert _entries(view) == {}  # not yet written
    a.status.outcome.name = "SUCCESS"
    manager.sync(a)
    manager.finish()
    entries = _entries(view)
    assert set(entries) == {"a", "b"}
    assert entries["a"]["outcome"] == "SUCCESS"


def test_live_view_keeps_another_process_manifest_writes(tmp_path):
    manager = _manager(tmp_path, "always", flush_interval=3600)
    view = manager.start()
    assert view is not None
    manager.sync(_job(tmp_path, "a"))
    # Another process (e.g. a re-entrant batch) records its own job meanwhile.
    other = _manager(tmp_path, "always", flush_interval=0)
    other.start()
    other.sync(_job(tmp_path, "b"))
    manager.sync(_job(tmp_path, "c"))
    manager.finish()
    assert set(_entries(view)) == {"a", "b", "c"}


def test_always_is_live():
    assert ViewSettings(when="always").when == "live"
    assert ViewSettings().when == "auto"


def test_auto_view_applies_a_burst_of_updates_in_one_locked_pass(tmp_path, monkeypatch):
    manager = _manager(tmp_path, "auto", batch_interval=3600, flush_interval=0)
    view = manager.start()
    assert view is not None
    locks: list[int] = []
    locked = manager.locked

    def counting_locked():
        locks.append(1)
        return locked()

    monkeypatch.setattr(manager, "locked", counting_locked)
    first, *rest = [_job(tmp_path, name) for name in "abcd"]
    manager.sync(first)  # the first update after a quiet spell is applied at once
    assert (view.dir / "tests/a").is_symlink() and len(locks) == 1
    for job in rest:
        manager.sync(job)
    assert not (view.dir / "tests/b").exists() and len(locks) == 1
    rest[0].status.outcome.name = "SUCCESS"
    manager.sync(rest[0])  # the same job again: still one queued update
    manager.finish()
    assert len(locks) == 3  # the queued updates in one pass, then the final manifest write
    assert all((view.dir / f"tests/{name}").is_symlink() for name in "abcd")
    entries = _entries(view)
    assert set(entries) == set("abcd") and entries["b"]["outcome"] == "SUCCESS"


def test_auto_view_applies_queued_updates_when_the_interval_ends(tmp_path):
    manager = _manager(tmp_path, "auto", batch_interval=0.2, flush_interval=0)
    view = manager.start()
    assert view is not None
    manager.sync(_job(tmp_path, "a"))
    manager.sync(_job(tmp_path, "b"))  # queued; no further sync comes to apply it
    assert not (view.dir / "tests/b").exists()
    deadline = time.monotonic() + 5
    while not (view.dir / "tests/b").is_symlink() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (view.dir / "tests/b").is_symlink()
    manager.finish()
    assert set(_entries(view)) == {"a", "b"}


def test_a_run_leaves_a_directory_that_is_not_a_view_alone(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "TestResults").mkdir()
    (tmp_path / "a.pyt").write_text("import canary_pyt\n")
    assert CanaryCommand("run")(".").returncode == 0
    assert not list((tmp_path / "TestResults").iterdir())


def test_a_job_that_cannot_be_added_is_left_out_of_the_view(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "base").mkdir()
    (tmp_path / "base/base.pyt").write_text("import canary_pyt\n")
    CanaryCommand("run")("base")
    (tmp_path / "base/new.pyt").write_text("import canary_pyt\n")
    # TestResults/base links to the first job: TestResults/base/new would go in its directory
    p = CanaryCommand("run")(".", capture_output=True, text=True)
    assert p.returncode == 0
    assert p.stderr.count("new is left out of the results view") == 1
    assert CanaryCommand("view")("refresh").returncode == 0


def test_a_run_ends_normally_when_the_view_cannot_be_finished(tmp_path, monkeypatch):
    def fail(self):
        raise OSError("No space left on device")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ViewManager, "finish", fail)
    (tmp_path / "a.pyt").write_text("import canary_pyt\n")
    p = CanaryCommand("run", in_process=True)(".", capture_output=True, text=True)
    assert p.returncode == 0
    assert "The results view is incomplete: No space left" in p.stderr
