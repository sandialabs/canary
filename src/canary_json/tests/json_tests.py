# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json

import pytest

import canary
from canary_json.writer import JsonReporter
from canary_json.writer import JsonReportRequest

PASSING = """\
import canary

def test():
    pass

if __name__ == "__main__":
    test()
"""


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("canary-json")
    for name in ("one", "two"):
        (root / f"{name}.pyt").write_text(PASSING)
    with canary.filesystem.working_dir(root):
        cp = canary.CanaryCommand("run", in_process=True)("--json", "-k", "one", ".")
    assert cp.returncode == 0, cp.stderr
    return root


def job_names(path):
    return sorted(job["spec"]["family"] for job in json.loads(path.read_text()).values())


def test_run_writes_a_report_of_the_session_into_the_invocation_dir(workspace):
    assert job_names(workspace / "canary.json") == ["one"]


def test_command_reports_the_latest_result_of_every_job(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("run", in_process=True)("-k", "two", ".")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("json", in_process=True)("-o", "all.json")
    assert cp.returncode == 0, cp.stderr
    assert job_names(workspace / "all.json") == ["one", "two"]


def test_writer_keys_jobs_by_id(workspace, tmp_path):
    jobs = canary.Workspace.load(workspace).load_jobs()
    output = tmp_path / "nested" / "canary.json"
    JsonReporter().write(JsonReportRequest(jobs=jobs, output=output))
    assert sorted(json.loads(output.read_text())) == sorted(job.id for job in jobs)


def test_the_timekeeper_has_public_names(workspace):
    (record,) = json.loads((workspace / "canary.json").read_text()).values()
    assert set(record["timekeeper"]) == {"submitted", "staged", "started", "stopped", "finished"}


def test_a_job_has_its_notes(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("annotate", in_process=True)("one", "accepted")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("json", in_process=True)("-o", "notes.json")
        assert cp.returncode == 0, cp.stderr
    notes = {
        job["spec"]["family"]: [note["text"] for note in job["notes"]]
        for job in json.loads((workspace / "notes.json").read_text()).values()
    }
    assert notes["one"] == ["accepted"]
