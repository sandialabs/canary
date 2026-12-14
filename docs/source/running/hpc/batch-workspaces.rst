.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _hpc-batch-workspaces:

Batch workspaces
================

A batch is a job of the session you started: one that submits the batch to the scheduler
and waits for it.  Its directory holds everything the batch needs to run and everything
Canary records about it, so you can read it, and run the batch again, without the original
command line.

:Commands: :ref:`canary query <canary-query>`, :ref:`canary hpc log <canary-hpc-log>`
:See also: :doc:`/concepts/sessions`, :doc:`/running/hpc/monitoring`

Layout
------

Batch directories live in the session that made them, named by the first seven
characters of the batch ID:

.. code-block:: text

   .canary/sessions/<session>/
   ├── batches.json           how the run was set up: backend, batch spec, batches
   └── <batch-id-prefix>/
       ├── testcase.lock      the batch's job: the jobs it runs, its state and record
       ├── submit.sh          the script submitted to the scheduler
       ├── config.json        the configuration the batch runs with
       ├── environment.json   the environment variables the batch runs with
       ├── resource_pool.json the batch's resource pool
       └── canary-out.txt     output of Canary running inside the batch

The jobs themselves are not here.  Each batch runs its jobs in a session of its own, which
the batch launches: the jobs' directories and results are in that session, laid out
exactly as in a local run.  Its ``session.lock`` names the batch as its ``parent``, and
the batch's job names it in its ``hpc`` attribute, ``child_session``.

The session you started lists the batches as its jobs while they run.  ``canary status``,
the summary, reporters and the exit code show the jobs the batches ran in their place, and
so does ``session.lock`` once the session ends.  ``canary log JOB --stat`` shows each run of
a job and the batch that ran it.

The batch record
----------------

The record is the ``batch`` measurement of the batch's job, in its ``testcase.lock``.
Canary rewrites it on every state change, so ``canary query batch BATCH_ID`` can read it
while the batch waits, runs, and after it finishes.  The command prints it as below, with
the batch's id, session and jobs from the job's spec; this example is abbreviated:

.. code-block:: json

   {
     "id": "16613fa5-cad5-4e09-8f9b-b2b1ed55dff8",
     "session": "2026-12-01T08-03-35.645144",
     "child_session": "2026-12-01T08-03-35.702518",
     "jobs": [{"id": "d39455...", "name": "ok"}, {"id": "87d46b...", "name": "bad"}],
     "files": {"script": "submit.sh", "stdout": "canary-out.txt"},
     "state": "finished",
     "scheduler": {"backend": "slurm", "jobid": "260496", "termination": null},
     "times": {
       "submitted_on": "2026-12-01T08:03:35.991644",
       "started_on": "2026-12-01T08:03:36.001135",
       "finished_on": "2026-12-01T08:03:37.001758",
       "queued": 0.01, "running": 0.12, "total": 1.01
     },
     "summary": {
       "total": 2,
       "outcomes": {"FAILED": 1, "SUCCESS": 1},
       "not_passed": [
         {"id": "87d46b...", "name": "bad", "outcome": "FAILED",
          "reason": "Test exited with exit code = 1", "dir": ".../bad"}
       ]
     },
     "estimated_runtime": 225.0,
     "status": {"category": "FAIL", "outcome": "FAILED", "reason": "One or more jobs did not pass"}
   }

``state`` is ``pending`` (not yet submitted), ``queued``, ``running``, or ``finished``.
``times.queued`` and ``times.running`` are in seconds.  ``scheduler.termination`` explains
an allocation the scheduler ended, such as one that reached its time limit, when the
scheduler reports it.  ``summary`` is ``null`` until the batch finishes.  The record also
holds the packing details (``schedule_metadata``), the batch's timestamps (``timekeeper``),
``measurements``, and the ``allocation``.  A batch of an earlier canary kept the record in
``batch.lock``, which the command still reads.

The submit script
-----------------

``submit.sh`` holds the scheduler's directives, such as ``#SBATCH --time=00:30:00``, which
depend on the backend, and one command that runs Canary on the batch's directory.  The
command takes nothing else.  The configuration and environment come from ``config.json``
and ``environment.json``.  Only ``PYTHONPATH`` is exported in the script, when it is set,
because Python needs it to start.

.. _hpc-config-layer:

Configuration and environment
-----------------------------

``config.json`` is a layer over the session's ``config.json`` (see :ref:`basics-session`).
It names the session's file by a relative path, so it resolves wherever the session
directory is mounted, and sets only the batch's ``resource_pool`` and, from
``hpc:exec_prefix``, ``exec_prefix``.  Every other setting is the session's.

The batch runs with exactly the configuration, options, and pool the file records.  The
shell and the machine it runs on add nothing, and ``--oversubscribe`` and GPU discovery
are not applied again, because they were applied when the pool was written.  A session
without a ``config.json`` gets a full configuration snapshot in the batch instead.

``environment.json`` maps variable names to the values the batch sets before it starts.
A value of ``null`` unsets the variable.  ``CANARY_BATCH_ID`` holds the batch's full ID.

.. _hpc-rerun-batch:

Running a batch again
---------------------

To debug a batch, run it where it failed.  Get an interactive allocation, or use a login
node if the failure does not depend on the compute node, and run ``submit.sh`` in the
batch's directory.  Canary executes the jobs the batch lists, on the pool and environment
the batch recorded, in a new session whose parent is the batch.  The script reads the jobs
to run from the batch's ``testcase.lock``.  To run a job outside any
batch, use ``canary run`` as described in :doc:`/running/rerun`.
