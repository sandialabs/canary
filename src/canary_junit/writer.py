# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""JUnit XML rendering of Canary jobs."""

import dataclasses
import os
import xml.dom.minidom as xdom
import xml.sax.saxutils
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import canary
from canary import xmlsafe

from . import DEFAULT_OUTPUT

logger = canary.get_logger(__name__)


@dataclasses.dataclass
class JunitReportRequest:
    jobs: list[canary.Job]
    output: Path


class JunitReporter:
    """JUnit XML renderer for Canary reports."""

    default_output = DEFAULT_OUTPUT

    def write(self, request: JunitReportRequest) -> Path:
        """Write a JUnit XML report and return the output path."""
        doc = JunitDocument()
        root = doc.create_testsuite_element(
            request.jobs, name=get_root_name(), tagname="testsuites"
        )

        groups = groupby_classname(request.jobs)
        for classname, jobs in groups.items():
            suite = doc.create_testsuite_element(jobs, name=classname)
            for job in jobs:
                el = doc.create_testcase_element(job)
                suite.appendChild(el)
            root.appendChild(suite)

        doc.appendChild(root)

        output = request.output
        canary.filesystem.mkdirp(output.parent)
        tmp = output.with_name(f".{output.name}.tmp-{os.getpid()}")

        try:
            with open(tmp, "w") as fh:
                fh.write(doc.toprettyxml(indent="  ", newl="\n"))
            os.replace(tmp, output)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        rel = os.path.relpath(output, canary.config.invocation_dir)
        logger.info(f"JUnit report written to {rel}")
        return output


def get_root_name() -> str:
    name = "Canary Session"
    if "CI_MERGE_REQUEST_IID" in os.environ:
        name = f"Merge Request {os.environ['CI_MERGE_REQUEST_IID']}"
    elif "CI_JOB_NAME" in os.environ:
        name = os.environ["CI_JOB_NAME"].replace(":", " ")
    return name


def groupby_classname(jobs: list[canary.Job]) -> dict[str, list[canary.Job]]:
    grouped: dict[str, list[canary.Job]] = {}
    for job in jobs:
        classname = get_classname(job)
        grouped.setdefault(classname, []).append(job)
    return grouped


def get_classname(job: canary.Job) -> str:
    if "classname" in job.spec.attributes:
        return job.spec.attributes["classname"]
    return job.spec.file_path.parent.name


class JunitDocument(xdom.Document):
    def create_element(self, tagname: str) -> xdom.Element:
        element = xdom.Element(tagname)
        element.ownerDocument = self
        return element

    def create_cdata_node(self, text: str) -> xdom.CDATASection:
        """Return a single CDATA node (``]]>`` is made harmless); prefer :meth:`append_cdata`."""
        nodes = xmlsafe.cdata_nodes(self, text.replace("]]>", "]] >"), max_length=max_output())
        return nodes[0]

    def append_cdata(self, parent: xdom.Element, text: str) -> None:
        """Append *text* to *parent* as XML-safe CDATA, preserving ``]]>`` exactly."""
        for node in xmlsafe.cdata_nodes(self, text, max_length=max_output()):
            parent.appendChild(node)

    def create_testsuite_element(
        self, jobs: list[canary.Job], tagname: str = "testsuite", **attrs: str
    ) -> xdom.Element:
        """Create a testsuite/testsuites element."""
        element = self.create_element(tagname)
        stats = gather_statistics(jobs)

        for name, value in attrs.items():
            xmlsafe.set_attribute(element, name, value)

        element.setAttribute("tests", str(stats.num_tests))
        element.setAttribute("errors", str(stats.num_error))
        element.setAttribute("skipped", str(stats.num_skipped))
        element.setAttribute("failures", str(stats.num_failed))
        element.setAttribute("time", str(stats.time))
        element.setAttribute("timestamp", stats.timestamp)

        return element

    def create_testcase_element(self, job: canary.Job) -> xdom.Element:
        testcase = self.create_element("testcase")
        xmlsafe.set_attribute(testcase, "name", job.display_name())
        xmlsafe.set_attribute(testcase, "classname", get_classname(job))
        testcase.setAttribute("time", str(job.timekeeper.running()))
        xmlsafe.set_attribute(testcase, "file", getattr(job, "relpath", str(job.spec.file_path)))

        if job.status.is_failure():
            failure = self.create_element("failure")
            failure.setAttribute("message", f"Test job status: {job.status.outcome.name}")
            failure.setAttribute("type", job.status.outcome.name)
            testcase.appendChild(failure)

            if job.status.reason:
                xmlsafe.set_attribute(
                    failure, "message", f"{job.status.outcome.name}: {job.status.reason}"[:1024]
                )
            output = job.read_output()
            system_out = self.create_element("system-out")
            self.append_cdata(system_out, output)
            testcase.appendChild(system_out)

            if "CI_SERVER_VERSION_MAJOR" in os.environ:
                # Older versions of GitLab only read from <failure>...</failure>.
                major = int(os.environ["CI_SERVER_VERSION_MAJOR"])
                minor = int(os.environ["CI_SERVER_VERSION_MINOR"])
                if (major, minor) < (16, 5):
                    self.append_cdata(failure, output)

        elif job.status.is_skipped():
            skipped = self.create_element("skipped")
            xmlsafe.set_attribute(skipped, "message", job.status.reason or job.status.outcome.name)
            testcase.appendChild(skipped)

        return testcase


def gather_statistics(jobs: list[canary.Job]) -> SimpleNamespace:
    stats = SimpleNamespace(num_skipped=0, num_failed=0, num_error=0, num_tests=0, time=0.0)
    started_on: datetime | None = None
    finished_on: datetime | None = None

    for job in jobs:
        stats.num_tests += 1

        if job.status.is_failure():
            stats.num_failed += 1
        elif job.status.is_skipped():
            stats.num_skipped += 1
        elif not job.state.is_done():
            stats.num_error += 1

        if job.state.is_done():
            t = job.timekeeper._started
            if started_on is None:
                if t > 0:
                    started_on = datetime.fromtimestamp(t)
            elif t > 0 and datetime.fromtimestamp(t) < started_on:
                started_on = datetime.fromtimestamp(t)

            t = job.timekeeper._stopped
            if finished_on is None:
                if t > 0:
                    finished_on = datetime.fromtimestamp(t)
            elif t > 0 and datetime.fromtimestamp(t) > finished_on:
                finished_on = datetime.fromtimestamp(t)

    stats.started_on = started_on
    stats.finished_on = finished_on

    if started_on is not None and finished_on is not None:
        stats.timestamp = started_on.strftime("%Y-%m-%dT%H:%M:%S")
        stats.time = (finished_on - started_on).total_seconds()
    else:
        stats.timestamp = "NA"

    return stats


def max_output() -> int:
    """Maximum characters of captured output embedded per test (``CANARY_JUNIT_MAX_OUTPUT``)."""
    try:
        return int(os.getenv("CANARY_JUNIT_MAX_OUTPUT", xmlsafe.DEFAULT_MAX_TEXT))
    except ValueError:
        return xmlsafe.DEFAULT_MAX_TEXT


def cleanup_text(text: str, escape: bool = False) -> str:
    """Strip ANSI sequences and characters that are invalid in XML 1.0."""
    text = xmlsafe.xml_safe(text)
    if escape:
        text = xml.sax.saxutils.escape(text)
    return text
