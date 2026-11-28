# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Request ids per caller, reading a request back, and who can read its files."""

import json
import os
import stat
import subprocess

import pytest

from _canary import config
from _canary.api import requests
from _canary.api.auth import ALL_SCOPES
from _canary.api.auth import Principal
from _canary.api.dispatch import REQUEST_ID
from _canary.api.dispatch import Unclaimed
from _canary.api.dispatch import accept
from _canary.service.fs import inbox
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import request_dir
from _canary.service.fs.testing import run
from _canary.service.fs.testing import server_dir
from _canary.service.fs.testing import wait_result

BOB = Principal("bob", frozenset({"read", "work"}), uid=1002)
CAROL = Principal("carol", frozenset({"read", "work"}), uid=1003)
ADMIN = Principal("admin", ALL_SCOPES, uid=1004)
HELP = {"path": "/canary/help"}


def _accept(root, request_id, envelope, principal):
    return accept(request_id, envelope, principal=principal, workspace_root=root)


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def shared(monkeypatch):
    original = config.get
    monkeypatch.setattr(
        config,
        "get",
        lambda key, default=None: (
            {"bob": ["work"]} if key == "server:principals" else original(key, default)
        ),
    )


# ---------------------------------------------------------------- namespaces


def test_a_namespace_is_the_uid_or_the_name_made_safe():
    assert BOB.namespace == "u1002"
    assert Principal("bob.smith@lab", method="token").namespace == "pbob-smith-lab"


@pytest.mark.parametrize("rid", ["u1002~nightly-1", "nightly-1", "pbob-x~a.b"])
def test_namespaced_ids_are_valid(rid):
    assert REQUEST_ID.match(rid)


@pytest.mark.parametrize("rid", ["U1~x", "u1~~x", "u1~x~y", "~x", "u1~"])
def test_malformed_namespaces_are_not(rid):
    assert not REQUEST_ID.match(rid)


def test_a_caller_names_requests_in_their_namespace(root):
    assert _accept(root, "u1002~mine", HELP, BOB).status_code == 200


@pytest.mark.parametrize("rid", ["nightly-1", "u1003~nightly-1"])
def test_an_id_outside_the_callers_namespace_is_refused_unclaimed(root, rid):
    with pytest.raises(Unclaimed, match=r"start with u1002~") as refused:
        _accept(root, rid, HELP, BOB)
    assert refused.value.status_code == 403
    assert not requests.request_dir(root, rid).exists()


def test_an_admin_may_use_any_id(root):
    assert _accept(root, "nightly-1", HELP, ADMIN).status_code == 200
    assert _accept(root, "u1002~for-bob", HELP, ADMIN).status_code == 200


def test_the_inbox_reports_a_foreign_id_in_rejected(root, monkeypatch):
    from _canary.api import auth

    me = os.getuid()
    monkeypatch.setattr(auth, "server_uid", lambda: me + 1)
    original = config.get
    monkeypatch.setattr(
        config,
        "get",
        lambda key, default=None: (
            {str(me): ["work"]} if key == "server:principals" else original(key, default)
        ),
    )
    inbox.make_dirs(root)
    drop(root, "not-mine", HELP)
    inbox.accept_inbox(root)
    reason = (server_dir(root) / "rejected" / "not-mine.json.reason").read_text()
    assert reason.startswith("403 ") and f"u{me}~" in reason


# ---------------------------------------------------------------- GET /requests/{id}


def test_the_owner_reads_their_result_or_status(root):
    done = _accept(root, "u1002~done", HELP, BOB)
    got = _accept(root, "u1002~g1", {"method": "GET", "path": "/requests/u1002~done"}, BOB)
    assert got.status_code == 200 and got.data == json.loads(done.model_dump_json())
    assert _accept(root, "u1002~queued", run(["ok"]), BOB) is None
    got = _accept(root, "u1002~g2", {"path": "/requests/u1002~queued"}, BOB)
    assert got.data["state"] == "queued" and "result" not in got.data


def test_someone_elses_request_is_403_and_an_admins_read_is_allowed(root):
    _accept(root, "u1002~done", HELP, BOB)
    refused = _accept(root, "u1003~g", {"path": "/requests/u1002~done"}, CAROL)
    assert refused.status_code == 403 and "not theirs" in refused.error
    assert _accept(root, "g", {"path": "/requests/u1002~done"}, ADMIN).status_code == 200


def test_an_unknown_request_is_404(root):
    assert _accept(root, "u1002~g", {"path": "/requests/u1002~nope"}, BOB).status_code == 404


def test_work_includes_read():
    assert Principal("w", frozenset({"work"})).may("read")
    assert not Principal("r", frozenset({"read"})).may("work")


# ---------------------------------------------------------------- modes


def test_a_requests_files_are_the_servers_alone(root, serving):
    drop(root, "r", run(["ok"]))
    wait_result(root, "r")
    d = request_dir(root, "r")
    assert _mode(d) == 0o700
    for name in ("status.json", "result.json", "request.json", "stdout", "stderr"):
        assert _mode(d / name) == 0o600, name


def test_shared_mode_lets_the_group_read_results_but_not_requests(root, shared):
    from _canary.service.fs.testing import Serving

    serving = Serving(root).start()
    try:
        drop(root, "r", run(["ok"]))
        wait_result(root, "r")
    finally:
        serving.stop()
    d = request_dir(root, "r")
    assert _mode(d) == 0o2750
    for name in ("status.json", "result.json", "stdout", "stderr"):
        assert _mode(d / name) == 0o640, name
    assert _mode(d / "request.json") == 0o600  # it holds the caller's env


# ---------------------------------------------------------------- carl


def test_carl_names_a_non_owners_requests_in_their_namespace(root, serving, tmp_path):
    """A fake `id` makes carl a caller other than the server's user (uid 4242)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "id").write_text("#!/bin/sh\necho 4242\n")
    (bin_dir / "id").chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
    carl = str(root / "share" / "carl")
    url = f"file://{root.parent}"
    post = subprocess.run(
        [carl, "POST", f"{url}/canary/help", "-H", "Idempotency-Key: mine", "-s"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert post.returncode == 0, post.stderr
    assert json.loads(post.stdout)["id"] == "u4242~mine"
    get = subprocess.run(
        [carl, "GET", f"{url}/requests/mine", "-s"], capture_output=True, text=True, env=env
    )
    assert get.returncode == 0 and json.loads(get.stdout)["id"] == "u4242~mine"
