# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import copy
import hashlib
import io
import json
import math
import os
import re
import shlex
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import canary
from _canary.core.job import BEGIN_EXECUTING
from _canary.core.status import Outcome
from _canary.core.status import Status
from _canary.generation.generator import AbstractTestGenerator
from _canary.util.schema import validate

warning_cache: set[str] = set()

logger = canary.get_logger(__name__)


def warn_unsupported_ctest_option(option: str) -> None:
    if option in warning_cache:
        return
    file = io.StringIO()
    file.write(f"The ctest test property {option.upper()!r} is currently not supported, ")
    file.write("contact the canary developers to implement this property")
    logger.warning(file.getvalue())
    warning_cache.add(option)


class CTestTestGenerator(AbstractTestGenerator):
    file_patterns = ("CTestTestfile.cmake",)

    def __init__(self, root: str, path: str | None = None) -> None:
        super().__init__(root, path=path)
        self.owners: list[str] = []

    def lock(self, on_options: list[str] | None = None) -> list[canary.JobSpec]:
        cmake = find_cmake()
        if cmake is None:
            logger.warning("cmake not found, jobs cannot be generated")
            return []

        tests = self.load()
        if not tests:
            return []

        irs: list[canary.JobSpecIR] = []
        realpath = os.path.realpath

        families = unique_families(tests)
        by_name: dict[str, list[str]] = {}
        for key, details in tests.items():
            by_name.setdefault(details["name"], []).append(families[key])
        for key, details in tests.items():
            name = details.pop("name")
            path = os.path.relpath(details["ctestfile"], self.root)
            if not os.path.exists(os.path.join(self.root, path)):
                path = os.path.relpath(realpath(details["ctestfile"]), realpath(self.root))

            if depends := details.get("depends"):
                # ctest ignores DEPENDS entries that name no test, e.g. a test only
                # defined for some configurations.
                if missing := [d for d in depends if d not in by_name]:
                    logger.warning(
                        f"ctest test {name!r}: ignoring DEPENDS on undefined test(s) "
                        f"{', '.join(map(repr, missing))}"
                    )
                named = [family for d in depends for family in by_name.get(d, ())]
                details["depends"] = list(dict.fromkeys(named))

            ir = create_ir(
                file_root=self.root,
                file_path=path,
                family=families[key],
                ctestfile=details.pop("ctestfile"),
                command=details.pop("command"),
                **details,
            )
            ir.attributes["ctest_name"] = name
            irs.append(ir)

        resolved = self.resolve_inter_dependencies(irs)
        self.resolve_fixtures(resolved)
        self.bypass_disabled(resolved)
        return resolved  # type: ignore

    def describe(self, on_options: list[str] | None = None) -> str:
        file = io.StringIO()
        file.write(f"--- {self.name} ------------\n")
        file.write(f"File: {self.file}\n")
        jobs = self.lock(on_options=on_options)
        file.write(f"{len(jobs)} test jobs:\n")
        canary.print_spec_graph(jobs, file=file)
        return file.getvalue()

    def info(self) -> dict[str, Any]:
        info: dict[str, Any] = {}
        tests = self.load()
        for details in tests.values():
            info.setdefault("keywords", []).extend(details.get("labels", []))
        return info

    def load(self) -> dict:
        tests = load(self.file.as_posix())
        if not tests:
            return {}
        for name, defn in tests.items():
            transformed: dict[str, Any] = {"name": defn["name"], "command": defn["command"]}
            transformed["ctestfile"] = defn["ctestfile"] or self.file.as_posix()
            for prop in defn["properties"]:
                prop_name = prop["name"]
                prop_value = prop["value"]
                if prop_name == "ENVIRONMENT":
                    prop_value = parse_environment(prop_value)
                elif prop_name == "ENVIRONMENT_MODIFICATION":
                    prop_value = parse_environment_modification(prop_value)
                elif prop_name == "RESOURCE_GROUPS":
                    prop_value = parse_resource_groups(prop_value)
                transformed[prop_name.lower()] = prop_value
            tests[name] = transformed
        return tests

    def resolve_fixtures(self, specs: list["canary.JobSpec"]) -> None:
        from _canary.core.jobspec import SpecDependency

        setup_fixtures: dict[str, list[canary.JobSpec]] = {}
        cleanup_fixtures: dict[str, list[canary.JobSpec]] = {}

        for spec in specs:
            for fixture_name in spec.attributes["fixtures"]["setup"]:
                setup_fixtures.setdefault(fixture_name, []).append(spec)
            for fixture_name in spec.attributes["fixtures"]["cleanup"]:
                cleanup_fixtures.setdefault(fixture_name, []).append(spec)

        def depend(spec: "canary.JobSpec", upstream: "canary.JobSpec", when: str) -> None:
            # ctest's JSON usually lists fixture tests in DEPENDS already, which only orders
            # tests; give that edge the fixture's semantics rather than adding a second one.
            edge = next((d for d in spec.dependencies if d.spec == upstream), None)
            if edge is None:
                spec.dependencies.append(
                    SpecDependency(spec=upstream, when=when, labels=[f"job={upstream.name}"])
                )
            else:
                edge.when = when

        # ctest does not run a test whose fixture setup failed, and runs a fixture's cleanup tests
        # after its setup and requiring tests whether or not those pass.
        required_by: dict[str, list[canary.JobSpec]] = {}
        for spec in specs:
            if spec.mask:  # ctest ignores the fixtures that a disabled test requires
                continue
            for fixture_name in spec.attributes["fixtures"]["required"]:
                required_by.setdefault(fixture_name, []).append(spec)
                for fixture in setup_fixtures.get(fixture_name, []):
                    depend(spec, fixture, "pass or skipped")

        for fixture_name, cleanups in cleanup_fixtures.items():
            upstream = setup_fixtures.get(fixture_name, []) + required_by.get(fixture_name, [])
            for cleanup in cleanups:
                for spec in upstream:
                    if spec is not cleanup:
                        depend(cleanup, spec, "always")

    def bypass_disabled(self, specs: list["canary.JobSpec"]) -> None:
        """Replace each dependency on a disabled test with what that test depends on: canary
        would leave out its dependents, and ctest runs them in that order."""
        from _canary.core.jobspec import SpecDependency

        for spec in specs:
            for edge in spec.dependencies:  # grows as disabled tests are passed over
                if edge.spec.mask:
                    known = [d.spec for d in spec.dependencies]
                    spec.dependencies.extend(
                        SpecDependency(spec=d.spec, when="always", labels=edge.labels)
                        for d in edge.spec.dependencies
                        if d.spec not in known
                    )
            spec.dependencies = [d for d in spec.dependencies if not d.spec.mask]

    def resolve_inter_dependencies(self, irs: list["canary.JobSpecIR"]) -> list["canary.JobSpec"]:
        from _canary.generation.generate import resolve

        resolved = resolve(irs)
        return resolved


def safe_family(name: str) -> str:
    """*name* usable as a canary test name: ctest allows '/' and '\\', which canary uses for paths."""
    family = name.replace("/", "_").replace("\\", "_")
    if family != name:
        logger.warning(f"ctest test {name!r} is named {family!r} in canary")
    return family


def unique_families(tests: dict[str, dict[str, Any]]) -> dict[str, str]:
    """The canary name of each of *tests*, by its key: names that differ only in what
    :func:`safe_family` replaces, or that one file gives twice, are told apart."""
    families: dict[str, str] = {}
    taken: set[tuple[str, str]] = set()
    # A test whose name canary can use keeps it, whatever order they are defined in.
    for key in sorted(
        tests, key=lambda key: "/" in tests[key]["name"] or "\\" in tests[key]["name"]
    ):
        name, file = tests[key]["name"], str(tests[key]["ctestfile"])
        family = safe_family(name)
        if (file, family) in taken:
            base = f"{family}-{hashlib.sha256(name.encode()).hexdigest()[:6]}"
            family, n = base, 1
            while (file, family) in taken:
                n += 1
                family = f"{base}-{n}"
            logger.warning(f"ctest test {name!r} is named {family!r}: its name is another's")
        taken.add((file, family))
        families[key] = family
    return families


def create_ir(
    *,
    file_root: str,
    file_path: str,
    family: str,
    command: list[str] | None,
    ctestfile: str,
    attached_files: list[str] | None = None,
    attached_files_on_fail: list[str] | None = None,
    cost: float | None = None,
    depends: list[str] | None = None,
    disabled: bool = False,
    environment: dict[str, str] | None = None,
    environment_modification: list[dict[str, str]] | None = None,
    fail_regular_expression: list[str] | None = None,
    fixtures_cleanup: list[str] | None = None,
    fixtures_required: list[str] | None = None,
    fixtures_setup: list[str] | None = None,
    generated_resource_spec_file: str | None = None,
    labels: list[str] | None = None,
    measurement: dict[str, float | str] | None = None,
    pass_regular_expression: list[str] | None = None,
    processor_affinity: bool = False,
    processors: int | None = None,
    required_files: list[str] | None = None,
    resource_groups: list[list[dict[str, Any]]] | None = None,
    resource_lock: list[str] | None = None,
    run_serial: bool = False,
    skip_regular_expression: list[str] | None = None,
    skip_return_code: int | None = None,
    timeout: float | None = None,
    timeout_after_match: dict[str, str | float] | None = None,
    timeout_signal_grace_period: float | None = None,
    timeout_signal_name: str | None = None,
    will_fail: bool | None = None,
    working_directory: str | None = None,
    _backtrace_triples: list[str] | None = None,
    **kwds,
) -> canary.JobSpecIR:
    kwargs: dict[str, Any] = {}
    kwargs["file_root"] = Path(file_root)
    kwargs["file_path"] = Path(file_path)
    kwargs["family"] = family
    labels = labels or []
    kwargs["keywords"] = ["ctest", *labels]

    attributes: dict[str, Any] = kwargs.setdefault("attributes", {})

    attributes["will_fail"] = will_fail or False

    attributes["ctestfile"] = str(ctestfile)
    attributes["ctest_working_directory"] = working_directory
    attributes["binary_dir"] = os.path.dirname(str(ctestfile))

    sh = canary.filesystem.which("sh", required=True)
    exec_dir = ""  # ctest gives every test a directory, unless WORKING_DIRECTORY is set to "".
    if working_directory:
        # A relative one starts from the directory ctest is run in.
        top = os.path.join(file_root, os.path.dirname(file_path))
        exec_dir = os.path.abspath(os.path.join(top, working_directory))
    if command is None:
        message = shlex.quote(f"Unable to find executable for ctest test {family!r}")
        kwargs["command"] = [sh, "-c", f"echo {message} >&2; exit 1"]
    else:
        kwargs["command"] = [sh, "-c", f"cd {shlex.quote(exec_dir)} && exec {shlex.join(command)}"]
    attributes["ctest_command"] = command
    attributes["ctest_exec_dir"] = exec_dir

    if processors is not None:
        kwargs.setdefault("parameters", {})["cpus"] = processors
    elif command and (np := parse_np(command)):
        kwargs.setdefault("parameters", {})["cpus"] = np
    else:
        kwargs.setdefault("meta_parameters", {})["cpus"] = 1
    if depends:
        deps = kwargs.setdefault("dependencies", [])
        for d in depends:
            deps.append(canary.DependencySelector(pattern=d, expects="+", when="always"))
    if environment is not None:
        kwargs.setdefault("environment", {}).update(environment)
    if environment_modification is not None:
        # Applied after ENVIRONMENT, as ctest does.  Values may reference
        # ``$NAME``; they are expanded against the job's runtime environment
        # (see Job.get_environ_from_spec), so path_list_* etc. compose with the
        # environment the test actually runs in.
        try:
            kwargs.setdefault("environment", {}).update(
                apply_env_mods(environment_modification, base=kwargs.get("environment"))
            )
        except ValueError as e:
            attributes["setup_error"] = str(e)
    if disabled:
        kwargs["mask"] = canary.Mask.masked(f"Explicitly disabled in {file_root}/{file_path}")

    attributes.setdefault("resource_groups", [])
    if resource_groups is not None:
        attributes["resource_groups"].extend(resource_groups)
        params: dict[str, float | int] = {}
        for group in resource_groups:
            for item in group:
                params[item["type"]] = params.get(item["type"], 0) + item["slots"]
        kwargs.setdefault("parameters", {}).update(params)

    if attached_files is not None:
        artifacts = kwargs.setdefault("artifacts", [])
        artifacts.extend([canary.Artifact(pattern=f, when="always") for f in attached_files])
    if attached_files_on_fail is not None:
        artifacts = kwargs.setdefault("artifacts", [])
        artifacts.extend(
            [canary.Artifact(pattern=f, when="on_failure") for f in attached_files_on_fail]
        )
    if run_serial is True:
        kwargs["exclusive"] = True
    if required_files:
        attributes["required_files"] = required_files

    if timeout is not None:
        kwargs["timeout"] = float(timeout) or math.inf  # ctest takes 0 for no limit
    elif var := canary.config.getoption("canary_cmake_test_timeout"):
        kwargs["timeout"] = float(var)
    elif var := os.getenv("CTEST_TEST_TIMEOUT"):
        kwargs["timeout"] = canary.time.time_in_seconds(var)
    elif t := kwds.get("timeout_property"):
        kwargs["timeout"] = float(t)
    else:
        kwargs["timeout"] = canary.config.get("timeout:ctest", 1500.0)

    attributes["pass_regular_expression"] = pass_regular_expression
    attributes["fail_regular_expression"] = fail_regular_expression
    attributes["skip_regular_expression"] = skip_regular_expression
    attributes["skip_return_code"] = skip_return_code
    for patterns in (pass_regular_expression, fail_regular_expression, skip_regular_expression):
        for pattern in patterns or []:
            try:
                cmake_regex(pattern)
            except re.error as e:
                logger.warning(f"ctest test {family!r}: {pattern!r} never matches: {e}")

    fixtures: dict[str, list] = attributes.setdefault("fixtures", {})
    cleanup_fixtures = fixtures.setdefault("cleanup", [])
    if fixtures_cleanup:
        cleanup_fixtures.extend(fixtures_cleanup)
    required_fixtures = fixtures.setdefault("required", [])
    if fixtures_required:
        required_fixtures.extend(fixtures_required)
    setup_fixtures = fixtures.setdefault("setup", [])
    if fixtures_setup:
        setup_fixtures.extend(fixtures_setup)
    if cost is not None:
        warn_unsupported_ctest_option("cost")
    if generated_resource_spec_file is not None:
        warn_unsupported_ctest_option("generated_resource_spec_file")
    if measurement is not None:
        warn_unsupported_ctest_option("measurement")
    if processor_affinity:
        warn_unsupported_ctest_option("processor_affinity")
    if resource_lock is not None:
        warn_unsupported_ctest_option("resource_lock")
    if timeout_after_match is not None:
        warn_unsupported_ctest_option("timeout_after_match")
    if timeout_signal_grace_period is not None:
        warn_unsupported_ctest_option("timeout_signal_grace_period")
    if timeout_signal_name is not None:
        warn_unsupported_ctest_option("timeout_signal_name")

    return canary.JobSpecIR(**kwargs)  # ty: ignore[missing-argument]


def apply_env_mods(
    mods: list[dict[str, str]], base: dict[str, str | None] | None = None
) -> dict[str, str | None]:
    """Translate CTest ``ENVIRONMENT_MODIFICATION`` operations into environment values.

    Operations are applied in order and compose: each sees the result of earlier
    operations on the same variable, then the test's ``ENVIRONMENT`` (*base*).
    Otherwise ``string_*`` operations use the variable's current value in
    ``os.environ`` and list operations reference ``$NAME``, which is expanded
    against the runtime environment when the job starts.  ``reset`` drops
    earlier operations on the variable.  The result maps names to values
    (``None`` unsets).
    """
    base = dict(base or {})
    variables: dict[str, str | None] = {}

    def known(name: str) -> tuple[bool, str | None]:
        if name in variables:
            return True, variables[name]
        if name in base:
            return True, base[name]
        return False, None

    def list_op(name: str, value: str, sep: str, append: bool) -> str:
        found, cur = known(name)
        if not found:
            cur = f"${name}"
            sep = f"${{{name}:+{sep}}}"  # no separator if the variable is unset or empty
        if not cur:
            return value
        return f"{cur}{sep}{value}" if append else f"{value}{sep}{cur}"

    for em in mods:
        op, name, value = em["op"], em["name"], em.get("value", "")
        found, cur = known(name)
        if not found:
            cur = os.getenv(name, "")
        match op:
            case "set":
                variables[name] = value
            case "unset":
                variables[name] = None
            case "reset":
                variables.pop(name, None)
                base.pop(name, None)
            case "string_append":
                variables[name] = f"{cur or ''}{value}"
            case "string_prepend":
                variables[name] = f"{value}{cur or ''}"
            case "path_list_append":
                variables[name] = list_op(name, value, ":", append=True)
            case "path_list_prepend":
                variables[name] = list_op(name, value, ":", append=False)
            case "cmake_list_append":
                variables[name] = list_op(name, value, ";", append=True)
            case "cmake_list_prepend":
                variables[name] = list_op(name, value, ";", append=False)
            case _:
                raise ValueError(f"ENVIRONMENT_MODIFICATION: unknown operation {op!r} for {name!r}")
    return variables


def setup_ctest(job: canary.Job):
    exec_dir = job.spec.attributes["ctest_exec_dir"]
    if not os.path.isdir(exec_dir):
        raise NotADirectoryError(f"{exec_dir!r}: working directory not found")
    command = job.spec.attributes["ctest_command"]
    if command is not None and not os.access(command[0], os.X_OK):
        raise PermissionError(f"{command[0]}: not found or not executable")
    if error := job.spec.attributes.get("setup_error"):
        raise ValueError(error)
    for file in job.spec.attributes.get("required_files") or []:
        if not os.path.exists(os.path.join(exec_dir, file)):
            raise FileNotFoundError(f"{file}: required file not found")
    variables = resource_groups_vars(job)
    job.add_variables(**variables)


def resource_groups_vars(job: canary.Job) -> dict[str, str]:
    """Set the resource group variables as required by CTest

    canary does not have a notion of resource groups, like ctest does.  When a test checks out
    resources from a pool the resources are in a dictionary of the form

      {str: list[spec]}

    where a spec is:

      {"slots": N, "count": N}

    """
    variables: dict[str, str] = {}
    resource_groups = job.spec.attributes.get("resource_groups") or []
    if not resource_groups:
        return variables
    avail: dict[str, Any] = {}
    for type, items in job.resources.items():
        slots_per_id: dict[str, Any] = {}
        for item in items:
            slots_per_id[item["id"]] = slots_per_id.get(item["id"], 0) + item["slots"]
        instances = [{"id": key, "slots": val} for key, val in slots_per_id.items()]
        avail[type] = sorted(instances, key=lambda x: x["slots"])
    for i, group in enumerate(resource_groups):
        types = sorted(set([_["type"] for _ in group]))
        variables[f"CTEST_RESOURCE_GROUP_{i}"] = ",".join(types)
        specs: dict[str, list] = {}
        for item in group:
            type = item["type"]
            if type not in avail:
                if canary.config.getoption("canary_cmake_resource_spec_file"):
                    raise ValueError(f"the resource spec file has no {type}")
                continue
            spec = specs.setdefault(type, [])
            slots = item["slots"]
            for inst in avail[type]:
                if inst["slots"] >= slots:
                    id = inst["id"]
                    if id.startswith(("NVIDIA:", "AMD:")):
                        id = id.split(":")[1]
                    spec.append(f"id:{id},slots:{slots}")
                    inst["slots"] = inst["slots"] - slots
                    break
            else:
                raise ValueError(f"Insufficient slots of {type} to fill CTest resource group")
        for type, spec in specs.items():
            key = f"CTEST_RESOURCE_GROUP_{i}_{type.upper()}"
            variables[key] = ";".join(spec)
    variables["CTEST_RESOURCE_GROUP_COUNT"] = str(len(resource_groups))
    return variables


def read_test_output(job: "canary.Job") -> bytes:
    """The job's log after the lines Canary writes before the test starts."""
    log = job.workspace.joinpath(job.stdout).read_bytes()
    _, _, output = log.partition(f"] {BEGIN_EXECUTING} {job.spec.fullname}\n".encode())
    return output


def cmake_regex(pattern: str) -> re.Pattern[bytes]:
    """Compile a CMake regular expression as the Python one that matches the same bytes.

    CMake's special characters are ``^ $ . [] * + ? | ()`` and ``\\``.  ``^`` and ``$`` match only
    at the start and end of the text, ``.`` matches any byte, and a backslash makes the next
    character literal, except in ``[]``, where it is itself literal.  Raises ``re.error`` if
    *pattern* does not compile.
    """
    translated, previous, i = "", "", 0
    while i < len(pattern):
        token = pattern[i]
        if token == "\\":
            token = pattern[i : i + 2]
            translated += re.escape(token[1:]) or token
        elif token == "[":
            start = i + 2 if pattern[i + 1 : i + 2] == "^" else i + 1
            end = pattern.find("]", start + 1)  # a "]" that comes first is literal
            if end < 0:
                raise re.error("unmatched [")
            token = pattern[i : end + 1]
            # The end of a range can start another: a-c-e is a-c and c-e.
            members = re.sub(r"(?s)-(.)(?=-.)", r"-\1\1", pattern[start:end])
            members = re.escape(members).replace(r"\-", "-")
            translated += f"{pattern[i:start]}{members}]"
        elif token in "*+?":
            if previous in ("(", "*", "+", "?"):  # Python gives these a meaning of their own
                raise re.error(f"{token} follows nothing it can repeat")
            translated += token
        elif token in "^$":
            translated += r"\A" if token == "^" else r"\Z"
        else:
            translated += token if token in ".|()" else re.escape(token)
        previous = token
        i += len(token)
    return re.compile(translated.encode(), re.DOTALL)


def matches(pattern: str, output: bytes) -> bool:
    """Whether ctest would find the CMake regular expression *pattern* in *output*.

    A pattern that does not compile is never found.  As in ctest, a missing final newline is added.
    """
    text = output.replace(b"\r\n", b"\n")
    if text and not text.endswith(b"\n"):
        text += b"\n"
    try:
        return cmake_regex(pattern).search(text) is not None
    except re.error:
        return False


def finish_ctest(job: "canary.Job") -> None:
    if job.exit_code:
        # To ctest any nonzero code is a failure; canary took 80 for a skip.
        reason = job.reason_from_log(None) or f"Test exited with exit code = {job.exit_code}"
        job.status = Status.FAILED(reason=reason, code=job.exit_code)

    if job.status.is_skipped() or job.status.is_cancelled():
        return
    elif job.status.is_timeout():
        return

    if job.spec.attributes.get("ctest_command") is None:
        job.set_status(
            outcome="INVALID",
            reason="CMake could not find the test's executable, or the test needs --ctest-config",
        )
        return

    if job.status.outcome in (Outcome.ERROR, Outcome.BROKEN):
        # Canary could not run the test, so there is no result to match or invert.
        return

    if job.exit_code is not None and job.exit_code < 0:
        # Killed by a signal: a failure whatever the properties say, as in ctest.
        return

    output = read_test_output(job)

    # ctest checks the skip code before any regular expression or WILL_FAIL.
    skip_return_code = job.spec.attributes.get("skip_return_code")
    if skip_return_code is not None and job.status.has_code(skip_return_code):
        job.status = Status.SKIPPED(f"Return code={skip_return_code!r}")
        return

    if pass_regular_expression := job.spec.attributes.get("pass_regular_expression"):
        for regex in pass_regular_expression:
            if matches(regex, output):
                job.status = Status.SUCCESS()
                break
        else:
            regex = ", ".join(pass_regular_expression)
            job.status = Status.FAILED(
                reason=f"Regular expressions {regex} not found in {job.stdout}"
            )

    if skip_regular_expression := job.attributes.get("skip_regular_expression"):
        for regex in skip_regular_expression:
            if matches(regex, output):
                job.status = Status.SKIPPED(
                    reason=f"Regular expression {regex!r} found in {job.stdout}"
                )
                return

    if fail_regular_expression := job.spec.attributes.get("fail_regular_expression"):
        for regex in fail_regular_expression:
            if matches(regex, output):
                job.status = Status.FAILED(
                    reason=f"Regular expression {regex!r} found in {job.stdout}"
                )
                break

    # invert logic
    if job.spec.attributes.get("will_fail"):
        if job.status.is_success():
            job.status = Status.FAILED(reason="Test job marked will_fail but succeeded")
        else:
            job.status = Status.SUCCESS()


def safeint(arg: str) -> None | int:
    try:
        return int(arg)
    except (ValueError, TypeError):
        return None


#: Launchers whose rank/process-count flags determine a test's CPU count.
_MPI_LAUNCHERS = frozenset(
    ("mpiexec", "mpirun", "mpiexec.hydra", "orterun", "srun", "jsrun", "aprun", "flux", "prun")
)
#: Flags (with a separate value or ``=value``) that give the number of ranks.
_NP_FLAGS = ("-n", "-np", "--np", "--ntasks", "-c")
_NP_JOINED = re.compile(r"^(?:--np=|--ntasks=|-np|-n|-c)([0-9]+)$")


def parse_np(args: list[str]) -> int | None:
    """Return the process count requested by an MPI launcher in *args*, if any.

    Only the option section of a known MPI launcher (``mpiexec``, ``mpirun``,
    ``srun``, ``jsrun``, ``flux run``, ...) is examined -- it ends at the first
    argument that is neither a flag nor a flag's value -- so the launched
    program's own arguments and ordinary commands such as ``head -n 100 file``
    or ``sh -c "..."`` are never misread as CPU requests.  For backward
    compatibility, a bare argument list that starts with a flag (no executable)
    is examined the same way.  A trailing flag with no value is ignored.

    Launcher options of unknown arity are skipped heuristically (an option is
    assumed to take the following bare word as its value only when another
    option follows), so in rare layouts such as ``mpiexec --flag exe -n 5`` the
    program's own ``-n`` may still be picked up; set the ``PROCESSORS`` test
    property to be explicit.
    """
    if not args:
        return None
    start: int | None = None
    for i, arg in enumerate(args):
        if os.path.basename(arg) in _MPI_LAUNCHERS:
            start = i + 1
            break
    if start is None:
        if not args[0].startswith("-"):
            return None
        start = 0
    tokens = args[start:]
    i = 0
    while i < len(tokens):
        arg = tokens[i]
        if arg == "run" and i == 0 and start > 0 and os.path.basename(args[start - 1]) == "flux":
            i += 1
            continue
        if not arg.startswith("-"):
            break  # the launched executable: stop
        if arg in _NP_FLAGS:
            if i + 1 < len(tokens) and (n := safeint(tokens[i + 1])):
                return n
            i += 2
            continue
        if match := _NP_JOINED.match(arg):
            if n := int(match.group(1)):
                return n
        elif "=" not in arg and i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
            # An unknown launcher option followed by a bare word: treat the word
            # as the option's value (e.g. ``--bind-to core``, ``-host a,b``) if
            # more options follow it; otherwise it is the launched executable.
            if i + 2 < len(tokens) and tokens[i + 2].startswith("-"):
                i += 2
                continue
        i += 1
    return None


def load(file: str) -> dict[str, Any]:
    """The tests ``ctest --show-only`` lists, by name; one whose name an earlier test in
    another directory has gets a key of its own.  ``name`` is each test's name."""
    tests: dict[str, Any] = {}
    logger.debug(f"Loading ctest tests from {file}")

    ctest = canary.filesystem.which("ctest", required=True)
    assert ctest is not None

    with canary.filesystem.working_dir(os.path.dirname(file)):
        project_binary_dir: str | None = find_project_binary_dir(os.path.dirname(file))
        project_source_dir: str | None = None
        if project_binary_dir is not None:
            project_source_dir = infer_project_source_dir(project_binary_dir)
        try:
            env = dict(os.environ)
            env["PATH"] = f"{os.path.dirname(file)}:{env['PATH']}"
            args = [ctest, "--show-only=json-v1"]
            if ctest_config := canary.config.getoption("canary_cmake_ctest_config"):
                args.extend(["-C", ctest_config])
            out = subprocess.check_output(args, env=env)
            # ctest prints regular expression errors to stdout, before the JSON.
            payload = json.loads(out[out.index(b"{") :])
            # The JSON leaves out the tests whose command is NOT_AVAILABLE; the plain list does not.
            args[args.index("--show-only=json-v1")] = "--show-only=human"
            listing = subprocess.check_output(args, env=env, text=True, stderr=subprocess.DEVNULL)
            names = re.findall(r"(?m)^ +Test +#\d+: (.*)$", listing)
            listed = Counter(name for name in names if not name.endswith(" (Disabled)"))
            listed.subtract(test["name"] for test in payload["tests"])
            payload["tests"].extend({"name": name, "properties": []} for name in listed.elements())
        finally:
            canary.filesystem.force_remove(".ctest-json-v1.json")

        nodes = payload["backtraceGraph"]["nodes"]
        files = payload["backtraceGraph"]["files"]
        for test in payload["tests"]:
            key, n = test["name"], 1
            while key in tests:
                n += 1
                key = f"{test['name']} ({n})"
            t = tests[key] = {"name": test["name"]}
            t["properties"] = test.get("properties", [])
            # CMake leaves the command out when it could not find the executable at
            # configure time; ctest reports such a test as "Not Run".
            t["command"] = test.get("command")
            if t["command"] is None:
                logger.warning(
                    f"ctest test {test['name']!r} has no command: CMake could not find its "
                    "executable, or it needs --ctest-config.  It is reported as INVALID, as ctest "
                    "reports it Not Run"
                )
            t["file"] = os.path.abspath(file)

            # Determine where this test is defined
            t["ctestfile"] = None
            # A test added by a script ctest runs, as gtest_discover_tests writes, has none.
            backtrace = test.get("backtrace")
            if (
                backtrace is not None
                and nodes
                and project_source_dir is not None
                and project_binary_dir is not None
            ):
                node = nodes[backtrace]
                while True:
                    if "parent" not in node:
                        break
                    node = nodes[node["parent"]]
                f = os.path.abspath(files[node["file"]])
                if os.access(f, os.R_OK):
                    # With the CMakeList we can infer the CTest file if we can find the project
                    # source directory
                    reldir = os.path.relpath(os.path.dirname(f), project_source_dir)
                    f = os.path.join(project_binary_dir, reldir, "CTestTestfile.cmake")
                    if os.path.exists(f):
                        t["ctestfile"] = f
            if t["ctestfile"] is None or not os.path.exists(t["ctestfile"]):
                for prop in t["properties"]:
                    if prop["name"] == "WORKING_DIRECTORY":
                        working_directory = prop["value"]
                        f = os.path.join(working_directory, "CTestTestfile.cmake")
                        if os.path.exists(f):
                            # Assume that this test is defined in this file (which is not a guarantee)
                            t["ctestfile"] = os.path.abspath(f)
                            break
            if t["ctestfile"] is None or not os.path.exists(t["ctestfile"]):
                t["ctestfile"] = file

            assert os.path.exists(t["ctestfile"]), "CTestTestfile.cmake not found"

    return tests


def find_project_binary_dir(start: str) -> str | None:
    dirname = start
    while True:
        cmakecache = os.path.join(dirname, "CMakeCache.txt")
        if os.path.exists(cmakecache):
            return dirname
        dirname = os.path.dirname(dirname)
        if dirname == os.path.sep:
            break
    return None


def infer_project_source_dir(project_binary_dir: str) -> str | None:
    f = os.path.join(project_binary_dir, "CMakeCache.txt")
    cache = open(f, "r").read()
    if match := re.search(r"(?im)^\s*CMAKE_PROJECT_NAME.*=(.*)", cache):
        name = match.group(1)
        if match := re.search(r"(?im)^\s*%s_SOURCE_DIR.*=(.*)" % name, cache):
            return match.group(1)
    return None


def find_cmake():
    cmake = canary.filesystem.which("cmake")
    if cmake is None:
        return None
    out = subprocess.check_output([cmake, "--version"]).decode("utf-8")
    parts = [_.strip() for _ in out.split() if _.split()]
    if parts and parts[0:2] == ["cmake", "version"]:
        nums = re.findall(r"\d+", parts[2])
        version_parts = tuple(int(_) for _ in nums[:3]) if nums else (0,)
        if version_parts[:2] <= (3, 20):
            logger.warning("canary ctest integration requires cmake > 3.20")
            return None
        return cmake
    return None


def parse_resource_groups(resource_groups: list[dict[str, list]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    for rg in resource_groups:
        group: list[dict[str, Any]] = []
        for requirement in rg["requirements"]:
            type, slots = requirement[".type"], requirement["slots"]
            group.append({"type": type, "slots": slots})
        groups.append(group)
    return groups


def parse_environment(environment: list[str]) -> dict[str, str]:
    """Convert the CTest ENVIRONMENT list[str] to dict[str, str]:

    ["name=value", ..., "name=value"] -> {"name": "value", ...}
    """
    env: dict[str, str] = {}
    for item in environment:
        key, sep, value = item.partition("=")
        if not sep or not key:
            logger.warning(f"Ignoring malformed ENVIRONMENT entry {item!r} (expected NAME=VALUE)")
            continue
        env[key] = value
    return env


def parse_environment_modification(environment_modification: list[str]) -> list[dict[str, str]]:
    """Convert the CTest ENVIRONMENT_MODIFICATION list[str] to list[dict]:

    ["name=op:value", ..., "name=op:value"] -> [{"name": "name", "op": "op", "value": "value", ...}]
    """
    envmod: list[dict[str, str]] = []
    for item in environment_modification:
        if match := re.match("([^=]+)=([^:]*):(.*)", item):
            name, op, value = match.group(1), match.group(2), match.group(3)
            envmod.append({"name": name, "op": op, "value": value})
        else:
            envmod.append({"name": item, "op": "", "value": ""})
    return envmod


def read_resource_specs(file: str) -> dict:
    with open(file) as fh:
        data = json.load(fh)
    resource_specs = validate_resource_specs(data)
    return resource_specs


def validate_resource_specs(resource_specs: dict) -> dict:
    """Validate a resource spec file and return it with ``local`` as ``{type: [resource]}``.

    CTest's format (version 1.0) gives ``local`` as a list of resource sets; the resources
    of every set are merged.  Canary also reads its older form, where ``local`` is a single
    ``{type: [resource]}`` mapping.
    """
    resource = {
        "type": "object",
        "properties": {
            "id": {"type": ["string", "integer"]},
            "slots": {"type": "number", "default": 1},
        },
        "required": ["id"],
        "additionalProperties": False,
    }
    resource_set = {"type": "object", "additionalProperties": {"type": "array", "items": resource}}
    resource_spec_schema = {
        "type": "object",
        "properties": {
            "version": {
                "type": "object",
                "properties": {"major": {"type": "integer"}, "minor": {"type": "integer"}},
                "required": ["major", "minor"],
                "additionalProperties": False,
            },
            "local": {"anyOf": [{"type": "array", "items": resource_set}, resource_set]},
        },
        "required": ["local"],
        "additionalProperties": False,
    }
    validate(resource_specs, resource_spec_schema)
    data = copy.deepcopy(resource_specs)
    for resources in data["local"] if isinstance(data["local"], list) else [data["local"]]:
        for items in resources.values():
            for item in items:
                item["id"] = str(item["id"])
                item.setdefault("slots", 1)
    if isinstance(data["local"], list):
        merged: dict[str, list] = {}
        for resources in data["local"]:
            for type, items in resources.items():
                merged.setdefault(type, []).extend(items)
        data["local"] = merged
    return data
