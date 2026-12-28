# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The Python fold and the SQL upserts give the same rows for any delivery of records."""

import random
import sqlite3
import uuid

import pytest

from _canary.core import jobrecords as J
from _canary.core.epic import Epic
from _canary.core.note import make_note
from _canary.persistence import journal_index
from _canary.util import journal

SESSIONS = ("s1", "s2")
PHASE = J.LATEST.columns.index("phase")
STATUS = J.LATEST.columns.index("status")


def random_stream(rng: random.Random, job: str) -> list[dict]:
    records = []
    for _ in range(rng.randint(1, 30)):
        session = rng.choice(SESSIONS)
        attempt = rng.randint(0, 2)
        # Few distinct times, so that versions often tie on t and fall through to the id.
        t = round(rng.uniform(0, 100), rng.choice([0, 0, 3]))
        rid = uuid.UUID(int=rng.getrandbits(128)).hex
        kind = rng.choice(
            [J.JOB_STATE, J.JOB_STATE, J.JOB_MEASUREMENT, J.JOB_MEASUREMENT, J.JOB_RECORD]
            + [J.JOB_ANNOTATION, J.JOB_CREATED, J.JOB_ALLOCATION, J.DEFINITION]
            + [J.SESSION_CREATED, J.SESSION_STATE, J.SESSION_SEAL, J.SESSION_REMOVE]
            + [J.OP_BEGIN, J.OP_END, J.SPEC_ALIAS, J.EPIC, J.EPIC_COMMENT, J.NOTE]
        )
        if kind == J.DEFINITION:
            spec = {
                "id": job,
                "family": "f",
                "keywords": rng.sample("abc", 2),
                "x": rng.randint(0, 3),
            }
            records.append(J.definition(spec, t=t))
            continue
        if kind in (J.SESSION_CREATED, J.SESSION_STATE):
            records.append(random_session_record(rng, session, rid, t, kind))
            continue
        if kind == J.SESSION_SEAL:
            seal = J.session_seal(session, seal=rng.choice("ab"))
            records.append({**seal, "id": rid, "t": t})
            continue
        if kind == J.SESSION_REMOVE:
            removal = J.session_remove(session, removed=rng.choice([True, False]))
            records.append({**removal, "id": rid, "t": t})
            continue
        if kind == J.SPEC_ALIAS:
            alias = J.spec_alias(job, rng.choice(["new1", "new2"]), op=f"{session}.reindex")
            records.append({**alias, "id": rid, "t": t})
            continue
        if kind == J.EPIC:
            epic = Epic("e-1", rng.choice("ab"), "", [("job", "x")], created="2026-12-26")
            made = J.epic_record("s1@epic", epic, deleted=rng.random() < 0.3)
            records.append({**made, "id": rid, "t": t})
            continue
        if kind == J.EPIC_COMMENT:
            records.append(old_comment(rng.choice([{"text": "x"}, {"n": 1}]), id=rid, t=t))
            continue
        if kind == J.NOTE:
            run = {"session": session, "attempt": attempt} if rng.random() < 0.5 else {}
            text = rng.choice(["x", "job:y", "see abcdef1#1234567 and e-1234567", "`abcdef1`"])
            note = make_note("job", job, text, "u", **run)
            records.append({**J.note_record({**note, "id": rid}, op="s1@annotate"), "t": t})
            continue
        if kind in (J.OP_BEGIN, J.OP_END):
            fields = {"command": rng.choice(["run", "rm"]), "started_on": "2026-12-14T00:00:00"}
            fields |= {"returncode": rng.choice([None, 0, 1]), "argv": ["canary"]}
            records.append({**J.op_record(kind, f"{session}.run", **fields), "id": rid, "t": t})
            continue
        envelope = {"v": 1, "id": rid, "kind": kind, "t": t, "job": job}
        envelope |= {"session": session, "attempt": attempt}
        if kind == J.JOB_STATE:
            payload = {
                "phase": rng.choice(list(J.PHASE_RANK)),
                "status": rng.choice([None, "SUCCESS", "FAILED", "BROKEN"]),
                "reason": rng.choice([None, "r", "é", "中"]),
                "exit_code": rng.choice([None, 0, 1, -9]),
                "started": rng.choice([None, t]),
                "finished": rng.choice([None, t, 7]),
                "failure_sig": rng.choice([None, "sig"]),
            }
            envelope["authority"] = rng.choice([J.OBSERVER, J.RUNNER, J.RECONCILER])
        elif kind == J.JOB_MEASUREMENT:
            payload = {
                "name": rng.choice("abc"),
                "action": rng.choice([J.SET, J.SET, J.REPLACE, J.OVERRULED]),
                "value": rng.choice([1, 2.5, "x", [1, 2], {"k": None}, None]),
            }
            if rng.random() < 0.3:
                payload["annotation"] = True
        elif kind in (J.JOB_RECORD, J.JOB_ANNOTATION):
            payload = {"kind": "note", "author": "u", "date": "2026-12-12", "record": {"n": t}}
            payload["action"] = "append"
        elif kind == J.JOB_CREATED:
            payload = {"def": rng.choice(["d1", "d2"]), "exec_path": f"{job}/{attempt}"}
            if rng.random() < 0.3:
                payload["launches"] = True
            if rng.random() < 0.3:
                payload["parent"] = {"session": rng.choice(["s0", "s1"]), "job": "b"}
        else:
            payload = {"resources": [{"cpus": rng.randint(1, 4)}]}
        records.append({**envelope, "payload": payload})
    return records


def old_comment(record: dict, **fields) -> dict:
    """An ``epic.comment`` record, which canary no longer writes."""
    payload = {"epic": "e-1", "author": "u", "date": "2026-12-26", "kind": "k", "record": record}
    return {"v": 1, "kind": J.EPIC_COMMENT, "op": "s1@epic", "payload": payload, **fields}


def random_session_record(rng: random.Random, session: str, rid: str, t: float, kind: str):
    envelope = {"v": 1, "id": rid, "kind": kind, "t": t, "session": session}
    if kind == J.SESSION_CREATED:
        parent = rng.choice([None, {"session": "s0", "job": "b"}])
        payload = {"parent": parent, "root": rng.choice(["/a", "/b"]), "argv": ["canary"]}
        payload["op"] = rng.choice([None, f"{session}.run"])
        return {**envelope, "payload": payload}
    payload = {
        "phase": rng.choice(list(J.SESSION_PHASE_RANK)),
        "started_on": rng.choice([None, "2026-12-14T00:00:00"]),
        "finished_on": rng.choice([None, "2026-12-14T00:01:00"]),
        "returncode": rng.choice([None, 0, 1]),
        "error": rng.choice([None, "e"]),
        "measurements": {"n": rng.randint(0, 2)},
    }
    authority = rng.choice([J.OBSERVER, J.RECONCILER])
    return {**envelope, "authority": authority, "payload": payload}


def sql_fold(records: list[dict], upserts: dict[str, str]) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(":memory:")
    for table in J.TABLES:
        conn.execute(journal_index.table_ddl(table))
    for record in records:
        for table, row in J.candidate_rows(record):
            conn.execute(upserts[table.name], row)
    result = {}
    for table in J.TABLES:
        sql = f"SELECT {', '.join(table.columns)} FROM {table.name} ORDER BY {', '.join(table.key)}"
        result[table.name] = [tuple(row) for row in conn.execute(sql)]
    conn.close()
    return result


def python_fold(records: list[dict]) -> dict[str, list[tuple]]:
    fold = J.fold(records)
    return {table.name: fold.rows(table) for table in J.TABLES}


def deliveries(rng: random.Random, n: int) -> list[tuple[list[dict], list[dict]]]:
    """*n* streams, each with a shuffled delivery that repeats half of its records."""
    out = []
    for i in range(n):
        records = random_stream(rng, f"job{i:05d}")
        delivered = records + rng.sample(records, k=len(records) // 2)
        rng.shuffle(delivered)
        out.append((records, delivered))
    return out


def count_mismatches(upserts: dict[str, str], n: int = 2000, seed: int = 7) -> int:
    rng = random.Random(seed)
    mismatches = 0
    for records, delivered in deliveries(rng, n):
        if sql_fold(delivered, upserts) != python_fold(records):
            mismatches += 1
    return mismatches


def test_python_and_sql_folds_agree_on_any_delivery():
    assert count_mismatches(journal_index.UPSERTS) == 0


@pytest.mark.parametrize(
    "table,old,new",
    [
        ("job_measurements", "(excluded.t, excluded.rid) < (", "(excluded.t, excluded.rid) > ("),
        ("job_latest", "excluded.authority, excluded.t", "excluded.t, excluded.authority"),
        ("session_latest", "excluded.authority, excluded.t", "excluded.t, excluded.authority"),
        ("operations", "excluded.rank, excluded.t", "excluded.t, excluded.rank"),
        ("session_seals", "(excluded.t, excluded.rid) >", "(excluded.t, excluded.rid) <"),
        ("session_removals", "(excluded.t, excluded.rid) >", "(excluded.t, excluded.rid) <"),
        ("spec_aliases", "(excluded.t, excluded.rid) >", "(excluded.t, excluded.rid) <"),
    ],
)
def test_the_equivalence_test_detects_a_changed_rule(table, old, new):
    mutated = dict(journal_index.UPSERTS)
    assert old in mutated[table]
    mutated[table] = mutated[table].replace(old, new)
    assert count_mismatches(mutated, n=500) > 0


def test_python_fold_ignores_order_duplicates_and_grouping():
    rng = random.Random(11)
    for records, delivered in deliveries(rng, 300):
        expected = python_fold(records)
        assert python_fold(list(reversed(delivered))) == expected
        cut = rng.randint(0, len(delivered))
        left, right = J.fold(delivered[:cut]), J.fold(delivered[cut:])
        left.update(right)
        assert {table.name: left.rows(table) for table in J.TABLES} == expected


def test_a_rerun_replaces_every_state_of_the_earlier_attempt():
    done = J.job_state("j", "s", 0, phase="DONE", status="FAILED", t=50.0)
    rerun = J.job_state("j", "s", 1, phase="PENDING", t=10.0)
    (row,) = J.fold([done, rerun]).rows(J.LATEST)
    assert (row[2], row[PHASE], row[STATUS]) == (1, "PENDING", None)


def test_the_parent_outranks_the_runner_at_the_same_phase():
    runner = J.job_state("j", "s", 0, phase="DONE", status="INTERRUPTED", authority=J.RUNNER, t=2.0)
    parent = J.job_state("j", "s", 0, phase="DONE", status="TIMEOUT", authority=J.OBSERVER, t=1.0)
    reconciler = J.job_state("j", "s", 0, phase="DONE", status="BROKEN", authority=J.RECONCILER)
    for order in ([runner, parent, reconciler], [reconciler, parent, runner]):
        (row,) = J.fold(order).rows(J.LATEST)
        assert row[STATUS] == "TIMEOUT"
    running = J.job_state("j", "s", 0, phase="RUNNING", authority=J.OBSERVER)
    (row,) = J.fold([running, runner, reconciler]).rows(J.LATEST)
    assert row[STATUS] == "INTERRUPTED"


def test_measurements_keep_the_first_value_unless_one_replaces():
    first = J.job_measurement("j", "s", 0, "m", 1)
    second = J.job_measurement("j", "s", 0, "m", 2)
    first["t"], second["t"] = 1.0, 2.0
    (row,) = J.fold([second, first]).rows(J.MEASUREMENTS)
    assert row[-1] == "1"
    replaced = J.job_measurement("j", "s", 0, "m", 3, action=J.REPLACE)
    replaced["t"] = 0.5
    (row,) = J.fold([second, replaced, first]).rows(J.MEASUREMENTS)
    assert row[-1] == "3"


def test_an_overruled_value_never_wins():
    first = J.job_measurement("j", "s", 0, "m", 1)
    lost = J.job_measurement("j", "s", 0, "m", 2, action=J.OVERRULED)
    first["t"], lost["t"] = 2.0, 1.0  # a writer whose clock is behind
    (row,) = J.fold([lost, first]).rows(J.MEASUREMENTS)
    assert row[-1] == "1"


def test_an_unknown_action_is_reported_and_not_folded():
    later = {
        **J.job_measurement("j", "s", 0, "m", 1),
        "payload": {"name": "m", "value": 1, "action": "add"},
    }
    folded = J.fold([later])
    assert folded.rows(J.MEASUREMENTS) == []
    assert folded.unknown == {"job.measurement action 'add' (v1)": 1}


def test_a_record_an_earlier_canary_wrote_is_kept_as_an_event_only():
    payload = {"kind": "software", "author": "a", "date": "d", "record": {}, "action": "append"}
    old = journal.make_record(J.JOB_RECORD, payload, job="j", session="s", attempt=0)
    folded = J.fold([old])
    assert folded.unknown == {} and len(folded.rows(J.EVENTS)) == 1


def test_invalid_and_unknown_records_are_counted_not_folded():
    good = J.job_state("j", "s", 0, phase="RUNNING")
    records = [
        good,
        {**good, "id": "x1", "kind": "job.future"},
        {**good, "id": "x2", "v": 2},
        {**good, "id": "x3", "attempt": True},
        {**good, "id": "x4", "payload": {"phase": "SUBMITTED"}},
        {**J.definition({"id": "a"}), "id": "not-the-hash"},
    ]
    fold = J.fold(records)
    assert len(fold.rows(J.LATEST)) == 1 and len(fold.rows(J.DEFINITIONS)) == 0
    assert fold.unknown == {"job.future (v1)": 1, "job.state (v2)": 1}
    assert len(fold.invalid) == 3


def test_job_state_rejects_fields_it_does_not_fold():
    with pytest.raises(TypeError, match="returncode"):
        J.job_state("j", "s", 0, phase="DONE", returncode=0)


def test_a_session_that_ended_outranks_a_later_running_state_and_its_canary_its_closer():
    def state(phase, authority, t, **fields):
        record = J.session_state(
            "s",
            phase=phase,
            authority=authority,
            started_on=None,
            finished_on=None,
            returncode=None,
            error=None,
            **fields,
        )
        return {**record, "t": t}

    closed = state("crashed", J.RECONCILER, 3.0)
    late = state("running", J.OBSERVER, 4.0)
    (row,) = J.fold([late, closed]).rows(J.SESSION_LATEST)
    assert row[J.SESSION_LATEST.columns.index("phase")] == "crashed"
    finished = state("finished", J.OBSERVER, 2.0)
    (row,) = J.fold([closed, finished, late]).rows(J.SESSION_LATEST)
    assert row[J.SESSION_LATEST.columns.index("phase")] == "finished"


def test_an_operations_end_outranks_its_begin_whatever_the_clocks():
    fields = {"command": "run", "started_on": "2026-12-14T00:00:00", "argv": ["canary"]}
    begin = {**J.op_record(J.OP_BEGIN, "o.run", **fields), "t": 9.0}
    end = {**J.op_record(J.OP_END, "o.run", **fields, returncode=0), "t": 1.0}
    for records in ([begin, end], [end, begin]):
        (row,) = J.fold(records).rows(J.OPERATIONS)
        assert row[J.OPERATIONS.columns.index("returncode")] == 0


def test_a_seal_counts_records_but_annotations_per_job():
    def seal(records):
        fold = J.fold(records)
        return J.seal(J.seal_jobs(*[fold.rows(t) for t in (J.LATEST, J.RUNS, J.EVENTS)]))

    phase = next(iter(J.PHASE_RANK))
    state = J.job_state("j", "s", 1, phase=phase, status="SUCCESS", authority=J.OBSERVER)
    created = J.job_created("j", "s", 1, def_sha="d", exec_path="j")
    measured = J.job_measurement("j", "s", 1, "m", 1)
    annotated = J.job_measurement("j", "s", 1, "verdict", "ok", annotation=True)
    sealed = seal([created, state, measured])
    assert seal([created, state, measured, annotated]) == sealed
    assert seal([created, state]) != sealed


def test_an_epic_comment_folds_into_a_note_if_it_has_text():
    comments = [{"text": "ruled out", "n": 1}, {"title": "old"}, {"text": 1}, {"text": ""}, None]
    fold = J.fold(old_comment(body, id=f"c{i}", t=i) for i, body in enumerate(comments))
    (row,) = fold.rows(J.NOTES)
    assert row == ("c0", "epic", "e-1", None, None, "u", "2026-12-26", "ruled out", 0.0)
    assert not fold.invalid and not fold.unknown


@pytest.mark.parametrize(
    "change", [{"on": "tag"}, {"on_id": ""}, {"text": ""}, {"text": None}, {"author": 1}]
)
def test_a_malformed_note_is_not_folded(change):
    record = J.note_record(make_note("epic", "e-1", "x", "u"), op="s1@annotate")
    record["payload"] |= change
    fold = J.fold([record])
    assert len(fold.invalid) == 1 and not fold.rows(J.NOTES)
