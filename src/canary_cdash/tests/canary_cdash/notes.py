# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import subprocess
import sys
import xml.dom.minidom as xml

from _canary.util.filesystem import working_dir


def canary(*args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "CANARY_DISABLE_KB": "1"}
    env.pop("CANARYCFG64", None)
    for name in ("CANARY_JOB_ID", "CANARY_JOURNAL", "CANARY_LOCKFILE"):
        env.pop(name, None)
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, env=env, capture_output=True, text=True)


def text_of(node: xml.Element, tag: str) -> str:
    """The text in the first *tag* element under *node*, CDATA too."""
    return "".join(n.nodeValue or "" for n in node.getElementsByTagName(tag)[0].childNodes)


def test_a_jobs_notes_are_a_measurement_of_its_test(tmp_path):
    with working_dir(str(tmp_path)):
        (tmp_path / "one.pyt").write_text("")
        (tmp_path / "two.pyt").write_text("")
        assert canary("run", ".").returncode == 0
        cp = canary("annotate", "one", "accepted <for> review", "--author", "ann")
        assert cp.returncode == 0, cp.stderr
        cp = canary("cdash", "create")
        assert cp.returncode == 0, cp.stderr
        doc = xml.parse(str(tmp_path / "TestResults/CDASH/Test-0.xml"))
    notes = {}
    for test in doc.getElementsByTagName("Test"):
        if not test.getElementsByTagName("Results"):
            continue
        name = text_of(test, "Name")
        for m in test.getElementsByTagName("NamedMeasurement"):
            if m.getAttribute("name") == "Notes":
                notes[name] = text_of(m, "Value")
    assert list(notes) == ["one"]
    assert "  ann  (session " in notes["one"] and notes["one"].endswith("accepted <for> review")
