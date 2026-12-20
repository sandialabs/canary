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

A small run lists every job.  A large run lists only the jobs that did not pass; pass
``--all`` to list every job, or ``--failed`` to list the ones that did not pass in a
small run too.

Choose which statuses to show
-----------------------------

``-r`` takes a string of characters, one per status: ``p`` passed, ``t`` timeout,
``d`` diffed, ``f`` failed, ``r`` running, ``n`` not run, ``s`` skipped, ``a`` everything
except passed, ``A`` everything.  The default is ``dftnrs``.  To show only the failed
jobs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run .", "returns": 14, "cwd": "examples"}]
   :script: [{"args": "canary status -rf", "cwd": "examples"}]

Show the slowest jobs
---------------------

``--durations=N`` lists the ``N`` slowest jobs, and ``--sort-by duration`` sorts the
table by duration rather than name:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run .", "returns": 14, "cwd": "examples"}]
   :script: [{"args": "canary status --durations=5", "cwd": "examples"}]

Show the history of one job
---------------------------

Name jobs with ``-j`` (an ID prefix or a name; repeatable) to list their results from
every session they ran in, and a session with ``-s`` (its name, a unique prefix, or
``latest``) to list that session's results instead of each job's latest:

.. code-block:: console

   canary status -j first
   canary status -s latest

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
