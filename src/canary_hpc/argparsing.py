# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""argparse.Action subclasses for canary_hpc batch options"""

import argparse
import math
import os
import re
import shlex
from typing import Any

import canary
from _canary.util.string import csvsplit
from _canary.util.string import strip_quotes
from _canary.util.time import time_in_seconds

from .batching import MAX_COUNT
from .batching import BatchingSpec

logger = canary.get_logger(__name__)

#: The default of ``--hpc-allow-hyperthreading``.
CANARY_HPC_ALLOW_HYPERTHREADING_ENV = "CANARY_HPC_ALLOW_HYPERTHREADING"


def env_flag(name: str) -> bool:
    return os.getenv(name, "").lower() in ("1", "true", "yes", "on")


def _allow_hyperthreading_default() -> bool:
    return env_flag(CANARY_HPC_ALLOW_HYPERTHREADING_ENV)


class CanaryHPCSchedulerArgs(argparse.Action):
    """Arguments to pass directly to scheduler"""

    @staticmethod
    def defaults() -> list[str]:
        options: list[str] = []
        if arg := os.getenv("CANARY_HPC_SUBMIT_ARGS"):
            options.extend(shlex.split(arg))
        if arg := os.getenv("CANARY_HPC_SCHEDULER_ARGS"):
            options.extend(shlex.split(arg))
        return options

    def __call__(self, parser, namespace, values, option_string=None):
        del parser, option_string
        assert isinstance(values, str)
        args = getattr(namespace, self.dest, None) or self.defaults()
        args.extend(self.parse(strip_quotes(values)))
        setattr(namespace, self.dest, args)

    @staticmethod
    def parse(arg: str) -> list[str]:
        return csvsplit(strip_quotes(arg))


class CanaryHPCBatchExec(argparse.Action):
    "Arguments to determine how to partition test jobs"

    def __call__(self, parser, namespace, values, option_string=None):
        del parser, option_string
        assert isinstance(values, str)
        spec = self.parse(strip_quotes(values))
        setattr(namespace, self.dest, spec)

    @staticmethod
    def parse(value: str) -> dict[str, str]:
        spec: dict[str, str] = {}
        for arg in csvsplit(value):
            lowered = arg.lower()

            if match := re.search(r"^backend[:=](.*)$", lowered):
                spec["backend"] = match.group(1)
            elif match := re.search(r"^batch[:=](.*)$", lowered):
                spec["batch"] = match.group(1)
            elif match := re.search(r"^job[:=](.*)$", lowered):
                spec["job"] = match.group(1)

        if "backend" not in spec:
            raise ValueError("Batch exec spec missing required key 'backend'")
        if "batch" not in spec:
            raise ValueError("Batch exec spec missing required key 'batch'")

        return spec


class CanaryHPCBatchSpec(argparse.Action):
    @staticmethod
    def defaults() -> dict[str, Any]:
        return {"nodes": None, "layout": None, "count": None, "duration": None}

    def __call__(self, parser, namespace, values, option_string=None):
        del parser, option_string
        assert isinstance(values, str)
        current = getattr(namespace, self.dest, None)

        if current is None:
            spec = self.defaults()
        elif isinstance(current, dict):
            spec = dict(current)
        else:
            raise TypeError(f"unexpected {self.dest} type: {type(current).__name__}")

        spec.update(self.parse(strip_quotes(values)))
        setattr(namespace, self.dest, spec)

    @staticmethod
    def validate_and_set_defaults(spec: dict[str, Any] | BatchingSpec | None) -> BatchingSpec:
        if isinstance(spec, BatchingSpec):
            return spec

        data = CanaryHPCBatchSpec.defaults()
        if spec is not None:
            data.update(spec)

        return BatchingSpec.with_defaults(**data)

    @staticmethod
    def parse(value: str) -> dict[str, Any]:
        spec: dict[str, Any] = {}

        for arg in csvsplit(strip_quotes(value)):
            lowered = arg.lower()

            if match := re.search(r"^nodes[:=](any|same)$", lowered):
                spec["nodes"] = match.group(1)

            elif match := re.search(r"^atomic(?:[:=](true|false|1|0|yes|no))?$", lowered):
                # ``atomic`` is a boolean spelling of ``layout``:
                #   atomic            -> layout=atomic (default true)
                #   atomic:true/1/yes -> layout=atomic
                #   atomic:false/0/no -> layout=flat
                value_str = match.group(1)
                is_atomic = value_str in (None, "true", "1", "yes")
                spec["layout"] = "atomic" if is_atomic else "flat"

            elif match := re.search(r"^layout[:=](flat|atomic)$", lowered):
                spec["layout"] = match.group(1)

            elif match := re.search(r"^count[:=]([-]?\d+)$", lowered):
                count = int(match.group(1))
                if count <= 0:
                    raise ValueError("count <= 0")
                spec["count"] = count

            elif re.search(r"^count[:=]max$", lowered):
                spec["count"] = MAX_COUNT

            elif re.search(r"^count[:=]auto$", lowered):
                raise ValueError("count=auto is no longer supported; use duration=T")

            elif match := re.search(r"^duration[:=](.*)$", lowered):
                duration = time_in_seconds(match.group(1))
                if not 0 < duration < math.inf:
                    raise ValueError("batch duration must be > 0 and finite")
                spec["duration"] = duration

            else:
                raise ValueError(f"invalid batch spec arg: {arg}")

        return spec

    @staticmethod
    def helppage() -> str:
        description = """\
    Batch specification syntax

    A batch spec controls how Canary HPC groups test jobs into batches.

    Syntax:
        option=value[,option=value...]

    Notes:
    - Comma-separated option=value pairs
    - Order does not matter
    - Unknown options/values are invalid
    - Scheduler simulation width is computed by the HPC integration layer as:
          node_count * cpus_per_node
      It is not a user-facing batch-spec option.

    Options:

      count
          Controls how many batches are created.

          count=max
              create the maximum number of batches allowed by the selected mode.

              Without atomic (the default):
                  one test job per batch.

              With atomic:
                  one dependency-connected component per batch.

          count=N
              N is [1-9][0-9]*. Partition test jobs into at most N batches.

      duration
          Target approximate simulated runtime per batch.

          duration=N
              N is [0-9]+ seconds.

          duration=<go-duration>
              Go duration syntax such as: 40s, 2h, 4h30m30s, 45m

          Notes:
              Duration-targeted packing is not supported with atomic.

      atomic
          Controls dependency rules within and between batches.  Takes an
          optional boolean value; ``atomic`` on its own means ``atomic=true``.

          atomic (or atomic=true)
              Jobs within a batch MAY depend on each other.
              Batches do NOT depend on other batches.
              Requires nodes=any and defaults to count=max if no count is
              supplied.

          atomic=false (default)
              Jobs within a batch do NOT depend on each other.
              Batches MAY depend on other batches.

      nodes
          Controls whether tests in a batch must request the same node count.

          nodes=same (default)
              All test jobs in a batch require the same number of nodes.

          nodes=any
              Jobs within a batch may require different numbers of nodes.

    Examples:

      1) Time-targeted batching
          nodes=same,duration=1800
              Create batches of approximately 1800 simulated seconds each.

      2) Independent atomic batches
          atomic,nodes=any,count=2
              Partition dependency-connected components into at most 2
              independent batches.

      3) One test/component per batch
          count=max

      4) Limit the number of batches
          count=4

      5) Allow mixed node counts within a batch
          nodes=any,duration=30m
              Create ~30-minute batches, allowing tests with different node counts
              in the same batch."""
        return description


class DeprecatedArg(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        arg = option_string or self.option_strings[0]
        from _canary.util.deprecation import deprecated

        deprecated(arg, "it is ignored; remove it")


class CanaryHPCResourceSetter(argparse.Action):
    """Set one batching option from ``-b KEY=VALUE``."""

    def __call__(self, parser, namespace, values, option_string=None):
        try:
            self.set(namespace, values)
        except ValueError as e:
            raise argparse.ArgumentError(self, str(e)) from None

    def set(self, namespace: argparse.Namespace, values: str) -> None:
        if match := re.search(r"^spec=(.*)$", values):
            dest = "hpc_batchspec"
            raw = strip_quotes(match.group(1))

            current = getattr(namespace, dest, None)
            if current is None:
                spec = CanaryHPCBatchSpec.defaults()
            elif isinstance(current, dict):
                spec = dict(current)
            elif isinstance(current, BatchingSpec):
                # This should be rare if normalization happens later.
                spec = {
                    "nodes": current.node_policy,
                    "layout": current.layout,
                    "count": current.count,
                    "duration": current.duration,
                }
            else:
                raise TypeError(f"unexpected {dest} type: {type(current).__name__}")

            spec.update(CanaryHPCBatchSpec.parse(raw))
            setattr(namespace, dest, spec)

        elif match := re.search(r"^exec=(.*)$", values):
            dest = "hpc_batchexec"
            raw = strip_quotes(match.group(1))
            spec = CanaryHPCBatchExec.parse(raw)
            setattr(namespace, dest, spec)

        elif match := re.search(r"^workers[:=](\d+)$", values):
            workers = int(match.group(1))
            if workers <= 0:
                raise ValueError("batch workers <= 0")
            setattr(namespace, "hpc_batch_workers", workers)

        elif match := re.search(r"^(backend|scheduler|type)[:=](.+)$", values):
            raw = match.group(2)
            setattr(namespace, "hpc_backend", raw)

        elif match := re.search(r"^(name|job_name|job-name)[:=](.+)$", values):
            raw = strip_quotes(match.group(2))
            setattr(namespace, "hpc_batch_name", raw)

        elif match := re.search(r"^timeout[:=](.+)$", values):
            raw = strip_quotes(match.group(1))
            from _canary.util.deprecation import deprecated

            deprecated(f"-b timeout={raw}", "it has no effect on batching; remove it")

        elif match := re.search(r"^queue[_-]?timeout[:=](.+)$", values):
            # Backward compatibility: -b queue_timeout=T is the deprecated spelling
            # of --timeout queue=T.  Store it in the same `timeout` dict so it flows
            # through config.get_timeout("queue").
            from _canary.util.deprecation import deprecated

            deprecated("-b queue_timeout=T", "use --timeout queue=T")
            raw = strip_quotes(match.group(1))
            timeouts = getattr(namespace, "timeout", None) or {}
            timeouts["queue"] = time_in_seconds(raw)
            setattr(namespace, "timeout", timeouts)

        elif match := re.search(
            r"^allow[_-]hyperthreading(?:[:=](true|false|1|0|yes|no))?$", values.lower()
        ):
            value_str = match.group(1)
            enabled = value_str in (None, "true", "1", "yes")
            setattr(namespace, "hpc_allow_hyperthreading", enabled)

        elif values in ("exact_estimate", "exact-estimate"):
            setattr(namespace, "hpc_batch_exact_estimate", True)

        elif match := re.search(r"^(option|args|options|with)[:=](.*)$", values):
            dest = "hpc_submit_args"
            opts = getattr(namespace, dest, None) or CanaryHPCSchedulerArgs.defaults()
            raw = strip_quotes(match.group(2))
            opts.extend(CanaryHPCSchedulerArgs.parse(raw))
            setattr(namespace, dest, opts)

        else:
            raise ValueError(f"invalid batch value: {values!r}")
