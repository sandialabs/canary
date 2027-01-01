.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _hpc-timeouts:

Timeouts in a scheduler run
===========================

A scheduler run has more places to run out of time than a local one: a batch waits in a
queue, then runs under a wall limit the scheduler enforces, and each job inside it has
its own timeout.  This page describes each limit, how to set it, and how to tell which
one stopped your run.

:Commands: :ref:`canary hpc run <canary-hpc-run>`

``canary hpc run`` takes the same ``--timeout KEY=T`` settings as ``canary run`` (see
:ref:`configuration-sections`), one ``KEY=T`` per ``--timeout``.  ``queue``, ``session``
and ``multiplier`` are described below.  Any other key names a test keyword, so
``--timeout long=1h`` gives jobs with the ``long`` keyword a 1-hour timeout.

.. code-block:: console

   canary hpc run --backend slurm --timeout queue=30m --timeout session=3h --timeout long=1h ./tests

Queue timeout
-------------

``--timeout queue=T`` limits how long a batch may wait in the scheduler queue.  The
clock starts when Canary submits the batch and stops when the batch starts running.  A
batch that has not started by then is cancelled.  The default is 4 hours.  Schedulers
keep a pending job indefinitely, so Canary enforces this limit itself.

Batch wall limit
----------------

The wall limit is the time Canary asks the scheduler for when it submits a batch; the
scheduler ends the batch when it runs out.  There is no Canary option for it.  Canary
computes it:

* A batch of one job gets ``M`` times the job's timeout, where ``M`` is the timeout
  multiplier.
* A batch of several jobs gets 1.25 times the packer's upper bound on the batch's run
  time, which comes from the jobs' run-time estimates.  It is capped at ``M`` times the
  sum of the jobs' timeouts.
* No wall limit is less than 5 minutes, since a batch needs time to start.

If Canary loses contact with the scheduler, it cancels a batch that has run for twice
its wall limit.

To pin the wall limit instead, give the scheduler's time flag in ``--submit-arg``:
``--time``, ``-t``, or ``--time-limit``.  The last one given wins.  The value is
``HH:MM:SS``, ``MM:SS``, or a duration such as ``2h``.  A bare number is minutes for
``--time`` and ``-t``, and seconds for ``--time-limit``.  Flux reads a bare ``--time-limit`` as
minutes and takes only one unit, so give it as ``90m``, not ``90`` or ``1h30m``.

.. code-block:: console

   canary hpc run --backend slurm --submit-arg="-t 2:00:00" ./tests
   canary hpc run --backend flux --submit-arg="--time-limit=2h" ./tests

Canary reads only those flags.  PBS's ``-l walltime=2:00:00`` reaches the scheduler, but
it does not replace the wall limit Canary computed.

Job timeouts and the multiplier
-------------------------------

Each job keeps the timeout it has in a local run, and Canary kills a job that exceeds it
inside the batch.  ``--timeout multiplier=M`` scales every job's timeout by ``M`` and the
single-job wall limit with it:

.. code-block:: console

   canary hpc run --backend slurm --timeout multiplier=3 ./tests

The run-time estimates behind a multi-job wall limit are not multiplied, but the cap on
that limit is.

Session timeout
---------------

``--timeout session=T`` limits the whole run.  The clock starts when Canary starts
running batches.  At ``T``, the jobs in batches still running end ``INTERRUPTED`` and the
jobs in batches not yet started end ``CANCELLED``.  Canary excludes a job whose timeout
is not less than ``T`` before the run starts.  There is no session limit by default.

Which limit stopped the run
---------------------------

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Limit
     - What you see
   * - Job timeout
     - The job's status is ``timeout``.  The rest of the batch carries on.
   * - Batch wall limit
     - Jobs that had not finished get the status ``BROKEN`` with a reason that starts
       ``Did not complete: the scheduler ended the allocation at its time limit``.
       ``canary query BATCH_ID measurements.batch.scheduler`` shows the scheduler's termination
       reason when it reports one.
   * - Queue timeout
     - The batch never starts, and its error reads ``Batch ID exceeded queue timeout
       ...; raise with --timeout queue=T``.
   * - Lost contact with the scheduler
     - The error reads ``exceeded canary backstop ... scheduler communication may have
       been lost``.
   * - Session timeout
     - Jobs end ``INTERRUPTED`` or ``CANCELLED``.

If the wall limit stopped the batch, raise it with ``--submit-arg``, or form smaller
batches (see :doc:`/running/hpc/batching`).  To see how long batches waited and ran, use
the commands in :doc:`/running/hpc/monitoring`.
