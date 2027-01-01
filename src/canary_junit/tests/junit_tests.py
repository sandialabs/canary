# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import xml.dom.minidom as xdom

import pytest

import canary
from canary_junit.writer import JunitReporter
from canary_junit.writer import JunitReportRequest

PASSING = """\
import canary

def test():
    pass

if __name__ == "__main__":
    test()
"""


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("canary-junit")
    for name in ("one", "two"):
        (root / f"{name}.pyt").write_text(PASSING)
    with canary.filesystem.working_dir(root):
        cp = canary.CanaryCommand("run", in_process=True)("--junit", "-k", "one", ".")
    assert cp.returncode == 0, cp.stderr
    return root


def case_names(path):
    return [
        el.getAttribute("name") for el in xdom.parse(str(path)).getElementsByTagName("testcase")
    ]


def test_run_writes_a_report_of_the_session_into_the_invocation_dir(workspace):
    assert case_names(workspace / "junit.xml") == ["one"]


def test_command_reports_the_latest_result_of_every_job(workspace):
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("run", in_process=True)("-k", "two", ".")
        assert cp.returncode == 0, cp.stderr
        cp = canary.CanaryCommand("junit", in_process=True)("-o", "all.xml")
    assert cp.returncode == 0, cp.stderr
    assert sorted(case_names(workspace / "all.xml")) == ["one", "two"]


def test_writer_creates_parent_directories(workspace, tmp_path):
    jobs = canary.Workspace.load(workspace).load_jobs()
    output = tmp_path / "nested" / "junit.xml"
    JunitReporter().write(JunitReportRequest(jobs=jobs, output=output))
    assert output.exists()


def test_a_report_to_a_symlink_updates_the_file_it_names(workspace, tmp_path):
    link = tmp_path / "link.xml"
    link.symlink_to("report.xml")
    with canary.filesystem.working_dir(workspace):
        cp = canary.CanaryCommand("junit", in_process=True)("-o", str(link))
    assert cp.returncode == 0, cp.stderr
    assert link.is_symlink()
    assert "one" in case_names(tmp_path / "report.xml")


@pytest.mark.parametrize(
    "status", [canary.Status.CANCELLED("Why"), canary.Status.INTERRUPTED("Why")]
)
def test_a_job_that_was_cancelled_or_interrupted_is_a_failure(workspace, tmp_path, status):
    job = canary.Workspace.load(workspace).load_jobs()[0]
    job.status = status
    output = tmp_path / "junit.xml"
    JunitReporter().write(JunitReportRequest(jobs=[job], output=output))
    report = xdom.parse(str(output))
    (failure,) = report.getElementsByTagName("failure")
    assert failure.getAttribute("message") == f"{status.outcome.name}: Why"
    (testsuites,) = report.getElementsByTagName("testsuites")
    assert testsuites.getAttribute("failures") == "1"


def test_a_job_that_did_not_start_took_no_time(workspace, tmp_path):
    job = canary.Workspace.load(workspace).load_jobs()[0]
    job.timekeeper.reset()
    output = tmp_path / "junit.xml"
    JunitReporter().write(JunitReportRequest(jobs=[job], output=output))
    (testcase,) = xdom.parse(str(output)).getElementsByTagName("testcase")
    assert testcase.getAttribute("time") == "0.0"
