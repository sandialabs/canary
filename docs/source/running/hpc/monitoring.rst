.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _hpc-monitoring:

Monitoring a run and finding failures
=====================================

A run through a scheduler can take hours, and most of that time Canary is waiting.  While
it waits, you can ask the workspace how the batches are doing.  These commands read the
session's files, so they work from a second terminal, and after the run ends or is
interrupted.

:Commands: :ref:`canary query <canary-query>`, :ref:`canary hpc log <canary-hpc-log>`, :ref:`canary status <canary-status>`, :ref:`canary log <canary-log>`

Progress
--------

``canary query batches --progress`` prints one line that counts the session's batches by
state.  Here a run makes two batches with the ``shell`` backend:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary hpc run --backend shell --batch-spec count=2 ./basic", "cwd": "examples"}, {"args": "canary query batches --progress", "cwd": "examples"}]

A batch is in one of four scheduler states:

``unsubmitted``
  Canary has not yet sent the batch to the scheduler.

``pending``
  The scheduler has the batch and is waiting for nodes.

``running``
  The batch is running on its allocation.

``done``
  The batch finished.  Its pass or fail outcome is in ``status.category``.

Without ``--progress``, ``canary query batches`` prints a JSON array with one entry per
batch.  Each entry has the batch's ``id`` and 7-character ``id_prefix``, ``job_count``,
``estimated_runtime`` in seconds, ``node_count``, ``scheduler_state``, ``status``, and
``timings``.  Use ``--session`` to name another session (the default is ``latest``), and
``--terse`` for compact output.

Filtering batches
-----------------

``--where EXPR`` keeps the batches for which the expression is true.  Compare any field
with ``==`` and compare the numbers in ``timings`` with ``<`` and ``>``:

.. code-block:: console

   canary query batches --where "scheduler_state==pending" --progress
   canary query batches --where "status.category==FAIL" --terse
   canary query batches --where "timings.queue_wait>3600" --terse

The last command lists the batches that waited more than an hour in the queue.
``timings`` has ``queue_wait``, ``running``, and ``total``, all in seconds.

Examining one batch
-------------------

``canary query batch BATCH_ID`` prints the batch's record, ``batch.lock``.  ``BATCH_ID``
is the 7-character prefix or the full ID.  Give a path to read part of the record, and
``--list`` to see which paths exist:

.. code-block:: console

   canary query batch 585cc3b --list
   canary query batch 585cc3b status
   canary query batch 585cc3b times
   canary query batch 585cc3b scheduler

``status`` is the batch's outcome and reason, ``times`` the queue and run times,
``scheduler`` the backend and the scheduler's job ID, and ``summary`` the list of jobs
that did not pass, with the reason and directory of each.  ``summary`` is ``null`` until
the batch finishes.  :doc:`/running/hpc/batch-workspaces` describes the whole record.

Reading a batch's log
---------------------

``canary hpc log BATCH_ID`` prints the output of the Canary process that ran inside the
batch, the file ``canary-out.txt`` in the batch's directory.  It names each job as it is
submitted, started, and finished, with the result and duration, and ends with a progress
line:

.. code-block:: console

   $ canary hpc log 585cc3b
   .canary/sessions/2026-12-01T14-42-10.553201/585cc3b/canary-out.txt:
   [info] Selected 26 tests from batch 585cc3b1-5497-4cc5-aa3e-d62bb71fa615
   ...
   14:43:48.22  job   6c24d3e  finished   rank=26/26 worker=5 duration=00:00:02 result=TIMEOUT reason=Test exceeded timeout of 2.0 s
   14:43:48.23  progress       unit=job done=26/26 running=0 submitted=0 queued=0 fail=3 notrun=1 pass=22

Give ``canary hpc log`` the batch ID.  It searches every session in the workspace for a
batch with that prefix.  Without an ID it looks at the latest session that ran batches:
if that session ran one batch, it prints that batch's log, and otherwise it lists the
session's batch IDs.  The output of an individual job is in the job's own log; read it
with ``canary log`` as after a local run (see :doc:`/start/tutorial/results`).

Finding out why jobs did not pass
---------------------------------

Start from the jobs, then work toward the scheduler:

1. Run ``canary status`` to list the jobs that did not pass, with the reason for each.
2. For a ``failed`` or ``timeout`` job, read its log with ``canary log``.  The failure is
   in the job, not in the scheduler.
3. For a ``BROKEN`` or ``CANCELLED`` job, the reason says what happened to the batch.
   ``Batch was not submitted because preflight failed`` means Canary found a problem
   before it submitted the batch.
   ``Did not complete: the scheduler ended the allocation at its time limit`` means the
   batch hit its wall limit.  Both are covered in :doc:`/running/hpc/timeouts`.
4. For anything else, find the job's batch with ``canary query batches --terse``, which
   lists each batch's jobs, then read ``canary hpc log`` and ``canary query batch
   BATCH_ID scheduler``.
5. If the batch never started, check the scheduler's own tools with the scheduler job ID
   from step 4.

To run a batch again by hand, see :ref:`hpc-rerun-batch`.

Verbose output
--------------

``canary -v hpc run`` prints more about batch formation and submission.  Use it when a
run fails before any batch starts.  Run ``canary hpc info BACKEND`` first to confirm that
Canary can reach the backend and see the pool it builds.
