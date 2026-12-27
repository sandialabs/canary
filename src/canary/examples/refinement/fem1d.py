#!/usr/bin/env python3
# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The code under study: linear finite elements for -u'' = pi^2 sin(pi x), u(0) = u(1) = 0.

fem1d.py mesh -n ELEMENTS -o MESH          write a mesh of [0, 1]
fem1d.py solve MESH -o SOLUTION            solve on MESH; print error norms as JSON
"""

import argparse
import array
import json
import math
import time

VERSION = "1.0.0"


def solve(x: list[float]) -> list[float]:
    """The nodal values: a tridiagonal system, solved with the Thomas algorithm."""
    h = [b - a for a, b in zip(x, x[1:])]
    n = len(h)
    # The load is integrated against each hat function exactly.
    load = [
        (math.sin(math.pi * x[i]) - math.sin(math.pi * x[i - 1])) / h[i - 1]
        - (math.sin(math.pi * x[i + 1]) - math.sin(math.pi * x[i])) / h[i]
        for i in range(1, n)
    ]
    diagonal = [1 / h[i - 1] + 1 / h[i] for i in range(1, n)]
    for i in range(1, n - 1):
        factor = 1 / h[i] / diagonal[i - 1]
        diagonal[i] -= factor / h[i]
        load[i] += factor * load[i - 1]
    u = [0.0] * (n + 1)
    for i in range(n - 1, 0, -1):
        u[i] = (load[i - 1] + u[i + 1] / h[i]) / diagonal[i - 1]
    return u


def error_norms(x: list[float], u: list[float]) -> tuple[float, float]:
    """The L2 and H1-seminorm errors, by three-point Gauss quadrature on each element."""
    points = [(-math.sqrt(0.6), 5 / 9), (0.0, 8 / 9), (math.sqrt(0.6), 5 / 9)]
    l2 = h1 = 0.0
    for a, b, ua, ub in zip(x, x[1:], u, u[1:]):
        slope = (ub - ua) / (b - a)
        for point, weight in points:
            s = (a + b + point * (b - a)) / 2
            l2 += weight * (b - a) / 2 * (ua + slope * (s - a) - math.sin(math.pi * s)) ** 2
            h1 += weight * (b - a) / 2 * (slope - math.pi * math.cos(math.pi * s)) ** 2
    return math.sqrt(l2), math.sqrt(h1)


def main() -> None:
    parser = argparse.ArgumentParser(prog="fem1d.py")
    parser.add_argument("--version", action="version", version=f"fem1d {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True)
    mesh = commands.add_parser("mesh")
    mesh.add_argument("-n", type=int, required=True)
    mesh.add_argument("-o", required=True)
    solver = commands.add_parser("solve")
    solver.add_argument("mesh")
    solver.add_argument("-o", required=True)
    args = parser.parse_args()

    if args.command == "mesh":
        with open(args.o, "w") as fh:
            json.dump([i / args.n for i in range(args.n + 1)], fh)
        return

    with open(args.mesh) as fh:
        x = json.load(fh)
    start = time.perf_counter()
    u = solve(x)
    elapsed = time.perf_counter() - start
    with open(args.o, "wb") as fh:
        array.array("d", u).tofile(fh)
    l2, h1 = error_norms(x, u)
    print(json.dumps({"error_l2": l2, "error_h1": h1, "solve_time": elapsed}))


if __name__ == "__main__":
    main()
