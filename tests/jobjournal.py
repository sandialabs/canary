# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What a run writes to the workspace journal (``core.jobjournal``)."""

import collections
import subprocess
import sys

from _canary.core import jobrecords as J
from _canary.persistence.journal_index import JournalIndex
from _canary.util import journal


def sessions(directory, state):
    """The sessions in the journal, without the operations."""
    return [s for s in journal.sessions(directory, state) if not journal.is_operation(s)]


JOB = """\
import sys
import canary

if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_measurement("answer", 42)
        f.add_record("note", {"text": "from the test"})
    sys.exit(1)
"""


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def column(table, row, name):
    return row[table.columns.index(name)]


def test_each_process_journals_a_change_once(tmp_path):
    (tmp_path / "job.pyt").write_text(JOB)
    assert canary(tmp_path, "run", "-w", ".").returncode != 0
    root = tmp_path / ".canary"
    records = list(journal.iter_records(root / "var/lib/journal"))

    states = [r for r in records if r["kind"] == J.JOB_STATE]
    by_writer = collections.defaultdict(list)
    for r in states:
        by_writer[r["w"]].append(r["payload"])
    for payloads in by_writer.values():
        assert all(a != b for a, b in zip(payloads, payloads[1:]))
    assert {r["authority"] for r in states} == {J.RUNNER, J.OBSERVER}

    # The test writes its measurement; the runner and the session, which read it from the
    # test's file, do not write it again.
    answer = [
        r for r in records if r["kind"] == J.JOB_MEASUREMENT and r["payload"]["name"] == "answer"
    ]
    assert len(answer) == 1
    assert {r["payload"]["value"] for r in answer} == {42}

    ix = JournalIndex(root / "var/lib/workspace.sqlite3", root / "var/lib/journal")
    (row,) = ix.rows(J.LATEST)
    assert column(J.LATEST, row, "phase") == "DONE"
    assert column(J.LATEST, row, "status") == "FAILED"
    names = {column(J.MEASUREMENTS, m, "name") for m in ix.rows(J.MEASUREMENTS)}
    assert {"answer", "inputs", "command_line"} <= names
    kinds = {column(J.RECORDS, r, "kind") for r in ix.rows(J.RECORDS)}
    assert "note" in kinds
    (definition,) = ix.rows(J.DEFINITIONS)
    (run,) = ix.rows(J.RUNS)
    assert column(J.RUNS, run, "def_sha") == column(J.DEFINITIONS, definition, "sha")


def test_a_rerun_in_a_new_session_is_a_second_run(tmp_path):
    (tmp_path / "job.pyt").write_text(JOB)
    canary(tmp_path, "run", "-w", ".")
    canary(tmp_path, "run", "--only", "failed", ".")
    root = tmp_path / ".canary"
    rows = JournalIndex(root / "var/lib/workspace.sqlite3", root / "var/lib/journal").rows(J.LATEST)
    assert len(rows) == 2 and len({column(J.LATEST, r, "session") for r in rows}) == 2


def test_annotating_a_finished_run_journals_an_annotation(tmp_path):
    (tmp_path / "job.pyt").write_text(JOB)
    canary(tmp_path, "run", "-w", ".")
    run = canary(
        tmp_path, "annotate", "--job", "job", "-r", "note", "text=reviewed", "-m", "verdict=ok"
    )
    assert run.returncode == 0, run.stderr
    root = tmp_path / ".canary"
    ix = JournalIndex(root / "var/lib/workspace.sqlite3", root / "var/lib/journal")
    ix.catch_up()
    sources = collections.Counter(column(J.RECORDS, r, "source") for r in ix.rows(J.RECORDS))
    assert sources["annotation"] == 2  # the note, and the record of the measurement
    names = {column(J.MEASUREMENTS, m, "name") for m in ix.rows(J.MEASUREMENTS)}
    assert "verdict" in names
    (session,) = sessions(root / "var/lib/journal", "completed")
    (pack,) = journal.files(root / "var/lib/journal", "completed", session)
    assert pack.name.startswith(f"{session}~pack-")


def test_an_ended_session_is_one_pack(tmp_path):
    (tmp_path / "job.pyt").write_text(JOB)
    canary(tmp_path, "run", "-w", ".")
    directory = tmp_path / ".canary" / "var/lib/journal"
    assert sessions(directory, "inflight") == []
    (session,) = sessions(directory, "completed")
    (pack,) = journal.files(directory, "completed", session)
    assert pack.name.startswith(f"{session}~pack-")


def test_removing_a_session_removes_its_journal(tmp_path):
    (tmp_path / "job.pyt").write_text(JOB)
    canary(tmp_path, "run", "-w", ".")
    canary(tmp_path, "run", "--only", "failed", ".")
    root = tmp_path / ".canary"
    first, second = sessions(root / "var/lib/journal", "completed")
    run = canary(tmp_path, "rm", "--session", first)
    assert run.returncode == 0, run.stderr
    assert sessions(root / "var/lib/journal", "completed") == [second]
    rows = JournalIndex(root / "var/lib/workspace.sqlite3", root / "var/lib/journal").rows(J.LATEST)
    assert [column(J.LATEST, r, "session") for r in rows] == [second]


TWICE = """\
import canary

if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_measurement("answer", 42)
        f.add_measurement("answer", 41)
    with canary.get_instance().open() as f:
        f.add_measurement("answer", 43)
"""


def test_a_second_value_is_journaled_and_loses_to_the_first(tmp_path):
    (tmp_path / "job.pyt").write_text(TWICE)
    run = canary(tmp_path, "run", "-w", ".")
    assert run.returncode == 0, run.stderr
    root = tmp_path / ".canary"
    values = {
        (r["payload"]["value"], r["payload"]["action"])
        for r in journal.iter_records(root / "var/lib/journal")
        if r["kind"] == J.JOB_MEASUREMENT and r["payload"]["name"] == "answer"
    }
    assert values == {(42, J.SET), (41, J.OVERRULED), (43, J.OVERRULED)}
    ix = JournalIndex(root / "var/lib/workspace.sqlite3", root / "var/lib/journal")
    (value,) = [
        column(J.MEASUREMENTS, m, "value")
        for m in ix.rows(J.MEASUREMENTS)
        if column(J.MEASUREMENTS, m, "name") == "answer"
    ]
    assert value == "42"
    (lock,) = (tmp_path / ".canary").glob("sessions/*/job/testcase.lock")
    assert '"answer": 42' in lock.read_text()
