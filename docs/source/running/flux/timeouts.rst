.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-timeouts:

Timeouts and timing
===================

Timeouts
--------

Three timeouts apply to a Flux run, in addition to each job's own timeout.

Queue timeout
   ``--timeout queue=T`` is the longest Canary waits for the allocation to be granted.
   The default is 20 minutes.  If it expires the run fails.

Allocation time limit
   The walltime requested for the allocation.  Canary rounds it up to whole minutes and
   passes it to Flux as ``--time-limit``.  It is the first of these that is set:

   1. ``--timeout allocation=T``
   2. a ``--time-limit`` (or ``-t``) given with ``--alloc-arg``, read as minutes unless it has
      a unit
   3. ``--timeout session=T``
   4. one hour

Job timeout
   Each job's timeout, as under ``canary run`` (the ``timeout`` directive and
   ``--timeout TYPE=T`` for keywords, ``multiplier`` and ``all``), becomes the time limit of its
   Flux job.

``T`` is a duration such as ``90`` (seconds), ``30m``, ``2h`` or ``1h30m``.

.. code-block:: console

   canary flux run --timeout queue=30m --timeout allocation=4h ./tests

Canary also stops waiting when the allocation time limit has passed on its own clock: it
cancels the jobs still outstanding, closes the allocation, and fails with "Session time
has expired".  Set the allocation time limit longer than the work you expect, since jobs
still running when Flux ends the allocation are lost.

Timing measurements
-------------------

For each job Canary stores a ``flux`` measurement (see :doc:`/results/measurements`) with the
Flux job id, the process information Flux reports, and three groups of timings, all in
seconds.

``timing.allocation``
   ``requested_at``, ``granted_at`` and ``wait_seconds``.  They are the same for every job of a
   run.

``timing.jobspec_v1``
   Timestamps for one job: ``submitted_at``, ``flux_started_at``, ``inner_opened_at``,
   ``inner_started_at``, ``inner_stopped_at``, ``inner_finished_at`` and ``flux_finished_at``.
   "Flux" marks the Flux job, "inner" the job's own run inside it.

``timing.durations``
   Intervals between those points, for example ``jobspec_submit_to_flux_start_seconds``
   (time Flux held the job before starting it), ``flux_start_to_inner_finish_seconds``,
   ``flux_jobspec_total_seconds``, and ``inner_total_seconds`` with its
   ``inner_pending_seconds``, ``inner_staging_seconds``, ``inner_command_seconds`` and
   ``inner_finishing_seconds`` phases.

``overhead``
   ``launch_seconds`` (Flux start to the job opening), ``return_seconds`` (job finishing to
   Flux job completing), and ``total_external_seconds``, their sum.  This is the cost Flux
   adds to the job.

The job's run time proper is ``inner_command_seconds``.  A large ``launch_seconds`` across
many short jobs is the reason to consider batching with :doc:`/running/hpc/index`.
