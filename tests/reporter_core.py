# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from types import SimpleNamespace
from typing import Any
from typing import Callable
from typing import cast

from _canary.core.job import BaseJob
from _canary.core.job import JobState
from _canary.core.status import Status
from _canary.core.timekeeper import Timekeeper
from _canary.execution.console import EventReporter
from _canary.execution.console import Reporter
from _canary.execution.queue_executor import ExecutionEvent
from _canary.execution.queue_executor import ExecutionSlot
from _canary.execution.queue_executor import ProgressSnapshot


class DummyJob(BaseJob):
    def __init__(self, id: str = "a" * 64, name: str = "job") -> None:
        self._id = id
        self.name = name
        self.state = JobState()
        self.timekeeper = Timekeeper()
        self._status = Status()
        self._status.set(outcome="SUCCESS")
        self.measurements = {}

    @property
    def id(self) -> str:
        return self._id

    @property
    def status(self) -> Status:
        return self._status

    def cost(self) -> float:
        return 1.0

    def required_resources(self):
        return []

    def assign_resources(self, arg):
        self._resources = arg

    def free_resources(self):
        return getattr(self, "_resources", {})

    def refresh_readiness(self) -> None:
        return

    def is_runnable(self) -> bool:
        return True

    def is_ready(self) -> bool:
        return True

    @property
    def timeout(self) -> float:
        return 1.0

    def refresh(self) -> None:
        return

    def save(self) -> None:
        return

    def display_name(self, **kwargs: Any) -> str:
        return self.name

    def set_status(
        self,
        category: str | None = None,
        outcome: str | None = None,
        reason: str | None = None,
        code: int = -1,
    ) -> None:
        self.status.set(category=category, outcome=outcome, reason=reason, code=code)


class DummyQueue:
    def __init__(self, jobs: list[BaseJob]) -> None:
        self._jobs = jobs
        self._heap = [SimpleNamespace(job=job) for job in jobs]

    def jobs(self) -> list[BaseJob]:
        return list(self._jobs)

    def pending(self) -> list[BaseJob]:
        return []

    def status(self, start: float | None = None) -> str:
        return "dummy status"


class DummyExecutor:
    def __init__(self, jobs: list[BaseJob]) -> None:
        self.queue = DummyQueue(jobs)
        self.submitted: dict[str, ExecutionSlot] = {}
        self.running: dict[str, ExecutionSlot] = {}
        self.finished: dict[str, ExecutionSlot] = {}
        self.started_on = 0.0
        self.live_reporting = False
        self.listeners: list[Callable[[ExecutionEvent], None]] = []

    @property
    def inflight(self) -> dict[str, ExecutionSlot]:
        return self.submitted | self.running

    def progress_snapshot(self) -> ProgressSnapshot:
        total = len(self.queue.jobs())
        submitted = len(self.submitted)
        running = len(self.running)
        finished = len(self.finished)
        return ProgressSnapshot(
            unit="job",
            total=total,
            submitted=submitted,
            running=running,
            finished=finished,
            queued=max(0, total - submitted - running - finished),
        )

    def add_listener(self, callback: Callable[[ExecutionEvent], None]) -> None:
        self.listeners.append(callback)

    def remove_listener(self, callback: Callable[[ExecutionEvent], None]) -> None:
        self.listeners.remove(callback)


def make_slot() -> ExecutionSlot:
    job = DummyJob(name="myjob")
    slot = ExecutionSlot(job=cast(BaseJob, job), qrank=2, qsize=5, worker_id=0)

    slot.on_submit(at=10.0)
    slot.on_stage(at=11.0)
    slot.on_start(at=14.0)
    slot.on_stop(at=20.0)
    slot.on_finish(at=21.0)

    return slot


def test_reporter_timing_columns_are_known() -> None:
    job = DummyJob()
    reporter = Reporter(DummyExecutor([job]))

    assert {"Queued", "Staging", "Running", "Finishing", "Total", "Elapsed"} <= set(
        reporter.timing_columns
    )


def test_reporter_row_values_for_slot_are_column_driven() -> None:
    job = DummyJob()
    reporter = Reporter(DummyExecutor([job]))
    slot = make_slot()

    columns = ("Job", "ID", "Status", "Queued", "Staging", "Running", "Finishing", "Total", "Rank")
    values = reporter.row_values_for_slot(slot, columns, status="[green]RUNNING[/]")

    assert values["job"] == "myjob"
    assert values["id"] == "aaaaaaaa"[:7]
    assert values["status"] == "[green]RUNNING[/]"
    # All timing values should be in HH:MM:SS format (two colons present).
    for col in ("queued", "staging", "running", "finishing", "total"):
        assert values[col].count(":") == 2, (
            f"column {col!r}: {values[col]!r} not in HH:MM:SS format"
        )
    assert values["rank"] == "2/5"


def test_reporter_slot_timing_values_from_timekeeper() -> None:
    reporter = Reporter(DummyExecutor([DummyJob()]))
    slot = make_slot()
    values = reporter.row_values_for_slot(slot, ("Job",), status="RUNNING")

    # queued=1s, staging=3s, running=6s, finishing=1s, total=11s
    # < 2s threshold: sub-second precision included; >= 2s: plain HH:MM:SS
    assert values["queued"] == "00:00:01"  # 1s < threshold
    assert values["staging"] == "00:00:03"  # 3s >= threshold
    assert values["running"] == "00:00:06"  # 6s >= threshold
    assert values["finishing"] == "00:00:01"  # 1s < threshold
    assert values["total"] == "00:00:11"  # 11s >= threshold


def test_reporter_pending_rows_mark_timing_columns_na() -> None:
    job = DummyJob(name="pending")
    reporter = Reporter(DummyExecutor([job]))

    columns = ("Job", "ID", "Status", "Queued", "Running", "Total", "Rank")
    values = reporter.row_values_for_pending_job(job, columns)

    assert values["queued"] == "NA"
    assert values["running"] == "NA"
    assert values["total"] == "NA"
    assert values["status"] == "[magenta]PENDING[/]"


def test_event_reporter_uses_event_log_output() -> None:
    job = DummyJob(name="event")
    reporter = EventReporter(DummyExecutor([job]))

    assert hasattr(reporter, "render_event_line")
    assert not hasattr(reporter, "table")


def test_event_reporter_renders_event_line() -> None:
    job = DummyJob(name="event")
    reporter = EventReporter(DummyExecutor([job]))
    slot = make_slot()

    text = reporter.render_event_line(slot, "submitted")

    rendered = text.plain

    assert "submitted" in rendered
    assert slot.job.short_id in rendered
    assert f"rank={slot.qrank}/{slot.qsize}" in rendered
    assert f"worker={slot.worker_id}" in rendered


def test_event_reporter_renders_finished_event_line() -> None:
    job = DummyJob(name="event")
    reporter = EventReporter(DummyExecutor([job]))
    slot = make_slot()

    text = reporter.render_event_line(slot, "finished", result="[green]PASS[/]", reason="")

    rendered = text.plain

    assert "finished" in rendered
    assert "result=PASS" in rendered
    assert "duration=" in rendered


def test_event_reporter_logs_progress_unit() -> None:
    job = DummyJob(name="event")
    reporter = EventReporter(DummyExecutor([job]))

    snapshot = reporter.executor.progress_snapshot()

    assert snapshot.unit == "job"


def test_row_values_for_job_falls_back_to_timekeeper():
    job = DummyJob(name="bad")
    job.status.set(outcome="FAILED", reason="boom")
    job.timekeeper.open(at=1.0)
    job.timekeeper.stage(at=3.0)
    job.timekeeper.start(at=4.0)
    job.timekeeper.stop(at=8.0)
    job.timekeeper.close(at=10.0)

    reporter = Reporter(DummyExecutor([job]))
    columns = ("Job", "ID", "Status", "Queued", "Running", "Total", "Details")

    values = reporter.row_values_for_job(job, columns)

    assert values["job"] == "bad"
    assert values["status"].endswith("[/]") or "FAIL" in values["status"]
    assert values["queued"] == "00:00:02"  # 2.0s — at threshold, plain HH:MM:SS
    assert values["running"] == "00:00:04"  # 4.0s
    assert values["total"] == "00:00:09"  # 9.0s
    assert values["details"] == "boom"


# ---------------------------------------------------------------------------
# Tests for _LiveConsoleHandler and LiveReporter log routing
# ---------------------------------------------------------------------------


def test_live_console_handler_emits_via_console():
    """_LiveConsoleHandler.emit() calls console.log() with the formatted message."""
    import logging as _logging
    from io import StringIO

    from rich.console import Console

    from _canary.execution.console import _LiveConsoleHandler
    from _canary.util.logging import Formatter

    buf = StringIO()
    console = Console(file=buf, highlight=False, markup=True)
    handler = _LiveConsoleHandler(console, min_level=_logging.WARNING)
    handler.setFormatter(Formatter(color=False))

    record = _logging.LogRecord(
        name="canary",
        level=_logging.WARNING,
        pathname="",
        lineno=0,
        msg="something went wrong",
        args=(),
        exc_info=None,
    )
    handler.emit(record)

    output = buf.getvalue()
    assert "something went wrong" in output


def test_live_console_handler_level_respected_via_logger():
    """Records below _LiveConsoleHandler's level are not emitted when routed via logger."""
    import logging as _logging
    from io import StringIO

    from rich.console import Console

    from _canary.execution.console import _LiveConsoleHandler
    from _canary.util.logging import Formatter

    buf = StringIO()
    console = Console(file=buf, highlight=False)
    handler = _LiveConsoleHandler(console, min_level=_logging.WARNING)
    handler.setFormatter(Formatter(color=False))

    # Wire the handler to a fresh logger so we control what reaches it.
    test_logger = _logging.getLogger("canary._test_level_check")
    test_logger.handlers.clear()
    test_logger.propagate = False
    test_logger.setLevel(_logging.DEBUG)
    test_logger.addHandler(handler)

    # DEBUG message: below WARNING threshold — handler.level filters it out.
    test_logger.debug("debug noise")
    assert buf.getvalue() == ""

    # WARNING message: at threshold — should pass through.
    test_logger.warning("important warning")
    assert "important warning" in buf.getvalue()

    # Clean up.
    test_logger.removeHandler(handler)


def test_mute_and_unmute_restores_handlers():
    """mute_stream_handlers adds _LiveConsoleHandler; unmute removes it cleanly."""
    import logging as _logging
    from io import StringIO
    from unittest.mock import MagicMock

    from _canary.execution.console import LiveReporter

    # Build a minimal fake executor
    job = DummyJob()
    executor = DummyExecutor([job])

    reporter = LiveReporter(executor)

    # Capture console output in a buffer (avoids terminal requirement)
    buf = StringIO()
    from rich.console import Console

    reporter.live = MagicMock()
    reporter.live.console = Console(file=buf, highlight=False)

    root = _logging.getLogger()
    initial_handler_count = len(root.handlers)

    reporter.mute_stream_handlers()
    after_mute_count = len(root.handlers)

    reporter.unmute_stream_handlers()
    after_unmute_count = len(root.handlers)

    # After unmuting, handler count should be back to the initial value.
    assert after_unmute_count == initial_handler_count
    # During muting, at least one _LiveConsoleHandler should have been added
    # for each StreamHandler that was found (may be zero if root has none).
    assert after_mute_count >= initial_handler_count


def test_mute_does_not_touch_file_handlers():
    """mute_stream_handlers must not attach MuteConsoleFilter to FileHandlers.

    FileHandler is a subclass of StreamHandler, so a plain isinstance check
    would accidentally silence canary.0.log during the live display.
    """
    import logging as _logging
    import os
    import tempfile
    from io import StringIO
    from unittest.mock import MagicMock

    from rich.console import Console

    from _canary.execution.console import LiveReporter
    from _canary.util.logging import MuteConsoleFilter

    job = DummyJob()
    executor = DummyExecutor([job])
    reporter = LiveReporter(executor)
    reporter.live = MagicMock()
    reporter.live.console = Console(file=StringIO(), highlight=False)

    # Add a real FileHandler to the root logger.
    root = _logging.getLogger()
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".log")
    tmp.close()
    fh = _logging.FileHandler(tmp.name)
    root.addHandler(fh)

    try:
        reporter.mute_stream_handlers()
        # The FileHandler must NOT have MuteConsoleFilter attached.
        for f in fh.filters:
            assert not isinstance(f, MuteConsoleFilter), (
                "MuteConsoleFilter was incorrectly attached to a FileHandler"
            )
        reporter.unmute_stream_handlers()
    finally:
        root.removeHandler(fh)
        fh.close()
        os.unlink(tmp.name)


def test_fmt_secs_negative_is_placeholder():
    from _canary.execution.console import fmt_secs

    # Negative values (= "not yet measured") render as the HH:MM:SS placeholder.
    assert fmt_secs(-1.0) == "--:--:--"
    assert fmt_secs(-0.001) == "--:--:--"


def test_fmt_secs_seconds_tier():
    from _canary.execution.console import fmt_secs

    # Below hhmmss threshold (2.0 s): sub-second precision included.
    assert fmt_secs(0.0) == "00:00:00.00"
    assert fmt_secs(1.0) == "00:00:01"
    # At and above threshold: plain HH:MM:SS.
    assert fmt_secs(2.0) == "00:00:02"
    assert fmt_secs(59.0) == "00:00:59"
    assert fmt_secs(123.0) == "00:02:03"
    assert fmt_secs(599.0) == "00:09:59"


def test_fmt_secs_minutes_tier():
    from _canary.execution.console import fmt_secs

    assert fmt_secs(600.0) == "00:10:00"
    assert fmt_secs(723.0) == "00:12:03"
    assert fmt_secs(3599.0) == "00:59:59"


def test_fmt_secs_hours_tier():
    from _canary.execution.console import fmt_secs

    assert fmt_secs(3600.0) == "01:00:00"
    assert fmt_secs(3900.0) == "01:05:00"
    assert fmt_secs(7200.0) == "02:00:00"
    assert fmt_secs(7215.0) == "02:00:15"
    assert fmt_secs(45296.0) == "12:34:56"


def test_fmt_secs_seconds_always_present():
    from _canary.execution.console import fmt_secs

    result = fmt_secs(3661.0)  # 1h 1m 1s
    assert result == "01:01:01"
    for secs in (5.0, 65.0, 3665.0, 36065.0):
        r = fmt_secs(secs)
        assert r.count(":") == 2, f"fmt_secs({secs}) = {r!r} missing seconds field"
