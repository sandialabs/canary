# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

# ---------------------------------------------------------------------------
# Eager imports — needed at test-script runtime
# ---------------------------------------------------------------------------
# These are imported unconditionally because test scripts (*.pyt, *.vvt) need
# them at execution time without any attribute access indirection.

import argparse
import atexit
import sys
from pathlib import Path

import _canary.config as config
import _canary.core.status as status
from _canary.cli.argparsing import Parser
from _canary.config.config import Config
from _canary.core.error import TestDiffed
from _canary.core.error import TestFailed
from _canary.core.error import TestSkipped
from _canary.core.error import TestTimedOut
from _canary.core.job import BaseJob
from _canary.core.job import Job
from _canary.core.jobspec import Artifact
from _canary.core.jobspec import Asset
from _canary.core.jobspec import JobSpec
from _canary.core.jobspec import Mask
from _canary.core.jobspec_ir import DependencySelector
from _canary.core.jobspec_ir import JobSpecIR
from _canary.core.rules import Rule
from _canary.core.rules import RuleOutcome
from _canary.core.rules import RuntimeRule
from _canary.core.testinst import LockFileNotFoundError
from _canary.core.testinst import MissingTestInstance
from _canary.core.testinst import TestInstance
from _canary.core.testinst import TestMultiInstance
from _canary.execution.launcher import Launcher
from _canary.execution.launcher import SubprocessLauncher
from _canary.generation.generator import AbstractSpecGenerator
from _canary.plugins.hookspec import hookimpl
from _canary.plugins.hookspec import hookspec
from _canary.resource_pool import ResourcePool
from _canary.util import _difflib as difflib
from _canary.util import filesystem
from _canary.util import logging
from _canary.util import module
from _canary.util import rich as color
from _canary.util import shell
from _canary.util import string
from _canary.util import time
from _canary.util.executable import Executable
from _canary.util.query_data import load_query_data
from canary_pyt import directives
from canary_pyt import enums

from . import patterns

# Keeps ``import canary.directives`` working: the module itself is in canary_pyt.
sys.modules["canary.directives"] = directives

get_logger = logging.get_logger

# Backward-compatible aliases for ``parameterize(type=...)``; they are the strings
# ``"list"``, ``"centered"``, and ``"random"``, which new code passes directly.
list_parameter_space = enums.list_parameter_space
centered_parameter_space = enums.centered_parameter_space
random_parameter_space = enums.random_parameter_space

ResolvedSpec = JobSpec
AbstractTestGenerator = AbstractSpecGenerator
# ``TestCase`` is the historical name for ``Job``; kept for backward
# compatibility (still used by plugins).  Formerly re-exported from the
# now-removed ``_canary.testcase`` shim.
TestCase = Job


# ---------------------------------------------------------------------------
# Public API declarations
# ---------------------------------------------------------------------------
# CLI-only names (CanarySubcommand, Collector, console_main,
# Runner, NotAWorkspaceError, Session, ViewSettings, Workspace) are resolved
# lazily via __getattr__ below to avoid loading ~55 ms of CLI-only modules
# in every test subprocess that does `import canary`.

__all__ = [
    "Generator",
    "Collector",
    "config",
    "status",
    "Status",
    "enums",
    "Parser",
    "Config",
    "Runner",
    "Selector",
    "Rule",
    "RuntimeSelector",
    "RuntimeRule",
    "RuleOutcome",
    "Mask",
    "centered_parameter_space",
    "list_parameter_space",
    "random_parameter_space",
    "TestDiffed",
    "TestFailed",
    "TestSkipped",
    "TestTimedOut",
    "AbstractSpecGenerator",
    "AbstractTestGenerator",
    "hookimpl",
    "hookspec",
    "console_main",
    "CanaryPluginManager",
    "CanarySubcommand",
    "BaseJob",
    "Job",
    "TestCase",
    "Launcher",
    "logging",
    "ResourcePool",
    "MissingTestInstance",
    "SubprocessLauncher",
    "TestInstance",
    "TestMultiInstance",
    "get_instance",
    "get_job",
    "get_logger",
    "DependencySelector",
    "Artifact",
    "Asset",
    "JobSpec",
    "ResolvedSpec",
    "JobSpecIR",
    "color",
    "difflib",
    "filesystem",
    "print_spec_graph",
    "module",
    "shell",
    "string",
    "time",
    "Executable",
    "version",
    "version_info",
    "NotAWorkspaceError",
    "Session",
    "ViewSettings",
    "Workspace",
    "ScanPathsRequest",
    "load_query_data",
    "serialize",
    "xmlsafe",
    "CanaryCommand",
    "directives",
    "patterns",
]


class TestParser(argparse.ArgumentParser):
    def parse_args(self, args=None, namespace=None):
        namespace, unknown_args = super().parse_known_args(args, namespace)
        namespace.extra_args = unknown_args
        return namespace


def make_argument_parser() -> TestParser:
    parser = TestParser()
    parser.add_argument("--stage", default="run")
    parser.add_argument("--baseline", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-a", action="store_true")
    group.add_argument("--analyze", action="store_true")
    group.add_argument("--execute-analysis-sections", action="store_true")
    return parser


make_std_parser = make_argument_parser


def get_instance(arg_path: Path | str | None = None) -> TestInstance | MissingTestInstance:
    from _canary.core.testinst import load_instance

    try:
        return load_instance(arg_path)
    except LockFileNotFoundError:
        return MissingTestInstance(arg_path)


def get_job(arg_path: Path | str | None = None) -> Job | None:
    from _canary.workspace.workspace import load_job_from_file

    try:
        job = load_job_from_file(arg_path)
        atexit.register(lambda: job.save())
    except FileNotFoundError:
        return None
    return job


get_testcase = get_job


# ---------------------------------------------------------------------------
# Lazy attribute loader
# ---------------------------------------------------------------------------
# Names listed here are loaded on first access only.  This keeps `import canary`
# fast for test subprocesses while remaining fully transparent to CLI code and
# extension authors.

_LAZY_IMPORTS: dict[str, tuple[str, str | None]] = {
    # name -> (module_path, attribute_in_module); attribute None imports the module itself
    "CanarySubcommand": ("_canary.cli.base", "CanarySubcommand"),
    "CanaryPluginManager": ("_canary.plugins.pluginmanager", "CanaryPluginManager"),
    "Collector": ("_canary.generation.collect", "Collector"),
    "console_main": ("_canary.main", "console_main"),
    "Generator": ("_canary.generation.generate", "Generator"),
    "RuntimeSelector": ("_canary.engine.selector", "RuntimeSelector"),
    "Selector": ("_canary.engine.selector", "Selector"),
    "Runner": ("_canary.execution.runtest", "Runner"),
    "NotAWorkspaceError": ("_canary.workspace.workspace", "NotAWorkspaceError"),
    "Session": ("_canary.workspace.session", "Session"),
    "Workspace": ("_canary.workspace.workspace", "Workspace"),
    "ViewSettings": ("_canary.workspace.view", "ViewSettings"),
    "print_spec_graph": ("_canary.core.jobspec_graph", "print_spec_graph"),
    "Status": ("_canary.core.status", "Status"),
    "ScanPathsRequest": ("_canary.app.pathspec", "ScanPathsRequest"),
    "load_query_data": ("_canary.util.query_data", "load_query_data"),
    "serialize": ("_canary.util.serialize", "serialize"),
    "xmlsafe": ("_canary.util.xmlsafe", None),
    "CanaryCommand": ("_canary.testing", "CanaryCommand"),
}


def __getattr__(name: str):
    if name in _LAZY_IMPORTS:
        import importlib

        mod_path, attr = _LAZY_IMPORTS[name]
        mod = importlib.import_module(mod_path)
        value = mod if attr is None else getattr(mod, attr)
        # Cache in module globals so subsequent accesses skip __getattr__
        globals()[name] = value
        return value

    if name in ("version", "__version__", "version_info", "__version_info__"):
        from _canary import version as _v

        return getattr(_v, name)

    import canary_pyt

    if name == "FILE_SCANNING":
        return canary_pyt.FILE_SCANNING
    elif name == "test":
        test = type("Test", (), {"instance": get_instance()})()
        return test
    raise AttributeError(name)
