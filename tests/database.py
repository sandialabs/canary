# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import Generator
from typing import Protocol

import pytest

from _canary.persistence.database import NotASelection
from _canary.persistence.database import WorkspaceDatabase
from _canary.persistence.database import prefix_upper_bound
from _canary.testing import generate_random_jobs
from _canary.testing import generate_random_jobspecs

if TYPE_CHECKING:
    from _canary.core.jobspec import JobSpec


class MakeRandomSpecs(Protocol):
    def __call__(
        self, root: Path, count: int = 10, max_params: int = 3, max_rows: int = 5
    ) -> list["JobSpec"]: ...


@pytest.fixture
def db(tmp_path: Path) -> Generator[WorkspaceDatabase, None, None]:
    f = tmp_path / "db.sqlite3"
    db = WorkspaceDatabase.create(f)
    yield db
    db.close()


@pytest.fixture
def make_random_specs():
    def factory(root: Path, count: int = 10, max_params: int = 3, max_rows: int = 5):
        return generate_random_jobspecs(root, count=count, max_params=max_params, max_rows=max_rows)

    return factory


@pytest.fixture
def make_session():
    def factory(root: Path, count: int = 10, max_params: int = 3, max_rows: int = 5):
        jobs = generate_random_jobs(root, count=count, max_params=max_params, max_rows=max_rows)
        for i, job in enumerate(jobs):
            base = float(10 + i)
            job.timekeeper.open(at=base)
            job.timekeeper.stage(at=base + 0.1)
            job.timekeeper.start(at=base + 0.2)
            job.timekeeper.stop(at=base + 0.8)
            job.timekeeper.close(at=base + 1.0)
            job.status.set(category="PASS", outcome="SUCCESS")
            if job.workspace.session is None:
                job.workspace.session = "session"
        session = SimpleNamespace(name="session", jobs=jobs)
        return session

    return factory


def spec_ids(specs):
    return {s.id for s in specs}


def test_put_and_load_specs_roundtrip(db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs):
    specs = make_random_specs(db.path.parent, count=5)

    db.put_specs(specs)
    loaded = db.load_specs()

    assert spec_ids(loaded) == spec_ids(specs)


def test_dependencies_roundtrip(db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs):
    specs = make_random_specs(db.path.parent, count=6)

    db.put_specs(specs)
    loaded = {s.id: s for s in db.load_specs()}

    for s in specs:
        orig = {d.spec.id for d in s.dependencies}
        new = {d.spec.id for d in loaded[s.id].dependencies}
        assert orig == new


def test_loading_a_spec_the_index_does_not_hold_loads_nothing(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs
):
    """A meta job's spec is in its lock only: loading it by ID finds nothing, and does not
    trip over the other specs' dependencies."""
    specs = []
    while not any(s.dependencies for s in specs):  # the random specs depend on others at times
        specs = make_random_specs(db.path.parent, count=10)
    db.put_specs(specs)
    assert db.get_edges() and db.get_edges([]) == []
    assert db.load_specs(["local-" + "0" * 64]) == []


# -----------------------------------------------------------------------------
# Spec ID resolution
# -----------------------------------------------------------------------------


def test_resolve_unique_prefix(db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs):
    specs = make_random_specs(db.path.parent, count=3)
    db.put_specs(specs)

    full = specs[0].id
    prefix = full[:6]

    assert db.resolve_spec_id(prefix) == full


def test_resolve_missing_prefix_returns_none(db: WorkspaceDatabase):
    assert db.resolve_spec_id("deadbeef") is None


# -----------------------------------------------------------------------------
# Dependency graph traversal
# -----------------------------------------------------------------------------


def xx_test_upstream_and_downstream(db: WorkspaceDatabase, make_linear_specs):
    """
    A -> B -> C
    """
    specs = make_linear_specs(3)
    db.put_specs(specs)

    A, B, C = specs

    downstream = db.get_downstream_ids([A.id])
    assert downstream == {B.id, C.id}

    upstream = db.get_upstream_ids([C.id])
    assert upstream == {A.id, B.id}


def test_get_dependency_graph_includes_all_nodes(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs
):
    specs = make_random_specs(db.path.parent, count=5)
    db.put_specs(specs)

    graph = db.get_dependency_graph()

    for s in specs:
        assert s.id in graph


# -----------------------------------------------------------------------------
# Selections
# -----------------------------------------------------------------------------


def test_put_and_load_selection(db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs):
    specs = make_random_specs(db.path.parent, count=4)
    db.put_specs(specs)

    db.put_selection(tag="smoke", specs=specs[:2], scanpaths={"tests": ["a", "b"]}, owners=["me"])

    meta = db.get_selection_metadata("smoke")
    assert meta["tag"] == "smoke"
    assert meta["scanpaths"] == {"tests": ["a", "b"]}

    loaded = db.load_specs_by_tagname("smoke")
    assert {s.id for s in loaded} == {s.id for s in specs[:2]}


def test_rename_selection(db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs):
    specs = make_random_specs(db.path.parent, count=2)
    db.put_specs(specs)
    db.put_selection(tag="old", specs=specs, scanpaths={})

    db.rename_selection("old", "new")

    assert db.is_selection("new")
    assert not db.is_selection("old")


def test_rename_selection_to_itself_keeps_it(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, monkeypatch
):
    specs = make_random_specs(db.path.parent, count=2)
    db.put_specs(specs)
    db.put_selection(tag="old", specs=specs, scanpaths={})
    import _canary.util.journal as journal

    monkeypatch.setattr(journal.time, "time", lambda: 1.0e9)
    db.rename_selection("old", "old")

    assert db.is_selection("old")


def test_missing_selection_raises(db: WorkspaceDatabase):
    with pytest.raises(NotASelection):
        db.get_selection_metadata("nope")


# -----------------------------------------------------------------------------
# Results
# -----------------------------------------------------------------------------


def test_put_and_get_results(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent)
    db.put_results(*session.jobs)
    results = db.get_results()
    for spec_id, result in results.items():
        assert result["id"] == spec_id
        assert result["status"] is not None
        assert result["timekeeper"] is not None
        assert result["measurements"] is not None


def test_store_specs_and_results_without_blake2b(db: WorkspaceDatabase, make_session, monkeypatch):
    # Some FIPS builds expose OpenSSL's BLAKE2b without a digest_size argument.
    def unavailable(*args, **kwargs):
        raise TypeError("'digest_size' is an invalid keyword argument for openssl_blake2b()")

    monkeypatch.setattr(hashlib, "blake2b", unavailable, raising=False)
    job = make_session(db.path.parent, count=1).jobs[0]
    job.add_measurement("answer", 42)
    db.put_specs([job.spec])
    db.put_results(job)
    assert db.has_spec(job.id)
    assert db.get_results()[job.id]["measurements"].data["answer"] == 42


def test_listing_reads_answer_from_sql(db: WorkspaceDatabase, make_session):
    """The reads ``canary status``/``info`` list from, without rebuilding the specs."""
    session = make_session(db.path.parent, count=4)
    db.put_specs([job.spec for job in session.jobs])
    specs = db.load_specs()
    ran, never = session.jobs[:-1], session.jobs[-1]
    db.put_results(*ran)
    ran_ids = {job.id for job in ran}

    assert db.count_specs() == len(specs)
    assert {s.id for s in db.specs_without_results()} == {s.id for s in specs} - ran_ids
    assert never.id in {s.id for s in db.specs_without_results([never.id])}
    assert db.specs_without_results([ran[0].id]) == []
    assert db.spec_roots() == sorted({str(s.file_root) for s in specs})
    assert db.spec_stdout(never.id) == never.spec.stdout
    assert db.spec_id_for_name(ran[1].name) == ran[1].id
    assert db.spec_id_for_name(never.name) is None  # it never ran


def test_result_history(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent)
    for job in session.jobs:
        job.workspace.session = "s1"
    db.put_results(*session.jobs)

    for i, job in enumerate(session.jobs):
        base = float(100 + i)
        job.timekeeper.open(at=base)
        job.timekeeper.stage(at=base + 0.1)
        job.timekeeper.start(at=base + 0.2)
        job.timekeeper.stop(at=base + 0.8)
        job.timekeeper.close(at=base + 1.0)
        job.status.set(category="PASS", outcome="SUCCESS")
        job.workspace.session = "s2"
    db.put_results(*session.jobs)

    spec_id = session.jobs[0].id
    history = db.get_result_history(spec_id)
    assert len(history) == 2
    assert {history[0]["session"], history[1]["session"]} == {"s1", "s2"}


def test_reconcile_running_jobs_flips_non_terminal_rows(db: WorkspaceDatabase, make_session):
    """Non-terminal (running/pending) rows are flipped to a terminal failure."""
    from _canary.core.job import JobPhase

    session = make_session(db.path.parent)
    # Simulate a mix: some jobs finished (DONE/SUCCESS), some left running/pending.
    running = session.jobs[: len(session.jobs) // 2]
    finished = session.jobs[len(session.jobs) // 2 :]
    for job in running:
        job.state.phase = JobPhase.RUNNING
        job.status.reset()
    for job in finished:
        job.state.phase = JobPhase.DONE
        job.status.set(category="PASS", outcome="SUCCESS")
    db.put_results(*session.jobs)

    n = db.reconcile_running_jobs("session")
    assert n == len(running)

    results = db.get_results()
    for job in running:
        r = results[job.id]
        assert r["state"].phase == JobPhase.DONE
        assert r["status"].outcome.name == "BROKEN"
        assert r["status"].category.value == "FAIL"
        assert r["status"].reason
    for job in finished:
        r = results[job.id]
        assert r["state"].phase == JobPhase.DONE
        assert r["status"].outcome.name == "SUCCESS"


def test_reconcile_running_jobs_noop_when_all_terminal(db: WorkspaceDatabase, make_session):
    """Reconciliation does nothing when every row is already terminal."""
    from _canary.core.job import JobPhase

    session = make_session(db.path.parent)
    for job in session.jobs:
        job.state.phase = JobPhase.DONE
        job.status.set(category="PASS", outcome="SUCCESS")
    db.put_results(*session.jobs)
    assert db.reconcile_running_jobs("session") == 0
    results = db.get_results()
    for job in session.jobs:
        assert results[job.id]["status"].outcome.name == "SUCCESS"


# -----------------------------------------------------------------------------
# View-based selection
# -----------------------------------------------------------------------------


def test_select_from_view_glob(db: WorkspaceDatabase):
    from _canary.core.jobspec import JobSpec

    root = db.path.parent
    a = JobSpec(file_root=root, file_path=Path("foo/a_b/test.py"), family="a", id="a" * 64)
    b = JobSpec(file_root=root, file_path=Path("foo/axb/test.py"), family="b", id="b" * 64)
    c = JobSpec(file_root=root, file_path=Path("bar/test.py"), family="c", id="c" * 64)
    db.put_specs([a, b, c])

    assert sorted(db.select_from_view(["foo/%"])) == [a.id, b.id]
    # The _ in "a_b" is literal: the glob does not also match "axb".
    assert db.select_from_view([f"{a.exec_path.parent.as_posix()}/%"]) == [a.id]
    assert sorted(db.select_from_view(["foo/a_b/%", "bar/%"])) == [a.id, c.id]
    assert db.select_from_view(["baz/%"]) == []


def test_select_from_view_escapes_like_wildcards(db: WorkspaceDatabase):
    from _canary.core.jobspec import JobSpec

    root = db.path.parent
    a = JobSpec(file_root=root, file_path=Path("foo/a_b/test.py"), family="a", id="a" * 64)
    b = JobSpec(file_root=root, file_path=Path("foo/axb/test.py"), family="b", id="b" * 64)
    db.put_specs([a, b])

    ids = db.select_from_view([f"{a.exec_path.as_posix()}/{a.file.name}"])

    assert ids == [a.id]


def test_get_results_uses_latest_inserted_row_not_lexicographic_session(db: WorkspaceDatabase):
    from _canary.core.execspace import ExecutionSpace
    from _canary.core.job import Job
    from _canary.core.job import JobPhase
    from _canary.core.jobspec import JobSpec

    root = db.path.parent
    spec = JobSpec(
        file_root=root, file_path=Path("case.pyt"), family="case", id="c" * 64, timeout=10.0
    )
    db.put_specs([spec])

    old = Job(
        spec=spec,
        workspace=ExecutionSpace(
            root=root / "sessions" / "m-session", path=Path("case"), session="m-session"
        ),
    )
    old.status.set(outcome="FAILED")
    old.state.phase = JobPhase.DONE

    new = Job(
        spec=spec,
        workspace=ExecutionSpace(
            root=root / "sessions" / "2026-01-01", path=Path("case"), session="2026-01-01"
        ),
    )
    new.status.set(outcome="SUCCESS")
    new.state.phase = JobPhase.DONE

    db.put_results(old)
    db.put_results(new)

    result = db.get_results()[spec.id]

    assert result["session"] == "2026-01-01"
    assert result["status"].outcome.name == "SUCCESS"


# -----------------------------------------------------------------------------
# Specs and tags are folded from the journal
# -----------------------------------------------------------------------------


def _spec_tables(db: WorkspaceDatabase) -> dict[str, list[tuple]]:
    tables = ("specs", "specs_meta", "spec_deps", "selections", "tags")
    return {t: sorted(db.connection.execute(f"SELECT * FROM {t}").fetchall()) for t in tables}


def test_deleted_database_is_rebuilt_from_the_journal(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path
):
    specs = make_random_specs(tmp_path, count=8)
    db.put_specs(specs)
    specs[0].keywords = [*specs[0].keywords, "changed_kw"]
    db.put_specs(specs)
    db.put_selection("smoke", specs[:3], owners=["me"])
    db.put_selection("all", specs)
    db.put_selection("gone", specs[:1])
    db.rename_selection("smoke", "quick")
    db.delete_selection("gone")
    before = _spec_tables(db)
    db.close()
    for path in db.path.parent.glob(db.path.name + "*"):
        path.unlink()

    rebuilt = WorkspaceDatabase.create(db.root)
    rebuilt.reindex()
    assert _spec_tables(rebuilt) == before
    assert rebuilt.tags == ["all", "quick"]
    assert rebuilt.get_selection_metadata("quick")["owners"] == ["me"]
    assert "changed_kw" in rebuilt.load_specs([specs[0].id])[0].keywords
    rebuilt.close()


def test_spec_deps_follow_the_latest_spec(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path
):
    from _canary.core.jobspec import SpecDependency

    specs = make_random_specs(tmp_path, count=6)
    spec, upstream = specs[0], specs[-1]
    spec.dependencies = [SpecDependency(spec=upstream)]
    db.put_specs(specs)
    expected = {(s.id, d.spec.id) for s in specs for d in s.dependencies}
    assert (spec.id, upstream.id) in expected
    assert set(db.get_edges()) == expected
    spec.dependencies = []
    db.put_specs(specs)
    assert set(db.get_edges()) == {e for e in expected if e[0] != spec.id}


def test_selections_hold_only_a_tags_latest_members(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path
):
    specs = make_random_specs(tmp_path, count=4)
    db.put_specs(specs)
    db.put_selection("t", specs)
    db.put_selection("t", specs[:1])
    assert db.tag_counts() == {"t": 1}
    assert {s.id for s in db.load_specs_by_tagname("t")} == {specs[0].id}
    db.put_selection("empty", [])
    assert db.is_selection("empty") and db.tag_counts()["empty"] == 0
    db.delete_selection("t")
    assert not db.is_selection("t")
    rows = db.connection.execute("SELECT tag FROM selections").fetchall()
    assert rows == []


def test_specs_are_written_through_without_rereading_the_journal(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path, monkeypatch
):
    from _canary.util import journal

    specs = make_random_specs(tmp_path, count=4)
    db.put_specs(specs[:2])
    reads: list[Path] = []
    real = journal.read_segment
    monkeypatch.setattr(journal, "read_segment", lambda p, o=0: reads.append(p) or real(p, o))
    db.put_specs(specs)
    assert reads == []
    assert db.count_specs() == len(specs)


def test_a_store_the_journal_refuses_fails_and_changes_nothing(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path, monkeypatch
):
    from _canary.util.journal import JournalWriter

    specs = make_random_specs(tmp_path, count=3)

    def refuse(self, records, *, sync=True):
        raise OSError("disk full")

    monkeypatch.setattr(JournalWriter, "extend", refuse)
    with pytest.raises(OSError, match="disk full"):
        db.put_specs(specs)
    assert db.count_specs() == 0


# -----------------------------------------------------------------------------
# Read-only query surface (schema / stats / select)
# -----------------------------------------------------------------------------


def test_select_rejects_non_select_statements(db: WorkspaceDatabase):
    for statement in (
        "DELETE FROM specs",
        "DROP TABLE specs",
        "INSERT INTO specs VALUES ('x','{}')",
    ):
        with pytest.raises(ValueError):
            db.select(statement)


def test_select_returns_rows_as_dicts(db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs):
    specs = make_random_specs(db.path.parent, count=3)
    db.put_specs(specs)

    rows = db.select("SELECT spec_id FROM specs ORDER BY spec_id")

    assert {row["spec_id"] for row in rows} == spec_ids(specs)


def test_schema_reports_table_definitions(db: WorkspaceDatabase):
    schema = db.get_schema()

    assert {"specs", "spec_deps", "selections", "results"} <= set(schema)
    assert schema["specs"].strip().upper().startswith("CREATE TABLE")


def test_a_result_read_back_names_the_attempt_it_was_saved_as(db: WorkspaceDatabase, make_session):
    import json

    from _canary.core.job import attempt_of

    session = make_session(db.path.parent, count=1)
    job = session.jobs[0]
    job.timekeeper._submitted = 1797543161.282468
    db.put_specs([job.spec])
    db.put_results(job)
    db.catch_up()
    (text,) = db.connection.execute(
        "SELECT timekeeper FROM job_results WHERE spec_id = ?", (job.id,)
    ).fetchone()
    assert json.loads(text)["_submitted"] == 1797543161.282468
    assert '"_submitted":1797543161.282468,' in text
    row = db.get_results([job.id])[job.id]
    assert attempt_of(row["timekeeper"]._submitted) == attempt_of(job.timekeeper._submitted)


def test_results_for_session_filters_by_session(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent)
    for job in session.jobs:
        job.workspace.session = "s1"
    db.put_results(*session.jobs)

    rows = db.get_results_for_session("s1")

    assert {row["id"] for row in rows} == {job.id for job in session.jobs}
    assert db.get_results_for_session("does-not-exist") == []


def test_stats_reports_latest_session_outcomes(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent)
    for job in session.jobs:
        job.workspace.session = "s1"
    db.put_specs([job.spec for job in session.jobs])
    db.put_results(*session.jobs)

    stats = db.get_stats()

    assert stats["spec_count"] == len(session.jobs)
    assert stats["session_count"] == 1
    assert stats["latest_session"] == "s1"
    # make_session sets every job to SUCCESS, so the latest-session histogram
    # must attribute all specs to a single outcome bucket.
    assert sum(stats["outcomes"].values()) == len(session.jobs)


# -----------------------------------------------------------------------------
# Order-independent result upserts (shared result spool)
# -----------------------------------------------------------------------------


def _versioned_job(
    db: WorkspaceDatabase, *, session: str, submitted: float, phase: str, outcome: str
):
    from _canary.core.execspace import ExecutionSpace
    from _canary.core.job import Job
    from _canary.core.job import JobPhase
    from _canary.core.jobspec import JobSpec

    root = db.path.parent
    spec = JobSpec(
        file_root=root, file_path=Path("case.pyt"), family="case", id="d" * 64, timeout=10.0
    )
    db.put_specs([spec])
    job = Job(
        spec=spec,
        workspace=ExecutionSpace(
            root=root / "sessions" / session, path=Path("case"), session=session
        ),
    )
    job.timekeeper.open(at=submitted)
    job.state.phase = JobPhase(phase)
    job.status.set(outcome=outcome)
    return job


def test_put_results_late_running_record_does_not_replace_done(db: WorkspaceDatabase):
    done = _versioned_job(db, session="s1", submitted=10.0, phase="DONE", outcome="SUCCESS")
    running = _versioned_job(db, session="s1", submitted=10.0, phase="RUNNING", outcome="NONE")
    db.put_results(done)
    db.put_results(running)
    result = db.get_results()[done.id]
    assert result["state"].phase.value == "DONE"
    assert result["status"].outcome.name == "SUCCESS"


def test_put_results_same_batch_out_of_order(db: WorkspaceDatabase):
    done = _versioned_job(db, session="s1", submitted=10.0, phase="DONE", outcome="FAILED")
    pending = _versioned_job(db, session="s1", submitted=10.0, phase="PENDING", outcome="NONE")
    db.put_results(done, pending)
    assert db.get_results()[done.id]["status"].outcome.name == "FAILED"


def test_put_results_new_attempt_replaces_previous_attempt(db: WorkspaceDatabase):
    old = _versioned_job(db, session="s1", submitted=10.0, phase="DONE", outcome="FAILED")
    new = _versioned_job(db, session="s1", submitted=20.0, phase="RUNNING", outcome="NONE")
    db.put_results(old)
    db.put_results(new)
    assert db.get_results()[old.id]["state"].phase.value == "RUNNING"


def test_put_results_late_done_replaces_reconciled_row(db: WorkspaceDatabase):
    running = _versioned_job(db, session="s1", submitted=10.0, phase="RUNNING", outcome="NONE")
    db.put_results(running)
    assert db.reconcile_running_jobs("s1") == 1
    assert db.get_results()[running.id]["status"].outcome.name == "BROKEN"
    done = _versioned_job(db, session="s1", submitted=10.0, phase="DONE", outcome="SUCCESS")
    db.put_results(done)
    assert db.get_results()[running.id]["status"].outcome.name == "SUCCESS"


def test_put_results_accepted_write_becomes_latest_row(db: WorkspaceDatabase):
    a = _versioned_job(db, session="a", submitted=10.0, phase="DONE", outcome="FAILED")
    b = _versioned_job(db, session="b", submitted=20.0, phase="DONE", outcome="FAILED")
    db.put_results(a)
    db.put_results(b)
    rerun_a = _versioned_job(db, session="a", submitted=30.0, phase="DONE", outcome="SUCCESS")
    db.put_results(rerun_a)
    result = db.get_results()[a.id]
    assert result["session"] == "a"
    assert result["status"].outcome.name == "SUCCESS"
    stale_b = _versioned_job(db, session="b", submitted=20.0, phase="RUNNING", outcome="NONE")
    db.put_results(stale_b)
    assert db.get_results()[a.id]["session"] == "a"


def test_records_roundtrip_and_are_queryable_across_jobs(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent, count=3)
    db.put_specs([job.spec for job in session.jobs])
    a, b, c = session.jobs[:3]
    a.add_record("software", {"name": "solver", "version": "2026.2"}, author="Tim Fuller")
    b.add_record("software", {"name": "solver", "version": "2026.1"}, author="Tim Fuller")
    b.add_record("note", {"text": "coarse mesh"}, author="Claude")
    db.put_results(*session.jobs)

    results = db.get_results()
    assert results[a.id]["records"] == a.records
    assert results[c.id]["records"] == []

    rows = db.select(
        "SELECT spec_id, author FROM records "
        "WHERE kind = 'software' AND json_extract(record, '$.version') = '2026.2'"
    )
    assert rows == [{"spec_id": a.id, "author": "Tim Fuller"}]
    assert {r["kind"] for r in db.select("SELECT kind FROM records")} == {"software", "note"}
    assert "records" in db.get_schema()


def test_a_new_attempt_replaces_the_sessions_records(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent, count=1)
    job = session.jobs[0]
    db.put_specs([job.spec])
    job.add_record("note", {"text": "first attempt"}, author="me")
    db.put_results(job)

    job.records.clear()  # what setup() does for an in-place rerun
    job.timekeeper.reset()
    job.timekeeper.open(at=100.0)
    job.add_record("note", {"text": "second attempt"}, author="me")
    db.put_results(job)

    rows = db.select("SELECT json_extract(record, '$.text') AS text FROM records")
    assert rows == [{"text": "second attempt"}]


def test_get_partial_specs_with_tag_filters_early(db: WorkspaceDatabase, make_random_specs):
    """get_partial_specs with tag should only process tagged specs' results."""
    from types import SimpleNamespace

    # Parameterization can yield more specs than requested.
    specs = make_random_specs(root=db.path.parent, count=20)
    db.put_specs(specs)
    total_count = len(specs)

    smoke_count = max(3, total_count // 10)
    smoke_specs = specs[:smoke_count]
    db.put_selection("smoke", [SimpleNamespace(id=s.id) for s in smoke_specs])

    critical_count = max(3, total_count // 10)
    critical_specs = specs[smoke_count : smoke_count + critical_count]
    db.put_selection("critical", [SimpleNamespace(id=s.id) for s in critical_specs])

    all_partial = db.get_partial_specs()
    assert len(all_partial) == total_count
    all_ids = {p.id for p in all_partial}
    assert all_ids == {s.id for s in specs}

    smoke_partial = db.get_partial_specs(tag="smoke")
    assert len(smoke_partial) == smoke_count
    smoke_ids = {p.id for p in smoke_partial}
    assert smoke_ids == {s.id for s in smoke_specs}

    critical_partial = db.get_partial_specs(tag="critical")
    assert len(critical_partial) == critical_count
    critical_ids = {p.id for p in critical_partial}
    assert critical_ids == {s.id for s in critical_specs}

    all_partial2 = db.get_partial_specs(tag=None)
    assert len(all_partial2) == total_count


def test_get_partial_specs_with_tag_includes_results(db: WorkspaceDatabase, make_session):
    """get_partial_specs with tag returns specs with their latest results."""
    from types import SimpleNamespace

    session = make_session(db.path.parent, count=20)
    db.put_specs([job.spec for job in session.jobs])

    tagged_jobs = session.jobs[:10]
    db.put_selection("test-tag", [SimpleNamespace(id=job.id) for job in tagged_jobs])

    for job in session.jobs:
        job.status.set(category="PASS", outcome="SUCCESS")
        db.put_results(job)

    partial = db.get_partial_specs(tag="test-tag")
    assert len(partial) == 10

    for p in partial:
        assert p.result_category == "PASS"
        assert p.result_outcome == "SUCCESS"

    partial_ids = {p.id for p in partial}
    assert partial_ids == {job.id for job in tagged_jobs}


def test_summary_results_leave_out_measurements_and_records(db: WorkspaceDatabase, make_session):
    session = make_session(db.path.parent, count=3)
    db.put_specs([job.spec for job in session.jobs])
    for job in session.jobs:
        job.status.set(category="PASS", outcome="SUCCESS")
        job.add_record("note", {"text": "hi"}, author="me")
        db.put_results(job)
    full = db.get_results()
    for ids in (None, [session.jobs[0].id]):
        summary = db.get_results(ids, summary=True)
        assert summary
        for id, row in summary.items():
            assert "measurements" not in row and "records" not in row
            expected = {k: v for k, v in full[id].items() if k not in ("measurements", "records")}
            assert {k: v for k, v in row.items() if k not in ("status", "state", "timekeeper")} == {
                k: v for k, v in expected.items() if k not in ("status", "state", "timekeeper")
            }
            assert row["status"].outcome == full[id]["status"].outcome
            assert row["timekeeper"].duration() == full[id]["timekeeper"].duration()


@pytest.mark.parametrize("prefix", ["3f", "ff", "slurm", "slurm-3f2a", "flux.sh-"])
def test_prefix_upper_bound_ends_the_range_of_the_ids_that_start_with_a_prefix(prefix):
    bound = prefix_upper_bound(prefix)
    ids = [prefix, prefix + "0", prefix + "f" * 64, prefix + "~"]
    assert all(prefix <= id < bound for id in ids)
    assert not prefix[:-1] + chr(ord(prefix[-1]) + 1) < bound


def test_put_specs_rewrites_only_specs_whose_blob_changed(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path
):
    specs = make_random_specs(tmp_path, count=6)
    db.put_specs(specs)
    db.put_selection("tag", specs)
    rowids = dict(db.connection.execute("SELECT spec_id, rowid FROM specs").fetchall())

    statements: list[str] = []
    db.connection.set_trace_callback(statements.append)
    db.put_specs(specs)
    db.connection.set_trace_callback(None)
    assert not [
        s for s in statements if s.lstrip().upper().startswith(("INSERT INTO SPECS", "DELETE"))
    ]

    specs[0].keywords = [*specs[0].keywords, "changed_kw"]
    db.put_specs(specs)
    assert dict(db.connection.execute("SELECT spec_id, rowid FROM specs").fetchall()) == rowids
    assert "changed_kw" in db.load_specs([specs[0].id])[0].keywords
    # The upsert keeps the row, so its selection and the others' are untouched.
    assert {s.id for s in db.load_specs_by_tagname("tag")} == {s.id for s in specs}


def test_digest_change_alone_does_not_rewrite_a_spec(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path
):
    specs = make_random_specs(tmp_path, count=1, max_rows=1)
    db.put_specs(specs)
    db.put_selection("saved", specs)
    # Simulate a workspace written with a different digest algorithm.
    db.connection.execute("UPDATE specs_meta SET digest = ?", ("0" * 32,))
    before = _spec_tables(db)
    db.put_specs(specs)
    assert _spec_tables(db) == before


def test_specs_meta_answers_spec_queries_without_the_blob(
    db: WorkspaceDatabase, make_random_specs: MakeRandomSpecs, tmp_path: Path
):
    specs = make_random_specs(tmp_path, count=5)
    specs[1].options = ["dbg"]
    db.put_specs(specs)
    ids = [s.id for s in specs]
    assert db.spec_files(ids[:2]) == {s.id: (s.file_root, s.file_path) for s in specs[:2]}
    assert db.spec_exec_paths() == {str(s.exec_dir): [(s.id, s.file)] for s in specs}
    assert db.spec_options() == {specs[1].id: ["dbg"]}
    assert db.spec_options([specs[0].id]) == {}
    assert db.spec_stdout(specs[2].id) == specs[2].stdout
    assert db.spec_roots() == sorted({s.file_root.as_posix() for s in specs})
