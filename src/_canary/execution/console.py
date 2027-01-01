# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import sys
import threading
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import Protocol

from rich import box
from rich.console import Console
from rich.console import Group
from rich.live import Live
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from .. import config
from ..core.job import BaseJob
from ..core.status import Category
from ..util import logging

if TYPE_CHECKING:
    from .queue_executor import ExecutionEvent
    from .queue_executor import ExecutionSlot
    from .queue_executor import ProgressSnapshot


logger = logging.get_logger(__name__)


class ReporterQueueProtocol(Protocol):
    _heap: list[Any]

    def jobs(self) -> Sequence[BaseJob]: ...

    def pending(self) -> Sequence[BaseJob]: ...

    def status(self, start: float | None = None) -> str: ...


class ReporterExecutorProtocol(Protocol):
    submitted: dict[str, "ExecutionSlot"]
    running: dict[str, "ExecutionSlot"]
    finished: dict[str, "ExecutionSlot"]
    started_on: float

    def live_reporting(self) -> bool: ...

    @property
    def queue(self) -> ReporterQueueProtocol: ...

    @property
    def inflight(self) -> dict[str, "ExecutionSlot"]: ...

    def progress_snapshot(self) -> "ProgressSnapshot": ...

    def add_listener(self, callback: Callable[["ExecutionEvent"], None]) -> None: ...

    def remove_listener(self, callback: Callable[["ExecutionEvent"], None]) -> None: ...


class Reporter:
    metadata_columns = {"Job", "ID", "Status", "Rank", "Details"}
    timing_columns = {"Pending", "Staging", "Queued", "Running", "Finishing", "Elapsed", "Total"}

    def __init__(
        self, executor: ReporterExecutorProtocol, live_columns: str | Sequence[str] | None = None
    ) -> None:
        self.executor = executor
        style = config.get("console_style") or {}
        self.namefmt = style.get("name", "short")

        self.live_columns: tuple[str, ...]
        if live_columns is not None:
            self.live_columns = self.expand_column_name_shortcuts(list(live_columns))
        elif "live_columns" in style:
            self.live_columns = self.expand_column_name_shortcuts(
                [col.strip() for col in style["live_columns"].split(",")]
            )
        else:
            self.live_columns = ("Job", "ID", "Status", "Running", "Rank")
        self.validate_columns(self.live_columns)

        self.final_columns: tuple[str, ...]
        if "final_columns" in style:
            self.final_columns = tuple(col.strip() for col in style["final_columns"].split(","))
        else:
            self.final_columns = ("Job", "ID", "Status", "Total", "Details")
        self.validate_columns(self.final_columns)

    def poll(self) -> None:
        pass

    def job_time_for_column(self, job: BaseJob, column: str) -> float:
        """
        Return persisted timing for a finished job.

        """
        tk = job.timekeeper
        match column:
            case "Pending" | "Queued":
                return tk.pending(live=True)
            case "Staging" | "Startup":
                return tk.staging(live=True)
            case "Running":
                return tk.running(live=True)
            case "Finishing" | "Teardown":
                return tk.finishing(live=True)
            case "Total":
                return tk.total(live=True)
            case "Elapsed":
                return tk.elapsed(live=True)
        return -1.0

    def row_values_for_slot(
        self, slot: "ExecutionSlot", columns: tuple[str, ...], *, status: str, details: str = ""
    ) -> dict[str, str]:
        values: dict[str, str] = {
            "job": slot.job.display_name(style="rich", resolve=self.namefmt == "long"),
            "id": slot.job.short_id,
            "status": status,
            "rank": f"{slot.qrank}/{slot.qsize}",
            "details": details,
        }

        for column in self.timing_columns:
            values[column.lower()] = fmt_secs(self.job_time_for_column(slot.job, column))

        return values

    def row_values_for_job(
        self, job: BaseJob, columns: tuple[str, ...], *, details: str | None = None
    ) -> dict[str, str]:
        values: dict[str, str] = {
            "job": job.display_name(style="rich", resolve=self.namefmt == "long"),
            "id": job.short_id,
            "status": job.status.display_name(style="rich"),
            "rank": "",
            "details": details if details is not None else escape(job.status.reason or ""),
        }

        for column in self.timing_columns:
            values[column.lower()] = fmt_secs(self.job_time_for_column(job, column))

        return values

    def row_values_for_pending_job(self, job: BaseJob, columns: tuple[str, ...]) -> dict[str, str]:
        values: dict[str, str] = {
            "job": job.display_name(style="rich", resolve=self.namefmt == "long"),
            "id": job.short_id,
            "status": "[magenta]PENDING[/]",
            "rank": "",
            "details": "",
        }

        for column in self.timing_columns:
            values[column.lower()] = "NA"

        return values

    def add_table_row_from_values(
        self, table: Table, columns: tuple[str, ...], values: dict[str, str]
    ) -> None:
        table.add_row(*(values.get(name.lower(), "") for name in columns))

    def format_row_values(self, columns: tuple[str, ...], values: dict[str, str]) -> list[str]:
        return [values.get(name.lower(), "") for name in columns]

    def validate_columns(self, columns: tuple[str, ...]) -> None:
        for col in columns:
            if col in self.metadata_columns:
                continue
            if col in self.timing_columns:
                continue
            # Any other valid identifier-like label is treated as a timing phase.
            normalized = col.replace("_", "").replace("-", "")
            if not normalized.isalnum():
                raise ValueError(f"Illegal column name: {col!r}")

    def add_table_columns(self, table: Table, columns: tuple[str, ...]) -> None:
        for name in columns:
            kwds: dict[str, Any] = {}

            if name == "Job":
                kwds["overflow"] = "fold"
            elif name == "Details":
                kwds["overflow"] = "ellipsis"
            elif name in self.timing_columns:
                kwds["justify"] = "right"
            elif name == "Rank":
                kwds["justify"] = "right"

            table.add_column(name, **kwds)

    def add_table_row(self, table: Table, columns: tuple[str, ...], **kwargs: str) -> None:
        row: list[str] = []
        for name in columns:
            row.append(kwargs.get(name.lower(), ""))
        table.add_row(*row)

    def final_table(self, footer_text: str = "") -> Group:
        """Build and return the final-results Rich renderable.

        Delegates to the module-level :func:`build_final_table` helper so the
        same rendering logic is accessible from the end-of-session summary
        hook without needing a live executor reference.

        Args:
            footer_text: Optional summary line to show below the table.
                Defaults to an empty string (no footer row).
        """
        jobs = self.executor.queue.jobs()
        return build_final_table(
            jobs, columns=self.final_columns, namefmt=self.namefmt, footer_text=footer_text
        )

    def expand_column_name_shortcuts(self, args: Sequence[str]) -> tuple[str, ...]:
        column_names: list[str] = []
        for arg in args:
            match arg.lower():
                case "j" | "job":
                    column_names.append("Job")
                case "i" | "id":
                    column_names.append("ID")
                case "x" | "status":
                    column_names.append("Status")
                case "w" | "rank":
                    column_names.append("Rank")
                case "d" | "details":
                    column_names.append("Details")
                case "p" | "pending":
                    column_names.append("Pending")
                case "s" | "staging":
                    column_names.append("Staging")
                case "q" | "queued":
                    column_names.append("Queued")
                case "r" | "running":
                    column_names.append("Running")
                case "f" | "finishing":
                    column_names.append("Finishing")
                case "e" | "elapsed":
                    column_names.append("Elapsed")
                case "t" | "total":
                    column_names.append("Total")
                case _:
                    raise ValueError(f"Unknown column name: {arg}")
        return tuple(column_names)


#: The order results tables list jobs in: what went wrong first, what passed last.
CATEGORY_ORDER = (Category.FAIL, Category.ABORTED, Category.NOTRUN, Category.NONE, Category.PASS)
#: At most this many jobs of a category are listed where the rest are only counted.
MAX_PER_CATEGORY = 10


def omitted_note(n: int, category: Category, command: str) -> str:
    """The Details, in Rich markup, of the row standing for *n* jobs of *category* that were
    left out; *command* lists them."""
    return (
        f"[dim]{n} more {category.value} job{'s' if n != 1 else ''}"
        f" — run [italic]{escape(command)}[/] for the full list[/]"
    )


def build_final_table(
    jobs: Sequence[BaseJob],
    *,
    columns: tuple[str, ...] = ("Job", "ID", "Status", "Total", "Details"),
    namefmt: str = "short",
    footer_text: str = "",
) -> Group:
    """Build the post-session results table as a Rich :class:`~rich.console.Group`.

    This is a pure function that depends only on the completed job list; it does
    not require access to the executor or queue.  Both :class:`Reporter` (via its
    :meth:`~Reporter.final_table` wrapper) and the end-of-session summary
    call this function so the rendering logic lives in exactly one place.

    Jobs are grouped by status category in a fixed order (FAIL → ABORTED → NOTRUN →
    NONE → PASS) so failures are always visible at the top.  Within each category
    the list order (== execution/finish order) is preserved.  At most
    :data:`MAX_PER_CATEGORY` rows are shown per category; when the group is larger an
    ellipsis row notes how many were omitted and the ``canary status`` command that lists them.

    Args:
        jobs: Completed (or partially completed) job objects.
        columns: Tuple of column names to include in the table.
        namefmt: ``"short"`` or ``"long"`` — passed to :meth:`BaseJob.display_name`.
        footer_text: Optional one-line summary to render below the table.  An
            empty string suppresses the footer row.

    Returns:
        A Rich :class:`~rich.console.Group` containing the table and (optionally)
        the footer row.
    """
    from collections import defaultdict

    # ---- timing column helper (mirrors Reporter.job_time_for_column) ----
    _timing_columns = Reporter.timing_columns

    def _job_time(job: BaseJob, column: str) -> float:
        tk = job.timekeeper
        match column:
            case "Pending" | "Queued":
                return tk.pending(live=True)
            case "Staging" | "Startup":
                return tk.staging(live=True)
            case "Running":
                return tk.running(live=True)
            case "Finishing" | "Teardown":
                return tk.finishing(live=True)
            case "Total":
                return tk.total(live=True)
            case "Elapsed":
                return tk.elapsed(live=True)
        return -1.0

    def _row_values(job: BaseJob) -> dict[str, str]:
        values: dict[str, str] = {
            "job": job.display_name(style="rich", resolve=namefmt == "long"),
            "id": job.short_id,
            "status": job.status.display_name(style="rich"),
            "rank": "",
            "details": escape(job.status.reason or ""),
        }
        for col in _timing_columns:
            values[col.lower()] = fmt_secs(_job_time(job, col))
        return values

    def _add_columns(table: Table) -> None:
        for name in columns:
            kwds: dict[str, Any] = {}
            if name == "Job":
                kwds["overflow"] = "fold"
            elif name == "Details":
                kwds["overflow"] = "ellipsis"
            elif name in _timing_columns:
                kwds["justify"] = "right"
            elif name == "Rank":
                kwds["justify"] = "right"
            table.add_column(name, **kwds)

    # ---- build the grouped table ----
    by_category: dict = defaultdict(list)
    for job in jobs:
        by_category[job.status.category].append(job)

    table = Table(expand=False, box=box.SQUARE)
    _add_columns(table)

    for category in CATEGORY_ORDER:
        group = by_category.get(category, [])
        if not group:
            continue
        shown = group[:MAX_PER_CATEGORY]
        remainder = len(group) - len(shown)
        for job in shown:
            vals = _row_values(job)
            table.add_row(*(vals.get(col.lower(), "") for col in columns))
        if remainder:
            ellipsis_vals: dict[str, str] = {col.lower(): "" for col in columns}
            ellipsis_vals["job"] = "..."
            # canary status limits only the jobs that passed.
            command = "canary status"
            if category is Category.PASS:
                command += " --outcome all"
            ellipsis_vals["details"] = omitted_note(remainder, category, command)
            table.add_row(*(ellipsis_vals.get(col.lower(), "") for col in columns))

    if footer_text:
        footer = Table(expand=True, show_header=False, box=None)
        footer.add_column("stats")
        footer.add_row(footer_text)
        return Group(table, footer)

    return Group(table)


class _LiveConsoleHandler(logging.builtin_logging.Handler):
    """Logging handler that writes records through a Rich ``Console``.

    Installed by :class:`LiveReporter` in place of the normal stream handlers
    while the live table is active.  Rich's ``Console.log()`` knows to print
    *above* (i.e. before rewinding) the live display, so warnings and
    diagnostics appear in-scroll rather than being hidden or corrupting the
    table.

    Only records at or above *min_level* are forwarded; records below that
    threshold (e.g. DEBUG during a default-INFO run) are silently dropped,
    preserving the behaviour of the original stream handler's level filter.
    """

    def __init__(self, console: Console, min_level: int) -> None:
        super().__init__(level=min_level)
        self._console = console

    def emit(self, record: logging.builtin_logging.LogRecord) -> None:
        try:
            # Reuse the canary Formatter to get the colored level prefix.
            msg = self.format(record)
            self._console.log(msg, markup=True, highlight=False)
        except Exception:  # nosec B110
            self.handleError(record)


class LiveReporter(Reporter):
    def __init__(self, executor: ReporterExecutorProtocol, **kwargs: Any) -> None:
        super().__init__(executor, **kwargs)
        console = Console(file=sys.stdout, force_terminal=True, emoji=False)
        self.live = Live(refresh_per_second=1, console=console, transient=True, auto_refresh=False)
        self._filter = logging.MuteConsoleFilter()
        self._stream_handlers: list[logging.builtin_logging.StreamHandler] = []
        self._live_handlers: list[_LiveConsoleHandler] = []
        self._stop = threading.Event()
        self.refresh_interval = 0.25

    def __enter__(self):
        self.mute_stream_handlers()
        self.live.__enter__()
        self._thread = threading.Thread(target=self._refresh, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.live.update(self.dynamic_table(), refresh=True)
        self._stop.set()
        self._thread.join()
        self.live.__exit__(exc_type, exc, tb)
        self.unmute_stream_handlers()

    def mute_stream_handlers(self) -> None:
        """Replace terminal stream handlers with Rich-aware equivalents.

        For each **terminal** ``StreamHandler`` found on the canary and root
        loggers (file handlers are explicitly excluded — see below):

        1. Attach the ``MuteConsoleFilter`` to silence its normal output
           (prevents raw text from leaking around the live display).
        2. Install a ``_LiveConsoleHandler`` on the *same logger* that routes
           records through ``live.console.log()``, which Rich renders above the
           live table without corrupting it.

        The pairing is recorded so :meth:`unmute_stream_handlers` can undo both
        operations in the right order.

        .. note::
            ``logging.FileHandler`` is a subclass of ``logging.StreamHandler``
            in the stdlib, so it would match a plain ``isinstance`` check.  We
            skip file handlers explicitly so that ``canary.0.log`` continues to
            receive all log records unmodified throughout the run — only the
            terminal (stderr/stdout) stream is redirected through Rich.
        """
        for logger_name in (logging.root_log_name, ""):
            root = logging.builtin_logging.getLogger(logger_name)
            for h in root.handlers:
                # Only intercept pure stream (terminal) handlers — NOT file
                # handlers.  FileHandler is a subclass of StreamHandler, so
                # we must explicitly exclude it to ensure log records continue
                # flowing to canary.0.log unmodified during the live display.
                if isinstance(h, logging.builtin_logging.FileHandler):
                    continue
                if not isinstance(h, logging.builtin_logging.StreamHandler):
                    continue
                # 1. Silence the original handler.
                h.addFilter(self._filter)
                h.flush()
                self._stream_handlers.append(h)
                # 2. Add a Rich-aware handler at the same level.
                rich_h = _LiveConsoleHandler(self.live.console, h.level)
                # Copy the canary formatter so the level prefix/colour is preserved.
                if h.formatter is not None:
                    rich_h.setFormatter(h.formatter)
                root.addHandler(rich_h)
                self._live_handlers.append(rich_h)

    def unmute_stream_handlers(self) -> None:
        """Restore the original stream handlers and remove Rich-aware ones."""
        for h in self._stream_handlers:
            h.removeFilter(self._filter)
        self._stream_handlers.clear()

        for logger_name in (logging.root_log_name, ""):
            root = logging.builtin_logging.getLogger(logger_name)
            for rich_h in self._live_handlers:
                root.removeHandler(rich_h)
        self._live_handlers.clear()

    def _refresh(self) -> None:
        while not self._stop.is_set():
            if self.executor.inflight:
                self.live.update(self.dynamic_table(), refresh=True)
            self._stop.wait(self.refresh_interval)

    def dynamic_table(self) -> Group:
        xtor = self.executor
        now = time.time()

        # ---- Footer ----
        text = xtor.queue.status(start=xtor.started_on)
        footer = Table(expand=True, show_header=False, box=None)
        footer.add_column("stats")
        footer.add_row(text)

        # ---- Main Table ----
        table = Table(expand=False, box=box.SQUARE)
        self.add_table_columns(table, self.live_columns)

        max_rows = 30
        rows_used = 0

        # ---------------------------------------------------------
        # 1) FINISHED (recent only, time-decay)
        # ---------------------------------------------------------
        decay_window = 8.0  # seconds to keep finished visible
        max_finished = 5  # hard cap

        recent_finished = [
            s for s in xtor.finished.values() if now - s.job.timekeeper._stopped < decay_window
        ]
        recent_finished.sort(key=lambda s: s.job.timekeeper._stopped, reverse=True)
        for slot in recent_finished[:max_finished]:
            if rows_used >= max_rows:
                break

            values = self.row_values_for_slot(
                slot,
                self.live_columns,
                status=slot.job.status.display_name(style="rich"),
                details=escape(slot.job.status.reason or ""),
            )
            self.add_table_row_from_values(table, self.live_columns, values)
            rows_used += 1

        # ---------------------------------------------------------
        # 2) RUNNING (longest-running first for stability)
        # ---------------------------------------------------------
        running = sorted(
            xtor.running.values(), key=lambda s: s.job.timekeeper.total(), reverse=True
        )
        for slot in running:
            if rows_used >= max_rows:
                break

            values = self.row_values_for_slot(slot, self.live_columns, status="[green]RUNNING[/]")
            self.add_table_row_from_values(table, self.live_columns, values)
            rows_used += 1

        # ---------------------------------------------------------
        # 3) SUBMITTED
        # ---------------------------------------------------------
        submitted = sorted(xtor.submitted.values(), key=lambda s: s.qrank)

        for slot in submitted:
            if rows_used >= max_rows:
                break

            values = self.row_values_for_slot(slot, self.live_columns, status="[cyan]SUBMITTED[/]")
            self.add_table_row_from_values(table, self.live_columns, values)
            rows_used += 1

        # ---------------------------------------------------------
        # 4) PENDING
        # ---------------------------------------------------------
        if rows_used < max_rows:
            for job in xtor.queue.pending():
                if rows_used >= max_rows:
                    break

                values = self.row_values_for_pending_job(job, self.live_columns)
                self.add_table_row_from_values(table, self.live_columns, values)
                rows_used += 1

        if not table.row_count:
            return Group("")

        return Group(table, footer)


class EventReporter(Reporter):
    def __init__(self, executor: ReporterExecutorProtocol) -> None:
        super().__init__(executor)

        self.debug = bool(config.get("debug"))

        style = config.get("console_style") or {}
        self.progress_interval = float(style.get("progress_interval", 60.0))
        self._last_progress = 0.0

    def __enter__(self):
        self.executor.add_listener(self.on_event)
        self.log_progress(force=True)
        return self

    def __exit__(self, exc_type, exc, tb):
        self.log_progress(force=True)
        self.executor.remove_listener(self.on_event)

    def poll(self) -> None:
        self.log_progress()

    def render_event_line(
        self, slot: "ExecutionSlot", event: str, *, result: str = "", reason: str = ""
    ) -> Text:
        fields = [f"rank={slot.qrank}/{slot.qsize}", f"worker={slot.worker_id}"]

        if event == "finished":
            fields.append(f"duration={fmt_secs(slot.job.timekeeper.total(live=True))}")

        if result:
            plain_result = Text.from_markup(result).plain
            fields.append(f"result={plain_result}")

        if reason:
            fields.append(f"reason={reason}")

        line = (
            f"{fmt_clock()}  "
            f"{slot.job.identity_label():<5} "
            f"{slot.job.short_id:<7}  "
            f"{event:<10} "
            f"{' '.join(fields)}"
        )

        return Text(line)

    def on_event(self, event: "ExecutionEvent") -> None:
        slot = event.slot
        if slot is None:
            return
        match event.name:
            case "job_submitted":
                self.on_job_submit(slot)
            case "job_staged":
                self.on_job_stage(slot)
            case "job_started":
                self.on_job_start(slot)
            case "job_stopped":
                self.on_job_stop(slot)
            case "job_updated":
                self.on_job_update(slot, detail=event.payload.get("detail", ""))
            case "job_finished":
                self.on_job_finish(slot)
            case _:
                return

    def on_job_submit(self, slot: "ExecutionSlot") -> None:
        self.log_event(slot, "submitted")

    def on_job_stage(self, slot: "ExecutionSlot") -> None:
        if self.debug:
            self.log_event(slot, "staging")

    def on_job_start(self, slot: "ExecutionSlot") -> None:
        self.log_event(slot, "started")

    def on_job_stop(self, slot: "ExecutionSlot") -> None:
        if self.debug:
            self.log_event(slot, "finalizing")

    def on_job_update(self, slot: "ExecutionSlot", *, detail: Any = "") -> None:
        self.log_event(slot, "updated", detail=str(detail) if detail else "")

    def on_job_finish(self, slot: "ExecutionSlot") -> None:
        self.log_event(
            slot, "finished", result=slot.job.result_label(), reason=slot.job.status.reason or ""
        )

    def log_event(
        self,
        slot: "ExecutionSlot",
        event: str,
        *,
        result: str = "",
        reason: str = "",
        detail: str = "",
    ) -> None:
        text = self.render_event_line(slot, event, result=result, reason=reason)
        if detail:
            text.append(f" {detail}")
        logger.info(escape(text.plain), extra={"prefix": ""})

    def log_progress(self, *, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_progress < self.progress_interval:
            return

        self._last_progress = now

        progress = self.executor.progress_snapshot()

        status_counts = self.finished_status_counts()

        status_text = " ".join(f"{name}={count}" for name, count in sorted(status_counts.items()))

        fields = [
            f"unit={progress.unit}",
            f"done={progress.finished}/{progress.total}",
            f"running={progress.running}",
            f"submitted={progress.submitted}",
            f"queued={progress.queued}",
        ]

        if status_text:
            fields.append(status_text)

        logger.info(f"{fmt_clock()}  progress       {' '.join(fields)}", extra={"prefix": ""})

    def finished_status_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}

        for slot in self.executor.finished.values():
            status = Text.from_markup(slot.job.status.display_name(style="rich")).plain
            key = status.split(" ", 1)[0].lower()
            counts[key] = counts.get(key, 0) + 1

        return counts


def fmt_secs(x: float) -> str:
    """Format a duration in seconds as ``HH:MM:SS``.

    Uses :func:`_canary.util.time.hhmmss` so the seconds field is always
    present at every magnitude — a monotonically-ticking seconds digit is
    the cheapest liveness signal for a running job and must never be dropped.

    Negative inputs (used internally to signal "not yet measured") render as
    ``"--:--:--"``.
    """
    from _canary.util.time import hhmmss

    return hhmmss(None if x < 0 else x, threshold=1)


def fmt_clock(at: float | None = None) -> str:
    now = time.time() if at is None else at
    return time.strftime("%H:%M:%S", time.localtime(now)) + f".{int((now % 1.0) * 100):02d}"
