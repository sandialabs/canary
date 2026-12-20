.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-status:

Getting the status of a session
===============================

``canary status`` summarizes the latest result of every job in the workspace.  Run it
after ``canary run``, or at any later time, from the workspace directory or below.

:Commands: :ref:`canary status <canary-status>`
:See also: :doc:`/concepts/status`, :doc:`/results/logs`, :doc:`/results/query`

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run .", "returns": 14, "cwd": "examples", "ellipsis": 0}, {"args": "canary status", "cwd": "examples"}]

The table lists the jobs that did not pass, whatever the size of the run, and the summary
line counts them all.  When every job passed, only the summary line is printed.

Choose which outcomes to show
-----------------------------

``--outcome`` takes the names the Status column shows, separated by commas: an outcome
(``SUCCESS``, ``FAILED``, ``DIFFED``, ``TIMEOUT``, ``SKIPPED``, ...), a category (``PASS``,
``FAIL``, ``ABORTED``, ``NOTRUN``), ``RUNNING``, or ``all`` for every job.  Case does not
matter.  To show only the failed jobs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run .", "returns": 14, "cwd": "examples"}]
   :script: [{"args": "canary status --outcome failed", "cwd": "examples"}]

``--json`` prints the same jobs as JSON; filter further with ``jq``.

Show the slowest jobs
---------------------

``--durations=N`` lists the ``N`` slowest jobs, and ``--sort-by duration`` sorts the
table by duration rather than name:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run .", "returns": 14, "cwd": "examples"}]
   :script: [{"args": "canary status --durations=5", "cwd": "examples"}]

Show some jobs, or one session
------------------------------

Name jobs with ``-j`` (an ID prefix or a name, or a glob pattern such as ``'rod.*'``;
repeatable) to show their latest results, whatever their outcome, and a session with
``-s`` (its name, a unique prefix, or ``latest``) to list that session's results instead
of each job's latest.  Together, ``-j JOB -s SESSION`` is the job's result in that
session.  Every run of a job is ``canary info -j JOB``:

.. code-block:: console

   canary status -j first
   canary status -s latest
   canary info -j first

Group failures by cause
-----------------------

``canary status --group`` prints the usual table, then groups the jobs that did not pass
by a normalized signature of their errors, so jobs that fail for the same reason appear
together:

.. code-block:: console

   Failure summary (7 jobs):
     2 Test exceeded timeout of <float> s [TIMEOUT:2] timeout, timeout
     1 error: this test intentionally fails [FAILED:1] willfail

For the same grouping as structured data, use ``canary status --group --json``;
see :doc:`/results/query`.

Other output
------------

``--json`` prints the table as a JSON array.  ``-o`` chooses the columns, for example
``-o ID,Name,Status``; ``--full-ids`` prints the full 64-character IDs instead of the
7-character prefixes.
