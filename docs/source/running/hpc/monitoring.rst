.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _hpc-monitoring:

Monitoring a run and finding failures
=====================================

A run through a scheduler can take hours, and most of that time Canary is waiting.  While
it waits, you can ask the workspace how the batches are doing.  These commands read the
session's files, so they work from a second terminal, and after the run ends or is
interrupted.

:Commands: :ref:`canary status <canary-status>`, :ref:`canary log <canary-log>`, :ref:`canary query <canary-query>`

A batch is a job
----------------

Each batch is a job of the session you started.  Its id is the backend's name followed by
the sha256 of its jobs' sorted ids, so the same jobs batched again give the same id, and
it is shown as the backend's name and the first seven characters of that hash
(``slurm-3f2a91c``).  ``canary status`` and the summary list the jobs a batch ran, not the
batch; ``canary info -s SESSION`` shows each batch of a session with the jobs it ran:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary hpc run --backend shell --batch-spec count=2 ./basic", "cwd": "examples"}, {"args": "canary info -s LATEST", "cwd": "examples"}]

``LATEST`` names the most recent session.  A batch's ID begins with its backend's name
(the ``shell`` backend's is ``local``), so ``canary status -j 'local-*'`` is the latest run of
every batch of that backend in the workspace.  ``canary info -j local-3f2a91c`` shows each run
of one batch, with the jobs that run started beneath it.

.. _hpc-latest:

``LATEST`` and the jobs of a batch
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Each batch runs its jobs in a session of its own.  ``LATEST`` names the session you started, which
ran the batches, not the jobs.  ``canary status -s LATEST`` and ``canary info -s LATEST`` look through the
batches to their jobs, but with ``-j JOB -s LATEST`` every command says that the job has no run in
that session.  Leave out ``-s`` to read or annotate the job's latest run:

.. code-block:: console

   $ canary query -j rod.n=10 measurements
   $ canary annotate rod.n=10 "accepted"

To name an earlier run, take its session from ``canary info -j JOB``.

Examining one batch
-------------------

``canary query -j BATCH_ID`` prints the batch's record, read from the index, so it is
current while the batch waits and runs.  Its ``batch`` measurement holds what changes as
the batch runs: its scheduler state and job ID, its times, and once it ends the jobs that
did not pass:

.. code-block:: console

   canary query -j slurm-3f2a91c status
   canary query -j slurm-3f2a91c measurements.batch --list

A batch passes if its jobs passed.  A skipped job does not count unless every job was skipped;
the batch is then ``SKIPPED``.

:doc:`/running/hpc/batch-workspaces` describes the record.

Reading a batch's log
---------------------

``canary log -j BATCH_ID`` prints the batch's output, ``canary-out.txt`` in the batch's
directory: the output of the Canary process that ran inside the batch.  It names each job
as it is submitted, started, and finished, with the result and duration, and ends with a
progress line.  ``canary info -j BATCH_ID`` lists each run of the batch, and
``canary log -s SESSION``, for the session the batch launched, prints what its canary logged.
The output of an individual job is in the job's own log; read it with ``canary log -j`` as
after a local run (see :doc:`/start/tutorial/results`).

Finding out why jobs did not pass
---------------------------------

Start from the jobs, then work toward the scheduler:

1. Run ``canary status`` to list the jobs; those that did not pass come last, with the reason for each.
2. For a ``failed`` or ``timeout`` job, read its log with ``canary log -j``.  The failure is
   in the job, not in the scheduler.
3. For a ``BROKEN`` or ``CANCELLED`` job, the reason says what happened to the batch.
   ``Batch was not submitted because preflight failed`` means Canary found a problem
   before it submitted the batch.
   ``Did not complete: the scheduler ended the allocation at its time limit`` means the
   batch hit its wall limit.  Both are covered in :doc:`/running/hpc/timeouts`.
4. For anything else, find the job's batch with ``canary info -j JOB``, which names
   the batch each run of the job ran in, then read ``canary log -j BATCH_ID`` and
   ``canary query -j BATCH_ID measurements.batch``.
5. If the batch never started, check the scheduler's own tools with the scheduler job ID
   from step 4.

To run a batch again by hand, see :ref:`hpc-rerun-batch`.

Verbose output
--------------

``canary -v hpc run`` prints more about batch formation and submission.  Use it when a
run fails before any batch starts.  Run ``canary hpc info BACKEND`` first to confirm that
Canary can reach the backend and see the pool it builds.
