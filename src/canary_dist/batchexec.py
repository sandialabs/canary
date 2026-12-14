# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import os
import shlex
import sys
from typing import TYPE_CHECKING
from typing import Any
from typing import Generator

import canary
import canary_hpc.batchexec as be
from _canary.util.envtransport import is_secret_name
from _canary.util.envtransport import is_valid_name

if TYPE_CHECKING:
    from canary_hpc.batchspec import BatchJob

logger = canary.get_logger(__name__)

#: The ``source`` of a dist batch's pool, which ``canary_dist.exec`` requires.
POOL_SOURCE = "distributed-checkout"


class HPCConnectDistRunner(be.HPCConnectBatchRunner):
    def batch_name_template(self) -> str:
        return canary.config.getoption("dist_batch_name") or "canary.{batch_short_id}"

    def batch_name_fields(self, batch: "BatchJob") -> dict[str, Any]:
        return {**super().batch_name_fields(batch), "hostname": hostname(batch)}

    def generate_resource_pool(self, batch: "BatchJob") -> None:
        """Write the batch's pool: the resources its job checked out, on their host.

        The server's resource ids are the host's own, so the ``node`` the adapter adds to
        each is dropped.
        """
        assert batch.job is not None
        allocation = batch.job.allocation
        resources = {
            rtype: [{k: v for k, v in rspec.items() if k != "node"} for rspec in rspecs]
            for rtype, rspecs in allocation["resources"].items()
        }
        host = hostname(batch)
        pool = {
            "allow_multinode": False,
            "additional_properties": {
                **allocation["metadata"],
                "source": POOL_SOURCE,
                "hostname": host,
            },
            "nodes": [{"id": host, "resources": resources}],
        }
        f = batch.workspace.joinpath("resource_pool.json")
        f.write_text(json.dumps({"resource_pool": pool}, indent=2))

    def rc_environ(self, batch: "BatchJob") -> dict[str, str | None]:
        variables = super().rc_environ(batch)
        export = canary.config.getoption("dist_export") or {}
        if export.get("ALL") == "==YES==":
            variables.update(self.filtered_env())
        else:
            for var, value in export.items():
                if value == "==YES==":
                    if env_value := os.getenv(var):
                        variables[var] = env_value
                else:
                    variables[var] = str(value)
        return variables

    @staticmethod
    def filtered_env() -> Generator[tuple[str, str], None, None]:
        """Environment forwarded by ``--export ALL``, minus shell internals and secrets.

        Credentials (tokens, passwords, keys -- see
        :func:`_canary.util.envtransport.is_secret_name`) are never forwarded
        implicitly: they would be written into the batch directory on a shared
        filesystem.  Export them explicitly by name to forward them.
        """
        for key, val in os.environ.items():
            if key.startswith(("_", "BASH_FUNC_")):
                continue
            if key in ("USER", "HOME", "PS1"):
                continue
            if not is_valid_name(key) or is_secret_name(key):
                continue
            yield (key, val)

    def extensions(self, batch: "BatchJob") -> dict[str, Any]:
        return {"remote_subprocess": {"host": hostname(batch)}}

    def canary_invocation(self, batch: "BatchJob") -> str:
        return shlex.join([sys.executable, "-m", "canary_dist.exec", str(batch.workspace.dir)])


def hostname(batch: "BatchJob") -> str:
    """The host the server checked the batch's resources out on."""
    assert batch.job is not None
    if host := batch.job.allocation["metadata"].get("hostname"):
        return host
    raise ValueError(f"{batch}: its allocation names no distributed host")
