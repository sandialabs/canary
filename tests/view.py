# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""ViewManager takes its inputs and never calls back into the workspace."""

import json
from types import SimpleNamespace
from typing import Any

from _canary.workspace.view import ResultsView
from _canary.workspace.view import ViewManager
from _canary.workspace.view import ViewSettings


def _manager(tmp_path, when: str, **kwargs: Any) -> ViewManager:
    settings = ViewSettings(when=when)  # type: ignore[arg-type]
    return ViewManager(root=tmp_path, cache_dir=tmp_path / "cache", settings=settings, **kwargs)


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
