# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""/canary/epic and the routes below it, through a server."""

import itertools
import json
import subprocess
import sys

import pytest

from _canary.service.fs.testing import cancel
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import run
from _canary.service.fs.testing import status
from _canary.service.fs.testing import wait_for
from _canary.service.fs.testing import wait_result

IDS = itertools.count()


@pytest.fixture
def do(root, serving):
    """Send a request, check its *status*, and return its data, or its error if not 200."""

    def do(route, /, status=200, **body):
        id = f"r{next(IDS)}"
        drop(root, id, {"path": route, "request": body})
        result = wait_result(root, id)
        assert result["status_code"] == status, result["error"]
        return result["data"] if status == 200 else result["error"]

    return do


def test_an_epic_from_create_to_delete(root, do):
    do("/canary/add", pathspec=["ok", "failing"])
    do("/canary/tag", tag="both", pathspec=["ok", "failing"])
    id = do("/canary/epic/create", title="Why does it diverge?", message="why")["epic"]
    assert do("/canary/epic/add", epic=id[:6], items=["both"]) == {"epic": id, "exit_code": 0}
    ids = [job["id"] for job in do("/canary/epic/jobs", epic=id)]
    assert do("/canary/run", pathspec=ids)["exit_code"] == 8
    (listed,) = do("/canary/epic")
    assert (listed["id"], listed["ran"], listed["jobs"]) == (id, 2, 2)
    assert listed["outcomes"] == {"FAILED": 1, "SUCCESS": 1}

    do("/canary/epic/edit", epic=id, title="Solver")
    note = {"kind": "verdict", "record": {"text": "the time step"}}
    do("/canary/epic/annotate", epic=id, records=[note], author="me")
    shown = do("/canary/epic/show", epic=id)
    assert (shown["title"], shown["description"]) == ("Solver", "why")
    added, edited, verdict = shown["comments"]
    assert (added["kind"], added["record"]) == ("added", {"text": "both"})
    assert edited["record"] == {"title": "Why does it diverge?"}
    assert (verdict["author"], verdict["record"]) == ("me", note["record"])
    cli = [sys.executable, "-m", "canary", "epic", "show", id, "--json"]
    out = subprocess.run(cli, cwd=root.parent, capture_output=True, text=True).stdout
    assert json.loads(out) == shown

    do("/canary/epic/rm", epic=id, items=["both"])
    assert do("/canary/epic/jobs", epic=id) == []
    do("/canary/epic/delete", epic=id)
    assert do("/canary/epic") == []


def test_an_epic_is_read_while_work_runs(root, do):
    do("/canary/add", pathspec=["slow"])
    id = do("/canary/epic/create", title="study")["epic"]
    do("/canary/epic/add", epic=id, items=["slow"])
    drop(root, "busy", run(["slow"]))
    wait_for(lambda: status(root, "busy").get("state") == "running")
    assert do("/canary/epic/show", epic=id)["ran"] == 0
    cancel(root, "busy")
    wait_result(root, "busy")


def test_a_request_canary_epic_refuses(do):
    id = do("/canary/epic/create", title="study")["epic"]
    assert "no such epic" in do("/canary/epic/show", status=404, epic="e-0000000")
    assert "no such epic" in do("/canary/epic/delete", status=404, epic="study")
    assert "title" in do("/canary/epic/create", status=400, title=" ")
    assert "nothing to change" in do("/canary/epic/edit", status=400, epic=id)
    assert "nope" in do("/canary/epic/add", status=400, epic=id, items=["nope"])
    assert "cannot hold" in do("/canary/epic/add", status=400, epic=id, items=[id])
    do("/canary/epic/annotate", status=400, epic=id, records=[])
