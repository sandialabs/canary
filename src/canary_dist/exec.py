# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Run one distributed batch on its host: ``python3 -m canary_dist.exec BATCH_DIR``.

As :mod:`canary_hpc.exec`, with the pool the batch's job checked out of the distributed
pool.
"""


def main(argv: list[str] | None = None) -> int:
    from _canary.cli.argparsing import Parser
    from canary_hpc.exec import run_batch_dir

    from .batchexec import POOL_SOURCE

    parser = Parser(
        prog="python3 -m canary_dist.exec",
        description="Run the distributed batch in BATCH_DIR (internal: submit.sh runs it)",
    )
    parser.add_argument("batch_dir", metavar="BATCH_DIR", help="The batch's directory")
    args = parser.parse_args(argv)
    return run_batch_dir(args.batch_dir, source=POOL_SOURCE)


if __name__ == "__main__":
    from _canary.main import run_entry_point

    raise SystemExit(run_entry_point(main))
