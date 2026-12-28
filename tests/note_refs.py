# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""References in a note's text to jobs, epics, sessions and notes, and the notes that mention
an object."""

import pytest

import canary
from _canary.core import jobrecords as J
from _canary.core.note import Ref
from _canary.core.note import make_note
from _canary.core.note import refs
from _canary.testing import CanaryCommand
from _canary.workspace.workspace import Workspace


@pytest.mark.parametrize(
    "text,expected",
    [
        ("compare with 3f1c9a2.", [Ref("job", "3f1c9a2")]),
        ("see e-91c04aa", [Ref("epic", "e-91c04aa")]),
        ("in 2026-12-26T08-54-31.250525", [Ref("session", "2026-12-26T08-54-31.250525")]),
        ("3f1c9a2#9f3e2a1 says so", [Ref("job", "3f1c9a2")]),
        ("e-91c04aa#9f3e2a1", [Ref("epic", "e-91c04aa")]),
        ("2026-12-26T08-54-31.250525#9f3e2a1", [Ref("session", "2026-12-26T08-54-31.250525")]),
        ("added job:3f1c9a2… and job:b80d417…", [Ref("job", "3f1c9a2"), Ref("job", "b80d417")]),
        ("3f1c9a2 and 3f1c9a2 again", [Ref("job", "3f1c9a2")]),
        # Too short, too long, inside a word or a path, or code: none.
        ("3f1c9a 2026-12-26 2026-12-26T08-54 2026-12-26T08-54-31.25", []),
        ("0123456789abcdef" * 5, []),
        ("x3f1c9a2 3f1c9a2x 3f1c9a2-x /tmp/3f1c9a2/out", []),
        ("`3f1c9a2` and ```\ne-91c04aa\n```", []),
        ("```\nnever closed 3f1c9a2", []),
        ("``3f1c9a2`` and ``a ` 3f1c9a2``, not e-91c04aa", [Ref("epic", "e-91c04aa")]),
        ("3F1C9A2", []),
    ],
)
def test_the_references_in_a_note(text, expected):
    assert refs(text) == expected


def test_a_notes_references_are_folded_from_its_text():
    note = make_note("epic", "e-1", "a: 3f1c9a2#9f3e2a1, `abcdef1`, e-91c04aa", "u")
    fold = J.fold([J.note_record(note, op="s1@annotate")])
    assert sorted(fold.rows(J.NOTE_REFS)) == [
        ("epic", "e-91c04aa", note["id"]),
        ("job", "3f1c9a2", note["id"]),
    ]


def canary_cmd(*args, returns=0):
    cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True)
    assert cp.returncode == returns, cp.stdout + cp.stderr
    return cp.stdout


@pytest.fixture
def study(tmp_path, monkeypatch):
    for name in ("CANARY_JOURNAL", "CANARY_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    for name in ("solve", "post"):
        (tmp_path / f"{name}.pyt").write_text("")
    monkeypatch.chdir(tmp_path)
    canary_cmd("run", ".")
    ids = {
        name: canary_cmd("query", "-j", name, "spec.id").strip().strip('"')
        for name in ("solve", "post")
    }
    epic = canary_cmd("epic", "create", "Why is the plug light?").strip()
    with canary.config.override():
        session = Workspace.load(tmp_path).db.latest_session()
    return {**ids, "epic": epic, "session": session}


def mentions(on: str, id: str) -> list[tuple[str, str, list[str]]]:
    with canary.config.override():
        found = Workspace.load().db.mentions(on, id)
    return [(m["note"]["on"], m["note"]["text"], m["refs"]) for m in found]


def test_a_note_mentions_what_its_text_refers_to(study):
    solve, post, epic, session = study["solve"], study["post"], study["epic"], study["session"]
    canary_cmd("annotate", "post", f"reads {solve[:7]}'s output; see {epic}")
    canary_cmd("annotate", epic, f"{solve[:12]}#abcdef1 says so, in {session}")
    canary_cmd("annotate", "solve", f"not `{post[:7]}`, and {solve[:7]} is this job")
    assert mentions("job", solve) == [
        ("job", f"reads {solve[:7]}'s output; see {epic}", [solve[:7]]),
        ("epic", f"{solve[:12]}#abcdef1 says so, in {session}", [solve[:12]]),
    ]
    assert mentions("job", post) == []  # in code
    assert [m[0] for m in mentions("epic", epic)] == ["job"]
    assert [m[0] for m in mentions("session", session)] == ["epic"]
    listed = canary_cmd("annotate", "solve")
    head, _, tail = listed.partition("Mentioned in\n")
    assert "is this job" in head and "reads" not in head
    assert f"job {post[:7]}#" in tail and f"epic {epic}#" in tail and "says so" in tail
    with canary.config.override():
        db = Workspace.load().db
        (own,) = db.notes("job", solve)
        cited = db.mentions("job", solve)[0]["note"]
    assert head.startswith(own["id"][:7] + "  ")  # a listed note begins with its ID, to cite it
    assert f"  job {post[:7]}#{cited['id'][:7]}  " in tail  # a mention, with its reference


def test_the_references_of_notes_already_written_are_found_on_a_rebuild(study):
    solve = study["solve"]
    canary_cmd("annotate", "post", f"after {solve[:7]}")
    with canary.config.override():
        db = Workspace.load().db
        db.connection.execute("DELETE FROM note_refs")
        assert db.mentions("job", solve) == []
        db.reindex()
        assert [m["refs"] for m in db.mentions("job", solve)] == [[solve[:7]]]


def test_a_prefix_of_two_jobs_old_ids_is_ambiguous(study):
    solve, post = study["solve"], study["post"]
    with canary.config.override():
        db = Workspace.load().db
        db._journal(lambda op: [J.spec_alias("abcdef1" + d * 57, solve, op=op) for d in "01"])
        db.put_note(make_note("epic", study["epic"], "abcdef1 plugs", "u"))
        assert [m["ambiguous"] for m in db.mentions("job", solve)] == [False]  # both old IDs are solve's
        db._journal(lambda op: [J.spec_alias("abcdef1" + "2" * 57, post, op=op)])
        for job in (solve, post):
            assert [m["ambiguous"] for m in db.mentions("job", job)] == [True]


def test_canarys_own_notes_are_not_mentions(study):
    """The note ``epic add`` leaves names every job added, so it is not listed under each."""
    canary_cmd("epic", "add", study["epic"], "solve")
    assert study["solve"] in canary_cmd("annotate", study["epic"])
    assert mentions("job", study["solve"]) == []
