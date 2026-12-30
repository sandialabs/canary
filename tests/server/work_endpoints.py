# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""/canary/add, /canary/tag, /canary/annotate, /canary/measurement and /canary/rebaseline: _canary.app in the worker child."""

import subprocess
import sys
from pathlib import Path

import pytest

from _canary.app.lifecycle import BootstrapOptions
from _canary.service.fs.server import serve
from _canary.service.fs.testing import cancel
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import run
from _canary.service.fs.testing import start_server_process
from _canary.service.fs.testing import status
from _canary.service.fs.testing import wait_for
from _canary.service.fs.testing import wait_for_server
from _canary.service.fs.testing import wait_result


def _do(root, request_id, route, /, cwd=".", **body):
    drop(root, request_id, {"path": route, "request": body, "cwd": cwd})
    return wait_result(root, request_id)


def _names(root, request_id):
    """The directories whose tests are in the workspace (the added jobs have not run)."""
    roots = _do(root, request_id, "/canary/info")["data"]["test_roots"]
    return sorted(Path(r).name for r in roots)


def test_add_finds_tests_relative_to_the_requests_cwd(root, serving):
    result = _do(root, "c1", "/canary/add", pathspec=["ok", "failing"])
    assert (result["state"], result["data"]) == ("done", {"added": 2, "exit_code": 0})
    assert _names(root, "s1") == ["failing", "ok"]
    in_ok = _do(root, "c2", "/canary/add", cwd="ok", pathspec=["."])
    assert in_ok["data"]["added"] == 1


def test_the_removed_routes_are_unknown(root, serving):
    for n, path in enumerate(
        (
            "/canary/collect",
            "/canary/select",
            "/canary/selection/delete",
            "/canary/selection/rename",
        )
    ):
        result = _do(root, f"c{n}", path, pathspec=["ok"])
        assert (result["state"], result["status_code"]) == ("rejected", 404), path
        assert "no endpoint" in result["error"]


def test_add_of_a_missing_path_is_rejected_by_the_worker(root, serving):
    result = _do(root, "c", "/canary/add", pathspec=["nowhere"])
    assert (result["state"], result["status_code"]) == ("rejected", 400)
    assert "nowhere" in result["error"] and result["data"] == {"exit_code": 5}


def test_tag_creates_lists_and_deletes_a_tag(root, serving):
    _do(root, "c", "/canary/add", pathspec=["ok", "failing", "slow"])
    assert _do(root, "l0", "/canary/tag")["data"]["tags"] == []  # no tag: list the tags
    made = _do(root, "s1", "/canary/tag", tag="mine", pathspec=["ok"])
    assert (made["state"], made["data"]) == ("done", {"tag": "mine", "selected": 1, "exit_code": 0})
    again = _do(root, "s2", "/canary/tag", tag="mine")
    assert (again["state"], again["status_code"]) == ("rejected", 409)
    forced = _do(root, "s2f", "/canary/tag", tag="mine", pathspec=["failing"], force=True)
    assert forced["data"]["selected"] == 1
    _do(root, "s2g", "/canary/tag", tag="mine", pathspec=["ok"], force=True)

    drop(root, "r", run(["mine"]))
    ran = wait_result(root, "r")
    assert ran["state"] == "done" and ran["data"]["exit_code"] == 0  # only ok/ ran

    _do(root, "m", "/canary/tag", tag="mine", message="worked")
    (listed,) = _do(root, "l1", "/canary/tag")["data"]["tags"]
    assert (listed["tag"], listed["tests"]) == ("mine", 1) and listed["created_on"]
    assert listed["metadata"]["message"]["text"] == "worked"
    info = _do(root, "i", "/canary/info", tag="mine")["data"]
    assert (info["tag"], info["spec_count"]) == ("mine", 1)
    assert _do(root, "i2", "/canary/info")["data"]["tags"] == ["mine"]

    assert _do(root, "s4", "/canary/tag", tag="nope", delete=True)["status_code"] == 404
    deleted = _do(root, "s5", "/canary/tag", tag="mine", delete=True)
    assert (deleted["state"], deleted["data"]) == ("done", {"deleted": "mine", "exit_code": 0})
    assert _do(root, "l2", "/canary/tag")["data"]["tags"] == []


def test_tag_filters_choose_the_tests(root, serving):
    _do(root, "c", "/canary/add", pathspec=["ok", "failing", "slow"])
    made = _do(root, "s1", "/canary/tag", tag="named", regex="sys.exit\\(1\\)")
    assert (made["state"], made["data"]["selected"]) == ("done", 1)
    both = _do(root, "s2", "/canary/tag", tag="derived", pathspec=["named"], keywords=[":all:"])
    assert both["data"]["selected"] == 1
    assert _do(root, "s3", "/canary/tag", tag="x", pathspec=["nope"])["status_code"] == 400


def test_tag_refuses_what_the_command_does(root, serving):
    _do(root, "c", "/canary/add", pathspec=["ok"])
    for n, body in enumerate(
        ({"delete": True}, {"tag": "t", "delete": True, "message": "a"}, {"tag": "t", "move": "a"})
    ):
        result = _do(root, f"b{n}", "/canary/tag", **body)
        assert (result["state"], result["status_code"]) == ("rejected", 400), body
    bad_name = _do(root, "n", "/canary/tag", tag="no good")
    assert bad_name["status_code"] == 400


def test_tag_from_a_root_outside_the_workspace_is_refused(root, serving, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    result = _do(root, "s", "/canary/tag", tag="t", pathspec=[str(outside)])
    assert (result["state"], result["status_code"]) == ("rejected", 403)


def test_rebaseline_reports_how_many_jobs_it_rebaselined(root, serving):
    drop(root, "r", run(["ok"]))
    assert wait_result(root, "r")["data"]["exit_code"] == 0
    result = _do(root, "b", "/canary/rebaseline", targets=["ok"])
    assert (result["state"], result["data"]) == ("done", {"rebaselined": 1, "exit_code": 0})


#: A session plugin: its collect hook leaves a mark next to itself.
MARKER_PLUGIN = """\
from pathlib import Path

import canary


@canary.hookimpl
def canary_collect_start(collector):
    (Path(__file__).parent / "collect-saw-the-plugin").touch()
"""


def test_the_worker_starts_up_as_the_server_did(root, tmp_path_factory, monkeypatch):
    """A `-p` plugin given to `canary server start` is active in the worker."""
    plugins = tmp_path_factory.mktemp("plugins")
    (plugins / "marker_plugin.py").write_text(MARKER_PLUGIN)
    monkeypatch.setenv("PYTHONPATH", str(plugins))
    srv = start_server_process(root.parent, options=["-p", "marker_plugin"])
    try:
        result = _do(root, "c", "/canary/add", pathspec=["ok"])
        assert result["state"] == "done", result
    finally:
        stop = [sys.executable, "-m", "canary", "server", "stop"]
        assert subprocess.run(stop, cwd=root.parent).returncode == 0
        srv.wait(30)
    assert (plugins / "collect-saw-the-plugin").exists()
    assert not (root / "var" / "server" / "config.json").exists()  # removed at stop


#: Run the server from Python, with no command line: argv[1] is the directory to serve.
SERVE = """\
import sys

from _canary.app.lifecycle import BootstrapOptions
from _canary.service.fs.server import serve

serve(BootstrapOptions(cwd=sys.argv[1], plugins=["marker_plugin"]), accept_single_user=True)
"""


def test_serve_starts_the_server_from_python_as_the_command_line_does(
    root, tmp_path_factory, monkeypatch
):
    """serve() sets canary up from BootstrapOptions; its plugin is active in the worker."""
    plugins = tmp_path_factory.mktemp("plugins")
    (plugins / "marker_plugin.py").write_text(MARKER_PLUGIN)
    monkeypatch.setenv("PYTHONPATH", str(plugins))
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    proc = subprocess.Popen(
        [sys.executable, "-c", SERVE, str(root.parent)],
        cwd=elsewhere,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_server(root, proc)
        result = _do(root, "c", "/canary/add", pathspec=["ok"])
        assert result["state"] == "done", result
    finally:
        stop = [sys.executable, "-m", "canary", "server", "stop"]
        assert subprocess.run(stop, cwd=root.parent).returncode == 0
        assert proc.wait(30) == 0
    assert (plugins / "collect-saw-the-plugin").exists()
    assert not (elsewhere / ".canary").exists()


def test_serve_requires_the_single_user_acknowledgement(tmp_path):
    with pytest.raises(ValueError, match="accept_single_user=True"):
        serve(BootstrapOptions(cwd=str(tmp_path)))
    assert not (tmp_path / ".canary").exists()


def test_run_reports_canarys_exit_codes(root, serving):
    """/canary/run goes through _canary.app (no command line), with canary's exit codes."""
    drop(root, "r1", run(["ok"]))
    assert wait_result(root, "r1")["data"] == {"exit_code": 0}
    drop(root, "r2", run(["./ok"]))  # passed already: nothing to run
    second = wait_result(root, "r2")
    assert (second["state"], second["data"]) == ("done", {"exit_code": 0})
    drop(root, "r4", run(["./ok"], keywords=["nosuch"]))
    assert wait_result(root, "r4")["data"] == {"exit_code": 7}
    drop(root, "r3", run(["failing"]))
    assert wait_result(root, "r3")["data"]["exit_code"] not in (0, 7)


def test_a_dry_run_returns_what_the_run_would_run(root, serving):
    drop(root, "d1", run(["failing"], dry_run=True))
    data = wait_result(root, "d1")["data"]
    assert data["exit_code"] == 0 and data["excluded"] == {}, data
    assert [job["last"] for job in data["jobs"]] == [None], data
    drop(root, "d2", run(["failing"]))  # the dry run stored nothing: it runs
    assert wait_result(root, "d2")["data"]["exit_code"] not in (0, 7)


CRASH_PLUGIN = """\
import canary


@canary.hookimpl
def canary_runtests_start(runner):
    raise RuntimeError("injected crash")
"""


def test_a_session_canary_crashed_in_says_why(root, tmp_path_factory, monkeypatch):
    """Not just cancelled jobs: the result's data, and the session, carry the exception."""
    plugins = tmp_path_factory.mktemp("plugins")
    (plugins / "crash_plugin.py").write_text(CRASH_PLUGIN)
    monkeypatch.setenv("PYTHONPATH", str(plugins))
    srv = start_server_process(root.parent, options=["-p", "crash_plugin"])
    try:
        drop(root, "r", run(["ok"]))
        result = wait_result(root, "r")
        session = _do(root, "q", "/canary/query", session="latest")
    finally:
        stop = [sys.executable, "-m", "canary", "server", "stop"]
        assert subprocess.run(stop, cwd=root.parent).returncode == 0
        srv.wait(30)
    assert result["state"] == "done", result
    assert result["data"]["session_error"] == "RuntimeError: injected crash"
    assert result["data"]["exit_code"] == 1
    assert session["data"]["error"] == "RuntimeError: injected crash"
    stderr = (root / "var" / "server" / "requests" / "r" / "stderr").read_text()


SESSION_HOOKS = """\
from pathlib import Path

import canary


@canary.hookimpl
def canary_runtests_start(runner):
    (Path(__file__).parent / "session-hook-ran").touch()
"""


def test_run_loads_the_canaryhooks_of_its_cwd(root, serving):
    """Session hooks too (they run in the worker, not only in the jobs' processes)."""
    (root.parent / "ok" / "canaryhooks.py").write_text(SESSION_HOOKS)
    drop(root, "r", {**run(["."]), "cwd": "ok"})
    assert wait_result(root, "r")["data"]["exit_code"] == 0
    assert (root.parent / "ok" / "session-hook-ran").exists()
    stderr = (root / "var" / "server" / "requests" / "r" / "stderr").read_text()


def test_a_finish_hook_that_raises_shows_in_the_jobs_status(root, serving):
    """The job still passes (its test did), but not cleanly, and the reason says why."""
    hooks = "import canary\n\n\n@canary.hookimpl\ndef canary_runtest_finish(case):\n"
    hooks += "    raise RuntimeError('boom in my hook')\n"
    (root.parent / "ok" / "canaryhooks.py").write_text(hooks)
    drop(root, "r", {**run(["."]), "cwd": "ok"})
    assert wait_result(root, "r")["data"] == {"exit_code": 0, "pass_with_errors": 1}
    status = _do(root, "q", "/canary/query", job=["ok"], path="status")["data"]
    assert (status["category"], status["outcome"]) == ("PASS", "PASS_WITH_ERRORS")
    assert "RuntimeError: boom in my hook" in status["reason"]
    (listed,) = _do(root, "f", "/canary/status", outcome=["PASS_WITH_ERRORS"])["data"]
    assert listed["name"] == "ok"  # it needs attention, though it passed


def test_a_canaryhooks_that_does_not_import_fails_the_run(root, serving):
    (root.parent / "ok" / "canaryhooks.py").write_text("import no_such_module\n")
    drop(root, "r", {**run(["."]), "cwd": "ok"})
    result = wait_result(root, "r")
    assert (result["state"], result["status_code"]) == ("failed", 500), result
    assert "canaryhooks" in result["error"] and "no_such_module" in result["error"]


def test_run_values_an_option_refuses_are_rejected(root, serving):
    drop(root, "bad", run(["ok"], timeout="session=not-a-time"))
    result = wait_result(root, "bad")
    assert (result["state"], result["status_code"]) == ("rejected", 400), result
    assert "timeout" in result["error"]


def test_plain_commands_never_load_the_api_models():
    """Endpoints register lazily: pydantic costs ~100 ms on canary's start-up."""
    probe = (
        "import sys\n"
        "from _canary import config\n"
        "config.pluginmanager.hook.canary_addcommand\n"
        "print('pydantic' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert out.stdout.strip() == "False", out.stderr


def test_hpc_run_goes_through_canary_hpcs_application_layer(root, serving):
    """/canary/hpc/run calls canary_hpc.app.run, as `canary hpc run` does (local backend)."""
    drop(
        root,
        "h1",
        {"path": "/canary/hpc/run", "request": {"pathspec": ["ok"], "hpc_backend": "local"}},
    )
    result = wait_result(root, "h1")
    assert (result["state"], result["data"]) == ("done", {"exit_code": 0}), result
    drop(
        root,
        "h2",
        {"path": "/canary/hpc/run", "request": {"pathspec": ["failing"], "hpc_backend": "local"}},
    )
    assert wait_result(root, "h2")["data"]["exit_code"] not in (0, 7)


def test_measurements_on_a_finished_run(root, serving):
    drop(root, "r", run(["ok"]))
    assert wait_result(root, "r")["data"]["exit_code"] == 0
    (job,) = _do(root, "q", "/canary/status", outcome="all")["data"]
    route, name = "/canary/measurement", f"job:{job['id'][:9]}"

    result = _do(root, "m1", route, object=name, measurements={"verdict": "accepted"})
    assert result["state"] == "done", result
    assert result["data"]["added"] == {"verdict": "accepted"}
    stored = _do(root, "q1", "/canary/query", job=[job["id"]])["data"]
    assert stored["measurements"]["verdict"] == "accepted"
    listed = _do(root, "l1", "/canary/measurement/list", object=name)["data"]
    assert listed["verdict"] == "accepted"

    again = _do(root, "m2", route, object=name, measurements={"verdict": "no"})
    assert again["data"]["added"] == {}  # the recorded value is kept, with a warning
    again = _do(root, "m3", route, object=name, measurements={"verdict": "no"}, replace=True)
    assert again["data"]["added"] == {"verdict": "no"}
    notes = _do(root, "n", "/canary/annotate/list", object=name)["data"]
    assert notes[-1]["text"] == 'added measurements: verdict = "no" (was "accepted")'
    by_id = _do(root, "m4", route, object=job["id"], measurements={"x": 1})
    assert by_id["data"]["added"] == {"x": 1}  # a job is named as canary run names one
    for i, (code, object, measurements) in enumerate(
        [
            (404, "job:nope", {"x": 1}),
            (404, "nope", {"x": 1}),
            (400, "e-5ec2e08", {"x": 1}),
            (400, name, {}),
        ]
    ):
        refused = _do(root, f"x{i}", route, object=object, measurements=measurements)
        assert (refused["state"], refused["status_code"]) == ("rejected", code), refused


def test_notes_are_listed_while_work_runs(root, serving):
    assert _do(root, "a", "/canary/add", pathspec=["slow"])["state"] == "done"
    id = _do(root, "c", "/canary/epic/create", title="study")["data"]["epic"]
    added = _do(root, "n1", "/canary/annotate", object=id, text="see job:1", author="Claude")
    note = added["data"]["note"]
    assert (note["on"], note["on_id"], note["author"]) == ("epic", id, "Claude")
    assert added["data"]["reference"] == f"{id}#{note['id'][:7]}"
    drop(root, "busy", run(["slow"]))
    wait_for(lambda: status(root, "busy").get("state") == "running")
    assert _do(root, "l", "/canary/annotate/list", object=id[:6])["data"] == [note]
    cancel(root, "busy")
    wait_result(root, "busy")
    for i, (code, body) in enumerate(
        [
            (404, {"object": "e-0000000", "text": "x"}),
            (404, {"object": "study", "text": "x"}),
            (400, {"object": id, "text": " "}),
            (400, {"object": id, "text": "x", "author": "canary"}),
            (400, {"object": id}),
        ]
    ):
        assert _do(root, f"x{i}", "/canary/annotate", **body)["status_code"] == code, body
