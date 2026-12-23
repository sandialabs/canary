# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import argparse
import os
import re
import sys
import typing

import canary
from _canary.core.status import Outcome
from _canary.util.query_data import load_query_data

from .vvt import VVTestAdapter
from .vvt import VVTestLoader
from .vvt import VVTestLockEmitter
from .vvt import VVTestModel

logger = canary.get_logger(__name__)


class VVTestSpecGenerator(canary.AbstractSpecGenerator):
    file_patterns: typing.ClassVar[tuple[str, ...]] = ("*.vvt",)

    def __init__(self, root: str, path: str | None = None) -> None:
        super().__init__(root, path=path)
        self.model = VVTestModel(root=self.root, path=self.path)  # whatever context needed
        self.adapter = VVTestAdapter(self.model)
        calls = VVTestLoader(file=self.file).parse()
        self.adapter.apply(calls)

    def lock(self, on_options=None):
        return VVTestLockEmitter().lock(self.model, on_options=on_options)

    def describe(self, on_options: list[str] | None = None) -> str:
        import io
        import os

        from _canary.core.jobspec_graph import print_spec_graph
        from _canary.generation.generate import resolve
        from _canary.util.field import Field
        from _canary.util.string import pluralize

        file = io.StringIO()
        file.write(f"--- {self.name} ------------\n")
        file.write(f"File: {self.file}\n")
        file.write(f"Keywords: {', '.join(self.model.get_keywords(on_options=on_options))}\n")
        options = self.model.option_expressions()
        if options:
            file.write(f"Recognized options: {', '.join(options)}\n")

        # Print raw (unsubstituted) source specs if present
        if hasattr(self.model, "sources") and isinstance(getattr(self.model, "sources"), Field):
            src_field = getattr(self.model, "sources")
            if src_field.items:
                file.write("Source files:\n")
                grouped: dict[str, list[tuple[str, str | None]]] = {}
                for c in src_field.items:
                    s = c.value
                    grouped.setdefault(s.action, []).append((s.src, s.dst))
                for action, files in grouped.items():
                    file.write(f"  {action.title()}:\n")
                    for src, dst in files:
                        file.write(f"    {src}")
                        if dst and dst != os.path.basename(src):
                            file.write(f" -> {dst}")
                        file.write("\n")

        try:
            specs = self.lock(on_options=on_options)
            resolved = resolve(specs)
            n = len(specs)
            opts = ", ".join(on_options or [])
            file.write(f"{n} test {pluralize('spec', n)} using on_options={opts}:\n")
            try:
                print_spec_graph(resolved, file=file)
            except Exception:  # nosec B110
                pass
        except Exception:
            logger.warning("Unable to generate dependency graph")
        return file.getvalue()

    def info(self) -> dict[str, typing.Any]:
        info: dict[str, typing.Any] = super().info()
        info["keywords"] = self.model.get_keywords()
        info["options"] = self.model.option_expressions()
        return info


@canary.hookimpl
def canary_collect_start(collector) -> None:
    collector.add_generator(VVTestSpecGenerator)


@canary.hookimpl
def canary_generate_modifyitems(generator: "canary.Generator") -> None:
    for spec in generator.specs:
        if spec.file_path.suffix == ".vvt":
            spec.stdout = "execute.log"
            spec.stderr = None
            set_vvtest_exec_path(spec)
            if "np" in spec.parameters:
                spec.meta_parameters["cpus"] = spec.parameters["np"]
            if "ndevice" in spec.parameters:
                spec.meta_parameters["gpus"] = spec.parameters["ndevice"]
            if "nnode" in spec.parameters:
                spec.meta_parameters["nodes"] = spec.parameters["nnode"]


@canary.hookimpl
def canary_cdash_name(case: canary.Job) -> str | None:
    if not case.spec.file_path.suffix == ".vvt":
        return None
    elif not case.spec.parameters:
        return case.spec.family
    _, _, s = case.spec.exec_path.name.partition(".")
    pattern = re.compile(r"([^.=]+)=.*?(?=\. [^.=]+=|$)", re.VERBOSE)
    s_params = ",".join([m.group() for m in pattern.finditer(s)])
    return f"{case.spec.family}[{s_params}]"


@canary.hookimpl
def canary_runtest_environment(case: "canary.Job") -> None:
    if case.spec.file_path.suffix == ".vvt":
        add_config_dirs_to_paths(case)


@canary.hookimpl
def canary_runtest_start(case: "canary.Job") -> None:
    if case.spec.file_path.suffix == ".vvt":
        with canary.filesystem.working_dir(case.workspace.dir):
            write_vvtest_util(case)


@canary.hookimpl(tryfirst=True)
def canary_runtest_rebaseline(case: "canary.Job") -> None:
    if case.spec.file_path.suffix == ".vvt":
        # The baseline script runs after this hook (tryfirst) and reads is_baseline from
        # vvtest_util.py, which the run wrote with is_baseline=False.
        with canary.filesystem.working_dir(case.workspace.dir):
            write_vvtest_util(case, baseline=True)


@canary.hookimpl
def canary_addoption(parser: "canary.Parser") -> None:
    parser.add_argument(
        "-R",
        action=RerunAction,
        nargs=0,
        command="run",
        group="vvtest options",
        dest="vvtest_runall",
        help="Rerun tests. Normally tests are not run if they previously completed.",
    )
    parser.add_argument(
        "-a",
        "--analyze",
        action=AnalyzeAction,
        nargs=0,
        command="run",
        group="vvtest options",
        dest="analyze",
        help="Only run the analysis sections of each test. Note that a test must be written to "
        "support this option (using the vvtest_util.is_analysis_only flag) otherwise the whole "
        "test is run.",
    )
    parser.add_argument(
        "--vvtest-config",
        action="append",
        command="run",
        group="vvtest options",
        dest="vvtest_config",
        metavar="DIR",
        help="A vvtest configuration directory, searched before canary_vvtest's own, which "
        "provides script_util.  The directories are vvtest_util.CONFIGDIR and are put on the "
        "PYTHONPATH and PATH of .vvt tests.  May be repeated; DIR may be a colon-separated list.  "
        "Defaults to $VVTEST_CONFIGDIR.",
    )


@canary.hookimpl
def canary_capabilities() -> dict[str, typing.Any] | None:
    return load_query_data("canary_vvtest.data", "capabilities.json")


@canary.hookimpl
def canary_skills() -> dict[str, typing.Any] | None:
    return load_query_data("canary_vvtest.data", "skills.json")


def set_vvtest_exec_path(spec: "canary.JobSpec") -> None:
    """Set the execution path of the job

    In the vvtest generator we call ``scalar.cast`` on each value.  That operation puts a
    ``string`` attribute on each value that is the string parameter given in the vvtest file.  this
    parameter is used for constructing execution path
    """
    getstr = lambda v: getattr(v, "string", str(v))
    parts = [f"{p}={getstr(spec.parameters[p])}" for p in sorted(spec.parameters.keys())]
    name = spec.family
    if parts:
        name = "%s.%s" % (name, ".".join(parts))
    spec.exec_path = spec.file_path.parent / name
    spec.view_path = spec.file_path.parent / name


class RerunAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, "only", "all")


class AnalyzeAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        script_args = getattr(namespace, "script_args", None) or []
        script_args.append("--execute-analysis-sections")
        setattr(namespace, "script_args", list(script_args))
        opts = getattr(namespace, "canary_vvtest", None) or {}
        opts[self.dest] = True
        setattr(namespace, "canary_vvtest", opts)


BUILTIN_CONFIG_DIR = os.path.join(os.path.dirname(__file__), "third_party")


def config_dirs() -> list[str]:
    """vvtest's configuration directories: those given by ``--vvtest-config`` (else
    ``$VVTEST_CONFIGDIR``), then canary_vvtest's own, which holds ``script_util``."""
    specs: list[str] = canary.config.getoption("vvtest_config") or []
    if not specs and (env := os.getenv("VVTEST_CONFIGDIR", "").strip()):
        specs = [env]
    dirs: list[str] = []
    for spec in specs:
        for path in spec.split(":"):
            if path and (path := os.path.normpath(os.path.abspath(path))) not in dirs:
                dirs.append(path)
    if BUILTIN_CONFIG_DIR not in dirs:
        dirs.append(BUILTIN_CONFIG_DIR)
    return dirs


def add_config_dirs_to_paths(job: "canary.Job") -> None:
    """Put the configuration directories on the job's ``PYTHONPATH`` and ``PATH``, after the
    directories canary puts first (the job's and its test file's), as vvtest does."""
    leading = {str(job.workspace.dir), str(job.spec.file.parent)}
    for name in ("PYTHONPATH", "PATH"):
        value = job.variables.get(name)
        if value is None:
            value = os.environ.get(name, "")
        parts = [_ for _ in value.split(":") if _] if value else []
        index = 0
        while index < len(parts) and parts[index] in leading:
            index += 1
        new = [d for d in config_dirs() if d not in parts]
        job.variables[name] = ":".join(parts[:index] + new + parts[index:])


def write_vvtest_util(job: "canary.Job", *, baseline: bool = False) -> None:
    if not job.spec.file_path.suffix == ".vvt":
        return
    attrs = get_vvtest_attrs(job, baseline=baseline)
    # One ``KEY = repr(value)`` line each, as vvtest writes them: script_util.deputils reads
    # this file line by line rather than importing it
    with job.workspace.openfile("vvtest_util.py", "w") as fh:
        fh.write("import os\n")
        fh.write("import sys\n")
        for key, value in attrs.items():
            if isinstance(value, str) and "in sys.argv" in value:
                fh.write(f"{key} = {value}\n")
            else:
                fh.write(f"{key} = {python_literal(value)!r}\n")


def python_literal(value: typing.Any) -> typing.Any:
    """``value`` as plain Python containers and scalars, whose ``repr`` is a literal."""
    if isinstance(value, dict):
        return {str(k): python_literal(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [python_literal(v) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    return str(value)


@typing.no_type_check
def get_vvtest_attrs(job: "canary.Job", *, baseline: bool = False) -> dict:
    attrs = {}
    compiler_spec = None
    if vendor := canary.config.get("cmake:compiler:vendor"):
        version = canary.config.get("cmake:compiler:version")
        compiler_spec = f"{vendor}@{version}"
    attrs["JOBID"] = job.spec.id
    attrs["CASEID"] = job.spec.id
    attrs["NAME"] = job.spec.family
    attrs["TESTID"] = job.spec.fullname
    attrs["PLATFORM"] = sys.platform.lower()
    attrs["COMPILER"] = compiler_spec or "UNKNOWN@UNKNOWN"
    attrs["TESTROOT"] = str(job.workspace.root)
    attrs["VVTESTSRC"] = ""
    attrs["PROJECT"] = ""
    attrs["OPTIONS"] = job.spec.options or []  # those -o options its generation used
    attrs["OPTIONS_OFF"] = []
    attrs["SRCDIR"] = str(job.spec.file.parent)
    attrs["CONFIGDIR"] = config_dirs()
    attrs["TIMEOUT"] = job.spec.timeout
    attrs["KEYWORDS"] = job.spec.keywords
    # Canary's own codes, so that exiting with them diffs or skips the job.  (vvtest's skip
    # code is 63, which Canary would count as a failure.)
    attrs["diff_exit_status"] = Outcome.DIFFED.value
    attrs["skip_exit_status"] = Outcome.SKIPPED.value

    # tjfulle: the vvtest_util.opt_analyze and vvtest_util.is_analysis_only attributes seem to
    # always be the same to me.  so far as I can tell, if you set -a/--analyze on the command line
    # the runtime config 'analyze' is set to True.  When vvtest writes out vvtest_util.py it writes
    #   - ``vvtest_util.is_analysis_only = rtconfig.getAttr("analyze")``; and
    #   - ``vvtest_util.opt_analyze = '--execute-analysis-sections' in sys.argv[1:].
    # ``--execute-analysis-sections`` is a appended to a test script's command line if
    # rtconfig.getAttr("analyze") is True.  Thus, it seems that there is no differenece between
    # ``opt_analyze`` and ``is_analysis_only``.  In canary, --execute-analysis-sections is added
    # in the AnalyzeAction class below
    analyze_check = "'--execute-analysis-sections' in sys.argv[1:]"
    attrs["opt_analyze"] = attrs["is_analysis_only"] = analyze_check

    attrs["is_analyze"] = "multicase" in job.spec.attributes
    attrs["is_baseline"] = baseline
    attrs["PARAM_DICT"] = job.spec.parameters or {}
    for key, val in job.spec.parameters.items():
        attrs[key] = val
    if attrs["is_analyze"]:
        for paramset in job.spec.attributes["paramsets"]:
            key = "_".join(paramset["keys"])
            table = attrs.setdefault(f"PARAM_{key}", [])
            for row in paramset["values"]:
                if len(paramset["keys"]) == 1:
                    table.append(row[0])
                else:
                    table.append(list(row))

    # DEPDIRS and DEPDIRMAP should always exist.
    attrs["DEPDIRS"] = sorted(str(dep.job.workspace.dir) for dep in job.dependencies)
    attrs["DEPDIRMAP"] = dependency_directory_map(job)

    attrs["exec_dir"] = str(job.workspace.dir)
    attrs["exec_root"] = str(job.workspace.root)
    attrs["exec_path"] = str(job.workspace.path)
    attrs["file_root"] = str(job.spec.file_root)
    attrs["file_dir"] = str(job.spec.file.parent)
    attrs["file_path"] = str(job.spec.file_path)

    attrs["RESOURCE_np"] = job.cpus
    attrs["RESOURCE_IDS_np"] = [int(_) for _ in job.cpu_ids]
    attrs["RESOURCE_TOTAL_np"] = resource_total("cpus")
    attrs["RESOURCE_ndevice"] = job.gpus
    attrs["RESOURCE_IDS_ndevice"] = [int(_) for _ in job.gpu_ids]
    attrs["RESOURCE_TOTAL_ndevice"] = resource_total("gpus")

    return attrs


def dependency_directory_map(job: "canary.Job") -> dict[str, list[str]]:
    """vvtest's ``DEPDIRMAP``: each ``depends on`` pattern, as written, mapped to the sorted
    execution directories of the dependencies it matched.

    As in vvtest, a dependency matched by more than one pattern is listed under the last of
    them, and dependencies no pattern names (an analyze test's children) are left out.
    """
    directories = {dep.job.id: str(dep.job.workspace.dir) for dep in job.dependencies}
    pattern_of: dict[str, str] = {}
    for spec_dep in job.spec.dependencies:
        spec_id = spec_dep.spec["id"] if isinstance(spec_dep.spec, dict) else spec_dep.spec.id
        if spec_dep.labels and spec_id in directories:
            pattern_of[directories[spec_id]] = spec_dep.labels[-1]
    depdirmap: dict[str, list[str]] = {}
    for directory, pattern in pattern_of.items():
        depdirmap.setdefault(pattern, []).append(directory)
    return {pattern: sorted(dirs) for pattern, dirs in depdirmap.items()}


def resource_total(type: str) -> int:
    """The number of ``type`` resources in the pool the job runs on, vvtest's
    ``RESOURCE_TOTAL_np``/``RESOURCE_TOTAL_ndevice``; 0 for a type the pool lacks."""
    from _canary.resource_pool.rpool import ResourceUnavailable

    try:
        return canary.config.resource_manager.count(type)
    except ResourceUnavailable:
        return 0
