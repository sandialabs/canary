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
whatever ``--only`` says about them.  Running one file, ``canary run b.pyt``, still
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

Rerun jobs from the view
------------------------

Pass a directory inside the workspace view to rerun the jobs whose results are listed
there and below it:

.. code-block:: console

   canary run ./TestResults/pass

.. warning::

   A rerun from the view runs the jobs in place and replaces that session's
   measurements, records, and annotations for those jobs.  Use it to fix a test before
   you commit it.  Run a new session to keep the history of each run.
