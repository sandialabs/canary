# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import canary


@canary.hookimpl
def canary_cdash_labels(case: canary.Job) -> list[str]:
    # Returning a list replaces the default labels, which are the job's keywords.
    return [*case.spec.keywords, f"family:{case.spec.family}"]


@canary.hookimpl
def canary_cdash_subproject_label(case: canary.Job) -> str | None:
    if "analysis" in case.spec.keywords:
        return "Analysis"
    return None


@canary.hookimpl
def canary_cdash_named_measurements(case: canary.Job) -> dict[str, str] | None:
    # Measurements are posted already; post the analysis verdict under a name of its own too.
    if (verdict := case.measurements.data.get("analysis.verdict")) is not None:
        return {"verdict": str(verdict)}
    return None
