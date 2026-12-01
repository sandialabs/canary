.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-log-files:

Inspecting log files
====================

Use :ref:`canary log<canary-log>` to view logs of test cases:

.. doc-run::
   :script: [{"args": "canary log -h"}]

Test case logs
--------------

The output of each test is logged to ``<path>/canary-out.txt`` and can be viewed by

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic/first", "ellipsis": 0, "cwd": "examples"}, {"args": "canary log first", "cwd": "examples"}]

The argument to ``canary log`` can by a test name or ``ID`` (as printed by :ref:`canary status<basics-status>`).

Batch metadata and tails
------------------------

``canary log`` supports multiple job IDs, JSON output, and log listing mode. For
many-job triage, prefer structured metadata from ``canary query jobs --with logs`` or
``canary query session latest --expand-jobs --with logs:40`` so log paths and tails
can be inspected without one subprocess per job.

Searching logs
--------------

``canary log --grep REGEX`` prints the log lines that match, one per line as
``JOB:FILE:LINE:TEXT``, so "which jobs logged X" is one command.  With no job given it
searches the latest run of every job; ``-f PATH`` searches that file of each job instead,
``-e`` its stderr, and ``--context N`` adds N lines around each match
(``JOB:FILE-LINE-TEXT``).  ``--json`` prints the matches as objects.  It exits 1 when
nothing matched:

.. code-block:: console

   $ canary log --grep 'MPI_ABORT|Segmentation fault'
   solver.np=4:canary-out.txt:212:Segmentation fault (core dumped)
   $ canary log --grep 'converged in' --context 2 solver.np=4

``canary log JOB --list`` prints the paths of the job's log files.

