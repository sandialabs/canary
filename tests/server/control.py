# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Cancel and stop are requests: authorized, answered at once, never sentinel files."""

import json
import os
import time

import pytest

from _canary import config
from _canary.api import auth
from _canary.api import requests
from _canary.api.auth import ALL_SCOPES
from _canary.api.auth import Principal
from _canary.api.dispatch import accept
from _canary.service.fs import inbox
from _canary.service.fs import server
from _canary.service.fs.testing import Serving
from _canary.service.fs.testing import cancel
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import read_json
from _canary.service.fs.testing import request_dir
from _canary.service.fs.testing import run
from _canary.service.fs.testing import server_dir
from _canary.service.fs.testing import status
from _canary.service.fs.testing import wait_for
from _canary.service.fs.testing import wait_result

OWNER = Principal("owner", frozenset({"read", "work"}), uid=5001)
OTHER = Principal("other", frozenset({"read", "work"}), uid=5002)
ADMIN = Principal("admin", ALL_SCOPES, uid=5003)
MINE, DONE = "u5001~mine", "u5001~done"


def _accept(root, request_id, envelope, principal, **kwargs):
    """Submit as *principal*, naming the request in their namespace as carl does."""
    if not principal.may("admin"):
        request_id = f"{principal.namespace}~{request_id}"
    return accept(request_id, envelope, principal=principal, workspace_root=root, **kwargs)


def _cancel(root, target, principal, request_id="c"):
    return _accept(root, request_id, {"path": f"/requests/{target}/cancel"}, principal)


# ---------------------------------------------------------------- cancel


def test_the_owner_may_cancel_their_request(root):
    assert _accept(root, "mine", run(["ok"]), OWNER) is None
    result = _cancel(root, MINE, OWNER)
    assert (result.status_code, result.data) == (200, {"id": MINE, "state": "cancelling"})
    assert (requests.request_dir(root, MINE) / "cancel").exists()


def test_someone_else_may_not_cancel_it_but_an_admin_may(root):
    assert _accept(root, "mine", run(["ok"]), OWNER) is None
    refused = _cancel(root, MINE, OTHER, "c1")
    assert refused.status_code == 403 and "not theirs" in refused.error
    assert not (requests.request_dir(root, MINE) / "cancel").exists()
    assert _cancel(root, MINE, ADMIN, "c2").status_code == 200


def test_cancelling_a_finished_request_changes_nothing(root):
    done = _accept(root, "done", {"path": "/canary/help"}, OWNER)
    assert done.status_code == 200
    result = _cancel(root, DONE, OWNER)
    assert result.data == {"id": DONE, "state": "done"}
    assert not (requests.request_dir(root, DONE) / "cancel").exists()


@pytest.mark.parametrize("target", ["missing", "u5001~c"])
def test_cancelling_an_unknown_request_or_itself_is_404(root, target):
    result = _cancel(root, target, OWNER)
    assert result.status_code == 404


def test_cancel_is_post_only(root):
    assert _accept(root, "mine", run(["ok"]), OWNER) is None
    envelope = {"method": "GET", "path": f"/requests/{MINE}/cancel"}
    assert _accept(root, "c", envelope, OWNER).status_code == 405


def test_cancel_answers_at_once_even_with_a_read_lane(root):
    class NoReads:
        def submit(self, *args):
            raise AssertionError("a control request was queued as a read")

    assert _accept(root, "mine", run(["ok"]), OWNER) is None
    result = _accept(root, "c", {"path": f"/requests/{MINE}/cancel"}, OWNER, reads=NoReads())
    assert result is not None and result.status_code == 200


def test_a_caller_cancels_a_running_request_through_the_inbox(root, serving):
    drop(root, "slow", run(["slow"]))
    wait_for(lambda: status(root, "slow").get("state") == "running")
    cancel_id = cancel(root, "slow")
    assert wait_result(root, cancel_id)["data"] == {"id": "slow", "state": "cancelling"}
    assert wait_result(root, "slow", timeout=30)["state"] == "cancelled"


# ---------------------------------------------------------------- stop


def test_stop_needs_admin(root):
    stopped = []
    result = _accept(
        root, "s", {"path": "/server/stop"}, OWNER, stop_server=lambda: stopped.append(1)
    )
    assert result.status_code == 403 and "admin" in result.error and not stopped


def test_stop_calls_the_servers_stop(root):
    stopped = []
    result = _accept(
        root, "s", {"path": "/server/stop"}, ADMIN, stop_server=lambda: stopped.append(1)
    )
    assert (result.status_code, result.data, stopped) == (200, {"stopping": True}, [1])


def test_stop_without_a_server_to_stop_is_503(root):
    assert _accept(root, "s", {"path": "/server/stop"}, ADMIN).status_code == 503


def test_a_stop_request_stops_a_running_server(root):
    serving = Serving(root).start()
    drop(root, "bye", {"path": "/server/stop"})
    serving.thread.join(30)
    assert not serving.thread.is_alive()
    assert read_json(request_dir(root, "bye") / "result.json")["status_code"] == 200
    assert not (server_dir(root) / "server.lock").exists()


def test_a_stop_file_does_nothing(root, serving):
    (server_dir(root) / "stop").touch()
    time.sleep(1.0)
    assert serving.thread.is_alive()


def test_a_stop_left_from_a_crash_does_not_stop_the_next_server(root):
    inbox.make_dirs(root)
    (server_dir(root) / "accepting" / "old-stop.json").write_text(
        json.dumps({"path": "/server/stop"})
    )
    serving = Serving(root).start()
    try:
        assert wait_result(root, "old-stop")["status_code"] == 503
        time.sleep(0.5)
        assert serving.thread.is_alive()
    finally:
        serving.stop()


def test_server_stop_refused_raises(root, monkeypatch):
    serving = Serving(root).start()
    me = os.getuid()
    monkeypatch.setattr(auth, "server_uid", lambda: me + 1)
    original = config.get
    monkeypatch.setattr(
        config,
        "get",
        lambda key, default=None: (
            {str(me): ["read", "work"]} if key == "server:principals" else original(key, default)
        ),
    )
    try:
        with pytest.raises(PermissionError, match="403"):
            server.stop(root, timeout=30)
        assert serving.thread.is_alive()
    finally:
        serving.stop()
