# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The read endpoints, through accept(), on a workspace with a finished run."""

import json
import subprocess
import sys
import uuid

import pytest

from _canary.api.auth import ALL_SCOPES
from _canary.api.auth import Principal
from _canary.api.dispatch import accept

PASSING = 'import sys\nif __name__ == "__main__":\n    sys.exit(0)\n'
# ok.pyt says what it is for and what it found, from its own process (as the skills advise)
RECORDING = """\
import canary
if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_record("description", {"text": "checks that ok runs"}, author="ok.pyt")
        f.add_record("note", {"text": "ran clean", "verdict": "pass"}, author="ok.pyt")
"""
FAILING = 'import sys\nif __name__ == "__main__":\n    sys.exit(1)\n'


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    """A workspace whose one session ran ok/ok.pyt (passes) and failing/failing.pyt."""
    anchor = tmp_path_factory.mktemp("ws")
    for name, body in (("ok", RECORDING), ("failing", FAILING)):
        (anchor / name).mkdir()
        (anchor / name / f"{name}.pyt").write_text(body)
    run = subprocess.run(
        [sys.executable, "-m", "canary", "run", "ok", "failing"],
        cwd=anchor,
        capture_output=True,
        text=True,
    )
    assert run.returncode != 0 and (anchor / ".canary").is_dir(), run.stderr
    return anchor / ".canary"


@pytest.fixture
def get(root):
    def get(route, /, **body):
        result = accept(
            f"q{uuid.uuid4().hex}",
            {"path": route, "request": body},
            principal=Principal("u", ALL_SCOPES),
            workspace_root=root,
        )
        assert result is not None
        return result

    return get


def _done(result):
    assert (result.status_code, result.state) == (200, "done"), result.error
    return result.data


def test_status_lists_the_jobs_that_did_not_pass_with_paths_relative_to_the_anchor(root, get):
    (failing,) = _done(get("/canary/status"))  # as `canary status --json`: the jobs not passed
    assert (failing["name"], failing["status"]["category"]) == ("failing", "FAIL")
    views = _done(get("/canary/status", outcome="all"))
    assert sorted(v["name"] for v in views) == ["failing", "ok"]
    # canary's own paths: file_path is relative to file_root (published relative to the
    # workspace, as the scan roots ok/ and failing/ are in it)
    assert {(v["file_root"], v["file_path"]) for v in views} == {
        ("ok", "ok.pyt"),
        ("failing", "failing.pyt"),
    }
    assert {v["name"]: v["status"]["category"] for v in views} == {"ok": "PASS", "failing": "FAIL"}


def test_status_ids_are_prefixes_unless_full_ids(get):
    ids = {v["id"] for v in _done(get("/canary/status", outcome="all"))}
    assert {len(i) for i in ids} == {7}
    full = {v["id"] for v in _done(get("/canary/status", outcome="all", full_ids=True))}
    assert {len(i) for i in full} == {64} and {i[:7] for i in full} == ids


def test_status_outcome_chooses_the_jobs(get):
    def names(**body):
        return [v["name"] for v in _done(get("/canary/status", **body))]

    assert names(outcome=["PASS"]) == ["ok"]
    assert names(outcome="pass") == ["ok"]  # any case, or a comma-separated string
    assert sorted(names(outcome="FAIL,pass")) == ["failing", "ok"]
    assert names(outcome=["FAILED"]) == ["failing"]
    assert sorted(names(outcome="all")) == ["failing", "ok"]
    result = get("/canary/status", outcome=["nonsense"])
    assert result.status_code == 400 and "nonsense" in (result.error or "")


def test_status_of_named_jobs_lists_each_whatever_its_outcome(get):
    assert [v["name"] for v in _done(get("/canary/status", job=["ok"]))] == ["ok"]
    assert sorted(v["name"] for v in _done(get("/canary/status", job=["ok", "failing"]))) == [
        "failing",
        "ok",
    ]
    assert [v["name"] for v in _done(get("/canary/status", job=["o*"]))] == ["ok"]  # a pattern
    assert _done(get("/canary/status", job=["ok"], outcome=["FAIL"])) == []
    assert get("/canary/status", job=["nope"]).status_code == 404
    assert get("/canary/status", job=["nope*"]).status_code == 404  # a pattern matching none
    assert get("/canary/status", job=[]).status_code == 400  # omit it for every job


def test_status_of_a_session(get):
    session = _done(get("/canary/info"))["latest_session"]
    assert sorted(
        v["name"] for v in _done(get("/canary/status", session="latest", outcome="all"))
    ) == ["failing", "ok"]
    prefix = session[:10]
    assert [v["name"] for v in _done(get("/canary/status", session=prefix))] == ["failing"]
    assert [v["name"] for v in _done(get("/canary/status", job=["ok"], session=session))] == ["ok"]
    assert get("/canary/status", session="nope").status_code == 404
    assert get("/canary/status", job=["ok"], session="nope").status_code == 404


def test_status_group_groups_the_failures(root, get):
    groups = _done(get("/canary/status", group=True))
    assert [g["count"] for g in groups] == [1]
    assert [j["name"] for j in groups[0]["jobs"]] == ["failing"]
    assert str(root.parent) not in json.dumps(groups)


def test_no_result_carries_the_servers_absolute_paths(root, get):
    for path, body in (
        ("/canary/status", {"outcome": "all"}),
        ("/canary/status", {"group": True}),
        ("/canary/info", {}),
        ("/canary/info", {"job": ["ok"]}),
        ("/canary/info", {"session": "latest"}),
        ("/canary/location", {"job": ["ok"], "selector": "input"}),
        ("/canary/query", {"job": ["ok"], "path": "spec"}),
        ("/canary/query", {"session": "latest", "path": "root_at_creation"}),
    ):
        assert str(root.parent) not in get(path, **body).model_dump_json(), (path, body)


def test_info_of_the_workspace_has_its_sessions(get):
    info = _done(get("/canary/info"))
    assert info["root"] == ".canary" and info["spec_count"] == 2 and info["tags"] == []
    assert info["test_roots"] == ["failing", "ok"]
    (session,) = info["sessions"]
    assert session["name"] == info["latest_session"] and session["job_count"] == 2
    assert session["outcomes"] == {"FAILED": 1, "SUCCESS": 1}


def test_info_of_a_session(get):
    name = _done(get("/canary/info"))["latest_session"]
    session = _done(get("/canary/info", session="latest"))
    assert session["name"] == name and sorted(j["name"] for j in session["jobs"]) == [
        "failing",
        "ok",
    ]
    assert session["argv"] and "returncode" in session
    assert _done(get("/canary/info", session=name[:10])) == session
    assert get("/canary/info", session="nope").status_code == 404


def test_info_of_jobs_is_keyed_by_job_as_named_when_there_are_several(get):
    ok = _done(get("/canary/info", job=["ok"]))
    assert ok["name"] == "ok" and ok["file"] == "ok/ok.pyt" and len(ok["runs"]) == 1
    both = _done(get("/canary/info", job=["ok", "failing"]))
    assert list(both) == ["ok", "failing"] and both["ok"] == ok
    assert both["failing"]["runs"][0]["outcome"] == "FAILED"
    in_session = _done(get("/canary/info", job=[ok["id"][:8]], session="latest"))
    assert in_session["id"] == ok["id"] and len(in_session["runs"]) == 1
    assert get("/canary/info", job=["nope"]).status_code == 404
    assert get("/canary/info", job=["ok"], session="nope").status_code == 404


def test_info_of_a_tag_and_refused_combinations(get):
    missing = get("/canary/info", tag="nope")
    assert missing.status_code == 404 and "nope" in (missing.error or "")
    assert get("/canary/info", tag="t", job=["ok"]).status_code == 400
    assert get("/canary/info", tag="t", session="latest").status_code == 400


def test_log_without_a_scope_is_the_operation_history(get):
    history = _done(get("/canary/log"))
    assert [op["command"] for op in history] == ["run"]
    assert history[0]["sessions"][0]["job_count"] == 2
    assert _done(get("/canary/log", tail=1)) == history
    assert _done(get("/canary/log", tail=0)) == []


def test_log_of_a_session_is_the_records_canary_logged_for_it(get):
    records = _done(get("/canary/log", session="latest"))
    assert records and all({"time", "level", "message"} <= set(r) for r in records)
    last = _done(get("/canary/log", session="latest", tail=2))
    assert last == records[-2:]
    assert get("/canary/log", session="nope").status_code == 404


def test_log_of_a_job_is_its_output(root, get):
    log = _done(get("/canary/log", job=["failing"]))
    assert log["file"].endswith("canary-out.txt") and (root.parent / log["file"]).is_file()
    assert log["text"] == (root.parent / log["file"]).read_text() and not log["omitted"]
    assert (log["name"], len(log["id"])) == ("failing", 64)
    tail = _done(get("/canary/log", job=["failing"], tail=1))
    assert tail["text"] == log["text"].splitlines(keepends=True)[-1] and tail["omitted"]
    assert _done(get("/canary/log", job=["failing"], session="latest")) == log
    assert _done(get("/canary/log", job=[log["id"][:8]])) == log  # by ID prefix


def test_log_of_several_jobs_is_keyed_by_job_as_named(get):
    both = _done(get("/canary/log", job=["failing", "ok"], tail=1))
    assert list(both) == ["failing", "ok"]
    assert both["failing"]["name"] == "failing" and both["ok"]["name"] == "ok"
    assert both["failing"]["text"] != both["ok"]["text"]


def test_log_refusals(get):
    assert get("/canary/log", job=["nope"]).status_code == 404
    assert (
        get("/canary/log", job=["failing"], error=True).status_code == 404
    )  # no stderr of its own
    assert get("/canary/log", job=["failing"], session="nope").status_code == 404
    assert get("/canary/log", error=True).status_code == 400  # -e needs a job
    assert get("/canary/log", session="latest", error=True).status_code == 400
    assert get("/canary/log", tail=-1).status_code == 400


def test_query_of_a_job_is_its_record_or_a_part_of_it(root, get):
    status = _done(get("/canary/query", job=["ok"], path="status"))
    assert (status["category"], status["outcome"]) == ("PASS", "SUCCESS")
    assert _done(get("/canary/query", job=["ok"], path="status.outcome")) == "SUCCESS"
    record = _done(get("/canary/query", job=["ok"]))
    assert record["spec"]["file_root"] == "ok" and "env" not in record
    assert record["spec"]["id"] == _done(get("/canary/info", job=["ok"]))["id"]
    assert "__type__" in record["status"]
    assert "__type__" not in _done(get("/canary/query", job=["ok"], clean=True))["status"]
    assert isinstance(_done(get("/canary/query", job=["ok"], path="env")), dict)  # env.json
    assert "state" in _done(get("/canary/query", job=["ok"], list=True))
    assert _done(get("/canary/query", job=["ok"], session="latest", path="status.outcome")) == (
        "SUCCESS"
    )


def test_query_of_several_jobs_is_keyed_by_job_as_named(get):
    both = _done(get("/canary/query", job=["ok", "failing"], path="status.outcome"))
    assert both == {"ok": "SUCCESS", "failing": "FAILED"}
    one = _done(get("/canary/query", job=["failing"], path="status.outcome"))
    assert one == "FAILED"  # not keyed: one job


def test_query_of_a_session(get):
    session = _done(get("/canary/query", session="latest"))
    assert session["argv"] and "returncode" in session
    assert _done(get("/canary/query", session="latest", path="returncode")) == session["returncode"]
    assert get("/canary/query", session="nope").status_code == 404


def test_query_refusals(get):
    assert get("/canary/query").status_code == 400  # name a job or a session
    assert get("/canary/query", job=["nope"]).status_code == 404
    missing = get("/canary/query", job=["ok"], path="measurements.nope")
    assert missing.status_code == 404 and "nope" in (missing.error or "")
    assert get("/canary/query", job=["ok"], session="nope").status_code == 404


def test_location_gives_paths_relative_to_the_workspace(root, get):
    workdir = _done(get("/canary/location", job=["ok"]))
    assert workdir.startswith(".canary/sessions/") and (root.parent / workdir).is_dir()
    assert _done(get("/canary/location", job=["ok"], selector="workdir")) == workdir
    log = _done(get("/canary/location", job=["ok"], selector="log"))
    assert log.startswith(workdir) and (root.parent / log).is_file()
    assert _done(get("/canary/location", job=["ok"], selector="input")) == "ok/ok.pyt"
    assert _done(get("/canary/location", job=["ok"], selector="source")) == "ok"
    assert _done(get("/canary/location", job=["ok"], selector="input", remap="none")) == "ok/ok.pyt"
    assert _done(get("/canary/location", job=["ok"], session="latest")) == workdir
    session = _done(get("/canary/location", session="latest"))
    assert session.startswith(".canary/sessions/") and workdir.startswith(session + "/")


def test_location_of_several_jobs_is_keyed_by_job_as_named(get):
    both = _done(get("/canary/location", job=["ok", "failing"], selector="source"))
    assert both == {"ok": "ok", "failing": "failing"}


def test_location_refusals(get):
    assert get("/canary/location").status_code == 400
    assert get("/canary/location", job=["nope"]).status_code == 404
    assert get("/canary/location", session="nope").status_code == 404
    assert get("/canary/location", session="latest", selector="log").status_code == 400
    assert get("/canary/location", job=["ok"], selector="x").status_code == 400


def test_a_job_is_named_by_name_id_prefix_or_pattern(get):
    ok = _done(get("/canary/info", job=["ok"]))["id"]
    for name in ("ok", ok[:8], ok, "o?", "[o]k"):
        assert _done(get("/canary/location", job=[name])).endswith("/ok"), name
        assert _done(get("/canary/query", job=[name], path="status.outcome")) == "SUCCESS", name
    both = _done(get("/canary/query", job=["*"], path="status.outcome"))
    assert sorted(both.values()) == ["FAILED", "SUCCESS"]  # a pattern is keyed by the IDs


def test_records_a_job_wrote_read_back_with_query(get):
    records = _done(get("/canary/query", job=["ok"], path="records"))
    assert [(r["kind"], r["author"]) for r in records] == [
        ("description", "ok.pyt"),
        ("note", "ok.pyt"),
    ]
    assert records[1]["record"] == {"text": "ran clean", "verdict": "pass"}


def test_removed_routes_are_unknown(get):
    for route in (
        "/canary/query/jobs",
        "/canary/query/sessions",
        "/canary/query/failures",
        "/canary/query/job/ok",
        "/canary/query/job/ok/log",
        "/canary/query/session/latest",
        "/canary/query/db",
        "/canary/query/db/schema",
        "/canary/query/db/stats",
        "/canary/location/ok",
        "/canary/collect",
        "/canary/select",
        "/canary/selection/delete",
        "/canary/selection/rename",
    ):
        result = get(route)
        assert (result.status_code, result.state) == (404, "rejected"), route
        assert "no endpoint" in (result.error or ""), route


def test_schema_describes_every_endpoint(get):
    data = _done(get("/canary/schema"))
    assert data["endpoints"]["/canary/run"]["lane"] == "work"
    assert "pathspec" in data["endpoints"]["/canary/run"]["request"]["properties"]
    assert data["endpoints"]["/canary/status"]["lane"] == "read"
    assert set(data) == {"envelope", "result", "endpoints"}
    json.dumps(data)


def test_learn_returns_what_canary_learn_prints(get):
    from _canary.app import learn

    caps = _done(get("/canary/learn/capabilities", topic="ext.pyt.parameters"))
    assert caps == learn.capabilities("ext.pyt.parameters") and "runtime_access" in caps
    assert "pyt" in _done(get("/canary/learn/capabilities", list_keys=True))
    skill = _done(get("/canary/learn/skills", topic="pyt.canary-pyt-authoring"))
    assert "canary.get_instance()" in skill["body"]
    assert "pyt.canary-pyt-authoring" in _done(get("/canary/learn/skills", list_keys=True))


def test_learn_unknown_topic_is_404(get):
    for path in ("/canary/learn/capabilities", "/canary/learn/skills"):
        result = get(path, topic="no.such.topic")
        assert result.status_code == 404 and "list_keys" in (result.error or ""), result


def test_a_tail_read_from_the_end_matches_the_whole_files_last_lines(tmp_path):
    from _canary.app.logs import read_tail

    log = tmp_path / "canary-out.txt"
    for text in ("", "one line", "one line\n", "a\nb\nc\n", "\n\n\n", "ünï ✓\n" * 40 + "last"):
        log.write_bytes(text.encode())
        whole = text.splitlines(keepends=True)
        assert read_tail(log, None) == (text, False)
        for n in (0, 1, 2, 3, 50):
            kept, omitted = read_tail(log, n)
            expected = whole[-n:] if n else []
            assert kept == "".join(expected)
            assert omitted == (n < len(whole))


def test_a_tail_of_a_large_log_uses_little_memory(tmp_path):
    """Regression: a 3-line tail of a 200 MB log read the whole file into the server."""
    import tracemalloc

    from _canary.app.logs import read_tail

    log = tmp_path / "canary-out.txt"
    with open(log, "w") as fh:
        for i in range(400_000):
            fh.write(f"line {i:07d} " + "x" * 40 + "\n")  # ~23 MB
    tracemalloc.start()
    try:
        text, omitted = read_tail(log, 3)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert text.splitlines()[-1].startswith("line 0399999") and omitted
    assert peak < 8 * 1024 * 1024, peak


def _canary(cwd, *args):
    return subprocess.run(
        [sys.executable, "-m", "canary", *args], cwd=cwd, capture_output=True, text=True
    )


@pytest.fixture(scope="module")
def meta_get(tmp_path_factory):
    """``get`` on a workspace whose meta job ``study`` stands for ok (passed) and failing."""
    anchor = tmp_path_factory.mktemp("meta")
    for name, body in (("ok", PASSING), ("failing", FAILING)):
        (anchor / name).mkdir()
        (anchor / name / f"{name}.pyt").write_text(body)
    _canary(anchor, "run", "ok", "failing")
    create = _canary(anchor, "meta", "create", "-m", "Does failing fail?", "study", "ok", "failing")
    assert create.returncode == 0, create.stderr

    def get(route, /, **body):
        return accept(
            f"q{uuid.uuid4().hex}",
            {"path": route, "request": body},
            principal=Principal("u", ALL_SCOPES),
            workspace_root=anchor / ".canary",
        )

    get.anchor = anchor
    return get


def test_log_of_a_meta_job_lists_the_runs_below_it(meta_get):
    log = _done(meta_get("/canary/log", job=["study"]))
    assert log["name"] == "study" and len(log["id"]) == 64
    cli = json.loads(_canary(meta_get.anchor, "log", "-j", "study", "--json").stdout)
    assert [r["name"] for r in log["runs"]] == [r["name"] for r in cli] == ["failing", "ok"]
    tail = _done(meta_get("/canary/log", job=["study"], tail=1))
    assert [r["name"] for r in tail["runs"]] == ["ok"]
    assert meta_get("/canary/log", job=["study"], session="latest").status_code == 400
    assert meta_get("/canary/log", job=["study"], error=True).status_code == 400


def test_query_of_a_meta_job_is_its_record(meta_get):
    record = _done(meta_get("/canary/query", job=["study"]))
    assert (record["name"], record["meta"]) == ("study", True)
    assert record["status"]["outcome"] == "FAILED"
    assert [r["record"]["text"] for r in record["records"]] == ["Does failing fail?"]
    assert sorted(d["name"] for d in record["dependencies"]) == ["failing", "ok"]
    assert _done(meta_get("/canary/query", job=["study"], path="status.outcome")) == "FAILED"
    assert meta_get("/canary/query", job=["study"], session="latest").status_code == 400
