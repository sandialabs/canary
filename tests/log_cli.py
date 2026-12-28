# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

LOUD = 'if __name__ == "__main__":\n    print("step 1")\n    print("BOOM here")\n    print("step 3")\n    print("BOOM again")\n'
QUIET = 'if __name__ == "__main__":\n    print("all fine")\n'


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


@pytest.fixture(scope="module")
def logs(tmp_path_factory):
    """Two finished jobs, loud and quiet, in a workspace that was then moved."""
    old = tmp_path_factory.mktemp("logs") / "old"
    old.mkdir()
    (old / "loud.pyt").write_text(LOUD)
    (old / "quiet.pyt").write_text(QUIET)
    assert canary(old, "run", "-w", ".").returncode == 0
    new = old.parent / "new"
    shutil.move(old, new)
    return new


def test_location_log_gives_paths_where_they_are_now(logs):
    paths = [Path(canary(logs, "location", "-j", job, "--log").stdout.strip()) for job in JOBS]
    assert all(p.is_file() and p.is_relative_to(logs) for p in paths)


JOBS = ("loud", "quiet")


def session_names(cwd) -> list[str]:
    """The sessions the operations of ``canary log --json`` ran, oldest first."""
    operations = json.loads(canary(cwd, "log", "--json").stdout)
    names = [session["name"] for op in operations for session in op["sessions"]]
    return list(dict.fromkeys(names))


def test_log_job_piped_is_the_output_alone(logs):
    run = canary(logs, "log", "-j", "loud")
    assert run.returncode == 0, run.stderr
    assert "canary-out.txt:" not in run.stdout  # no <path>: header off a terminal
    assert "\x1b[" not in run.stdout  # no markup
    assert run.stdout.endswith("step 3\nBOOM again\n")
    assert run.stderr == ""


def test_log_job_is_a_replacement_for_grep(logs):
    run = subprocess.run(
        f"{sys.executable} -m canary log -j loud | grep BOOM",
        shell=True,
        cwd=logs,
        capture_output=True,
        text=True,
    )
    assert run.stdout.splitlines() == ["BOOM here", "BOOM again"]


def test_log_several_jobs_prefix_each_line_with_the_job(logs):
    run = canary(logs, "log", "-j", "loud", "-j", "quiet")
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    assert all(line.startswith(("loud:", "quiet:")) for line in lines), lines
    assert "loud:BOOM here" in lines and "quiet:all fine" in lines


def test_log_job_tail_notes_what_it_left_out_on_stderr(logs):
    run = canary(logs, "log", "-j", "loud", "--tail", "2")
    assert run.stdout == "step 3\nBOOM again\n"
    assert "earlier lines omitted" in run.stderr
    whole = canary(logs, "log", "-j", "loud", "--tail", "1000")
    assert whole.stdout == canary(logs, "log", "-j", "loud").stdout
    assert "omitted" not in whole.stderr


def test_log_job_json_is_the_output_keyed_when_several(logs):
    whole = canary(logs, "log", "-j", "loud").stdout
    one = json.loads(canary(logs, "log", "-j", "loud", "--json").stdout)
    assert one["name"] == "loud" and one["text"] == whole and not one["omitted"]
    assert Path(one["file"]).read_text() == whole
    tail = json.loads(canary(logs, "log", "-j", "loud", "--tail", "2", "--json").stdout)
    assert tail["text"] == "step 3\nBOOM again\n" and tail["omitted"]
    several = json.loads(canary(logs, "log", "-j", "loud", "-j", "quiet", "--json").stdout)
    assert set(several) == {"loud", "quiet"} and several["quiet"]["name"] == "quiet"


def test_log_job_ids_from_stdin(logs):
    rows = json.loads(canary(logs, "status", "--json", "--outcome", "all").stdout)
    ids = [row["id"] for row in rows]
    run = subprocess.run(
        [sys.executable, "-m", "canary", "log", "-j", "-"],
        cwd=logs,
        input="\n".join(ids) + "\n\n",
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    # full IDs are labelled by their short ID, as the tables show them
    prefixes = {line.split(":", 1)[0] for line in run.stdout.splitlines()}
    assert prefixes == {id[:7] for id in ids}
    empty = subprocess.run(
        [sys.executable, "-m", "canary", "log", "-j", "-"],
        cwd=logs,
        input="",
        capture_output=True,
        text=True,
    )
    assert empty.returncode != 0 and "no job IDs on stdin" in empty.stderr


def test_log_a_missing_job_is_an_error_after_the_others(logs):
    run = canary(logs, "log", "-j", "nowhere", "-j", "quiet")
    assert run.returncode == 3
    assert "nowhere: no matching test job" in run.stderr
    assert "quiet:all fine" in run.stdout.splitlines()


def test_log_stderr_of_a_job_that_keeps_none_apart(logs):
    run = canary(logs, "log", "-j", "loud", "-e")
    assert run.returncode == 3 and "no separate stderr" in run.stderr


def test_log_positional_job_is_deprecated_for_dash_j(logs):
    run = canary(logs, "log", "loud", "quiet")
    assert run.returncode == 0, run.stderr
    assert run.stderr.count("deprecated") == 1
    assert "use canary log -j loud -j quiet" in run.stderr
    assert run.stdout == canary(logs, "log", "-j", "loud", "-j", "quiet").stdout


def test_log_job_and_session_is_the_jobs_output_from_that_run(logs):
    run = canary(logs, "log", "-j", "loud", "-s", "latest")
    assert run.returncode == 0, run.stderr
    assert run.stdout == canary(logs, "log", "-j", "loud").stdout
    run = canary(logs, "log", "-j", "loud", "-s", "nonesuch")
    assert run.returncode == 3 and "nonesuch" in run.stderr


@pytest.mark.parametrize(
    "removed, replacement",
    [
        (["-l"], "canary query -j ID"),
        (["--lock"], "canary query -j ID"),
        (["-f", "x"], "canary location -j ID"),
        (["--list"], "canary location -j ID --log"),
        (["--events"], "canary log -s SESSION"),
        (["--raw"], "canary log -s SESSION --json"),
        (["--stat"], "canary info -j ID"),
        (["--grep", "BOOM"], "canary log -j ID | grep REGEX"),
        (["--context", "1"], "grep -C N"),
    ],
)
def test_log_removed_options_name_their_replacement(logs, removed, replacement):
    run = canary(logs, "log", *removed, "-j", "loud")
    assert run.returncode == 5
    assert f"{removed[0]} was removed: use" in run.stderr and replacement in run.stderr


def test_log_on_a_terminal_has_a_header_per_file(logs, monkeypatch):
    import argparse

    import canary as canary_api
    from _canary.cli import log as log_module
    from _canary.workspace.workspace import Workspace

    shown: list[str] = []
    monkeypatch.setattr(log_module, "is_terminal", lambda: True)
    monkeypatch.setattr(log_module, "page_text", shown.append)
    monkeypatch.chdir(logs)
    args = argparse.Namespace(error=False, json=False, tail=2)
    with canary_api.config.override():
        assert log_module.print_job_output(Workspace.load(), ["loud"], args) == 0
    (text,) = shown
    header, note, *rest = text.splitlines()
    assert header.endswith("canary-out.txt:") and "omitted" in note
    assert rest == ["step 3", "BOOM again"]


@pytest.mark.parametrize("chunk", [1, 3, 1 << 16])
@pytest.mark.parametrize(
    "content, n, expected",
    [
        (b"a\nb\nc\n", 2, b"b\nc\n"),
        (b"a\nb\nc", 1, b"c"),
        (b"a\nb\nc", 5, b"a\nb\nc"),
        (b"", 3, b""),
        (b"\n\n\n", 2, b"\n\n"),
        (b"a\nb\n", 0, b""),
    ],
)
def test_tail_start_reads_back_from_the_end(tmp_path, monkeypatch, chunk, content, n, expected):
    from _canary.util.filesystem import tail_start

    f = tmp_path / "out.txt"
    f.write_bytes(content)
    with open(f, "rb") as fh:
        start = tail_start(fh, n, chunk_size=chunk)
        fh.seek(start)
        assert fh.read() == expected


def test_stream_file_copies_bytes_that_are_not_utf8(tmp_path):
    import io

    from _canary.cli.log import stream_file

    f = tmp_path / "bad.log"
    f.write_bytes(b"ok\n\xff\xfe\nlast")
    out = io.BytesIO()
    stream_file(f, out, tail=None, prefix=None, name="j")
    assert out.getvalue() == b"ok\n\xff\xfe\nlast"
    out = io.BytesIO()
    stream_file(f, out, tail=None, prefix="j:", name="j")
    assert out.getvalue() == b"j:ok\nj:\xff\xfe\nj:last\n"


BIG = 'if __name__ == "__main__":\n    for i in range(200000):\n        print(f"line {i}")\n'


def test_log_exits_quietly_when_the_reader_closes_the_pipe(tmp_path):
    (tmp_path / "big.pyt").write_text(BIG)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    proc = subprocess.Popen(
        [sys.executable, "-m", "canary", "log", "-j", "big"],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None
    proc.stdout.readline()
    proc.stdout.close()  # as head does after its first line
    stderr = proc.stderr.read().decode()
    proc.wait(timeout=60)
    assert "Traceback" not in stderr and "BrokenPipe" not in stderr, stderr
    assert stderr == ""


FAIL = 'import sys\nif __name__ == "__main__":\n    sys.exit(1)\n'


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    """A workspace of three operations: a run with one failure, a rerun of the failure, and
    a measurement."""
    root = tmp_path_factory.mktemp("sessions")
    (root / "fail.pyt").write_text(FAIL)
    (root / "quiet.pyt").write_text(QUIET)
    assert canary(root, "run", "-w", ".").returncode != 0
    assert canary(root, "run", "--only", "failed", ".").returncode != 0
    quiet = json.loads(canary(root, "query", "-j", "quiet", "spec.id").stdout)
    assert canary(root, "measurement", f"job:{quiet}", '{"verdict": "ok"}').returncode == 0
    return root


def test_log_without_a_job_lists_operations_in_the_order_they_started(sessions):
    run = canary(sessions, "log", "--json")
    assert run.returncode == 0, run.stderr
    first, second, third = json.loads(run.stdout)
    assert first["started_on"] < second["started_on"] < third["started_on"]
    assert [op["command"] for op in (first, second, third)] == ["run", "run", "measurement"]
    assert {op["state"] for op in (first, second, third)} == {"finished"}
    assert first["returncode"] != 0 and first["duration"] >= 0 and third["returncode"] == 0
    (session,) = first["sessions"]
    assert session["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
    assert second["sessions"][0]["outcomes"] == {"FAILED": 1}
    assert third["sessions"] == [] and third["jobs"] == 1
    assert first["argv"][1:] == ["run", "-w", "."]
    assert second["argv"][1:] == ["run", "--only", "failed", "."]


def test_log_history_text_and_tail(sessions):
    lines = canary(sessions, "--no-pager", "log").stdout.splitlines()
    assert lines[0].split()[:4] == ["STARTED", "DURATION", "OPERATION", "STATE"]
    assert len(lines) == 4
    assert lines[1].endswith("canary run -w .")
    assert lines[2].endswith("canary run --only failed .")
    assert "1 FAILED, 1 SUCCESS" in lines[1]
    assert lines[3].split()[3] == "measurement"  # the date and time are two words
    (last,) = json.loads(canary(sessions, "log", "--tail", "1", "--json").stdout)
    assert last["command"] == "measurement"


def test_log_session_shows_what_canary_logged_for_it(sessions):
    first, second = session_names(sessions)
    run = canary(sessions, "log", "-s", second)
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    assert lines and all(re.match(r"\[\d{4}-\d\d-\d\d [\d:.]+\] [A-Z]+: ", line) for line in lines)
    assert "Begin executing" not in run.stdout  # the jobs' own output is canary log -j's
    records = json.loads(canary(sessions, "log", "-s", second, "--json").stdout)
    assert len(records) == len(lines) and all("message" in r for r in records)
    # The second run reran only the failure: its records name no other session's jobs.
    assert len(records) < len(json.loads(canary(sessions, "log", "-s", first, "--json").stdout))
    assert canary(sessions, "log", "-s", "latest").stdout == run.stdout
    assert canary(sessions, "log", "-s", second[:-3]).stdout == run.stdout  # a prefix


def test_each_session_keeps_its_own_log(sessions):
    first, second = session_names(sessions)
    for name in (first, second):
        own = sessions / ".canary/sessions" / name / "canary-events.log"
        records = [json.loads(line) for line in own.read_text().splitlines()]
        assert any(f"Starting session {name}" in r["message"] for r in records)
        other = second if name == first else first
        assert not any(other in r["message"] for r in records)
        assert len({r["process"] for r in records}) > 1  # the job processes' records too
    assert (
        canary(sessions, "log", "-s", first, "--json").stdout
        == json.dumps(
            [
                json.loads(line)
                for line in (sessions / ".canary/sessions" / first / "canary-events.log")
                .read_text()
                .splitlines()
            ],
            indent=2,
        )
        + "\n"
    )


def test_a_session_log_stops_even_where_the_executor_copied_its_handler(tmp_path):
    """The job executor replaces the root logger's JSON file handlers with copies when it
    stops; the session's log must not go on in the copy, into whatever runs next."""
    import logging as builtin_logging

    from _canary.util import logging

    log = tmp_path / "canary-events.log"
    stop = logging.start_json_log(log)
    root = builtin_logging.getLogger()
    original = root.handlers[-1]
    root.removeHandler(original)  # as ResourceQueueExecutor._stop_mp_logging does
    original.close()
    logging.add_handler(logging.json_file_handler(log))
    stop()
    stop()  # a second call does nothing
    assert not [h for h in root.handlers if getattr(h, "baseFilename", None) == str(log.absolute())]
    logging.get_logger("after").warning("not this session's")
    assert "not this session's" not in log.read_text()


def test_log_session_of_an_older_canary_reads_the_workspace_log(tmp_path):
    (tmp_path / "quiet.pyt").write_text(QUIET)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    (session,) = (tmp_path / ".canary/sessions").iterdir()
    (session / "canary-events.log").unlink()  # as a session written before it existed
    run = canary(tmp_path, "log", "-s", "latest")
    assert run.returncode == 0, run.stderr
    assert f"Starting session {session.name}" in run.stdout


def test_log_session_tail(sessions):
    run = canary(sessions, "log", "-s", "latest", "--tail", "2")
    assert len(run.stdout.splitlines()) == 2 and "earlier records omitted" in run.stderr
    (last,) = json.loads(canary(sessions, "log", "-s", "latest", "--tail", "1", "--json").stdout)
    assert last["message"]


def test_log_session_stderr_is_not_applicable(sessions):
    run = canary(sessions, "log", "-s", "latest", "-e")
    assert run.returncode == 5 and "not applicable" in run.stderr
    run = canary(sessions, "log", "-s", "nosuch")
    assert run.returncode != 0 and "no matching session" in run.stderr


def test_info_job_lists_every_run(sessions):
    run = canary(sessions, "info", "-j", "fail", "--json")
    assert run.returncode == 0, run.stderr
    runs = json.loads(run.stdout)["runs"]
    assert [r["outcome"] for r in runs] == ["FAILED", "FAILED"]
    text = canary(sessions, "info", "-j", "fail").stdout.splitlines()
    (header,) = [i for i, line in enumerate(text) if line.startswith("SESSION ")]
    assert text[header].split()[:3] == ["SESSION", "LAUNCHED", "BY"]
    assert [line.split()[0] for line in text[header + 1 :]] == [r["session"] for r in runs]
    (one,) = json.loads(canary(sessions, "info", "-j", "fail", "-s", "latest", "--json").stdout)[
        "runs"
    ]
    assert one == runs[-1]


def test_log_has_no_history(sessions):
    """A job's runs are canary info -j JOB."""
    run = canary(sessions, "log", "-j", "fail", "--history")
    assert run.returncode == 5 and "--history" in run.stderr


def test_log_stderr_needs_a_job(sessions):
    run = canary(sessions, "log", "-e")
    assert run.returncode == 5 and "needs -j JOB" in run.stderr


def test_log_without_sessions(tmp_path):
    assert canary(tmp_path, "init", ".").returncode == 0
    run = canary(tmp_path, "log")
    assert run.returncode == 0 and run.stdout.startswith("No operations in ")
    assert json.loads(canary(tmp_path, "log", "--json").stdout) == []


def test_a_table_too_wide_cuts_the_columns_named_in_order():
    from _canary.cli.log import format_table

    rows = [("A", "OUTCOMES", "COMMAND"), ("x", "1 FAILED, 2 SUCCESS", "canary run -w ./examples")]
    assert format_table(rows).splitlines()[1] == "x  1 FAILED, 2 SUCCESS  canary run -w ./examples"
    cut = [2, 1]
    assert (
        format_table(rows, width=40, cut=cut).splitlines()[1]
        == "x  1 FAILED, 2 SUCCESS  canary run -w .…"
    )
    assert format_table(rows, width=30, cut=cut).splitlines()[1] == "x  1 FAILED, 2 SUCCE…  canary…"


def test_a_sessions_own_log_is_tailed_from_its_end(tmp_path, monkeypatch):
    """--tail on a session's own canary-events.log seeks; it does not read the whole file."""
    from _canary.app.logs import SessionLog

    path = tmp_path / "canary-events.log"
    lines = [json.dumps({"msg": f"m{i}", "time": "2026-12-12 09:20:42,118"}) for i in range(50)]
    path.write_text("\n".join(lines) + "\n\nnot json\n" + lines[-1] + "\n")
    log = SessionLog(session="s", path=path)

    def whole(self):
        raise AssertionError("read the whole log")

    monkeypatch.setattr(SessionLog, "records", whole)
    records, omitted = log.tail(3)
    assert omitted and [r["msg"] for r in records] == ["m48", "m49", "m49"]
    records, omitted = log.tail(100)
    assert not omitted and len(records) == 51


def test_a_shared_log_is_tailed_after_it_is_filtered(tmp_path):
    import datetime

    from _canary.app.logs import SessionLog

    path = tmp_path / "canary.0.log"
    stamps = ["2026-12-12 09:00:00,000", "2026-12-12 10:00:00,000", "2026-12-12 11:00:00,000"]
    path.write_text("".join(json.dumps({"msg": s, "time": s}) + "\n" for s in stamps))
    log = SessionLog(
        session="s",
        path=path,
        start=datetime.datetime(2026, 12, 12, 9, 30).astimezone(),
        end=datetime.datetime(2026, 12, 12, 10, 30).astimezone(),
    )
    records, omitted = log.tail(1)
    assert [r["msg"] for r in records] == [stamps[1]] and not omitted
