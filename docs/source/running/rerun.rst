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

.. _rerun-in-place:

Continue a run in place
-----------------------

A job normally runs in a new directory in a new session, and its earlier runs are kept.
To continue its last run instead, from a restart file for example, run it in place:

.. code-block:: console

   canary run --in-place JOB_ID -- --restart

The job starts in the directory of its last run exactly as that run left it:

- Canary copies, links and removes nothing, so the copies of the job file and its inputs in
  the directory are used, with any edits you made there.  Changes to the originals are not
  seen.
- ``canary_runtest_start`` is not called, since the
  directory is prepared.  ``canary_runtest_environment`` is, so the job sees the GPUs it is
  given this time.
- The log is appended to.  The status, measurements and records of the last run are
  replaced, except the record of its inputs.  An ``in_place`` record says what was done.
- Only the jobs you name run.  Canary lists the jobs downstream, to run afterward.

Canary does not know how your code restarts: the job file must tell it.  Arguments after
``--`` are passed to the job file:

.. code-block:: python

   parser = argparse.ArgumentParser()
   parser.add_argument("--restart", action="store_true")
   args = parser.parse_args()

   command = ["solver", "-i", "deck.i"]
   if args.restart:
       command += ["--restart", "latest"]

``--in-place`` does not work with jobs run in batches (``-b`` or ``canary hpc run``) or with
``--exec-prefix``.

.. note::

   ``canary run`` refuses a path inside the ``TestResults/`` view or a session, such as
   ``canary run .`` from a job's directory, unless you add ``--in-place``.  Other commands,
   such as ``canary rebaseline .``, work there.
