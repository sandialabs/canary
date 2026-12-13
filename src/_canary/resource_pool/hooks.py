# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import io
import os
import re
from typing import TYPE_CHECKING
from typing import Any

from .. import config
from ..plugins.hookspec import hookimpl
from ..util import cpu_count
from ..util import logging
from ..util import yaml_helper as yaml
from . import modifiers
from .oversubscribe import oversubscribe
from .rpool import Outcome
from .schemas import validate_resource_pool

if TYPE_CHECKING:
    from ..cli.argparsing import Parser
    from ..config import Config as CanaryConfig
    from ..core.job import Job
    from .rpool import ResourcePool


logger = logging.get_logger(__name__)
resource_regex = r"^([a-zA-Z_][a-zA-Z0-9_]*?)[:=](\d+)$"
_NODE_RESOURCE_TYPES = {"node", "nodes"}


@hookimpl
def canary_addconfig(config: "CanaryConfig") -> None:
    config.add_section("resource_pool", modifiers.schema(), normalize=modifiers.normalize)


@hookimpl
def canary_addoption(parser: "Parser") -> None:
    parser.add_argument(
        "-r",
        "--resource-pool",
        type=resource_t,
        action=update_action,
        dest="resource_pool_mods",
        metavar="TYPE=N",
        group="resource control",
        help="Run on one local node with N instances of resource TYPE; nodes=N for N such "
        "nodes, slots_per_TYPE=N for N slots on each instance of TYPE, or file=PATH to "
        "read the pool from a JSON or YAML file "
        f"[default: cpus={cpu_count(logical=False)}]",
    )
    parser.add_argument(
        "--resource-pool-file",
        dest="resource_pool_mods",
        type=pool_file_t,
        action=update_action,
        metavar="FILE",
        group="resource control",
        help="Read resource pool from this JSON or YAML file (the same as -r file=FILE)",
    )
    parser.add_argument(
        "--enable-hyperthreads",
        action="store_true",
        default=False,
        dest="resource_pool_enable_hyperthreads",
        group="resource control",
        help="Include hyperthreads in resource detection [default: %(default)s]",
    )
    parser.add_argument("--gpu-backend", type=_deprecated_gpu_backend, help=argparse.SUPPRESS)


def add_oversubscribe_option(parser: "Parser", command: str | tuple[str, ...]) -> None:
    """Add ``--oversubscribe`` to the *command* subparser(s).

    For plugins whose run-like subcommands build their own parser.  Call it from a
    ``canary_addoption`` implementation.
    """
    parser.add_argument(
        "--oversubscribe",
        dest="resource_pool_oversubscribe",
        action=update_action,
        type=resource_t,
        metavar="TYPE=N",
        command=command,
        group="resource control",
        help="Apply the multiplier N to the number of slots available "
        "per resource instance of type TYPE",
    )


@hookimpl(specname="canary_addoption")
def add_oversubscribe_options(parser: "Parser") -> None:
    add_oversubscribe_option(parser, command=("run", "config"))


@hookimpl(specname="canary_resource_pool_update")
def fill_missing_cpus(config: "CanaryConfig", pool: "ResourcePool") -> None:
    """Give a single-node pool with no CPUs the node's CPUs, logical ones with
    ``--enable-hyperthreads``.

    A pool another plugin fills may give only the resources it knows (a CTest resource
    spec often lists only GPUs).  A multi-node (HPC) pool and one whose CPUs are set are
    left alone.  Runs before :func:`canary_resource_pool_update`, so ``--oversubscribe``
    multiplies these CPUs too.
    """
    if len(pool.nodes) != 1:
        return
    node = pool.first_node()
    if node.get_resource("cpus"):
        return
    hyperthreads = bool(config.getoption("resource_pool_enable_hyperthreads"))
    node.set_resource_count("cpus", _detected_cpus(hyperthreads=hyperthreads))


# trylast: the slots of every instance other plugins add (discovered GPUs) are multiplied.
@hookimpl(trylast=True)
def canary_resource_pool_update(config: "CanaryConfig", pool: "ResourcePool") -> None:
    oversubscribe(pool, config.getoption("resource_pool_oversubscribe") or {})


@hookimpl
def canary_cmdline_modifyargs(parser: "Parser", args: argparse.Namespace) -> None:
    """Treat ``-c resource_pool:TYPE:N``, the older spelling of ``-r TYPE=N``, as ``-r``.

    An ``-r`` option wins over it.
    """
    section = (getattr(args, "config_mods", None) or {}).get("resource_pool")
    if not isinstance(section, dict):
        return
    requests = {k: section.pop(k) for k in list(section) if k not in modifiers.POOL_KEYS}
    if not requests:
        return
    args.resource_pool_mods = {**requests, **(getattr(args, "resource_pool_mods", None) or {})}
    if not section:
        args.config_mods.pop("resource_pool")


def _deprecated_gpu_backend(arg: str) -> None:
    msg: str = f"--gpu-backend={arg} is deprecated, "
    if arg.lower() in {"cuda", "nvidia"}:
        msg += "use -p canary_nvidia to enable NVIDIA gpu support"
    elif arg.lower() in {"rocm", "amd"}:
        msg += "use -p canary_amd to enable AMD gpu support"
    elif arg.lower() == "none":
        msg += "remove option"
    else:
        msg = "use -r gpus=N to populate resource pool with GPUs"
    raise argparse.ArgumentTypeError(msg)


@hookimpl(trylast=True, specname="canary_resource_pool_fill")
def fill_default_node_local_pool(config: "CanaryConfig") -> dict[str, Any]:
    """Initialize the default single-node resource pool"""
    local: dict[str, Any] = {"id": os.uname().nodename}
    resources = local.setdefault("resources", {})
    resources["cpus"] = _resource_specs(_detected_cpus(hyperthreads=False))
    resources["gpus"] = _resource_specs(_testing_gpus())
    pool: dict[str, Any] = {"additional_properties": {}, "nodes": [local]}
    return pool


def _detected_cpus(*, hyperthreads: bool) -> int:
    if var := os.getenv("CANARY_TESTING_CPUS"):
        return int(var)
    return cpu_count(logical=hyperthreads)


def _testing_gpus() -> int:
    return int(var) if (var := os.getenv("CANARY_TESTING_GPUS")) else 0


@hookimpl(trylast=True)
def canary_resource_pool_accommodates(case: "Job") -> Outcome:
    return config.resource_manager.get_pool().accommodates(case.required_resources())


@hookimpl(trylast=True)
def canary_resource_pool_count(type: "str") -> int:
    return config.resource_manager.get_pool().count(type)


@hookimpl(trylast=True)
def canary_resource_pool_count_per_node(type: "str") -> int:
    return config.resource_manager.get_pool().count(type)


@hookimpl(trylast=True)
def canary_resource_pool_types() -> list[str]:
    return config.resource_manager.get_pool().types


@hookimpl(trylast=True)
def canary_resource_pool_describe() -> str:
    fp = io.StringIO()
    config.resource_manager.get_pool().dump(fp)
    return fp.getvalue()


@hookimpl(tryfirst=True, specname="canary_resource_pool_fill")
def fill_requested_pool(config: "CanaryConfig") -> dict[str, Any] | None:
    """The pool ``-r`` and ``--enable-hyperthreads`` request, else the configured one."""
    requests: dict[str, Any] = dict(config.getoption("resource_pool_mods") or {})
    hyperthreads = bool(config.getoption("resource_pool_enable_hyperthreads"))
    if file := requests.pop("file", None):
        if requests or hyperthreads:
            given = [f"-r {k}={v}" for k, v in requests.items()]
            given += ["--enable-hyperthreads"] if hyperthreads else []
            raise ValueError(
                f"-r file={file} (--resource-pool-file) is the whole pool and cannot be "
                f"combined with {', '.join(given)}"
            )
        return read_pool_file(file)
    if requests or hyperthreads:
        return requested_pool(requests, hyperthreads=hyperthreads)
    return modifiers.configured_pool()


def read_pool_file(path: str) -> dict[str, Any]:
    """Read a pool file: a pool, bare or under a ``resource_pool`` key."""
    with open(path) as fh:
        data = yaml.safe_load(fh)
    payload = data["resource_pool"] if "resource_pool" in data else data
    pool: dict[str, Any] = validate_resource_pool(payload)
    pool["additional_properties"]["resource_pool_file"] = os.path.abspath(path)
    return pool


def requested_pool(requests: dict[str, int], *, hyperthreads: bool) -> dict[str, Any]:
    """The pool of ``-r`` *requests*: ``nodes`` identical local nodes.

    - ``nodes=N``: N nodes (default 1).
    - ``TYPE=N``: N instances of TYPE on each node; CPUs are detected (logical ones if
      *hyperthreads*) unless given, and there are no GPUs unless given.
    - ``slots_per_TYPE=N``: N slots on each instance of TYPE.
    """
    errors: list[str] = []
    counts: dict[str, int] = {}
    slots: dict[str, int] = {}
    nodes = 1
    for key, count in requests.items():
        if _is_node_type(key):
            nodes = count
        elif key.startswith("slots_per_"):
            if _is_node_type(key[len("slots_per_") :]):
                errors.append(f"Cannot define {key}={count}; nodes do not have slots")
            else:
                slots[_normalize_resource_type(key[len("slots_per_") :])] = count
        else:
            counts[_normalize_resource_type(key)] = count
    if nodes < 1:
        errors.append("Resource pool must contain at least one node")
    counts.setdefault("cpus", _detected_cpus(hyperthreads=hyperthreads))
    counts.setdefault("gpus", _testing_gpus())
    resources = {rtype: _resource_specs(count) for rtype, count in counts.items()}
    for rtype, count in slots.items():
        if rtype not in resources:
            errors.append(
                f"Cannot define slots_per_{rtype}={count} since {rtype} "
                "is not a defined resource pool member"
            )
            continue
        for instance in resources[rtype]:
            instance["slots"] *= count
    if errors:
        raise ValueError("; ".join(errors))
    ids = [_local_node_id(), *(str(i) for i in range(1, nodes))]
    requested = {**requests, **({"enable_hyperthreads": True} if hyperthreads else {})}
    return {
        "additional_properties": {"source": "-r", "requested": requested},
        "nodes": [{"id": ids if nodes > 1 else ids[0], "resources": resources}],
    }


def pool_file_t(path: str) -> dict[str, str]:
    """Check ``--resource-pool-file``/``-r file=`` *path* while parsing; ``{"file": path}``."""
    try:
        read_pool_file(path)
    except Exception as e:
        raise argparse.ArgumentTypeError(f"{path}: {e}") from e
    return {"file": os.path.abspath(path)}


def _resource_specs(count: int) -> list[dict[str, Any]]:
    return [{"id": str(j), "slots": 1} for j in range(count)]


def _local_node_id() -> str:
    return os.uname().nodename


def _normalize_resource_type(rtype: str) -> str:
    if not rtype.endswith("s"):
        rtype += "s"
    return rtype


def _is_node_type(rtype: str) -> bool:
    return rtype in _NODE_RESOURCE_TYPES


def resource_t(arg: str) -> dict[str, Any]:
    if arg.startswith(("file=", "file:")):
        return pool_file_t(arg[5:])
    if match := re.search(resource_regex, arg):
        type = match.group(1)
        count = int(match.group(2))
        return {type: count}
    raise ValueError(f"Unable to determine resource type and count from {arg}")


class update_action(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        result = getattr(namespace, self.dest, None) or {}
        for key, value in values.items():
            result[key] = value
        setattr(namespace, self.dest, result)
