# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Journal segments (``util.journal``) and the index folded from them (``persistence.journal_index``)."""

import json
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from _canary.core import jobrecords as J
from _canary.persistence import journal_index
from _canary.util import journal


def all_rows(ix: journal_index.JournalIndex) -> dict[str, list[tuple]]:
    return {table.name: ix.rows(table) for table in J.TABLES}


def write_job(writer: journal.JournalWriter, job: str, session: str = "s", n: int = 3) -> None:
    writer.append(J.job_state(job, session, 0, phase="RUNNING", started=1.0))
    for i in range(n):
        writer.append(J.job_measurement(job, session, 0, f"m{i}", i))
    writer.append(
        J.job_state(job, session, 0, phase="DONE", status="SUCCESS", started=1.0), sync=True
    )


def test_each_record_is_one_line_of_the_writers_own_file(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
        inflight = writer.path("s")
        assert inflight is not None and inflight.parent == tmp_path / "inflight" / "s"
    segment = tmp_path / "completed" / "s" / f"s~{inflight.name}"
    assert segment.exists() and not inflight.parent.exists()
    host, pid, _ = inflight.stem.split("~")
    assert (host, int(pid)) == (journal.host_id(), os.getpid())
    lines = segment.read_text().splitlines()
    assert len(lines) == 5
    assert all(json.loads(line)["w"] == inflight.stem for line in lines)
    assert [r["kind"] for r in journal.iter_records(tmp_path)][:2] == [
        J.JOB_STATE,
        J.JOB_MEASUREMENT,
    ]


def test_a_new_writer_never_reopens_an_old_file(tmp_path):
    for _ in range(3):
        with journal.JournalWriter(tmp_path) as writer:
            write_job(writer, "a")
    assert len(journal.segments(tmp_path)) == 3


def test_a_writer_keeps_one_file_per_session(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a", session="s1")
        write_job(writer, "a", session="s2")
        write_job(writer, "b", session="s1")
    assert journal.sessions(tmp_path, "completed") == ["s1", "s2"]
    for session in ("s1", "s2"):
        (path,) = journal.files(tmp_path, "completed", session)
        records = journal.read_segment(path).records
        assert {r["session"] for r in records} == {session}


def test_a_record_without_a_session_is_refused(tmp_path):
    writer = journal.JournalWriter(tmp_path)
    for session in (None, "", "../up", ".hidden"):
        with pytest.raises(ValueError):
            writer.append({**J.job_state("a", "s", 0, phase="RUNNING"), "session": session})


def test_a_forked_child_writes_its_own_segment(tmp_path):
    writer = journal.JournalWriter(tmp_path)
    writer.append(J.job_state("parent", "s", 0, phase="RUNNING"))
    pid = os.fork()
    if pid == 0:  # pragma: no cover - the child
        try:
            writer.append(J.job_state("child", "s", 0, phase="RUNNING"))
            writer.close()
        finally:
            os._exit(0)
    os.waitpid(pid, 0)
    writer.append(J.job_state("parent", "s", 0, phase="DONE"))
    writer.close()
    by_segment = {
        path.stem.split("~")[2]: [r["job"] for r in journal.read_segment(path).records]
        for path in journal.segments(tmp_path)
    }
    assert by_segment == {str(os.getpid()): ["parent", "parent"], str(pid): ["child"]}


def test_a_line_without_its_newline_is_not_read_until_it_is_complete(tmp_path):
    segment = tmp_path / "host~1~1.jsonl"
    first = json.dumps(J.job_state("a", "s", 0, phase="RUNNING")) + "\n"
    second = json.dumps(J.job_state("a", "s", 0, phase="DONE", status="SUCCESS"))
    segment.write_text(first + second[:20])
    chunk = journal.read_segment(segment)
    assert len(chunk.records) == 1 and chunk.end == len(first.encode())
    assert journal.read_segment(segment, chunk.end).records == []
    with open(segment, "a") as fh:
        fh.write(second[20:] + "\n")
    (record,) = journal.read_segment(segment, chunk.end).records
    assert record["payload"]["status"] == "SUCCESS"


KILLED_WRITER = textwrap.dedent(
    """
    import sys
    from _canary.core import jobrecords as J
    from _canary.util import journal

    writer = journal.JournalWriter(sys.argv[1], fsync_every=1000)
    print("ready", flush=True)
    i = 0
    while True:
        writer.append(J.job_measurement("j", "s", 0, f"m{i}", "x" * 4000))
        i += 1
    """
)


def test_a_writer_killed_mid_stream_leaves_only_complete_records(tmp_path):
    proc = subprocess.Popen(
        [sys.executable, "-c", KILLED_WRITER, str(tmp_path)], stdout=subprocess.PIPE, text=True
    )
    assert proc.stdout is not None and proc.stdout.readline().strip() == "ready"
    time.sleep(0.3)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    (segment,) = journal.segments(tmp_path)
    chunk = journal.read_segment(segment)
    assert chunk.records and not chunk.invalid
    assert [r["payload"]["name"] for r in chunk.records] == [
        f"m{i}" for i in range(len(chunk.records))
    ]
    result = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path).catch_up()
    assert result.records == len(chunk.records) and not result.invalid


MANY_RECORDS_WRITER = textwrap.dedent(
    """
    import sys
    from _canary.core import jobrecords as J
    from _canary.util import journal

    directory, n, worker = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    with journal.JournalWriter(directory) as writer:
        for i in range(n):
            writer.append(J.job_measurement(f"job{worker}", "s", 0, f"m{i}", i))
    """
)


def test_concurrent_writers_lose_and_interleave_nothing(tmp_path):
    procs = [
        subprocess.Popen([sys.executable, "-c", MANY_RECORDS_WRITER, str(tmp_path), "2000", str(w)])
        for w in range(8)
    ]
    assert [p.wait() for p in procs] == [0] * 8
    assert len(journal.segments(tmp_path)) == 8
    result = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path).catch_up()
    assert result.records == 16000 and not result.invalid
    rows = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path).rows(
        J.MEASUREMENTS
    )
    assert len(rows) == 16000


def test_catch_up_applies_only_what_is_new_and_matches_a_reindex(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path / "journal")
    assert ix.catch_up().records == 0
    writer = journal.JournalWriter(tmp_path / "journal")
    write_job(writer, "a")
    assert ix.catch_up().records == 5
    assert ix.catch_up().records == 0
    write_job(writer, "b")
    with journal.JournalWriter(tmp_path / "journal") as other:
        write_job(other, "a", session="s2")
    result = ix.catch_up()
    assert (result.records, result.segments) == (10, 2)
    writer.close()
    incremental = all_rows(ix)
    assert [row[:2] for row in incremental["job_latest"]] == [("a", "s"), ("a", "s2"), ("b", "s")]
    assert ix.reindex().records == 15
    assert all_rows(ix) == incremental


def test_unknown_and_malformed_records_are_reported_and_passed_over(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        writer.append(J.job_state("a", "s", 0, phase="RUNNING"))
        writer.append({**J.job_state("a", "s", 0, phase="DONE"), "kind": "job.future"})
        writer.append({**J.job_state("a", "s", 0, phase="DONE"), "attempt": -1})
        segment = writer.path("s")
        assert segment is not None
        with open(segment, "a") as fh:
            fh.write("[1, 2]\nnot json\n")
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    result = ix.catch_up()
    assert result.records == 1
    assert result.unknown == {"job.future (v1)": 1}
    assert len(result.invalid) == 3
    assert ix.catch_up().invalid == []
    (row,) = ix.rows(J.LATEST)
    assert row[J.LATEST.columns.index("phase")] == "RUNNING"


def test_an_index_of_another_projection_version_is_rebuilt(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    assert not ix.catch_up().rebuilt
    expected = all_rows(ix)
    conn = ix.connect()
    conn.execute("UPDATE journal_meta SET value = '0' WHERE key = 'projection'")
    conn.execute("DELETE FROM job_latest")
    conn.close()
    result = ix.catch_up()
    assert result.rebuilt and result.records == 5
    assert all_rows(ix) == expected


def test_an_index_whose_specs_are_tables_is_rebuilt(tmp_path):
    """Before spec.drop, specs and specs_meta were tables; now they are views."""
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    ix.catch_up()
    expected = all_rows(ix)
    conn = ix.connect()
    for name in ("specs", "specs_meta"):
        conn.execute(f"DROP VIEW {name}")
        conn.execute(f"CREATE TABLE {name} (spec_id TEXT)")
    conn.execute("UPDATE journal_meta SET value = '22' WHERE key = 'projection'")
    conn.close()
    assert ix.catch_up().rebuilt
    assert all_rows(ix) == expected
    conn = ix.connect()
    kinds = dict(conn.execute("SELECT name, type FROM sqlite_master WHERE name LIKE 'specs%'"))
    conn.close()
    assert kinds == {"specs": "view", "specs_meta": "view"}


def test_a_shrunk_segment_is_reported_and_repaired_by_reindex(tmp_path):
    writer = journal.JournalWriter(tmp_path)
    write_job(writer, "a")
    (segment,) = journal.segments(tmp_path)
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    ix.catch_up()
    lines = segment.read_text().splitlines(keepends=True)
    segment.write_text("".join(lines[:2]))
    assert ix.catch_up().shrunk == [f"s/{segment.name}"]
    assert ix.reindex().records == 2
    assert len(ix.rows(J.MEASUREMENTS)) == 1


def test_catch_up_follows_a_file_as_it_moves_to_completed(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    writer = journal.JournalWriter(tmp_path)
    write_job(writer, "a")
    assert ix.catch_up().records == 5
    write_job(writer, "b")
    writer.close()
    assert ix.catch_up().records == 5
    assert ix.catch_up().records == 0


EXITED_WRITER = textwrap.dedent(
    """
    import os, sys
    from _canary.core import jobrecords as J
    from _canary.util import journal

    writer = journal.JournalWriter(sys.argv[1])
    writer.append(J.definition({"id": "a", "family": "f"}, session="s"))
    writer.append(J.job_measurement("a", "s", 0, "m" + str(os.getpid()), 1), sync=True)
    os._exit(0)  # without closing, as a killed process leaves its file
    """
)


def write_and_exit(directory, n: int) -> None:
    for _ in range(n):
        subprocess.run([sys.executable, "-c", EXITED_WRITER, str(directory)], check=True)


def marks(ix: journal_index.JournalIndex) -> dict[str, tuple[int, int]]:
    conn = ix.connect()
    try:
        rows = conn.execute("SELECT segment, offset, done FROM journal_watermarks")
        return {key: (offset, done) for key, offset, done in rows}
    finally:
        conn.close()


def test_a_pack_of_files_already_applied_is_not_read_again(tmp_path, monkeypatch):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    write_and_exit(tmp_path, 2)
    ix.catch_up()
    expected = all_rows(ix)
    read = []
    segment = journal.read_segment
    monkeypatch.setattr(
        journal, "read_segment", lambda path, *a, **k: read.append(path) or segment(path, *a, **k)
    )
    pack = ix.finish_session("s")
    assert pack is not None and read == []
    assert marks(ix) == {journal.key("completed", tmp_path / pack.name): (pack.size, 1)}
    assert all_rows(ix) == expected


def test_a_pack_holding_records_not_yet_applied_is_read(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
        ix.catch_up()
        write_job(writer, "b")
    pack = ix.finish_session("s")
    assert pack is not None
    assert {row[0] for row in ix.rows(J.LATEST)} == {"a", "b"}
    assert marks(ix) == {journal.key("completed", tmp_path / pack.name): (pack.size, 1)}


def test_a_session_packed_again_with_a_new_file_reads_the_new_records(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    ix.finish_session("s")
    with journal.JournalWriter(tmp_path) as writer:  # as canary annotate does
        write_job(writer, "b")
    pack = ix.finish_session("s")
    assert pack is not None and len(pack.merged) == 2
    assert marks(ix) == {journal.key("completed", tmp_path / pack.name): (pack.size, 1)}
    expected = all_rows(ix)
    assert {row[0] for row in ix.rows(J.LATEST)} == {"a", "b"}
    ix.reindex()
    assert all_rows(ix) == expected


def test_finishing_a_session_packs_it_without_changing_the_index(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        writer.append(J.definition({"id": "a", "family": "f"}, session="s"))
        write_job(writer, "a")
    write_and_exit(tmp_path, 2)
    ix.catch_up()
    expected = all_rows(ix)
    pack = ix.finish_session("s")
    assert pack is not None and len(pack.merged) == 3
    assert journal.sessions(tmp_path, "inflight") == []
    assert journal.files(tmp_path, "completed", "s") == [tmp_path / "completed" / "s" / pack.name]
    records = journal.read_segment(tmp_path / "completed" / "s" / pack.name).records
    assert sum(r["kind"] == J.DEFINITION for r in records) == 1
    assert marks(ix) == {journal.key("completed", tmp_path / pack.name): (pack.size, 1)}
    assert ix.catch_up().records == 0
    assert all_rows(ix) == expected
    assert ix.reindex().records == len(records)
    assert all_rows(ix) == expected


def test_a_file_whose_writer_is_alive_stays_inflight(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    write_and_exit(tmp_path, 1)
    writer = journal.JournalWriter(tmp_path)
    write_job(writer, "a")
    ix.finish_session("s")
    assert journal.files(tmp_path, "inflight", "s") == [writer.path("s")]
    write_job(writer, "b")
    writer.close()
    assert ix.catch_up().records == 5
    ix.finish_session("s")
    assert len(journal.files(tmp_path, "completed", "s")) == 1


def test_a_pack_with_records_not_yet_applied_is_read_again(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    pack = journal.pack(tmp_path, "s")
    assert pack is not None
    assert ix.catch_up().records == 5


def test_a_completed_file_once_read_is_not_stat_again(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_index, "RACY_NS", 0)
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    writer = journal.JournalWriter(tmp_path)
    write_job(writer, "a")
    assert ix.catch_up().records == 5
    writer.close()  # read while inflight, now completed and not yet marked done
    assert ix.catch_up().records == 0
    assert all(done for _, done in marks(ix).values())
    stat = journal.Path.stat
    statted = []
    monkeypatch.setattr(journal.Path, "stat", lambda p, **kw: statted.append(p) or stat(p, **kw))
    assert ix.catch_up().records == 0
    # Python 3.12's pathlib also stats the index's directory as it connects.
    assert [p for p in statted if p.suffix == ".jsonl"] == []


def test_a_file_written_into_an_ended_session_is_read(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    ix.finish_session("s")
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "b")
    assert ix.catch_up().records == 5
    assert ix.finish_session("s") is not None
    assert len(journal.files(tmp_path, "completed", "s")) == 1
    assert ix.catch_up().records == 0


def test_a_removed_session_leaves_nothing_in_the_journal_or_the_index(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        for session, spec in (("keep", {"id": "a", "v": 1}), ("drop", {"id": "a", "v": 2})):
            writer.append(J.definition(spec, session=session))
            sha = J.definition_sha(spec)
            writer.append(J.job_created("a", session, 0, def_sha=sha, exec_path="x"))
            write_job(writer, "a", session=session)
    ix.catch_up()
    ix.finish_session("drop")
    ix.remove_session("drop")
    remaining = all_rows(ix)
    assert len(remaining["job_definitions"]) == 1
    ix.reindex()
    assert all_rows(ix) == remaining
    assert journal.sessions(tmp_path, "completed") == ["keep"]
    sessions = {
        row[table.columns.index("session")]
        for table in J.TABLES
        if "session" in table.columns
        for row in ix.rows(table)
    }
    assert sessions == {"keep"}
    assert marks(ix) and all(key.startswith("keep/") for key in marks(ix))


def test_index_tables_sit_beside_the_workspace_tables(tmp_path):
    from _canary.persistence.database import WorkspaceDatabase

    db = WorkspaceDatabase.create(tmp_path)
    with journal.JournalWriter(tmp_path / "journal") as writer:
        write_job(writer, "a")
    ix = journal_index.JournalIndex(db.path, tmp_path / "journal")
    assert ix.catch_up().records == 5
    assert ix.reindex().records == 5
    conn = ix.connect()
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    assert {"results", "records", "job_latest", "journal_watermarks"} <= names
    from _canary.persistence.database import SCHEMA_VERSION

    assert version == SCHEMA_VERSION


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write a read-only directory")
def test_a_read_only_workspace_folds_what_its_index_lacks_in_a_copy(tmp_path):
    from _canary.persistence.database import WorkspaceDatabase

    db = WorkspaceDatabase.create(tmp_path)
    journal_dir = db.journal_dir
    with journal.JournalWriter(journal_dir) as writer:
        write_job(writer, "a")
    db.catch_up()
    db.close()
    with journal.JournalWriter(journal_dir) as writer:
        write_job(writer, "b")
    lib = db.path.parent
    modes = {p: p.stat().st_mode for p in [lib, db.path, *lib.rglob("*")]}
    try:
        for p in modes:
            p.chmod(modes[p] & ~0o222)
        reader = WorkspaceDatabase(tmp_path)
        reader.catch_up()
        assert reader.in_memory
        rows = reader.connection.execute("SELECT spec_id FROM job_latest").fetchall()
        assert {row[0] for row in rows} == {"a", "b"}
    finally:
        for p, mode in modes.items():
            p.chmod(mode)
    on_disk = journal_index.JournalIndex(db.path, journal_dir)
    assert {row[0] for row in on_disk.rows(J.LATEST)} == {"a"}


def test_a_reader_warns_once_when_another_process_holds_the_index(tmp_path, caplog):
    from _canary.persistence.database import WorkspaceDatabase

    db = WorkspaceDatabase.create(tmp_path)
    with journal.JournalWriter(db.journal_dir) as writer:
        write_job(writer, "a")
    holder = journal_index.JournalIndex(db.path, db.journal_dir).connect()
    holder.execute("BEGIN IMMEDIATE")
    try:
        with caplog.at_level("WARNING"):
            db.catch_up()
            db.catch_up()
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert sum("may be a few seconds behind" in r.message for r in caplog.records) == 1


KILLED_REINDEX = textwrap.dedent(
    """
    import sys, time
    from _canary.persistence import journal_index

    apply = journal_index.JournalIndex._apply

    def apply_and_stall(self, conn, result):
        apply(self, conn, result)
        print("applied", flush=True)
        time.sleep(60)

    journal_index.JournalIndex._apply = apply_and_stall
    journal_index.JournalIndex(sys.argv[1], sys.argv[2]).reindex()
    """
)


def test_a_reindex_killed_holding_the_lock_leaves_the_index_as_it_was(tmp_path):
    db, directory = tmp_path / "index.sqlite3", tmp_path / "journal"
    with journal.JournalWriter(directory) as writer:
        write_job(writer, "a")
    ix = journal_index.JournalIndex(db, directory, timeout=5.0)
    ix.catch_up()
    before = ix.rows(J.LATEST)
    proc = subprocess.Popen(
        [sys.executable, "-c", KILLED_REINDEX, str(db), str(directory)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None and proc.stdout.readline().strip() == "applied"
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    with journal.JournalWriter(directory) as writer:
        write_job(writer, "b")
        written = journal.read_segment(writer.path("s")).records
    assert ix.catch_up().records == len(written)
    assert {row[0] for row in ix.rows(J.LATEST)} == {"a", "b"}
    assert [row for row in ix.rows(J.LATEST) if row[0] == "a"] == before


@pytest.mark.parametrize("jobs", [10_000])
def test_reindex_folds_ten_records_a_job_quickly(tmp_path, jobs):
    with journal.JournalWriter(tmp_path, fsync_every=100_000) as writer:
        for j in range(jobs):
            job = f"job{j:06d}"
            writer.append(J.job_state(job, "s", 0, phase="STAGING", staged=1.0))
            writer.append(J.job_state(job, "s", 0, phase="RUNNING", started=2.0))
            for m in range(7):
                writer.append(J.job_measurement(job, "s", 0, f"m{m}", m))
            writer.append(J.job_state(job, "s", 0, phase="DONE", status="SUCCESS", finished=3.0))
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    start = time.monotonic()
    result = ix.reindex()
    elapsed = time.monotonic() - start
    assert result.records == jobs * 10
    assert len(ix.rows(J.LATEST)) == jobs
    # A few seconds; the bound only catches a fold that has become quadratic.
    assert elapsed < 30.0


def test_files_of_other_hosts_are_packed_only_when_their_writers_are_known_gone(tmp_path):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    inflight = tmp_path / "inflight" / "s"
    inflight.mkdir(parents=True)
    record = J.job_state("a", "s", 0, phase="RUNNING")
    (inflight / f"elsewhere+1~{os.getpid()}~1.jsonl").write_text(json.dumps(record) + "\n")
    mine = journal.JournalWriter(tmp_path)
    write_job(mine, "b")
    ix.finish_session("s")
    assert len(journal.files(tmp_path, "inflight", "s")) == 2
    ix.finish_session("s", other_hosts=True)
    assert journal.files(tmp_path, "inflight", "s") == [mine.path("s")]
    (pack,) = journal.files(tmp_path, "completed", "s")
    assert [r["job"] for r in journal.read_segment(pack).records] == ["a"]
    mine.close()
    ix.finish_session("s")
    assert len(journal.files(tmp_path, "completed", "s")) == 1
    assert {row[0] for row in ix.rows(J.LATEST)} == {"a", "b"}


def test_a_writer_closes_one_session_and_keeps_writing_the_others(tmp_path):
    writer = journal.JournalWriter(tmp_path)
    write_job(writer, "a", session="s1")
    write_job(writer, "a", session="s2")
    writer.close("s1")
    assert journal.sessions(tmp_path, "inflight") == ["s2"]
    assert len(journal.files(tmp_path, "completed", "s1")) == 1
    write_job(writer, "b", session="s2")
    writer.close()
    assert journal.sessions(tmp_path, "inflight") == []


def listed_months(monkeypatch) -> list[str]:
    """The months of ``completed/`` that catch-up lists from now on."""
    listed: list[str] = []
    files_in = journal.files_in
    monkeypatch.setattr(journal, "files_in", lambda d: listed.append(d.name) or files_in(d))
    return listed


def test_sessions_of_two_months_are_completed_in_two_directories(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a", session="2026-11-30T23-59-59.000000")
        write_job(writer, "b", session="2026-12-01T00-00-00.000000")
    assert sorted(p.name for p in (tmp_path / "completed").iterdir()) == ["2026-11", "2026-12"]
    assert journal.sessions(tmp_path, "completed") == [
        "2026-11-30T23-59-59.000000",
        "2026-12-01T00-00-00.000000",
    ]


def test_a_clean_index_lists_no_month_and_a_new_file_dirties_its_month(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_index, "RACY_NS", 0)
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a", session="2026-11-30T00-00-00.000000")
        write_job(writer, "b", session="2026-12-01T00-00-00.000000")
    assert ix.catch_up().records == 10
    listed = listed_months(monkeypatch)
    assert ix.catch_up().records == 0
    assert listed == []
    # A write into an ended session moves a file into its month, which is listed again.
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "c", session="2026-11-30T00-00-00.000000")
    assert ix.catch_up().records == 5
    assert set(listed) == {"2026-11"}  # by the check without the lock, then under it


def test_a_month_changed_too_recently_is_listed_again(tmp_path, monkeypatch):
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    assert ix.catch_up().records == 5
    listed = listed_months(monkeypatch)
    assert ix.catch_up().records == 0
    assert "s" in listed  # another change in the same clock tick would not show


def test_reindex_lists_every_month_again(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_index, "RACY_NS", 0)
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
    ix.catch_up()
    assert ix.reindex().records == 5


def test_a_session_is_completed_in_the_directory_of_its_month():
    import datetime
    import re

    from _canary.workspace.session import new_session_name

    name = new_session_name()
    assert re.fullmatch(r"\d{4}-\d{2}", journal.shard(name))
    assert journal.shard(name) == datetime.date.today().strftime("%Y-%m")
    assert journal.valid_session(name)


def test_a_file_moved_while_it_is_read_is_read_to_its_end(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_index, "RACY_NS", 0)
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    writer = journal.JournalWriter(tmp_path)
    write_job(writer, "a")
    path = writer.path("s")
    assert path is not None
    # The scan lists the file in inflight/; before it is read, its writer appends and moves it,
    # so the same pass lists it again in completed/.
    scan = ix._scan

    def scan_then_move(conn):
        entries, applied, listed = scan(conn)
        if any(not completed for _, _, completed in entries):
            writer.append(J.job_state("b", "s", 0, phase="RUNNING"), sync=True)
            writer.close()
            entries += [
                (journal.key("completed", p), p, True)
                for p in journal.files(tmp_path, "completed", "s")
            ]
        return entries, applied, listed

    monkeypatch.setattr(ix, "_scan", scan_then_move)
    ix.catch_up()
    monkeypatch.setattr(ix, "_scan", scan)
    jobs = {row[0] for row in ix.rows(J.LATEST)}
    assert jobs == {"a", "b"}
    assert all(done for _, done in marks(ix).values())


def test_a_pack_sweeps_only_its_own_sessions_temporary_files(tmp_path):
    one, two = "2026-12-01T00-00-00.000001", "2026-12-01T00-00-00.000002"
    for session in (one, two):
        with journal.JournalWriter(tmp_path) as writer:
            write_job(writer, "a", session=session)
            write_job(writer, "b", session=session)
    month = tmp_path / "completed" / "2026-12"
    dead = 2**22 + 1  # no such pid
    mine = month / f".tmp-{one}~{journal.host_id()}~{dead}~0.jsonl"
    other = month / f".tmp-{two}~{journal.host_id()}~{dead}~0.jsonl"
    mine.touch()
    other.touch()
    assert journal.pack(tmp_path, one) is not None
    assert not mine.exists() and other.exists()


def test_an_index_added_to_the_schema_reaches_an_existing_index(tmp_path):
    import sqlite3

    from _canary.persistence import journal_index

    conn = sqlite3.connect(tmp_path / "index.sqlite3", isolation_level=None)
    journal_index.ensure_schema(conn)
    conn.execute("DROP INDEX ix_job_runs_launches")  # as an index built before it was added
    assert journal_index.ensure_schema(conn) is False  # not rebuilt
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "ix_job_runs_launches" in names
