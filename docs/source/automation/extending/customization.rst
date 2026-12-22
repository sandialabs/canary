.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-plugins:

Hooks for a project
===================

A hook is a function Canary calls at a fixed point in a run.  You write one by
decorating a function with ``@canary.hookimpl`` and giving it the name of the hook.
This page covers the three hooks most projects need, to record measurements from a
job's output files and to summarize a session, and the three places you can put them.
It also covers the hook that sets scheduler options for each batch of an HPC run.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary runhook <canary-runhook>`, :ref:`canary hpc run <canary-hpc-run>`
:See also: :doc:`/writing/canaryconf`, :doc:`/results/measurements`, :doc:`/developer/plugins/hooks`

The hooks
---------

``canary_runtest_start(case)``
   Called for each job before its command runs, with the job's execution directory as
   the working directory.  Use it to prepare inputs or record what is known before the
   job starts.

``canary_runtest_finish(case)``
   Called for each job after its command ends, in the same directory, whether or not the
   job passed.  Use it to read the job's output files and record measurements.  The
   output may be missing if the job failed early, so check before reading.  If the hook
   raises, the job keeps its outcome (a passing job becomes ``PASS_WITH_ERRORS``) and
   the error is added to its reason.

``canary_session_start(session)``
   Called once, in the process that runs the session, before any job starts.  Use it to
   check what every job needs, such as a solver on ``PATH``, and fail early.  Jobs run in
   other processes, so per-job records belong in ``canary_runtest_start``.

``canary_session_finish(session)``
   Called once, in the process that ran the session, after every job has finished.  Use
   it to aggregate across jobs.

:doc:`/start/tutorial/analysis` uses these hooks for a small study: records before each
job, measurements and a verdict after it, and a result across jobs at the end.

``case`` is a :class:`canary.Job` and ``session`` a :class:`canary.Session <_canary.workspace.session.Session>`.  Both have
``add_measurement(name, value)``.  A job keeps the first value of a name in a run;
recording it again logs a warning unless you pass ``replace=True``.  See
:doc:`/results/measurements`.

Hooks for the jobs in one directory
-----------------------------------

Put the hooks that belong to one study in a ``canaryconf.py`` beside its jobs.  Canary
finds the file from each job's location, so there is nothing to load, and the hooks run
only for jobs in that directory and below.  The job here writes ``result.txt``, and the hook
turns it into a measurement:

.. literalinclude:: /examples/canaryconf/study/solve.pyt
   :language: python
   :lines: 5-

.. literalinclude:: /examples/canaryconf/study/canaryconf.py
   :language: python
   :caption: canaryconf.py
   :lines: 5-

``replace=True`` lets :ref:`canary runhook <canary-runhook>` (below) run the hook again
on a job that already has the measurement.

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run examples/canaryconf/study"}, {"args": "canary query -j solve measurements.max_stress"}]

``canaryconf.py`` files can be nested, and their scoping and import rules are in
:doc:`/writing/canaryconf`.  Hooks that run before jobs exist, such as the ones that add
commands and options, are never seen from a ``canaryconf.py``.

Hooks for every job
-------------------

To apply hooks to every job in a project, or to use a session hook, put them in a
module and load it.  The simplest module is ``canaryhooks.py`` in the directory you run
``canary`` from: Canary loads it without being asked.  Otherwise, load a module with
the global ``-p`` option, which accepts an importable module name, a ``.py`` file, or a
package directory:

.. code-block:: console

   canary -p mysite.hooks run .
   canary -p ./hooks.py run .
   canary -p ./hooks_pkg run .

``-p`` is a global option, so it comes before the subcommand.  ``canary run -p`` is a
different option, a parameter filter.  To load a module on every run without typing
``-p``, see :doc:`/automation/extending/plugins`.

This hook counts the jobs that recorded ``max_stress`` and stores the count on the
session:

.. literalinclude:: /examples/plugins/summary.py
   :language: python
   :lines: 5-

Canary imports a module loaded from a file or directory by its path and does not add
that directory to ``sys.path``, so it cannot import a module that sits beside it.  Put
shared helpers in an installed package or a directory on ``PYTHONPATH``, and give the file
a name that does not clash with a module Canary imports, such as ``json``.

Scheduler options for each batch
--------------------------------

When ``canary hpc run`` submits batches, ``--submit-arg`` gives every batch the same
scheduler options.  To choose options batch by batch, implement
``canary_hpc_batch_setup``.  Canary calls it once for each batch before submitting it.
This hook sends a batch holding a job with the keyword ``long`` to the ``long``
partition:

.. code-block:: python

   # canaryhooks.py
   import canary

   @canary.hookimpl
   def canary_hpc_batch_setup(batch):
       if any("long" in job.spec.keywords for job in batch.jobs):
           batch.add_submit_option("--partition=long")

Canary passes the options to the scheduler unchanged.  When an option is also given with
``--submit-arg``, the command line wins.  See :doc:`/running/hpc/batching` for how jobs
are grouped into batches.

Replay a hook on stored results
-------------------------------

While you write a ``canary_runtest_finish`` or ``canary_session_finish`` hook, replay it
on the results you already have instead of rerunning the jobs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run examples/canaryconf/study"}]
   :script: [{"args": "canary -p examples/plugins/summary.py runhook canary_session_finish"}, {"args": "canary query -s latest measurements.jobs_with_max_stress"}]

See :doc:`/running/runhook` for selecting which jobs to replay.  What a hook logs while
jobs run goes to the JSON log, which ``canary log -s SESSION`` prints.

Plugins loaded with ``-p``, from the configuration, or from an installed package also
load in the worker processes that run the jobs, and in the batches of scheduler runs, so a
hook behaves the same wherever the job runs.

See also
--------

* :doc:`/writing/canaryconf` for directory-scoped hooks.
* :doc:`/results/measurements` for the measurement API.
* :doc:`/developer/plugins/hooks` for every hook.
