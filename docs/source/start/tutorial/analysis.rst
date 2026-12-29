.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-analysis:

8. Analyzing results with hooks
===============================

A test passes or fails.  A study asks more: what was run, with which software, what
it produced, and whether that meets a requirement.  Canary keeps those answers with
each job, as notes and measurements:

- A *measurement* is a value with a name, such as ``analysis.error = 0.0026``.  Scripts filter, compare
  and plot it.  Read it with ``canary query``.
- A *note* is a sentence with an author and a date, such as "python 3.13.1, modules: none".  People read
  it, to know what was run and what it means.  Read it with ``canary annotate``.

This chapter keeps the job itself thin and puts the bookkeeping in hooks in a ``canaryconf.py`` beside it.

The job
-------

``analysis/rod.pyt`` integrates :math:`\sin(\pi x)` over :math:`[0, 1]` with the
midpoint rule on 10, 20 and 40 elements.  It writes its answer to ``result.json`` and
judges nothing:

.. literalinclude:: /examples/analysis/rod.pyt
   :language: python
   :lines: 5-

The hooks
---------

``analysis/canaryconf.py`` applies to every job in ``analysis/`` and below:

.. literalinclude:: /examples/analysis/canaryconf.py
   :language: python
   :lines: 5-

Each hook has one job:

``canary_runtest_start``
   Runs before the job, in its directory.  It notes what the job is for, what it is judged
   against, and the software and modules it runs with.  Note whatever the result depends on:
   the application and its version, the modules loaded (``LOADEDMODULES``), the commit of a code
   you are developing; see :doc:`/results/provenance`.

``canary_runtest_finish``
   Runs after the job, in the same directory, whether or not it passed.  It reads
   ``result.json``, records the error and the verdict as measurements, and notes the
   verdict in words.  The job's status says whether the code ran; the verdict says whether
   the result meets the requirement.

``canary_session_finish``
   Runs once, after every job, and sees every job of the session.  It computes the
   observed order of convergence from the jobs' errors and records it on the session.

Run the study
-------------

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./analysis", "cwd": "examples"}]

Every job passed, because the code ran.  The verdicts say more:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./analysis", "cwd": "examples"}]
   :script: [{"args": "canary query rod.n=10 measurements.analysis.verdict", "cwd": "examples"}, {"args": "canary query rod.n=20 measurements.analysis.verdict", "cwd": "examples"}, {"args": "canary query rod.n=40 measurements.analysis.verdict", "cwd": "examples"}, {"args": "canary query rod.n=40 measurements.analysis.error", "cwd": "examples"}, {"args": "canary query LATEST measurements.analysis.order", "cwd": "examples"}, {"args": "canary annotate rod.n=10", "cwd": "examples"}]

The coarsest job misses the requirement, and the observed order is 2, as expected for
the midpoint rule.  ``canary annotate JOB`` lists a job's notes: what it checks, the
software it ran with, and its verdict.

Change the analysis, not the run
--------------------------------

The analysis will change as you learn more about the results.  Change the hook and
replay it on the saved results with ``canary runhook``; the jobs do not run again.
Here the requirement is tightened to ``5e-4`` in ``canaryconf.py``, and the finish
hook is replayed:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./analysis", "cwd": "examples"}, {"args": "python3 -c \"import pathlib; p = pathlib.Path('analysis/canaryconf.py'); p.write_text(p.read_text().replace('TOLERANCE = 1e-3', 'TOLERANCE = 5e-4'))\"", "cwd": "examples"}]
   :script: [{"args": "canary runhook canary_runtest_finish", "cwd": "examples"}, {"args": "canary query rod.n=10 measurements.analysis.verdict", "cwd": "examples"}, {"args": "canary query rod.n=20 measurements.analysis.verdict", "cwd": "examples"}, {"args": "canary query rod.n=40 measurements.analysis.verdict", "cwd": "examples"}, {"args": "canary annotate rod.n=20", "cwd": "examples"}]

The measurements are replaced, because the hook passes ``replace=True``: the 20-element job
no longer passes.  Notes are never replaced, so the job now has a second verdict note, and its
notes tell the story of the analysis.

The conclusion about the whole study is replayed the same way.  After a change to
``canary_session_finish``, run ``canary runhook canary_session_finish``.

A person's judgment goes in a note too, on a job or on the session:

.. code-block:: console

   $ canary annotate rod.n=10 "too coarse: do not use"
   $ canary annotate 2026-12-26T08-54 "second order, as expected for the midpoint rule"

This is how a study grows.  The first look at a result can be a script you run by
hand.  As soon as you run it a second time, or cite its number, move it into a
``canary_runtest_finish`` hook and replay it with ``canary runhook``.  The next run of
the study then measures every job the same way, and the results explain themselves to
whoever reads them later.

The study runs on a cluster unchanged: ``canary hpc run --backend slurm ./analysis`` calls the same hooks
for each job, and ``canary_session_finish`` once, after the last batch.  A study that takes several rounds
can collect its jobs in an :doc:`epic </concepts/epics>`, which is experimental.

See also
--------

* :doc:`/start/tutorial/refinement` for a study with several steps.
* :doc:`/results/measurements` for recording from a job, a shell script, or a hook, and
  for querying what was recorded.
* :doc:`/writing/canaryconf` for where ``canaryconf.py`` files apply.
* :doc:`/running/runhook` for choosing which jobs a replay covers.
* :doc:`/automation/extending/index` for hooks that apply to every job, commands,
  reports, and new test-file formats.
