# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json

import pytest

import canary
from canary_markdown.writer import MarkdownReporter
from canary_markdown.writer import MarkdownReportRequest

PASSING = """\
import canary

def test():
    pass

if __name__ == "__main__":
    test()
"""


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("canary-markdown")
    for name in ("one", "two"):
        (root / f"{name}.pyt").write_text(PASSING)
    with canary.filesystem.working_dir(root):
        cp = canary.CanaryCommand("run", in_process=True)("--markdown", "-k", "one", ".")
    assert cp.returncode == 0, cp.stderr
    return root


def manifest(report_dir):
    return json.loads((report_dir / "manifest.json").read_text())


def job_names(report_dir):
    return sorted(record["name"] for record in manifest(report_dir).values())


def test_run_writes_a_report_of_the_session_into_the_invocation_dir(workspace):
    assert (workspace / "MARKDOWN" / "index.md").exists()
    assert job_names(workspace / "MARKDOWN") == ["one"]


def test_command_reports_the_latest_result_of_every_job(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("run", in_process=True)("-k", "two", ".")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("markdown", in_process=True)("-o", "ALL")
    assert cp.returncode == 0, cp.stderr
    assert (workspace / "ALL" / "Total.md").exists()
    assert job_names(workspace / "ALL") == ["one", "two"]


def test_writer_updates_in_place(workspace, tmp_path):
    jobs = canary.Workspace.load(workspace).load_jobs()
    output_dir = tmp_path / "UPDATE"

    reporter = MarkdownReporter()
    reporter.write(MarkdownReportRequest(jobs=jobs, output_dir=output_dir))
    before = manifest(output_dir)
    assert len(before) == len(jobs)

    updated = jobs[0]
    updated.status = canary.Status.FAILED(reason="synthetic failure for report update test")
    reporter.write(MarkdownReportRequest(jobs=[updated], output_dir=output_dir))

    after = manifest(output_dir)
    assert len(after) == len(before)
    assert after[updated.id]["status"] == "FAILED"
    assert after[updated.id]["group"] == "Fail"
    for job in jobs[1:]:
        assert after[job.id]["status"] == before[job.id]["status"]


def test_a_jobs_page_shows_its_notes(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("annotate", in_process=True)("one", "accepted\n```for``` review")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("markdown", in_process=True)("-o", "NOTES")
    assert cp.returncode == 0, cp.stderr
    (job_id,) = [i for i, r in manifest(workspace / "NOTES").items() if r["name"] == "one"]
    page = (workspace / "NOTES" / f"{job_id}.md").read_text()
    assert "## Notes\n\n**" in page and "(session " in page
    assert "````text\naccepted\n```for``` review\n````\n" in page


def test_a_jobs_page_shows_its_measurements(workspace):
    (job_id,) = manifest(workspace / "MARKDOWN")
    page = (workspace / "MARKDOWN" / f"{job_id}.md").read_text()
    block = page.split("## Measurements\n\n```json\n")[1].split("\n```\n")[0]
    assert "duration" in json.loads(block)


def test_a_jobs_page_shows_the_notes_that_mention_it(workspace):
    with canary.filesystem.working_dir(workspace):
        assert canary.CanaryCommand("run", in_process=True)("-k", "two", ".").returncode == 0
        ids = {job.name: job.id for job in canary.Workspace.load(workspace).load_jobs()}
        cp = canary.CanaryCommand("annotate", in_process=True)("two", f"after {ids['one'][:7]}")
        assert cp.returncode == 0, cp.stderr
        assert canary.CanaryCommand("markdown", in_process=True)("-o", "MENTIONS").returncode == 0
    page = (workspace / "MENTIONS" / f"{ids['one']}.md").read_text()
    assert "## Mentioned in\n\n**" in page
    assert f", on [job {ids['two'][:7]}]({ids['two']}.md)\n" in page
    assert "Mentioned in" not in (workspace / "MENTIONS" / f"{ids['two']}.md").read_text()
