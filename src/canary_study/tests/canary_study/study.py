# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import json

import pytest

from _canary.testing import CanaryCommand

PYT = "import canary\ncanary.directives.parameterize('h', [1, 2])\n"


def canary_cmd(*args, returns=0):
    cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True)
    assert cp.returncode == returns, cp.stdout + cp.stderr
    return cp


def study(*args, returns=0):
    return canary_cmd("study", *args, returns=returns)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    for name in ("base", "heat"):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.pyt").write_text(PYT)
    monkeypatch.chdir(tmp_path)
    canary_cmd("add", ".")
    canary_cmd("tag", "-m", "Reproduce it", "baseline", "base")
    return tmp_path


def test_describe(workspace):
    canary_cmd("run", "baseline")
    study("create", "-m", "Why a plug?", "plug", "baseline", "heat.h=1")
    study("create", "-m", "Does damage help?", "damage", "plug")
    study("annotate", "plug", "-r", "note", "text=Softening", "-m", "velocity=355")
    assert study("describe").stdout.splitlines() == [
        "damage  NOTRUN  Does damage help?",
        "  plug  NOTRUN  Why a plug?",
        "    - note: text=Softening",
        "    - velocity = 355",
        "    baseline  Reproduce it",
        "      base/base.h=1  SUCCESS",
        "      base/base.h=2  SUCCESS",
        "    heat/heat.h=1  NOTRUN",
    ]


def test_a_study_follows_its_tags(workspace):
    study("create", "plug", "baseline")
    canary_cmd("tag", "--force", "baseline", ".")
    assert study("describe").stdout.count("h=") == 4
    canary_cmd("tag", "-d", "baseline")
    assert "  baseline  REMOVED" in study("describe").stdout


def test_add_and_remove(workspace):
    study("create", "plug", "baseline", "baseline")
    study("add", "plug", "heat.h=1", "heat.h=2")
    study("add", "plug", "heat.h=1")
    study("remove", "plug", "baseline", "heat.h=1")
    study("remove", "plug", "", returns=3)
    file = workspace / ".canary/var/lib/study/plug.json"
    assert [m["name"] for m in json.loads(file.read_text())["members"]] == ["heat/heat.h=2"]


@pytest.mark.parametrize("member", ["", "base", "h=1", "base.h=*", "FAILED", "baseline and heat"])
def test_member_must_be_a_tag_job_or_study(workspace, member):
    assert "no tag, job or study named" in study("create", "plug", member, returns=3).stderr


def test_full_name_picks_one_of_two_jobs_with_a_name(workspace):
    (workspace / "other").mkdir()
    (workspace / "other/base.pyt").write_text(PYT)
    canary_cmd("add", ".")
    assert "names 2 jobs: give an ID (" in study("create", "plug", "base.h=1", returns=3).stderr
    study("create", "plug", "other/base.h=1")
    assert "other/base.h=1  NOTRUN" in study("describe", "plug").stdout


def test_annotate_keeps_a_measurement_unless_told_to_replace_it(workspace):
    study("create", "plug")
    study("annotate", "plug", "-m", "v=1")
    study("annotate", "plug", "-m", "v=2")
    assert "- v = 1" in study("describe").stdout
    study("annotate", "plug", "-m", "v=3", "--replace")
    assert "- v = 3" in study("describe").stdout
    study("annotate", "plug", returns=3)


def test_a_study_cannot_hold_itself(workspace):
    study("create", "plug")
    study("create", "damage", "plug")
    study("add", "plug", "plug", returns=3)
    study("add", "plug", "damage", returns=3)


def test_a_name_is_one_study_or_tag(workspace):
    study("create", "plug")
    canary_cmd("tag", "plug", "base")
    study("create", "damage", "plug", returns=3)
    study("create", "plug", returns=3)
    study("create", "baseline", returns=3)


def test_run_runs_the_jobs_below_a_study_once(workspace):
    study("create", "plug", "baseline", "base.h=1")
    study("create", "damage", "plug", "heat.h=1")
    ran = canary_cmd("run", "--dry-run", "damage").stdout
    assert [ran.count(n) for n in ("base.h=1", "base.h=2", "heat.h=1", "heat.h=2")] == [1, 1, 1, 0]
    canary_cmd("run", "damage")
    assert "damage  PASS" in study("describe").stdout


def test_status_is_that_of_the_worst_job(workspace):
    (workspace / "bad.pyt").write_text("if __name__ == '__main__':\n    raise SystemExit(1)\n")
    canary_cmd("add", "bad.pyt")
    study("create", "plug", "baseline", "bad")
    canary_cmd("run", "plug", returns=8)
    assert "plug  FAIL" in study("describe").stdout


def test_a_study_with_a_member_gone_is_incomplete(workspace):
    study("create", "plug", "baseline")
    study("create", "damage", "plug")
    study("delete", "plug")
    assert study("describe").stdout.splitlines() == ["damage  INCOMPLETE  ", "  plug  REMOVED"]
    assert "no study named 'plug'" in canary_cmd("run", "damage", returns=3).stderr
