# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json

import pytest

import canary
from canary_html.writer import HTMLReporter
from canary_html.writer import HTMLReportRequest

PASSING = """\
import canary

def test():
    pass

if __name__ == "__main__":
    test()
"""


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("canary-html")
    for name in ("one", "two"):
        (root / f"{name}.pyt").write_text(PASSING)
    with canary.filesystem.working_dir(root):
        cp = canary.CanaryCommand("run", in_process=True)("--html", "-k", "one", ".")
    assert cp.returncode == 0, cp.stderr
    return root


def manifest(report_dir):
    return json.loads((report_dir / "manifest.json").read_text())


def job_names(report_dir):
    return sorted(record["name"] for record in manifest(report_dir).values())


def test_run_writes_a_report_of_the_session_into_the_invocation_dir(workspace):
    assert (workspace / "HTML" / "index.html").exists()
    assert job_names(workspace / "HTML") == ["one"]


def test_command_reports_the_latest_result_of_every_job(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("run", in_process=True)("-k", "two", ".")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("html", in_process=True)("-o", "ALL")
    assert cp.returncode == 0, cp.stderr
    assert (workspace / "ALL" / "Total.html").exists()
    assert job_names(workspace / "ALL") == ["one", "two"]


def test_writer_updates_in_place(workspace, tmp_path):
    jobs = canary.Workspace.load(workspace).load_jobs()
    output_dir = tmp_path / "UPDATE"

    reporter = HTMLReporter()
    reporter.write(HTMLReportRequest(jobs=jobs, output_dir=output_dir))
    before = manifest(output_dir)
    assert len(before) == len(jobs)

    updated = jobs[0]
    updated.status = canary.Status.FAILED(reason="synthetic failure for report update test")
    reporter.write(HTMLReportRequest(jobs=[updated], output_dir=output_dir))

    after = manifest(output_dir)
    assert len(after) == len(before)
    assert after[updated.id]["status"] == "FAILED"
    assert after[updated.id]["group"] == "Fail"
    for job in jobs[1:]:
        assert after[job.id]["status"] == before[job.id]["status"]


def test_a_jobs_page_shows_its_notes(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("annotate", in_process=True)("one", "accepted <for> review")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("html", in_process=True)("-o", "NOTES")
    assert cp.returncode == 0, cp.stderr
    (job_id,) = [i for i, r in manifest(workspace / "NOTES").items() if r["name"] == "one"]
    page = (workspace / "NOTES" / "jobs" / f"{job_id}.html").read_text()
    assert "<summary>Notes (1)</summary>" in page
    assert "accepted &lt;for&gt; review" in page and "(session " in page


def test_a_jobs_page_shows_the_notes_that_mention_it(workspace):
    with canary.filesystem.working_dir(workspace):
        assert canary.CanaryCommand("run", in_process=True)("-k", "two", ".").returncode == 0
        ids = {job.name: job.id for job in canary.Workspace.load(workspace).load_jobs()}
        cp = canary.CanaryCommand("annotate", in_process=True)("two", f"after {ids['one'][:7]}")
        assert cp.returncode == 0, cp.stderr
        assert canary.CanaryCommand("html", in_process=True)("-o", "MENTIONS").returncode == 0
    page = (workspace / "MENTIONS" / "jobs" / f"{ids['one']}.html").read_text()
    assert "<summary>Mentioned in (1)</summary>" in page
    assert f'<a href="{ids["two"]}.html">job {ids["two"][:7]}</a>' in page
    assert (
        "Mentioned in" not in (workspace / "MENTIONS" / "jobs" / f"{ids['two']}.html").read_text()
    )
