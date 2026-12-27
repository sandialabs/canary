#!/bin/sh
# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

# A solver wrapper: run the solver, then record what it produced in the job's results.
# Both commands find the job through variables that Canary sets for every job.
set -e
iterations=17
canary measurement "{\"max_stress\": 412.5, \"solver.iterations\": $iterations}"
canary annotate "converged in $iterations iterations" --author solver-wrapper
