# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import subprocess
import sys

import pytest

import canary
from _canary.app.meta import add
from _canary.app.meta import delete
from _canary.app.meta import rename
from _canary.core.meta_job import MetaJob
from _canary.persistence.journal_index import JournalIndex
from _canary.testing import CanaryCommand
from _canary.workspace.workspace import Workspace

PYT = """\
import canary
canary.directives.parameterize('h', [1, 2])
if __name__ == '__main__':
    raise SystemExit({rc})
"""


def canary_cmd(*args, returns=0):
    cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True)
    assert cp.returncode == returns, cp.stdout + cp.stderr
    return cp


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """ASB stands for the meta job baseline (base.h=1, base.h=2) and for heat.h=1."""
    for name, rc in (("base", 0), ("heat", 1)):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.pyt").write_text(PYT.format(rc=rc))
    monkeypatch.chdir(tmp_path)
    canary_cmd("add", ".")
    with canary.config.override():
        workspace = Workspace.load(tmp_path)
        jobs = {spec.name: spec for spec in workspace.db.load_specs()}
        baseline = MetaJob.create(tmp_path, "baseline")
        baseline.add("job=base", [jobs["base.h=1"], jobs["base.h=2"]])
        asb = MetaJob.create(tmp_path, "ASB")
        asb.add("job=baseline", [baseline])
        asb.add("job=heat.h=1", [jobs["heat.h=1"]])
        workspace.db.put_specs([baseline])
        workspace.db.put_specs([asb])
        yield workspace


def info(job):
    return json.loads(canary_cmd("info", "-j", job, "--json").stdout)


def test_status_comes_from_the_jobs_below(workspace):
    assert info("ASB")["status"] == "NOT RUN"
    canary_cmd("run", "base")
    assert (info("ASB")["status"], info("ASB")["reason"]) == ("IN PROGRESS", "2 of 3 jobs have run")
    assert info("baseline")["status"] == "PASS (SUCCESS)"
    canary_cmd("run", "ASB", returns=8)
    assert info("ASB")["status"] == "FAIL (FAILED)"
    assert info("ASB")["reason"] == "3 of 3 jobs have run, 1 did not pass"


def test_a_skipped_job_counts_only_if_all_were(workspace, tmp_path):
    skip = "import canary\nif __name__ == '__main__':\n    raise canary.TestSkipped('no gpu')\n"
    (tmp_path / "skip.pyt").write_text(skip)
    (tmp_path / "blocked.pyt").write_text(
        "import canary\ncanary.directives.depends_on('heat.h=1')\n"
    )
    canary_cmd("add", ".")
    meta("create", "all", "skip")
    meta("create", "some", "skip", "base.h=1")
    meta("create", "blocks", "blocked", "base.h=1")
    CanaryCommand("run")(".", check=False)
    assert info("all")["status"] == "NOTRUN (SKIPPED)"
    assert info("some")["status"] == "PASS (SUCCESS)"
    assert info("some")["reason"] == "2 of 2 jobs have run, 1 skipped"
    assert info("blocks")["status"] == "NOTRUN (BLOCKED)"


def test_a_stale_job_below_is_counted_at_every_level(workspace, tmp_path):
    (tmp_path / "up.pyt").write_text("import canary\n")
    (tmp_path / "down.pyt").write_text("import canary\ncanary.directives.depends_on('up')\n")
    canary_cmd("run", "up.pyt", "down.pyt")
    meta("create", "inner", "down")
    meta("create", "outer", "inner")
    assert info("outer")["reason"] == "1 of 1 jobs have run"
    canary_cmd("run", "up")
    for name in ("inner", "outer"):
        assert info(name)["status"] == "PASS (SUCCESS)"
        assert info(name)["reason"] == "1 of 1 jobs have run, 1 stale"
        (record,) = json.loads(canary_cmd("status", "-j", name, "--json").stdout)
        assert record["stale"]
    canary_cmd("run", "down")
    assert info("outer")["reason"] == "1 of 1 jobs have run"


def test_a_job_named_beside_a_meta_job_runs_though_it_passed(workspace):
    canary_cmd("run", "baseline")

    def runs(*args):
        out = canary_cmd("run", "--dry-run", *args).stdout
        return [line.split()[1] for line in out.splitlines()]

    assert runs("baseline") == []
    assert runs("baseline", "base.h=1") == ["base.h=1"]
    assert runs("--only", "not_pass", "baseline", "base.h=1") == []
    canary_cmd("run", "baseline", "base.h=1")
    assert len(info("base.h=1")["runs"]) == 2 and len(info("base.h=2")["runs"]) == 1


def test_status_lists_meta_jobs_without_counting_them(workspace):
    canary_cmd("run", "base")
    out = canary_cmd("status").stdout
    assert "IN PROGRESS" in out and "2 jobs: 2 passed" in out
    assert "IN PROGRESS" in canary_cmd("status", "-j", "ASB").stdout


def test_run_runs_the_jobs_below_that_have_not_passed(workspace):
    ran = canary_cmd("run", "--dry-run", "ASB").stdout
    assert [ran.count(n) for n in ("base.h=1", "base.h=2", "heat.h=1", "heat.h=2")] == [1, 1, 1, 0]
    canary_cmd("run", "baseline")
    assert canary_cmd("run", "--dry-run", "ASB").stdout.count("h=") == 1


def test_a_meta_job_does_not_run(workspace):
    ran = canary_cmd("run", "--dry-run")
    assert ran.stdout.count("h=") == 4
    assert "ASB" not in ran.stdout and "baseline" not in ran.stdout
    assert "downstream" not in canary_cmd("run", "--dry-run", "base.h=1").stderr


def test_a_dependency_pattern_does_not_match_a_meta_job(workspace, tmp_path):
    (tmp_path / "post.pyt").write_text("import canary\ncanary.directives.depends_on('base*')\n")
    canary_cmd("run", "post.pyt")
    assert info("baseline")["status"] == "PASS (SUCCESS)"


def test_annotations_are_kept_in_the_journal(workspace):
    canary_cmd("annotate", "-j", "ASB", "-r", "note", "text=Softening", "-m", "velocity=355")
    canary_cmd("reindex")
    found = info("ASB")
    assert found["measurements"] == {"velocity": 355}
    assert found["records"][0]["record"] == {"text": "Softening"}


def test_info_prints_a_tree(workspace):
    canary_cmd("run", "base")
    canary_cmd("annotate", "-j", "ASB", "-r", "note", "text=Softening")
    out = canary_cmd("info", "-j", "ASB").stdout.splitlines()
    assert [line.split(" (")[0] for line in out] == [
        "ASB",
        "  - note: text=Softening",
        "  baseline",
        "    base.h=1",
        "    base.h=2",
        "  heat.h=1",
    ]


def test_log_lists_the_runs_of_the_jobs_below(workspace):
    canary_cmd("run", "base")
    canary_cmd("run", "--only", "all", "base")
    assert canary_cmd("log", "-j", "ASB").stdout.count("SUCCESS") == 4


def test_tag_takes_the_jobs_below(workspace):
    canary_cmd("tag", "snapshot", "ASB")
    assert workspace.db.tag_counts() == {"snapshot": 3}


def test_a_job_that_cannot_run_is_not_waited_for(workspace, tmp_path):
    skip = "import canary\ncanary.directives.skipif(True, reason='no')\n"
    (tmp_path / "skip.pyt").write_text(skip)
    canary_cmd("add", "skip.pyt")
    with workspace.db.edit_meta_job(info("baseline")["id"]) as job:
        job.add("job=skip", [spec for spec in workspace.db.load_specs() if spec.name == "skip"])
    canary_cmd("run", "base")
    assert info("baseline")["status"] == "PASS (SUCCESS)"


def test_a_tag_cannot_take_the_name_of_a_meta_job(workspace):
    canary_cmd("tag", "b", "base")
    for args in (["tag", "ASB", "base"], ["tag", "--move", "b", "ASB"]):
        assert "'ASB' is a meta job" in canary_cmd(*args, returns=3).stderr


def edges(job):
    return {dep["name"]: dep["labels"] for dep in info(job)["dependencies"]}


def test_a_meta_job_follows_its_tags(workspace):
    canary_cmd("tag", "heat", "heat")
    asb = next(spec.id for spec in workspace.db.load_specs() if spec.name == "ASB")
    with workspace.db.edit_meta_job(asb) as job:
        job.add("tag=heat", workspace.db.load_specs_by_tagname("heat"))
    both = {"heat.h=1": ["job=heat.h=1", "tag=heat"], "heat.h=2": ["tag=heat"]}
    assert edges("ASB") == {"baseline": ["job=baseline"], **both}
    replaced = canary_cmd("tag", "--force", "heat", "base")
    assert "Updated meta job ASB" in replaced.stderr
    assert edges("ASB")["base.h=1"] == ["tag=heat"]
    assert edges("ASB")["heat.h=1"] == ["job=heat.h=1"]
    canary_cmd("tag", "--move", "heat", "hot")
    assert edges("ASB")["base.h=1"] == ["tag=hot"]
    canary_cmd("tag", "-d", "hot")
    assert edges("ASB") == {"baseline": ["job=baseline"], "heat.h=1": ["job=heat.h=1"]}


@pytest.mark.parametrize("change", ["delete", "rename", "replace"])
def test_a_tag_and_the_meta_jobs_that_follow_it_change_in_one_write(workspace, change):
    canary_cmd("tag", "heat", "heat")
    meta("create", "plug", "heat")
    db = workspace.db
    writes = []
    journal = db._journal
    db._journal = lambda make: writes.append([r["kind"] for r in make("op")]) or journal(make)
    if change == "delete":
        db.delete_selection("heat")
    elif change == "rename":
        db.rename_selection("heat", "hot")
    else:
        db.put_selection("heat", [spec for spec in db.load_specs() if spec.name == "base.h=1"])
    assert writes == [["tag"] * (2 if change == "rename" else 1) + ["spec"]]


def test_a_change_journaled_but_not_indexed_is_kept(workspace, monkeypatch):
    canary_cmd("tag", "heat", "heat")
    meta("create", "plug", "heat")
    base = [spec for spec in workspace.db.load_specs() if spec.name == "base.h=1"]

    def stop(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(JournalIndex, "write_through", stop)
        with pytest.raises(KeyboardInterrupt):
            workspace.db.put_selection("heat", base)
    meta("dep", "add", "plug", "heat.h=2")
    assert edges("plug") == {"base.h=1": ["tag=heat"], "heat.h=2": ["job=heat.h=2"]}


def meta(*args, returns=0):
    return canary_cmd("meta", *args, returns=returns)


def test_create_add_and_remove(workspace):
    canary_cmd("tag", "-m", "Heat the band", "heat", "heat")
    meta("create", "-m", "Why a plug?", "plug", "heat", "ASB")
    meta("dep", "add", "plug", "heat.h=1")
    out = canary_cmd("info", "-j", "plug").stdout.splitlines()
    assert [line.split(" (")[0] for line in out[:3]] == [
        "plug",
        "  - description: text=Why a plug?",
        "  heat",
    ]
    assert out[2] == "  heat (tag)  Heat the band"
    assert any(line.startswith("  heat.h=1") for line in out)
    meta("dep", "rm", "plug", "heat")
    assert edges("plug") == {"heat.h=1": ["job=heat.h=1"], "ASB": ["job=ASB"]}
    assert info("plug")["records"]
    assert "is not in 'plug'" in meta("dep", "rm", "plug", "heat", returns=3).stderr
    meta("dep", "rm", "plug", "heat.h=1", "ASB")
    assert "0 of 0 jobs have run" in canary_cmd("status").stdout  # still listed


@pytest.mark.parametrize("args", [["baseline"], ["base.h=1"], ["x", "nope"], ["x", "h=1"], ["a b"]])
def test_create_refuses(workspace, args):
    meta("create", *args, returns=3)


def test_a_name_that_starts_an_id_names_the_meta_job(workspace):
    name = next(spec.id for spec in workspace.db.load_specs() if spec.name == "heat.h=1")[:3]
    meta("create", name, "heat.h=1")
    assert info(name)["name"] == name
    assert edges(name) == {"heat.h=1": ["job=heat.h=1"]}


def test_add_refuses(workspace):
    assert "cannot stand for itself" in meta("dep", "add", "baseline", "ASB", returns=3).stderr
    assert "cannot stand for itself" in meta("dep", "add", "ASB", "ASB", returns=3).stderr
    assert "is not a meta job" in meta("dep", "add", "base.h=1", "ASB", returns=3).stderr


def test_two_adds_at_once_cannot_make_a_cycle(workspace, monkeypatch):
    meta("create", "other", "base.h=1")
    find = Workspace.find_jobspec
    adds = []

    def add_the_other_way(self, name):
        if not adds:  # after this add took the lock, before it checks for a cycle
            args = [sys.executable, "-m", "canary", "meta", "dep", "add", "other", "baseline"]
            adds.append(subprocess.Popen(args, stderr=subprocess.PIPE, text=True))
            with pytest.raises(subprocess.TimeoutExpired):
                adds[0].wait(timeout=3)
        return find(self, name)

    monkeypatch.setattr(Workspace, "find_jobspec", add_the_other_way)
    add(workspace, "baseline", ["other"])
    assert "cannot stand for itself" in adds[0].communicate(timeout=60)[1]
    assert "other" in edges("baseline") and "baseline" not in edges("other")


@pytest.mark.parametrize("change", [["rm", "ASB"], ["mv", "ASB", "plug"]])
def test_a_note_made_while_a_meta_job_goes_does_not_bring_it_back(workspace, monkeypatch, change):
    asb = info("ASB")["id"]
    drop = workspace.db.drop_meta_job
    notes = []

    def annotate_meanwhile(*args, **kwargs):
        args_ = [sys.executable, "-m", "canary", "annotate", "-j", asb, "-r", "note", "text=x"]
        notes.append(subprocess.Popen(args_, stderr=subprocess.PIPE, text=True))
        with pytest.raises(subprocess.TimeoutExpired):
            notes[0].wait(timeout=3)
        drop(*args, **kwargs)

    monkeypatch.setattr(workspace.db, "drop_meta_job", annotate_meanwhile)
    {"rm": delete, "mv": rename}[change[0]](workspace, *change[1:])
    assert "is not a meta job" in notes[0].communicate(timeout=60)[1]
    assert "ASB" not in [spec.name for spec in workspace.db.load_specs()]


def test_jobs_below_ends_on_a_cycle(workspace):
    ids = {spec.name: spec.id for spec in workspace.db.load_specs()}
    baseline, asb = ids["baseline"], ids["ASB"]
    workspace.db.connection.execute("INSERT INTO spec_deps VALUES (?, ?)", (baseline, asb))
    below = {ids[name] for name in ("base.h=1", "base.h=2", "heat.h=1")}
    assert workspace.db.jobs_below([asb]) == below


def test_a_job_is_not_mistaken_for_another_of_its_name(workspace, tmp_path):
    (tmp_path / "other").mkdir()
    (tmp_path / "other/base.pyt").write_text(PYT.format(rc=0))
    canary_cmd("add", ".")
    meta("create", "plug", "base/base.h=1")
    out = meta("dep", "rm", "plug", "other/base.h=1", returns=3)
    assert "'other/base.h=1' is not in 'plug'" in out.stderr


def test_a_job_whose_file_is_gone_does_not_count(workspace, tmp_path):
    canary_cmd("run", "ASB", returns=8)
    (tmp_path / "heat/heat.pyt").unlink()
    canary_cmd("add", ".")
    asb = info("ASB")
    assert (asb["status"], asb["reason"]) == ("PASS (SUCCESS)", "2 of 2 jobs have run, 1 gone")
    assert [(d["name"], d["gone"]) for d in asb["dependencies"]] == [
        ("baseline", False),
        ("heat.h=1", True),
    ]
    tree = canary_cmd("info", "-j", "ASB").stdout
    assert "heat.h=1" in tree and "(gone: its file no longer exists)" in tree
    run = canary_cmd("run", "ASB", returns=7)
    assert "1 job will not run: the test file no longer exists" in run.stderr


def test_query_answers_the_record_of_a_meta_job(workspace):
    canary_cmd("annotate", "-j", "ASB", "-r", "note", "text=Softening is enough")
    canary_cmd("run", "base")
    record = json.loads(canary_cmd("query", "-j", "ASB").stdout)
    assert (record["name"], record["status"]["outcome"]) == ("ASB", "NONE")
    assert record["status"]["reason"] == "2 of 3 jobs have run"
    notes = json.loads(canary_cmd("query", "-j", "ASB", "records").stdout)
    assert [r["record"]["text"] for r in notes] == ["Softening is enough"]
    both = json.loads(canary_cmd("query", "-j", "ASB", "-j", "base.h=1", "status.category").stdout)
    assert both == {"ASB": "NONE", "base.h=1": "PASS"}
    run = canary_cmd("query", "-j", "ASB", "-s", "latest", returns=1)
    assert "a meta job does not run in a session" in run.stderr


def test_a_note_says_which_runs_it_judged(workspace):
    canary_cmd("run", "baseline")
    canary_cmd("annotate", "-j", "baseline", "-r", "note", "text=Converged")
    (note,) = info("baseline")["records"]
    assert [(b["name"], b["outcome"]) for b in note["basis"]] == [
        ("base.h=1", "SUCCESS"),
        ("base.h=2", "SUCCESS"),
    ]
    assert note["out_of_date"] is False
    canary_cmd("run", "--only", "all", "base.h=1")
    (note,) = info("baseline")["records"]
    assert note["out_of_date"] is True
    assert (
        "(out of date: the jobs below have changed since)"
        in canary_cmd("info", "-j", "baseline").stdout
    )


def test_a_measurement_is_marked_out_of_date_until_it_is_replaced(workspace):
    def shown():
        out = canary_cmd("info", "-j", "baseline").stdout.splitlines()
        return next(line.strip() for line in out if "v = " in line)

    canary_cmd("run", "baseline")
    canary_cmd("annotate", "-j", "baseline", "-m", "v=3")
    assert shown() == "- v = 3"
    canary_cmd("run", "--only", "all", "base.h=1")
    assert shown() == "- v = 3  (out of date: the jobs below have changed since)"
    canary_cmd("annotate", "-j", "baseline", "--replace", "-m", "v=4")
    assert shown() == "- v = 4"


def test_notes_on_the_same_results_share_one_stored_basis(workspace):
    canary_cmd("run", "baseline")
    canary_cmd("annotate", "-j", "baseline", "-r", "note", "text=one", "-m", "a=1", "-m", "b=2")
    canary_cmd("annotate", "-j", "baseline", "-r", "note", "text=two")
    canary_cmd("run", "--only", "all", "base.h=1")
    canary_cmd("annotate", "-j", "baseline", "-r", "note", "text=three")
    (spec,) = [s for s in workspace.db.load_specs() if s.name == "baseline"]
    assert len(spec.attributes["bases"]) == 2
    assert {r["basis"] for r in spec.attributes["records"]} == set(spec.attributes["bases"])
    stale = [r["out_of_date"] for r in info("baseline")["records"] if "basis" in r]
    assert stale == [True] * 4 + [False]


def test_a_note_is_out_of_date_once_a_job_that_has_not_run_is_added(workspace):
    canary_cmd("annotate", "-j", "baseline", "-r", "note", "text=Not run yet")
    (note,) = info("baseline")["records"]
    assert [(b["name"], b["session"]) for b in note["basis"]] == [
        ("base.h=1", None),
        ("base.h=2", None),
    ]
    assert note["out_of_date"] is False
    canary_cmd("meta", "dep", "add", "baseline", "heat.h=1")
    (note,) = info("baseline")["records"]
    assert note["out_of_date"] is True


def test_rm_removes_a_meta_job_but_not_the_jobs_below(workspace, tmp_path):
    assert "'baseline' is in 'ASB'" in meta("rm", "baseline", returns=3).stderr
    assert "is not a meta job" in meta("rm", "base.h=1", returns=3).stderr
    meta("rm", "ASB")
    assert "ASB" not in canary_cmd("status").stdout
    assert canary_cmd("info", "-j", "ASB", returns=1).stderr
    meta("rm", "baseline")
    assert info("base.h=1")["name"] == "base.h=1"
    meta("create", "baseline", "base.h=2")  # the name is free, and the new job starts afresh
    assert (edges("baseline"), info("baseline")["records"]) == ({"base.h=2": ["job=base.h=2"]}, [])
    for path in (tmp_path / ".canary/var/lib").glob("workspace.sqlite3*"):
        path.unlink()  # rebuilt from the journal, the removal holds
    assert "ASB" not in canary_cmd("status").stdout
    assert edges("baseline") == {"base.h=2": ["job=base.h=2"]}


def test_mv_renames_a_meta_job_where_it_stands(workspace):
    canary_cmd("annotate", "-j", "baseline", "-r", "note", "text=Converged")
    old = info("baseline")["id"]
    meta("mv", "baseline", "mesh")
    moved = info("mesh")
    assert [r["record"]["text"] for r in moved["records"]] == ["Converged"]
    assert edges("mesh") == {"base.h=1": ["job=base"], "base.h=2": ["job=base"]}
    assert edges("ASB") == {"mesh": ["job=mesh"], "heat.h=1": ["job=heat.h=1"]}
    assert info(old[:7])["id"] == moved["id"]  # the old ID names it still
    assert canary_cmd("info", "-j", "baseline", returns=1).stderr
    meta("mv", "mesh", "grid")
    assert info(old[:7])["name"] == info(moved["id"][:7])["name"] == "grid"
    assert "exists" in meta("mv", "grid", "ASB", returns=3).stderr
    meta("mv", "grid", "baseline")  # back to its first name: no alias from its ID to itself
    assert info("baseline")["id"] == old
    rows = workspace.db.connection.execute("SELECT 1 FROM spec_aliases WHERE old = new")
    assert rows.fetchall() == []
