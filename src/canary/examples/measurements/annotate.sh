#!/bin/sh
# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

# A solver wrapper: run the solver, then record what it produced in the job's results.
# canary annotate finds the job through CANARY_LOCKFILE, which Canary sets for every job.
set -e
iterations=17
canary annotate -r software name=my_fe_solver version=2026.2
canary annotate -m max_stress=412.5 -m solver.iterations=$iterations
canary annotate -r note text="converged in $iterations iterations" --author solver-wrapper
