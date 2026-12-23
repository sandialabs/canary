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

import canary

if TYPE_CHECKING:
    from _canary.app.annotate import AnnotateOptions

DIRECTORY = "var/lib/study"


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(StudyCommand())


@canary.hookimpl
def canary_capabilities() -> dict[str, Any] | None:
    return canary.load_query_data("canary_study.data", "capabilities.json")


@canary.hookimpl
def canary_skills() -> dict[str, Any] | None:
    return canary.load_query_data("canary_study.data", "skills.json")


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

A member is a tag, a job (its ID or full name) or another study.  A tag's jobs are fixed when
it is added: add it again to update them.  To use a path, pattern or keyword, tag it first.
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
        p = sub.add_parser("add", help="Add members, or update their jobs")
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


def load(workspace: canary.Workspace, name: str) -> dict[str, Any]:
    try:
        return json.loads(study_file(workspace, name).read_text())
    except FileNotFoundError:
        raise ValueError(f"no study named {name!r}") from None


def save(workspace: canary.Workspace, study: dict[str, Any]) -> None:
    from _canary.util.filesystem import atomic_write

    file = study_file(workspace, study["name"])
    file.parent.mkdir(exist_ok=True)
    atomic_write(file, json.dumps(study, indent=2) + "\n", mode=0o644)


def create(workspace: canary.Workspace, name: str, message: str, members: list[str]) -> None:
    from _canary.core.job import default_author
    from _canary.util.string import check_tag_name

    check_tag_name(name)
    if study_file(workspace, name).exists() or workspace.is_tag(name):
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
        tags = [member.get("tag") for member in members]
        if "tag" in new and name in tags:
            members[tags.index(name)] = new
        elif new not in members:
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
    if not study_file(workspace, name).exists():
        return set()
    names = {name}
    for member in load(workspace, name)["members"]:
        if "study" in member:
            names |= studies_in(workspace, member["study"])
    return names


def resolve(workspace: canary.Workspace, name: str) -> dict[str, Any]:
    is_study = study_file(workspace, name).exists()
    if is_study and workspace.is_tag(name):
        raise ValueError(f"{name!r} is both a study and a tag: rename the tag")
    if is_study:
        return {"study": name}
    db = workspace.db
    if workspace.is_tag(name):
        return {"tag": name, "jobs": [spec.id for spec in db.load_specs_by_tagname(name)]}
    specs = db.load_specs()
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
        names = sorted(file.stem for file in (workspace.root / DIRECTORY).glob("*.json"))
        held = {m.get("study") for n in names for m in load(workspace, n)["members"]}
        names = [n for n in names if n not in held]
    jobs = job_lines(workspace)
    for name in names:
        print_study(workspace, name, jobs, indent="")


def job_lines(workspace: canary.Workspace) -> dict[str, str]:
    db = workspace.db
    results = db.get_results(summary=True)
    stale = db.tag_spec_ids("STALE")
    lines = {}
    for spec in db.load_specs():
        outcome = results[spec.id]["status"].outcome.name if spec.id in results else "NOT RUN"
        lines[spec.id] = f"{spec.fullname}  {outcome}{'  STALE' if spec.id in stale else ''}"
    return lines


def print_study(workspace: canary.Workspace, name: str, jobs: dict[str, str], indent: str) -> None:
    if not study_file(workspace, name).exists():
        print(f"{indent}{name}  REMOVED")
        return
    study = load(workspace, name)
    print(f"{indent}{name}  {study['description']}")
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
            print(f"{indent}{member['tag']}  {tag_message(workspace, member['tag'])}")
            for id in member["jobs"]:
                print(f"{indent}  {jobs.get(id, id[:7] + '  REMOVED')}")
        else:
            print(f"{indent}{jobs.get(member['job'], member['name'] + '  REMOVED')}")


def tag_message(workspace: canary.Workspace, tag: str) -> str:
    if not workspace.is_tag(tag):
        return ""
    message = workspace.db.get_selection_metadata(tag).get("message")
    return message["text"] if message else ""
