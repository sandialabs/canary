# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The public canary API.

Every ``.pyt`` test imports this module in its own process, so ``import canary`` loads
only what a test uses: :mod:`canary.directives` and :func:`get_instance` (and
:func:`get_job`), defined or imported below.

Every other public name is for plugin authors and is imported on first use.  Each is
listed twice:

1. in the ``if TYPE_CHECKING:`` block, so editors and type checkers see it;
2. in ``_LAZY``, which :func:`__getattr__` reads at run time.

``tests/public_api/lazy_names.py`` checks that the two lists agree.  Once canary
requires Python 3.15, both become ``lazy from ... import ...`` statements (PEP 810)
and ``__getattr__`` goes away.
"""

import argparse
import atexit
import sys
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from canary_pyt import directives
from canary_pyt import enums

# ``import canary.directives`` and ``from canary.directives import ...`` find the module in
# canary_pyt; it is the same module object, not a copy.
sys.modules["canary.directives"] = directives

# Backward-compatible aliases for ``parameterize(type=...)``; they are the strings
# ``"list"``, ``"centered"``, and ``"random"``, which new code passes directly.
list_parameter_space = enums.list_parameter_space
centered_parameter_space = enums.centered_parameter_space
random_parameter_space = enums.random_parameter_space


if TYPE_CHECKING:
    import _canary.config as config
    import _canary.core.status as status
    from _canary.app.pathspec import ScanPathsRequest
    from _canary.cli.argparsing import Parser
    from _canary.cli.base import CanarySubcommand
    from _canary.config.config import Config
    from _canary.core.error import TestDiffed
    from _canary.core.error import TestFailed
    from _canary.core.error import TestSkipped
    from _canary.core.error import TestTimedOut
    from _canary.core.job import BaseJob
    from _canary.core.job import Job
    from _canary.core.job import Job as TestCase
    from _canary.core.jobspec import Artifact
    from _canary.core.jobspec import Asset
    from _canary.core.jobspec import JobSpec
    from _canary.core.jobspec import JobSpec as ResolvedSpec
    from _canary.core.jobspec import Mask
    from _canary.core.jobspec_graph import print_spec_graph
    from _canary.core.jobspec_ir import DependencySelector
    from _canary.core.jobspec_ir import JobSpecIR
    from _canary.core.rules import Rule
    from _canary.core.rules import RuleOutcome
    from _canary.core.rules import RuntimeRule
    from _canary.core.status import Status
    from _canary.core.testinst import LockFileNotFoundError
    from _canary.core.testinst import MissingTestInstance
    from _canary.core.testinst import TestInstance
    from _canary.core.testinst import TestMultiInstance
    from _canary.engine.selector import RuntimeSelector
    from _canary.engine.selector import Selector
    from _canary.execution.launcher import Launcher
    from _canary.execution.launcher import SubprocessLauncher
    from _canary.execution.runtest import Runner
    from _canary.generation.collect import Collector
    from _canary.generation.generate import Generator
    from _canary.generation.generator import AbstractSpecGenerator
    from _canary.generation.generator import AbstractSpecGenerator as AbstractTestGenerator
    from _canary.main import console_main
    from _canary.plugins.hookspec import hookimpl
    from _canary.plugins.hookspec import hookspec
    from _canary.plugins.pluginmanager import CanaryPluginManager
    from _canary.resource_pool import ResourcePool
    from _canary.testing import CanaryCommand
    from _canary.util import _difflib as difflib
    from _canary.util import filesystem
    from _canary.util import logging
    from _canary.util import module
    from _canary.util import rich as color
    from _canary.util import shell
    from _canary.util import string
    from _canary.util import time
    from _canary.util import xmlsafe
    from _canary.util.executable import Executable
    from _canary.util.logging import get_logger
    from _canary.util.query_data import load_query_data
    from _canary.util.serialize import serialize
    from _canary.version import version
    from _canary.version import version_info
    from _canary.workspace.session import Session
    from _canary.workspace.view import ViewSettings
    from _canary.workspace.workspace import NotAWorkspaceError
    from _canary.workspace.workspace import Workspace

    from . import patterns


#: name -> (module, attribute); attribute ``None`` means the module itself.
_LAZY: dict[str, tuple[str, str | None]] = {
    "config": ("_canary.config", None),
    "status": ("_canary.core.status", None),
    "ScanPathsRequest": ("_canary.app.pathspec", "ScanPathsRequest"),
    "Parser": ("_canary.cli.argparsing", "Parser"),
    "CanarySubcommand": ("_canary.cli.base", "CanarySubcommand"),
    "Config": ("_canary.config.config", "Config"),
    "TestDiffed": ("_canary.core.error", "TestDiffed"),
    "TestFailed": ("_canary.core.error", "TestFailed"),
    "TestSkipped": ("_canary.core.error", "TestSkipped"),
    "TestTimedOut": ("_canary.core.error", "TestTimedOut"),
    "BaseJob": ("_canary.core.job", "BaseJob"),
    "Job": ("_canary.core.job", "Job"),
    "TestCase": ("_canary.core.job", "Job"),
    "Artifact": ("_canary.core.jobspec", "Artifact"),
    "Asset": ("_canary.core.jobspec", "Asset"),
    "JobSpec": ("_canary.core.jobspec", "JobSpec"),
    "ResolvedSpec": ("_canary.core.jobspec", "JobSpec"),
    "Mask": ("_canary.core.jobspec", "Mask"),
    "print_spec_graph": ("_canary.core.jobspec_graph", "print_spec_graph"),
    "DependencySelector": ("_canary.core.jobspec_ir", "DependencySelector"),
    "JobSpecIR": ("_canary.core.jobspec_ir", "JobSpecIR"),
    "Rule": ("_canary.core.rules", "Rule"),
    "RuleOutcome": ("_canary.core.rules", "RuleOutcome"),
    "RuntimeRule": ("_canary.core.rules", "RuntimeRule"),
    "Status": ("_canary.core.status", "Status"),
    "LockFileNotFoundError": ("_canary.core.testinst", "LockFileNotFoundError"),
    "MissingTestInstance": ("_canary.core.testinst", "MissingTestInstance"),
    "TestInstance": ("_canary.core.testinst", "TestInstance"),
    "TestMultiInstance": ("_canary.core.testinst", "TestMultiInstance"),
    "RuntimeSelector": ("_canary.engine.selector", "RuntimeSelector"),
    "Selector": ("_canary.engine.selector", "Selector"),
    "Launcher": ("_canary.execution.launcher", "Launcher"),
    "SubprocessLauncher": ("_canary.execution.launcher", "SubprocessLauncher"),
    "Runner": ("_canary.execution.runtest", "Runner"),
    "Collector": ("_canary.generation.collect", "Collector"),
    "Generator": ("_canary.generation.generate", "Generator"),
    "AbstractSpecGenerator": ("_canary.generation.generator", "AbstractSpecGenerator"),
    "AbstractTestGenerator": ("_canary.generation.generator", "AbstractSpecGenerator"),
    "console_main": ("_canary.main", "console_main"),
    "hookimpl": ("_canary.plugins.hookspec", "hookimpl"),
    "hookspec": ("_canary.plugins.hookspec", "hookspec"),
    "CanaryPluginManager": ("_canary.plugins.pluginmanager", "CanaryPluginManager"),
    "ResourcePool": ("_canary.resource_pool", "ResourcePool"),
    "CanaryCommand": ("_canary.testing", "CanaryCommand"),
    "difflib": ("_canary.util._difflib", None),
    "filesystem": ("_canary.util.filesystem", None),
    "logging": ("_canary.util.logging", None),
    "module": ("_canary.util.module", None),
    "color": ("_canary.util.rich", None),
    "shell": ("_canary.util.shell", None),
    "string": ("_canary.util.string", None),
    "time": ("_canary.util.time", None),
    "xmlsafe": ("_canary.util.xmlsafe", None),
    "Executable": ("_canary.util.executable", "Executable"),
    "get_logger": ("_canary.util.logging", "get_logger"),
    "load_query_data": ("_canary.util.query_data", "load_query_data"),
    "serialize": ("_canary.util.serialize", "serialize"),
    "version": ("_canary.version", "version"),
    "version_info": ("_canary.version", "version_info"),
    "Session": ("_canary.workspace.session", "Session"),
    "ViewSettings": ("_canary.workspace.view", "ViewSettings"),
    "NotAWorkspaceError": ("_canary.workspace.workspace", "NotAWorkspaceError"),
    "Workspace": ("_canary.workspace.workspace", "Workspace"),
    "patterns": ("canary.patterns", None),
}


def __getattr__(name: str) -> Any:
    """Import a name from ``_LAZY`` on first use and keep it in this module's globals."""
    if name in _LAZY:
        module_name, attr = _LAZY[name]
        value = import_module(module_name)
        if attr is not None:
            value = getattr(value, attr)
        globals()[name] = value
        return value
    if name in ("__version__", "__version_info__"):
        return __getattr__(name.strip("_"))
    if name == "FILE_SCANNING":  # read each time: canary_pyt sets it while loading a file
        import canary_pyt

        return canary_pyt.FILE_SCANNING
    if name == "test":  # ``canary.test.instance``, the old spelling of get_instance()
        return type("Test", (), {"instance": get_instance()})()
    raise AttributeError(f"module 'canary' has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY))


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


def get_instance(arg_path: Path | str | None = None) -> "TestInstance | MissingTestInstance":
    """The running test's instance: its parameters, dependencies and files.

    Outside a canary job (no lock file found), a :class:`MissingTestInstance`.
    """
    from _canary.core.testinst import LockFileNotFoundError
    from _canary.core.testinst import MissingTestInstance
    from _canary.core.testinst import load_instance

    try:
        return load_instance(arg_path)
    except LockFileNotFoundError:
        return MissingTestInstance(arg_path)


def get_job(arg_path: Path | str | None = None) -> "Job | None":
    from _canary.workspace.workspace import load_job_from_file

    try:
        job = load_job_from_file(arg_path)
        atexit.register(lambda: job.save())
    except FileNotFoundError:
        return None
    return job


get_testcase = get_job
