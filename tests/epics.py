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
    """base.h=1, base.h=2 and the tag small_dt: solve, which fails, and post, which it blocks."""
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
    canary_cmd("tag", "small_dt", "solve.pyt", "post.pyt")
    with canary.config.override():
        yield Workspace.load(tmp_path)


@pytest.fixture
def study(workspace):
    """An epic that holds base.h=1 and the epic solve, which holds the tag small_dt."""
    study, solve = epic.create(workspace, "study"), epic.create(workspace, "solve")
    epic.add(workspace, solve.id, ["small_dt"])
    epic.add(workspace, study.id, ["base.h=1", solve.id])
    return study.id, solve.id


class BlockedChange:
    """*change* made through another Workspace, which has to wait for this one's lock."""

    def __init__(self, root, change):
        workspace = Workspace.load(root)
        self.thread = threading.Thread(target=lambda: change(workspace))

    def start_blocked(self):
        if self.thread.ident is None:
            self.thread.start()
            self.thread.join(0.5)
            assert self.thread.is_alive()

    def finish(self):
        self.thread.join(30)
        assert not self.thread.is_alive()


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


def test_jobs_come_once_with_each_path_to_them(workspace, study):
    epic.add(workspace, study[0], ["small_dt"])
    via = {job["name"]: job["via"] for job in epic.jobs(workspace, study[0])}
    both = [[f"epic={study[1]}", "tag=small_dt"], ["tag=small_dt"]]
    assert via == {"base.h=1": [[]], "solve": both, "post": both}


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


def test_an_epic_follows_its_tags(workspace, study):
    canary_cmd("tag", "--force", "small_dt", "base.pyt")
    assert names(workspace, study[1]) == ["base.h=1", "base.h=2"]
    canary_cmd("tag", "--move", "small_dt", "fine_dt")
    assert names(workspace, study[1]) == ["base.h=1", "base.h=2"]
    canary_cmd("tag", "-d", "fine_dt")
    (member,) = epic.show(workspace, study[1])["members"]
    assert (member["name"], member["gone"], member["jobs"]) == ("fine_dt", True, 0)
    epic.remove(workspace, study[1], ["fine_dt"])
    assert epic.show(workspace, study[1])["members"] == []


def test_a_tag_renamed_to_a_deleted_one_the_epic_holds_is_one_member(workspace):
    held = epic.create(workspace, "study").id
    canary_cmd("tag", "other", "base.pyt")
    epic.add(workspace, held, ["small_dt", "other"])
    canary_cmd("tag", "-d", "other")
    canary_cmd("tag", "--move", "small_dt", "other")
    assert [m["name"] for m in epic.show(workspace, held)["members"]] == ["other"]


TAG_CHANGES_BY_READER = {
    "_tag_row": lambda db: db.rename_selection("small_dt", "fine_dt"),
    "get_selection_metadata": lambda db: db.set_tag_message("small_dt", {"text": "why"}),
}


@pytest.mark.parametrize("reader", TAG_CHANGES_BY_READER)
def test_a_tag_replaced_during_another_change_is_kept(workspace, monkeypatch, tmp_path, reader):
    base = [spec for spec in workspace.db.load_specs() if spec.family == "base"]
    replace = BlockedChange(tmp_path, lambda other: other.db.put_selection("small_dt", base))
    read = getattr(workspace.db, reader)
    monkeypatch.setattr(workspace.db, reader, lambda tag: (read(tag), replace.start_blocked())[0])
    TAG_CHANGES_BY_READER[reader](workspace.db)
    replace.finish()
    assert set(workspace.db.tag_members("small_dt")) == {spec.id for spec in base}


def test_an_epic_is_not_deleted_while_it_is_annotated(workspace, study, monkeypatch, tmp_path):
    delete = BlockedChange(tmp_path, lambda other: epic.delete(other, study[1]))
    make = epic.make_record
    monkeypatch.setattr(
        epic, "make_record", lambda *a, **kw: (make(*a, **kw), delete.start_blocked())[0]
    )
    epic.annotate(workspace, study[1], [AnnotationRecord("note")])
    delete.finish()
    assert workspace.db.epic_comments(study[1])[-1]["kind"] == "note"
    assert study[1] not in workspace.db.epics()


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
    epic.add(workspace, study[1], ["small_dt"])  # already a member: no comment
    epic.remove(workspace, study[1], ["small_dt"])
    comments = epic.show(workspace, study[1])["comments"]
    assert [(c["kind"], c["record"]) for c in comments] == [
        ("added", {"text": "small_dt"}),
        ("verdict", {"text": "ruled out"}),
        ("note", {"n": 1}),
        ("removed", {"text": "small_dt"}),
    ]
    assert comments[1]["author"] == "me"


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
            epic.find_epic(workspace, id)
    with pytest.raises(
        ValueError, match="no matching spec"
    ):  # a batch's ID: its spec is not in the index
        epic.add(workspace, study[0], ["local-" + "0" * 64])
    with pytest.raises(ValueError, match="nothing"):
        epic.add(workspace, study[0], ["nothing"])
    with pytest.raises(ValueError, match="not in"):
        epic.remove(workspace, study[0], ["base.h=2"])
