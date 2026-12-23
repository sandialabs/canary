.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-rerun:

Rerunning jobs
==============

``canary run`` in a workspace that already has results runs a subset of the jobs it
knows about.  By default that is every selected job whose latest result did not pass,
including jobs that never ran.  Jobs that passed are left alone.  ``--only`` changes
the rule.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary runhook <canary-runhook>`
:See also: :doc:`/running/run`, :doc:`/running/finding-tests`, :doc:`/concepts/workspaces`

Choose what to rerun with ``--only``
------------------------------------

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Strategy
     - Runs
   * - ``not_pass`` (default)
     - Jobs whose latest result did not pass: failed, diffed, timed out, aborted, or
       never run
   * - ``all``
     - Every selected job, even if it already passed
   * - ``failed``
     - Jobs whose latest result is a failure
   * - ``not_run``
     - Jobs that have never run
   * - ``changed``
     - Jobs whose file, or a file copied or linked into the job, changed since the
       last run; a job that never ran counts as changed

.. code-block:: console

   canary run --only all .
   canary run --only failed .

When you name jobs by ID, or give a path inside the ``TestResults`` view, ``--only``
defaults to ``all``.  Asking for a job by name means you want it to run, even if it
passed.  Canary logs a note when it applies this default; pass ``--only`` to override
it, as in ``canary run --only failed a1b2c3d``.

A job that runs invalidates the results of the jobs that depend on it, so those run too,
whatever ``--only`` says about them, unless it runs :ref:`in place <rerun-in-place>`.  Running one file, ``canary run b.pyt``, still
finds the jobs it depends on in other files: their existing results are used, and an
upstream job that never ran runs first.

Select jobs by previous status
------------------------------

Filters apply on top of ``--only``.  In a workspace with results, the previous status of
each job is also one of its keywords, so ``-k`` selects by result.  Start with a run
that has failures:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./status", "returns": 14, "cwd": "examples"}]

Rerun every job that did not succeed:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary run -k 'not success'", "returns": 14, "cwd": "examples"}]

or only the jobs that diffed:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary run -k diff", "returns": 2, "cwd": "examples"}]

.. _rerun-in-place:

Rerun jobs in place
-------------------

Name a job by ID or name to run it in a new directory.  Name it by the directory it ran in,
in the ``TestResults`` view or in a session, to run it again *there*, on top of what its last
run left.  Every job at or below the directory runs:

.. code-block:: console

   canary run TestResults/pass
   cd TestResults/pass/sim && canary run .

Use it to fix a test where it ran, or to continue a run from a restart file.  Arguments after
``--`` go to the job file:

.. code-block:: console

   canary run TestResults/sim -- --restart

In place:

- Nothing in the directory is removed or replaced.  Canary copies or links only the files
  that are missing, so edits you made there are used, and changes to the originals are not.
- The job keeps the keywords, timeout, parameters and other directives of its last run.
- The log is added to.  Measurements, records and annotations are kept, and a measurement
  that is recorded again takes the new value.
- Jobs downstream do not run.  They become stale (below).
- Only a job's last run can be run in place, and not in batches.

.. warning::

   Files from the last run are still there, so a job can pass on output that this run did
   not write.  Before you rely on a result, run the job in a new session.

.. _rerun-stale:

Stale jobs
----------

A job is stale if a job it depends on, directly or not, ran again after it: its result used
output that has since been replaced.  ``canary status`` says so under Details and counts the
stale jobs, and ``canary status --json`` gives each job a ``stale`` field.  The job keeps its
status, and is no longer stale once you run it again:

.. code-block:: console

   canary run JOB_ID
