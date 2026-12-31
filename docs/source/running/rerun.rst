.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-rerun:

Rerunning jobs
==============

Name a job and it runs, even if it passed.  Name a group of jobs (a path or a tag) and it runs
only those that have not passed.  With no argument the group is the whole workspace.  A test file
is a path: it can generate many jobs.  A :ref:`result <result-tags>` such as ``FAILED``, or a
directory in ``TestResults``, runs all its jobs.  ``--only`` changes the rule.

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
   * - ``stale``
     - Jobs that depend on a job that ran again after them (see :ref:`rerun-stale`)

.. code-block:: console

   canary run --only all .
   canary run --only failed .

When you name jobs by name, ID or :ref:`result <result-tags>`, or give a path inside the
``TestResults`` view, ``--only`` defaults to ``all``: you asked for them, so they run even if
they passed. Canary logs a note when it applies this default; pass
``--only`` to override it, as in ``canary run --only failed a1b2c3d``.

``canary run -`` reads job IDs from stdin, one per line:

.. code-block:: console

   canary status --json --outcome TIMEOUT | jq -r '.[].id' | canary run -

With no IDs, the command is an error and nothing runs.

Jobs named by ID, name, tag or results directory run alone, except that a job they need
that has no result runs first.  Those that depend on them become :ref:`stale <rerun-stale>`.
Add ``--include-downstream`` to run those too:

.. code-block:: console

   canary run --include-downstream a1b2c3d

Otherwise, as in ``canary run .``, the selected jobs that depend on one that runs run too,
whatever ``--only`` says about them.

Running one file, ``canary run b.pyt``, still
finds the jobs it depends on in other files: their existing results are used, and an
upstream job that never ran runs first.

Filters apply on top of ``--only``: ``canary run --only failed -k solver`` reruns the jobs
that failed and have the keyword ``solver``.  A job's result is not one of its keywords.

.. _rerun-in-place:

Rerun jobs in place
-------------------

Name a job by ID or name to run it in a new directory.  Name it by the directory it ran in,
in the ``TestResults`` view or in a session, to run it again *there*, on top of what its last
run left.  Every job at or below the directory runs:

.. code-block:: console

   canary run TestResults/pass
   cd TestResults/pass/sim && canary run .

In ``TestResults/pass``, write ``./sim``: ``sim`` alone is the job's name, and runs it in a new
directory.

To continue from a restart file, tell the test file so with arguments after ``--``:

.. code-block:: console

   canary run TestResults/sim -- --restart

In place:

- Canary removes nothing and copies or links only the files that are missing, so your edits
  there are used, and changes to the originals are not.
- The job keeps the directives of its last run, and its measurements.  A measurement that is
  recorded again takes the new value.  Notes stay on the run they were made on.
- The last run's log is renamed ``canary-out.txt.1``.
- ``--include-downstream`` runs the jobs downstream in place too.
- Only a job's last run can be run in place, and not in batches.
- A job cannot run itself.  In its directory, or one below it, ``.`` is the job: a test that runs
  ``canary run .`` must first change to a directory outside the workspace.

.. warning::

   A job can pass on output its last run left.  Before you rely on a result, run the job in
   a new session.

.. _rerun-stale:

Stale jobs
----------

A job is stale if a job it depends on, directly or not, ran again after it.  ``canary status``
says so under Details and counts them; ``canary status --json`` has a ``stale`` field.
Running the job again clears it; ``canary run STALE`` runs them all (see :ref:`result-tags`).
