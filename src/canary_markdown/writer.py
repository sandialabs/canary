# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Markdown rendering of Canary jobs, updated in place across runs."""

import dataclasses
import json
import os
from pathlib import Path
from typing import Any
from typing import TextIO

import canary

logger = canary.get_logger(__name__)

MANIFEST = "manifest.json"


@dataclasses.dataclass
class MarkdownReportRequest:
    jobs: list[canary.Job]
    output_dir: Path
    #: The notes on each job, by its ID, oldest first.
    notes: dict[str, list[dict[str, Any]]] = dataclasses.field(default_factory=dict)
    #: The notes elsewhere that refer to each job, by its ID, oldest first.
    mentions: dict[str, list[dict[str, Any]]] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class MarkdownReportRecord:
    id: str
    name: str
    display_name: str
    status: str
    group: str
    code: int
    reason: str
    duration: float
    session: str | None
    workspace: str
    page: str

    @classmethod
    def from_job(cls, job: canary.Job, reporter: "MarkdownReporter") -> "MarkdownReportRecord":
        return cls(
            id=job.id,
            name=job.name,
            display_name=job.display_name(),
            status=job.status.outcome.name,
            group=reporter.report_group(job),
            code=job.status.code,
            reason=job.status.reason or "",
            duration=job.timekeeper.duration(),
            session=job.workspace.session,
            workspace=str(job.workspace.dir),
            page=f"{job.id}.md",
        )


class MarkdownReporter:
    group_order = ("Not Run", "Timeout", "Fail", "Diff", "Pass", "Invalid", "Cancelled")

    def write(self, request: MarkdownReportRequest) -> Path:
        """Update a Markdown report in place and return its entry point."""
        final_dir = request.output_dir
        canary.filesystem.mkdirp(final_dir)

        records = load_manifest(final_dir)
        reported = set(records) | {job.id for job in request.jobs}

        for job in request.jobs:
            record = MarkdownReportRecord.from_job(job, self)
            records[job.id] = record

            page = final_dir / record.page
            tmp = page.with_name(f".{page.name}.tmp-{os.getpid()}")
            try:
                with open(tmp, "w") as fh:
                    self.generate_case_file(
                        job,
                        fh,
                        notes=request.notes.get(job.id, []),
                        mentions=request.mentions.get(job.id, []),
                        reported=reported,
                    )
                os.replace(tmp, page)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise

        save_manifest(final_dir, records)
        self.write_index_files(records, md_dir=final_dir)

        entrypoint = final_dir / "index.md"
        return entrypoint

    def write_index_files(self, records: dict[str, MarkdownReportRecord], *, md_dir: Path) -> None:
        all_records = list(records.values())

        totals: dict[str, list[MarkdownReportRecord]] = {}
        for record in all_records:
            totals.setdefault(record.group, []).append(record)

        index = md_dir / "index.md"
        tmp = index.with_name(f".{index.name}.tmp-{os.getpid()}")

        try:
            with open(tmp, "w") as fh:
                self.generate_index_records(
                    all_records, totals=totals, md_dir=md_dir, index=index, fh=fh
                )
            os.replace(tmp, index)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        for group in self.group_order:
            file = md_dir / f"{''.join(group.split())}.md"
            group_records = totals.get(group, [])
            if group_records:
                self.write_group_index_records(group_records, file=file, md_dir=md_dir)
            else:
                file.unlink(missing_ok=True)

        total_file = md_dir / "Total.md"
        self.write_all_tests_index_records(totals, file=total_file, md_dir=md_dir)

    def generate_case_file(
        self,
        job: canary.Job,
        fh: TextIO,
        *,
        notes: list[dict[str, Any]] | None = None,
        mentions: list[dict[str, Any]] | None = None,
        reported: set[str] | None = None,
    ) -> None:
        fh.write(f"# {escape_markdown_text(job.display_name())}\n\n")
        self.render_test_info_table(job, fh)
        self.render_notes(notes or [], fh)
        self.render_mentions(mentions or [], fh, reported=reported or set())
        self.render_measurements(job, fh)
        fh.write("## Test output\n\n")

        output = job.read_output()
        fence = code_fence_for(output)
        fh.write(f"{fence}console\n")
        fh.write(output)
        if output and not output.endswith("\n"):
            fh.write("\n")
        fh.write(f"{fence}\n\n")

    def render_notes(self, notes: list[dict[str, Any]], fh: TextIO) -> None:
        """The notes on the job, oldest first, each under its date, author and run's session."""
        if not notes:
            return
        fh.write("## Notes\n\n")
        for note in notes:
            fh.write(f"**{escape_markdown_text(note_heading(note))}**\n\n")
            fence = code_fence_for(note["text"])
            fh.write(f"{fence}text\n{note['text'].rstrip(chr(10))}\n{fence}\n\n")

    def render_mentions(
        self, mentions: list[dict[str, Any]], fh: TextIO, *, reported: set[str]
    ) -> None:
        """The notes elsewhere that refer to the job, oldest first; one on a job in the report
        links to its page."""
        if not mentions:
            return
        fh.write("## Mentioned in\n\n")
        for mention in mentions:
            note = mention["note"]
            owner = escape_markdown_text(owner_label(note))
            if note["on"] == "job" and note["on_id"] in reported:
                owner = f"[{escape_link_text(owner_label(note))}]({escape_link_target(note['on_id'] + '.md')})"
            also = " (ambiguous)" if mention.get("ambiguous") else ""
            fh.write(f"**{escape_markdown_text(note_heading(note))}**, on {owner}{also}\n\n")
            fence = code_fence_for(note["text"])
            fh.write(f"{fence}text\n{note['text'].rstrip(chr(10))}\n{fence}\n\n")

    def render_measurements(self, job: canary.Job, fh: TextIO) -> None:
        if not job.measurements.data:
            return
        text = json.dumps(canary.serialize(job.measurements.data, strict=True), indent=2)
        fence = code_fence_for(text)
        fh.write(f"## Measurements\n\n{fence}json\n{text}\n{fence}\n\n")

    def render_test_info_table(self, job: canary.Job, fh: TextIO) -> None:
        info: dict[str, str] = {
            "Status": job.status.outcome.name,
            "Exit code": str(job.status.code),
            "ID": str(job.id),
            "Location": str(job.workspace.dir),
            "Duration": f"{job.timekeeper.duration():.4f}",
        }

        if job.status.reason:
            info["Reason"] = job.status.reason

        fh.write("| | |\n")
        fh.write("| --- | --- |\n")
        for key, val in info.items():
            fh.write(f"| **{escape_table_cell(key)}** | {escape_table_cell(val)} |\n")
        fh.write("\n")

    def generate_index_records(
        self,
        records: list[MarkdownReportRecord],
        *,
        totals: dict[str, list[MarkdownReportRecord]],
        md_dir: Path,
        index: Path,
        fh: TextIO,
    ) -> None:
        fh.write("# Canary Summary\n\n")
        fh.write(
            "| Site | Project | Not Run | Timeout | Fail | Diff | Pass | Invalid | Cancelled | Total |\n"
        )
        fh.write("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n")

        fh.write(f"| {escape_table_cell(os.uname().nodename)} ")
        fh.write(f"| {escape_table_cell(str(canary.config.get('cmake:project') or ''))} ")

        for group in self.group_order:
            group_records = totals.get(group, [])
            if not group_records:
                fh.write("| 0 ")
                continue

            file = md_dir / f"{''.join(group.split())}.md"
            relpath = os.path.relpath(file, index.parent)
            fh.write(f"| [{len(group_records)}]({escape_link_target(relpath)}) ")

        total_file = md_dir / "Total.md"
        relpath = os.path.relpath(total_file, index.parent)
        fh.write(f"| [{len(records)}]({escape_link_target(relpath)}) |\n")

    def report_group(self, job: canary.Job) -> str:
        outcome = job.status.outcome.name

        if outcome == "NONE":
            return "Not Run"
        if outcome in {"SUCCESS", "XFAIL", "XDIFF", "PASS_WITH_ERRORS"}:
            return "Pass"
        if outcome == "TIMEOUT":
            return "Timeout"
        if outcome == "DIFFED":
            return "Diff"
        if outcome in {"FAILED", "ERROR", "BROKEN"}:
            return "Fail"
        if outcome == "INVALID":
            return "Invalid"
        if outcome in {"CANCELLED", "INTERRUPTED"}:
            return "Cancelled"
        if outcome in {"SKIPPED", "BLOCKED"}:
            return "Not Run"

        return outcome.title()

    def write_group_index_records(
        self, records: list[MarkdownReportRecord], *, file: Path, md_dir: Path
    ) -> None:
        tmp = file.with_name(f".{file.name}.tmp-{os.getpid()}")
        try:
            with open(tmp, "w") as fh:
                self.generate_group_index_records(records, file=file, md_dir=md_dir, fh=fh)
            os.replace(tmp, file)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def generate_group_index_records(
        self, records: list[MarkdownReportRecord], *, file: Path, md_dir: Path, fh: TextIO
    ) -> None:
        group = records[0].group

        fh.write(f"# {escape_markdown_text(group)} Summary\n\n")
        fh.write("| Test | ID | Duration | Status |\n")
        fh.write("| --- | --- | --- | --- |\n")

        for record in sorted(records, key=lambda r: r.name.lower()):
            link = self.record_link(from_file=file, md_dir=md_dir, record=record)
            duration = f"{record.duration:.2f}"
            fh.write(
                f"| {link} | {escape_table_cell(record.id)} | "
                f"{escape_table_cell(duration)} | {escape_table_cell(record.status)} |\n"
            )

        fh.write("\n")

    def write_all_tests_index_records(
        self, totals: dict[str, list[MarkdownReportRecord]], *, file: Path, md_dir: Path
    ) -> None:
        tmp = file.with_name(f".{file.name}.tmp-{os.getpid()}")
        try:
            with open(tmp, "w") as fh:
                self.generate_all_tests_index_records(totals, file=file, md_dir=md_dir, fh=fh)
            os.replace(tmp, file)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def generate_all_tests_index_records(
        self, totals: dict[str, list[MarkdownReportRecord]], *, file: Path, md_dir: Path, fh: TextIO
    ) -> None:
        fh.write("# Test Results\n\n")
        fh.write("| Test | ID | Duration | Status |\n")
        fh.write("| --- | --- | --- | --- |\n")

        for group in self.group_order:
            for record in sorted(totals.get(group, []), key=lambda r: r.duration):
                link = self.record_link(from_file=file, md_dir=md_dir, record=record)
                duration = f"{record.duration:.2f}"
                fh.write(
                    f"| {link} | {escape_table_cell(record.id)} | "
                    f"{escape_table_cell(duration)} | {escape_table_cell(record.status)} |\n"
                )

        fh.write("\n")

    def record_link(self, *, from_file: Path, md_dir: Path, record: MarkdownReportRecord) -> str:
        target = md_dir / record.page
        relpath = os.path.relpath(target, from_file.parent)
        return f"[{escape_link_text(record.display_name)}]({escape_link_target(relpath)})"


def load_manifest(report_dir: Path) -> dict[str, MarkdownReportRecord]:
    path = report_dir / MANIFEST
    if not path.exists():
        return {}

    data = json.loads(path.read_text())
    records: dict[str, MarkdownReportRecord] = {}
    for job_id, row in data.items():
        records[job_id] = MarkdownReportRecord(**row)
    return records


def save_manifest(report_dir: Path, records: dict[str, MarkdownReportRecord]) -> None:
    path = report_dir / MANIFEST
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")

    data = {job_id: dataclasses.asdict(record) for job_id, record in records.items()}
    try:
        with open(tmp, "w") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def escape_table_cell(value: str) -> str:
    return (
        str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>").replace("\r", "")
    )


def escape_markdown_text(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", " ")


def escape_link_text(value: str) -> str:
    return str(value).replace("[", "\\[").replace("]", "\\]").replace("\n", " ")


def escape_link_target(value: str) -> str:
    return str(value).replace(" ", "%20").replace(")", "%29")


def code_fence_for(text: str) -> str:
    longest = 0
    current = 0

    for ch in text:
        if ch == "`":
            current += 1
            longest = max(longest, current)
        else:
            current = 0

    return "`" * max(3, longest + 1)


def job_notes(jobs: list[canary.Job]) -> dict[str, list[dict[str, Any]]]:
    """The notes on each of *jobs*, by ID, from their workspace; none if it cannot be read."""
    if not jobs:
        return {}
    try:
        workspace = canary.Workspace.load(jobs[0].workspace.root)
        return workspace.job_notes([job.id for job in jobs])
    except Exception as e:
        logger.warning(f"The report leaves out the jobs' notes: {e}")
        return {}


def note_heading(note: dict[str, Any]) -> str:
    """Who wrote *note* and when: ``2026-12-26 08:54  ann  (session ...)``."""
    date = str(note.get("date") or "").replace("T", " ")[:16]
    session = f"  (session {note['session']})" if note.get("session") else ""
    return f"{date}  {note.get('author', '')}{session}"


def job_mentions(jobs: list[canary.Job]) -> dict[str, list[dict[str, Any]]]:
    """The notes elsewhere that refer to each of *jobs*, by ID; none if they cannot be read."""
    if not jobs:
        return {}
    try:
        workspace = canary.Workspace.load(jobs[0].workspace.root)
        return workspace.job_mentions([job.id for job in jobs])
    except Exception as e:
        logger.warning(f"The report leaves out the notes that mention the jobs: {e}")
        return {}


def owner_label(note: dict[str, Any]) -> str:
    """What *note* is on: ``job 3f1c9a2``, ``epic e-91c04aa`` or ``session NAME``."""
    on, id = note.get("on", ""), str(note.get("on_id", ""))
    return f"{on} {id[:7] if on == 'job' else id}"
