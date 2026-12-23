# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary study``: named collections of tags, jobs and other studies."""

import argparse
import datetime
import json
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import NamedTuple

import canary

if TYPE_CHECKING:
    from _canary.app.annotate import AnnotateOptions
    from _canary.app.pathspec import SpecIdsRequest

DIRECTORY = "var/lib/study"
WORST_FIRST = ("FAIL", "ABORTED", "NOTRUN", "NONE", "PASS")


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(StudyCommand())


@canary.hookimpl
def canary_capabilities() -> dict[str, Any] | None:
    return canary.load_query_data("canary_study.data", "capabilities.json")


@canary.hookimpl
def canary_skills() -> dict[str, Any] | None:
    return canary.load_query_data("canary_study.data", "skills.json")


@canary.hookimpl
def canary_resolve_pathspec(
    item: str, workspace: canary.Workspace | None
) -> "SpecIdsRequest | None":
    from _canary.app.pathspec import SpecIdsRequest

    if workspace is None or not is_study(workspace, item):
        return None
    ids = job_ids(workspace, item)
    if not ids:
        raise ValueError(f"study {item!r} holds no jobs")
    return SpecIdsRequest(value=sorted(ids))


class StudyCommand(canary.CanarySubcommand):
    name = "study"
    group = "results"
    description = "Collect tags and jobs into a study (experimental)"
    epilog = """\
examples:
  canary study create ASB -m 'Find what forms the plug' baseline synthetic_heating
  canary study add ASB subgrid
  canary study remove ASB subgrid
  canary study annotate ASB -r note text='Softening is enough' -m plug_velocity=355
  canary study describe ASB
  canary run ASB

A member is a tag, a job (its ID or full name) or another study.  A tag stands for the jobs it
has now.  To use a path, pattern or keyword, tag it first.
"""

    def setup_parser(self, parser: canary.Parser) -> None:
        from _canary.cli.annotate import parse_measurement
        from _canary.cli.options import Merge
        from _canary.cli.options import argument_type

        sub = parser.add_subparsers(dest="subcommand", metavar="COMMAND", required=True)
        p = sub.add_parser("create", help="Create a study")
        p.add_argument("name")
        p.add_argument("-m", "--message", default="", help="What the study is for")
        p.add_argument("members", nargs="*", metavar="member")
        p = sub.add_parser("add", help="Add members")
        p.add_argument("name")
        p.add_argument("members", nargs="+", metavar="member")
        p = sub.add_parser("remove", help="Remove members")
        p.add_argument("name")
        p.add_argument("members", nargs="+", metavar="member")
        p = sub.add_parser("annotate", help="Add records and measurements, as canary annotate does")
        p.add_argument("name")
        p.add_argument("-r", "--record", dest="records", action="append", nargs="+", default=[])
        p.add_argument(
            "-m",
            "--measurement",
            dest="measurements",
            action=Merge,
            start=dict,
            type=argument_type(parse_measurement),
            metavar="NAME=VALUE",
        )
        p.add_argument("--replace", action="store_true", help="Replace measurements it has")
        p = sub.add_parser("delete", help="Delete a study, but not its members")
        p.add_argument("name")
        p = sub.add_parser("describe", help="Print a study as a tree")
        p.add_argument("name", nargs="?", help="[default: every study that is in no other]")

    def execute(self, args: argparse.Namespace) -> int:
        from _canary.app.annotate import AnnotateOptions
        from _canary.cli.annotate import parse_record
        from _canary.util.filesystem import file_lock

        workspace = canary.Workspace.load()
        if args.subcommand == "describe":
            describe(workspace, args.name)
            return 0
        with workspace.operation("study"), file_lock(workspace.root / DIRECTORY):
            if args.subcommand == "create":
                create(workspace, args.name, args.message, args.members)
            elif args.subcommand == "add":
                add(workspace, args.name, args.members)
            elif args.subcommand == "remove":
                remove(workspace, args.name, args.members)
            elif args.subcommand == "delete":
                load(workspace, args.name)
                study_file(workspace, args.name).unlink()
            else:
                options = AnnotateOptions(
                    records=[parse_record(record) for record in args.records],
                    measurements=args.measurements or {},
                    replace=args.replace,
                )
                annotate(workspace, args.name, options)
        return 0


def study_file(workspace: canary.Workspace, name: str) -> Path:
    return workspace.root / DIRECTORY / f"{name}.json"


def study_names(workspace: canary.Workspace) -> list[str]:
    return sorted(file.stem for file in (workspace.root / DIRECTORY).glob("*.json"))


def is_study(workspace: canary.Workspace, name: str) -> bool:
    return name in study_names(workspace)


def load(workspace: canary.Workspace, name: str) -> dict[str, Any]:
    if not is_study(workspace, name):
        raise ValueError(f"no study named {name!r}")
    return json.loads(study_file(workspace, name).read_text())


def save(workspace: canary.Workspace, study: dict[str, Any]) -> None:
    from _canary.util.filesystem import atomic_write

    file = study_file(workspace, study["name"])
    file.parent.mkdir(exist_ok=True)
    atomic_write(file, json.dumps(study, indent=2) + "\n", mode=0o644)


def create(workspace: canary.Workspace, name: str, message: str, members: list[str]) -> None:
    from _canary.core.job import default_author
    from _canary.util.string import check_tag_name

    check_tag_name(name)
    if is_study(workspace, name) or workspace.is_tag(name):
        raise ValueError(f"a study or tag named {name!r} exists")
    study = {
        "v": 1,
        "name": name,
        "description": message,
        "author": default_author(),
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "members": [],
        "measurements": {},
        "records": [],
    }
    add_members(workspace, study, members)
    save(workspace, study)


def add(workspace: canary.Workspace, name: str, members: list[str]) -> None:
    study = load(workspace, name)
    add_members(workspace, study, members)
    save(workspace, study)


def add_members(workspace: canary.Workspace, study: dict[str, Any], names: list[str]) -> None:
    members = study["members"]
    for name in names:
        new = resolve(workspace, name)
        if "study" in new and study["name"] in studies_in(workspace, name):
            raise ValueError(f"{name!r} is or holds {study['name']!r}")
        if new not in members:
            members.append(new)


def remove(workspace: canary.Workspace, name: str, members: list[str]) -> None:
    study = load(workspace, name)
    for member in members:
        found = [m for m in study["members"] if is_named(m, member)]
        if len(found) != 1:
            raise ValueError(f"{member!r} names {len(found)} members of {name!r}, not one")
        study["members"].remove(found[0])
    save(workspace, study)


def is_named(member: dict[str, Any], name: str) -> bool:
    if not name:
        return False
    if "job" in member:
        return f"/{member['name']}".endswith(f"/{name}") or member["job"].startswith(name)
    return name in (member.get("tag"), member.get("study"))


def annotate(workspace: canary.Workspace, name: str, options: "AnnotateOptions") -> None:
    from _canary.app.annotate import add_annotations
    from _canary.app.annotate import as_measurements

    if not options.records and not options.measurements:
        raise ValueError("nothing to add: give -r or -m")
    study = load(workspace, name)
    measurements = as_measurements(study["measurements"])
    add_annotations(study["records"], measurements, options)
    study["measurements"] = measurements.data
    save(workspace, study)


def studies_in(workspace: canary.Workspace, name: str) -> set[str]:
    """*name* and the studies below it; empty if it is not a study."""
    if not is_study(workspace, name):
        return set()
    names = {name}
    for member in load(workspace, name)["members"]:
        if "study" in member:
            names |= studies_in(workspace, member["study"])
    return names


def job_ids(workspace: canary.Workspace, name: str) -> set[str]:
    ids: set[str] = set()
    for member in load(workspace, name)["members"]:
        if "study" in member:
            ids |= job_ids(workspace, member["study"])
        elif "job" in member:
            ids.add(member["job"])
        elif workspace.is_tag(member["tag"]):
            ids |= workspace.db.tag_spec_ids(member["tag"])
        else:
            raise ValueError(f"study {name!r} holds {member['tag']!r}, which is no longer a tag")
    return ids


def resolve(workspace: canary.Workspace, name: str) -> dict[str, Any]:
    if is_study(workspace, name) and workspace.is_tag(name):
        raise ValueError(f"{name!r} is both a study and a tag: rename the tag")
    if is_study(workspace, name):
        return {"study": name}
    if workspace.is_tag(name):
        return {"tag": name}
    specs = workspace.db.load_specs()
    found = [s for s in specs if name in (s.name, s.fullname)]
    found = found or [s for s in specs if name and s.id.startswith(name)]
    if not found:
        raise ValueError(f"no tag, job or study named {name!r} (to use a path or pattern, tag it)")
    if len(found) > 1:
        ids = ", ".join(s.id[:7] for s in found)
        raise ValueError(f"{name!r} names {len(found)} jobs: give an ID ({ids}), or tag them")
    return {"job": found[0].id, "name": found[0].fullname}


def describe(workspace: canary.Workspace, name: str | None) -> None:
    if name is not None:
        load(workspace, name)
        names = [name]
    else:
        names = study_names(workspace)
        held = {m.get("study") for n in names for m in load(workspace, n)["members"]}
        names = [n for n in names if n not in held]
    jobs = load_jobs(workspace)
    for name in names:
        print_study(workspace, name, jobs, indent="")


class Job(NamedTuple):
    name: str
    category: str
    outcome: str
    stale: bool

    def __str__(self) -> str:
        return f"{self.name}  {self.outcome}{'  STALE' if self.stale else ''}"


def load_jobs(workspace: canary.Workspace) -> dict[str, Job]:
    results = workspace.db.get_results(summary=True)
    stale = workspace.db.tag_spec_ids("STALE")
    jobs = {}
    for spec in workspace.db.load_specs():
        category, outcome = "NOTRUN", "NOTRUN"
        if spec.id in results:
            status = results[spec.id]["status"]
            category, outcome = status.category.name, status.outcome.name
        jobs[spec.id] = Job(spec.fullname, category, outcome, spec.id in stale)
    return jobs


def study_status(workspace: canary.Workspace, name: str, jobs: dict[str, Job]) -> str:
    try:
        held = [jobs[id] for id in job_ids(workspace, name)]
    except (ValueError, KeyError):
        return "INCOMPLETE"
    if not held:
        return "EMPTY"
    categories = {job.category for job in held}
    status = next(category for category in WORST_FIRST if category in categories)
    return f"{status}  STALE" if any(job.stale for job in held) else status


def print_study(workspace: canary.Workspace, name: str, jobs: dict[str, Job], indent: str) -> None:
    if not is_study(workspace, name):
        print(f"{indent}{name}  REMOVED")
        return
    study = load(workspace, name)
    print(f"{indent}{name}  {study_status(workspace, name, jobs)}  {study['description']}")
    indent += "  "
    for record in study["records"]:
        if record["kind"] == "measurement":
            continue
        fields = "  ".join(f"{key}={value}" for key, value in record["record"].items())
        print(f"{indent}- {record['kind']}: {fields}")
    for key, value in study["measurements"].items():
        print(f"{indent}- {key} = {json.dumps(value)}")
    for member in study["members"]:
        if "study" in member:
            print_study(workspace, member["study"], jobs, indent)
        elif "tag" in member:
            print_tag(workspace, member["tag"], jobs, indent)
        else:
            print(f"{indent}{jobs.get(member['job'], member['name'] + '  REMOVED')}")


def print_tag(workspace: canary.Workspace, tag: str, jobs: dict[str, Job], indent: str) -> None:
    if not workspace.is_tag(tag):
        print(f"{indent}{tag}  REMOVED")
        return
    message = workspace.db.get_selection_metadata(tag).get("message")
    print(f"{indent}{tag}  {message['text'] if message else ''}")
    for spec in workspace.db.load_specs_by_tagname(tag):
        print(f"{indent}  {jobs[spec.id]}")
