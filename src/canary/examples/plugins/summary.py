# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import canary


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    measured = [job for job in session.jobs if "max_stress" in job.measurements.data]
    session.add_measurement("jobs_with_max_stress", len(measured))
