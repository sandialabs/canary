# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A request's ``env``: names that change how a process starts are refused."""

import json

import pytest

from _canary import config
from _canary.api import requests
from _canary.api.auth import ALL_SCOPES
from _canary.api.auth import Principal
from _canary.api.dispatch import accept
from _canary.api.models import ENV_DENIED
from _canary.api.models import env_refusal
from _canary.service.fs.testing import Serving
from _canary.service.fs.testing import wait_result


def _accept(root, request_id, env):
    envelope = {"path": "/canary/run", "request": {"pathspec": ["ok"]}, "env": env}
    return accept(
        request_id, envelope, principal=Principal("alice", ALL_SCOPES), workspace_root=root
    )


@pytest.fixture
def server_config(monkeypatch):
    """Set ``server:*`` keys for the test; others answer as before."""
    values: dict = {}
    original = config.get
    monkeypatch.setattr(
        config, "get", lambda key, default=None: values.get(key, original(key, default))
    )
    return values


@pytest.mark.parametrize(
    "name",
    [
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "DYLD_INSERT_LIBRARIES",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "CANARY_PLUGINS",
        "CANARY_DIR",
        "CANARY_SERVER_CONFIG",
        "PATH",
        "HOME",
        "BASH_ENV",
        "ENV",
        "IFS",
        "PERL5OPT",
        "NODE_OPTIONS",
        "JAVA_TOOL_OPTIONS",
    ],
)
def test_a_known_bad_name_is_refused(root, name):
    result = _accept(root, "e", {name: "x"})
    assert result is not None and (result.status_code, result.state) == (400, "rejected")
    assert name in result.error and "may not be set" in result.error
    assert not (requests.request_dir(root, "e") / "request.json").exists()


@pytest.mark.parametrize(
    "name, value, message",
    [
        ("BASH_FUNC_x%%", "() { :; }", "not a variable name"),
        ("A=B", "x", "not a variable name"),
        ("", "x", "not a variable name"),
        ("1X", "x", "not a variable name"),
        ("OK", "a\0b", "NUL"),
    ],
)
def test_a_malformed_name_or_value_is_refused(root, name, value, message):
    result = _accept(root, "e", {name: value})
    assert result is not None and result.status_code == 400 and message in result.error


def test_every_refused_name_is_listed(root):
    result = _accept(root, "e", {"PATH": "/x", "OK": "1", "LD_PRELOAD": "/y"})
    assert result is not None and "PATH" in result.error and "LD_PRELOAD" in result.error


def test_ordinary_names_are_accepted(root):
    assert _accept(root, "e", {"OMP_NUM_THREADS": "4", "MY_TEST_FLAG": "1"}) is None
    record = requests.read_request(requests.request_dir(root, "e"))
    assert record["env"] == {"OMP_NUM_THREADS": "4", "MY_TEST_FLAG": "1"}


def test_matching_is_case_sensitive():
    assert env_refusal("path", "x") is None  # a different variable from PATH
    assert env_refusal("PATH", "x") is not None


def test_the_operator_can_deny_more_and_readmit_names(root, server_config):
    server_config["server:env_deny"] = ["SECRET_*"]
    server_config["server:env_allow"] = ["CANARY_TEST_*"]
    assert "SECRET_*" in (env_refusal("SECRET_TOKEN", "x") or "")
    assert env_refusal("CANARY_TEST_MODE", "x") is None
    assert env_refusal("CANARY_PLUGINS", "x") is not None  # still denied
    assert "CANARY_*" in ENV_DENIED


def test_a_queued_request_is_checked_again_when_it_starts(root, server_config):
    """Accepted under looser rules (an operator's allow), run after they were tightened."""
    server_config["server:env_allow"] = ["CANARY_TEST_*"]
    assert _accept(root, "loose", {"CANARY_TEST_MODE": "1"}) is None
    server_config.clear()
    serving = Serving(root).start()
    try:
        result = wait_result(root, "loose")
    finally:
        serving.stop()
    assert (result["state"], result["status_code"]) == ("failed", 500)
    assert "CANARY_TEST_MODE may not be set" in result["error"]
    assert not (requests.request_dir(root, "loose") / "stdout").exists()


def test_the_schema_describes_the_restriction():
    from _canary.api.models import Envelope

    description = json.dumps(Envelope.model_json_schema()["properties"]["env"])
    assert "refused" in description
