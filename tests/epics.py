# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import re
import subprocess
import sys
import threading

import pytest

import canary
from _canary.app import epic
from _canary.app.annotate import AnnotationRecord
from _canary.service.fs.testing import wait_for
from _canary.testing import CanaryCommand
from _canary.workspace.workspace import Workspace

BASE = "import canary\ncanary.directives.parameterize('h', [1, 2])\n"
SOLVE = "if __name__ == '__main__':\n    raise SystemExit(1)\n"
PASS = ""
DOWN = "import canary\ncanary.directives.depends_on('up')\n"
POST = "import canary\ncanary.directives.depends_on('solve')\n"


def canary_cmd(*args, returns=0, **kwargs):
    cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True, **kwargs)
    assert cp.returncode == returns, cp.stdout + cp.stderr
    return cp


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """base.h=1, base.h=2, solve, which fails, post, which it blocks, up and down."""
    for name, text in (
        ("base", BASE),
        ("solve", SOLVE),
        ("post", POST),
        ("up", PASS),
        ("down", DOWN),
    ):
        (tmp_path / f"{name}.pyt").write_text(text)
    monkeypatch.chdir(tmp_path)
    canary_cmd("add", ".")
    with canary.config.override():
        yield Workspace.load(tmp_path)


@pytest.fixture
def study(workspace):
    """An epic that holds base.h=1 and the epic solve, which holds solve and post."""
    study, solve = epic.create(workspace, "study"), epic.create(workspace, "solve")
    epic.add(workspace, solve.id, ["solve", "post"])
    epic.add(workspace, study.id, ["base.h=1", solve.id])
    return study.id, solve.id


def names(workspace, id):
    return [job["name"] for job in epic.jobs(workspace, id)]


def test_the_id_stays_when_the_title_changes(workspace):
    made = canary_cmd("epic", "create", "Why does it diverge?", "-m", "why").stdout.strip()
    assert re.fullmatch("e-[0-9a-f]{7}", made)
    canary_cmd("epic", "edit", made[:6], "--title", "Why does the solver diverge?")
    shown = json.loads(canary_cmd("epic", "--json", "show", made).stdout)
    assert (shown["id"], shown["title"]) == (made, "Why does the solver diverge?")


def test_a_comment_keeps_the_text_an_edit_replaced(workspace):
    made = epic.create(workspace, "first").id
    epic.edit(workspace, made, description="why")  # nothing replaced
    epic.edit(workspace, made, title="second", description="how")
    epic.edit(workspace, made, title="second")
    shown = epic.show(workspace, made)
    assert (shown["title"], shown["description"]) == ("second", "how")
    (comment,) = shown["comments"]
    assert comment["kind"] == "edited"
    assert comment["record"] == {"title": "first", "description": "why"}


def test_an_epic_is_not_a_job(workspace, study):
    assert len(workspace.db.load_specs()) == 6
    assert "not a valid test identifier" in canary_cmd("run", study[0], returns=3).stderr


def test_a_job_held_twice_comes_once(workspace, study):
    epic.add(workspace, study[0], ["solve"])
    assert names(workspace, study[0]) == ["base.h=1", "post", "solve"]


def test_the_tally_counts_each_outcome(workspace, study):
    assert epic.show(workspace, study[0])["ran"] == 0
    ids = canary_cmd("epic", "jobs", study[0]).stdout
    canary_cmd("run", "-", input=ids, returns=8)
    first = epic.overview(workspace)[0]
    assert (first["ran"], first["jobs"]) == (2, 3)  # post was blocked: it did not run
    assert first["outcomes"] == {"BLOCKED": 1, "FAILED": 1, "SUCCESS": 1}
    line = canary_cmd("epic").stdout.splitlines()[1]
    assert line.split(maxsplit=3) == [study[0], "study", "2/3", "1 blocked, 1 failed, 1 success"]


def test_a_job_whose_file_is_gone_is_masked(workspace, study, tmp_path):
    (tmp_path / "base.pyt").unlink()
    canary_cmd("add", ".")
    job = epic.jobs(workspace, study[0])[0]
    assert job["name"] == "base.h=1" and "no longer exists" in job["masked_reason"]
    assert epic.show(workspace, study[0])["masked"] == 1


def test_items_are_read_from_stdin(workspace, study):
    ids = canary_cmd("epic", "jobs", study[1]).stdout
    canary_cmd("epic", "add", study[0], "-", input=ids)
    held = {member["name"] for member in epic.show(workspace, study[0])["members"][2:]}
    assert held == {"solve", "post"}
    canary_cmd("epic", "rm", study[1], "-", input=ids)
    assert names(workspace, study[1]) == []
    assert "no job IDs" in canary_cmd("epic", "add", study[1], "-", input="", returns=3).stderr


def test_a_tag_is_not_an_item(workspace, study):
    canary_cmd("tag", "both", "base.pyt")
    with pytest.raises(ValueError, match="both"):
        epic.add(workspace, study[0], ["both"])


def test_two_adds_at_once_are_both_kept(workspace, study, monkeypatch, tmp_path):
    other = threading.Thread(
        target=lambda: epic.add(Workspace.load(tmp_path), study[0], ["base.h=2"])
    )
    resolve = epic.resolve_member

    def resolve_during_the_other_add(*args):
        if other.ident is None:
            other.start()
            other.join(0.5)
            assert other.is_alive()  # it waits for the lock
        return resolve(*args)

    monkeypatch.setattr(epic, "resolve_member", resolve_during_the_other_add)
    epic.add(workspace, study[0], ["up"])
    other.join(30)
    assert {"up", "base.h=2"} <= set(names(workspace, study[0]))


def test_a_stale_job_is_counted(workspace):
    held = epic.create(workspace, "study").id
    epic.add(workspace, held, ["down"])
    canary_cmd("run", "up", "down")
    canary_cmd("run", "up")
    assert epic.show(workspace, held)["stale"] == 1


def test_an_epic_that_was_deleted_is_gone_from_those_that_held_it(workspace, study):
    canary_cmd("epic", "delete", study[1])
    assert names(workspace, study[0]) == ["base.h=1"]
    assert epic.show(workspace, study[0])["members"][1]["gone"]
    epic.remove(workspace, study[0], [study[1]])
    workspace.db.reindex()
    assert [found["id"] for found in epic.overview(workspace)] == [study[0]]


def test_an_epic_cannot_hold_itself(workspace, study):
    for item in study:
        with pytest.raises(ValueError, match="cannot hold"):
            epic.add(workspace, study[1], [item])


def test_comments_are_kept_in_order_with_what_was_added_and_removed(workspace, study):
    canary_cmd("epic", "annotate", study[1], "-r", "verdict", "text=ruled out", "--author", "me")
    epic.annotate(workspace, study[1], [AnnotationRecord("note", {"n": 1})])
    epic.add(workspace, study[1], ["solve"])  # already a member: no comment
    epic.remove(workspace, study[1], ["solve"])
    comments = epic.show(workspace, study[1])["comments"]
    solve, post = (
        f"{name} ({workspace.find_jobspec(name).short_id})" for name in ("solve", "post")
    )
    assert [(c["kind"], c["record"]) for c in comments] == [
        ("added", {"text": f"{solve}, {post}"}),
        ("verdict", {"text": "ruled out"}),
        ("note", {"n": 1}),
        ("removed", {"text": solve}),
    ]
    assert comments[1]["author"] == "me"


def test_only_a_list_of_items_is_cut_short_when_printed(workspace, study, tmp_path):
    (tmp_path / "many.pyt").write_text(BASE.replace("[1, 2]", "list(range(30))"))
    canary_cmd("add", "many.pyt")
    epic.add(workspace, study[1], [f"many.h={h}" for h in range(30)])
    epic.annotate(workspace, study[1], [AnnotationRecord("verdict", {"text": "why " * 100})])
    added, verdict = canary_cmd("epic", "show", study[1]).stdout.splitlines()[-2:]
    assert added.endswith(" ...") and len(added) < 300
    assert verdict.count("why") == 100
    comments = epic.show(workspace, study[1])["comments"]
    assert "many.h=29" in comments[-2]["record"]["text"]


def test_a_comment_names_the_job_not_the_prefix_typed(workspace, study):
    job = workspace.find_jobspec("base.h=2")
    epic.add(workspace, study[0], [job.id[:9]])
    comment = epic.show(workspace, study[0])["comments"][-1]
    assert comment["record"] == {"text": f"base.h=2 ({job.short_id})"}


def test_records_are_added_all_or_none(workspace, study):
    before = epic.show(workspace, study[0])["comments"]
    with pytest.raises(ValueError, match="canary's own"):
        records = [AnnotationRecord("note", {"n": 1}), AnnotationRecord("dependency")]
        epic.annotate(workspace, study[0], records)
    assert epic.show(workspace, study[0])["comments"] == before


@pytest.mark.parametrize("title", ["", " ", "a\nb", "a\rb"])
def test_a_title_is_one_line(workspace, title):
    with pytest.raises(ValueError, match="title"):
        epic.create(workspace, title)


def test_a_job_may_have_the_name_of_an_epic_id(workspace, tmp_path):
    (tmp_path / "e-22222222.pyt").write_text(PASS)
    canary_cmd("add", "e-22222222.pyt")
    made = epic.create(workspace, "study").id
    epic.add(workspace, made, ["e-22222222"])
    assert names(workspace, made) == ["e-22222222"]


def test_a_cycle_in_the_journal_ends(workspace):
    a, b, other = (epic.create(workspace, title) for title in ("a", "b", "other"))
    a.members, b.members = [("epic", b.id)], [("epic", a.id)]
    workspace.db.put_epic(a)
    workspace.db.put_epic(b)
    epic.add(workspace, other.id, [a.id])
    assert epic.jobs(workspace, other.id) == []


def test_a_running_job_is_counted_as_running(workspace, tmp_path):
    done = tmp_path / "done"
    wait = f"import os, time\nif __name__ == '__main__':\n    while not os.path.exists({str(done)!r}):\n"
    (tmp_path / "wait.pyt").write_text(wait + "        time.sleep(0.05)\n")
    canary_cmd("add", "wait.pyt")
    made = epic.create(workspace, "study").id
    epic.add(workspace, made, ["wait"])
    run = subprocess.Popen(
        [sys.executable, "-m", "canary", "run", "wait"], stderr=subprocess.DEVNULL
    )
    try:
        wait_for(lambda: epic.show(workspace, made)["outcomes"] == {"RUNNING": 1})
        assert epic.show(workspace, made)["ran"] == 0
    finally:
        done.touch()
    assert run.wait(60) == 0
    assert epic.show(workspace, made)["outcomes"] == {"SUCCESS": 1}


def test_an_unknown_epic_or_item_is_an_error(workspace, study):
    for id in ("e-", "study", "e-zzz"):
        with pytest.raises(ValueError, match="no such epic"):
            epic.find_epic(workspace.db.epics(), id)
    with pytest.raises(
        ValueError, match="no matching spec"
    ):  # a batch's ID: its spec is not in the index
        epic.add(workspace, study[0], ["local-" + "0" * 64])
    with pytest.raises(ValueError, match="nothing"):
        epic.add(workspace, study[0], ["nothing"])
    with pytest.raises(ValueError, match="not in"):
        epic.remove(workspace, study[0], ["base.h=2"])
