# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Who may do what: principals, the server's policy, and what an outsider sees."""

import grp
import json
import os
import stat
import subprocess

import pytest

from _canary import config
from _canary.api import auth
from _canary.api import requests
from _canary.api.auth import ALL_SCOPES
from _canary.api.auth import Principal
from _canary.api.auth import peer_principal
from _canary.api.auth import still_may
from _canary.api.dispatch import Unclaimed
from _canary.api.dispatch import accept
from _canary.service.fs import inbox
from _canary.service.fs.testing import Serving
from _canary.service.fs.testing import drop
from _canary.service.fs.testing import read_json
from _canary.service.fs.testing import request_dir
from _canary.service.fs.testing import run
from _canary.service.fs.testing import server_dir
from _canary.service.fs.testing import wait_for
from _canary.service.fs.testing import wait_result

ME = os.getuid()
STATUS = {"path": "/canary/status"}


@pytest.fixture
def policy(monkeypatch):
    """``server:principals`` for the test (empty: the server's user alone)."""
    principals: dict = {}
    original = config.get

    def get(key, default=None):
        if key == "server:principals":
            return principals or default
        return original(key, default)

    monkeypatch.setattr(config, "get", get)
    return principals


@pytest.fixture
def outsider(monkeypatch):
    """Make the test's own uid someone else's than the server's."""
    monkeypatch.setattr(auth, "server_uid", lambda: ME + 1)


def _accept(root, request_id, envelope, principal):
    return accept(request_id, envelope, principal=principal, workspace_root=root)


# ---------------------------------------------------------------- the policy


def test_the_servers_own_user_holds_every_scope(policy):
    me = peer_principal(ME)
    assert me.scopes == ALL_SCOPES and me.uid == ME and me.method == "peer-uid"


def test_anyone_else_is_not_admitted_by_default(policy, outsider):
    assert not peer_principal(ME).admitted


@pytest.mark.parametrize("key", ["name", "uid", "group"])
def test_the_policy_admits_by_name_uid_or_group(policy, outsider, key):
    import pwd

    entry = pwd.getpwuid(ME)
    if key == "name":
        principal = entry.pw_name
    elif key == "uid":
        principal = str(ME)
    else:
        try:
            principal = "@" + grp.getgrgid(entry.pw_gid).gr_name
        except KeyError:  # a primary group with no entry, e.g. a directory-service account
            pytest.skip(f"group {entry.pw_gid} has no name")
    policy[principal] = ["read"]
    me = peer_principal(ME)
    assert me.scopes == {"read"} and me.may("read") and not me.may("work")


def test_admin_holds_every_scope():
    assert Principal("root", frozenset({"admin"})).may("work")


# ---------------------------------------------------------------- accept()


def test_a_caller_who_is_not_admitted_gets_401_and_claims_no_id(root):
    with pytest.raises(Unclaimed, match="server:principals") as refused:
        _accept(root, "nobody", STATUS, Principal("mallory"))
    assert refused.value.status_code == 401
    assert not requests.request_dir(root, "nobody").exists()
    # the id is still free for its real owner
    assert _accept(root, "nobody", STATUS, Principal("me", ALL_SCOPES)).status_code == 200


def test_a_reader_may_read_but_not_work(root):
    reader = Principal("reader", frozenset({"read"}))
    assert _accept(root, "preader~r", STATUS, reader).status_code == 200
    result = _accept(root, "preader~w", run(["ok"]), reader)
    assert result is not None and (result.status_code, result.state) == (403, "rejected")
    assert "'work' scope" in result.error
    assert read_json(request_dir(root, "preader~w") / "result.json")["status_code"] == 403
    assert not (request_dir(root, "preader~w") / "request.json").exists()


def test_a_work_request_stores_its_principal(root):
    worker = Principal("w", frozenset({"work"}), uid=4321)
    assert _accept(root, "u4321~stored", run(["ok"]), worker) is None
    record = requests.read_request(requests.request_dir(root, "u4321~stored"))
    assert record["user"] == "w"
    assert Principal.from_dict(record["principal"]) == worker


def test_still_may_looks_a_uid_up_again(policy, outsider):
    stored = Principal("me", frozenset({"work"}), uid=ME).to_dict()
    assert not still_may(stored, "work")
    policy[str(ME)] = ["work"]
    assert still_may(stored, "work")
    assert not still_may(None, "work")


# ---------------------------------------------------------------- the file binding


def test_an_outsiders_file_is_rejected_with_a_visible_reason(root, policy, outsider):
    inbox.make_dirs(root)
    drop(root, "theirs", STATUS)
    inbox.accept_inbox(root)
    reason = (server_dir(root) / "rejected" / "theirs.json.reason").read_text()
    assert reason.startswith("401 ") and "not admitted" in reason
    assert not request_dir(root, "theirs").exists()
    assert (
        stat.S_IMODE(os.stat(server_dir(root) / "rejected" / "theirs.json.reason").st_mode) == 0o640
    )


def test_every_reason_starts_with_its_status_code(root):
    inbox.make_dirs(root)
    drop(root, "x", STATUS, name="-bad name.json")
    inbox.accept_inbox(root)
    assert (server_dir(root) / "rejected" / "-bad name.json.reason").read_text().startswith("400 ")


def test_the_servers_directories_are_private_by_default(root):
    inbox.make_dirs(root)
    sdir = server_dir(root)
    for name in (".", "inbox", "rejected", "accepting", "requests"):
        assert stat.S_IMODE(os.stat(sdir / name).st_mode) == 0o700, name


def test_admitting_others_opens_the_inbox_to_their_group(root):
    inbox.make_dirs(root, shared=True)
    sdir = server_dir(root)
    names = (".", "inbox", "rejected", "requests")
    modes = {n: stat.S_IMODE(os.stat(sdir / n).st_mode) for n in names}
    assert modes == {".": 0o2750, "inbox": 0o1770, "rejected": 0o2750, "requests": 0o2750}
    assert stat.S_IMODE(os.stat(sdir / "accepting").st_mode) == 0o700


def test_a_started_server_applies_the_modes(root, policy):
    def mode(name):
        return stat.S_IMODE(os.stat(server_dir(root) / name).st_mode)

    serving = Serving(root).start()
    try:
        assert (mode("inbox"), mode("server.json")) == (0o700, 0o600)
    finally:
        serving.stop()
    policy["someone"] = ["read"]
    serving = Serving(root).start()
    try:
        # server.json is public: the principals' clients read it to find the server.
        assert (mode("inbox"), mode("server.json")) == (0o1770, 0o640)
        wait_for(lambda: read_json(server_dir(root) / "server.json")["beat"] > 1, 10)
        assert mode("server.json") == 0o640  # rewritten by each heartbeat, still readable
    finally:
        serving.stop()


def test_queued_work_whose_caller_lost_the_work_scope_never_runs(root, policy, monkeypatch):
    policy[str(ME)] = ["work"]
    monkeypatch.setattr(auth, "server_uid", lambda: ME + 1)
    rid = f"u{ME}~revoked"
    assert _accept(root, rid, run(["ok"]), peer_principal(ME)) is None
    policy.clear()  # revoked while it waited
    serving = Serving(root).start()
    try:
        result = wait_result(root, rid)
    finally:
        serving.stop()
    assert result["state"] == "failed" and "may no longer run work" in result["error"]
    assert not (request_dir(root, rid) / "stdout").exists()


def test_queued_work_without_a_stored_principal_never_runs(root):
    assert _accept(root, "old", run(["ok"]), Principal("me", ALL_SCOPES, ME)) is None
    path = request_dir(root, "old") / "request.json"
    record = json.loads(path.read_text())
    del record["principal"]
    path.write_text(json.dumps(record))
    serving = Serving(root).start()
    try:
        assert wait_result(root, "old")["state"] == "failed"
    finally:
        serving.stop()


def test_carl_prints_a_rejection_that_has_no_result(root, policy, outsider):
    serving = Serving(root).start()
    try:
        wait_for(lambda: (root / "share" / "carl").exists())
        proc = subprocess.run(
            [
                str(root / "share" / "carl"),
                "POST",
                f"file://{root.parent}/canary/status",
                "-s",
                "-f",
            ],
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin"},
            timeout=60,
        )
    finally:
        serving.stop()
    assert proc.returncode == 22, proc.stderr
    doc = json.loads(proc.stdout)
    assert (doc["state"], doc["status_code"]) == ("rejected", 401)
    assert "not admitted" in doc["error"]
