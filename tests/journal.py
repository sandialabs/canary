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


def test_each_record_is_one_line_of_the_writers_own_segment(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
        segment = writer.segment
    assert segment is not None and segment.parent == tmp_path / "live"
    host, pid, _ = segment.stem.split("~")
    assert (host, int(pid)) == (os.uname().nodename, os.getpid())
    lines = segment.read_text().splitlines()
    assert len(lines) == 5
    assert all(json.loads(line)["w"] == segment.stem for line in lines)
    assert [r["kind"] for r in journal.iter_records(tmp_path)][:2] == [
        J.JOB_STATE,
        J.JOB_MEASUREMENT,
    ]


def test_a_new_writer_never_reopens_an_old_segment(tmp_path):
    for _ in range(3):
        with journal.JournalWriter(tmp_path) as writer:
            write_job(writer, "a")
    assert len(journal.segments(tmp_path)) == 3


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
        path.stem.split("~")[1]: [r["job"] for r in journal.read_segment(path).records]
        for path in journal.segments(tmp_path)
    }
    assert by_segment == {str(os.getpid()): ["parent", "parent"], str(pid): ["child"]}


def test_a_line_without_its_newline_is_not_read_until_it_is_complete(tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    segment = live / "host~1~1.jsonl"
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
        segment = writer.segment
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


def test_a_shrunk_segment_is_reported_and_repaired_by_reindex(tmp_path):
    with journal.JournalWriter(tmp_path) as writer:
        write_job(writer, "a")
        segment = writer.segment
    assert segment is not None
    ix = journal_index.JournalIndex(tmp_path / "journal_index.sqlite3", tmp_path)
    ix.catch_up()
    lines = segment.read_text().splitlines(keepends=True)
    segment.write_text("".join(lines[:2]))
    assert ix.catch_up().shrunk == [segment.name]
    assert ix.reindex().records == 2
    assert len(ix.rows(J.MEASUREMENTS)) == 1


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
