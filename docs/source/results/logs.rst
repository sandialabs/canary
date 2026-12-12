.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-log-files:

Logs and job locations
======================

``canary log`` prints a job's output.  ``canary location`` prints where a job's
directories and files are, so you can ``cd`` to them or hand them to another tool.
Both take a job name or the ID that ``canary status`` prints.

:Commands: :ref:`canary log <canary-log>`, :ref:`canary location <canary-location>`
:See also: :doc:`/results/status`, :doc:`/results/query`, :doc:`/results/debugging`

Read a job's log
----------------

A job's standard output and error are written to ``canary-out.txt`` in its execution
directory.  ``canary log`` prints the file:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic/first", "ellipsis": 0, "cwd": "examples"}, {"args": "canary log first", "cwd": "examples"}]

Without a job, ``canary log`` prints the session log.  Other files:

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Option
     - Prints
   * - ``-e``
     - The job's stderr, if it has any
   * - ``-l``
     - The job's ``testcase.lock``
   * - ``-f PATH``
     - ``PATH`` from the job's execution directory
   * - ``--tail N``
     - Only the last ``N`` lines
   * - ``--list``
     - The paths of the job's log files, instead of their contents
   * - ``--json``
     - JSON instead of text

``canary log`` accepts several jobs.  To read the logs of many jobs from a script, use
``canary query jobs --with logs:40`` (the last 40 lines of each log) rather than one
``canary log`` per job.

Search the logs
---------------

``--grep REGEX`` prints the matching lines of the logs, one per line, as
``JOB:FILE:LINE:TEXT``.  With no job given it searches the latest run of every job.
``-f PATH`` searches that file of each job instead, ``-e`` searches stderr, and
``--context N`` adds ``N`` lines around each match (as ``JOB:FILE-LINE-TEXT``).
``canary log`` exits 1 when nothing matches.

.. code-block:: console

   $ canary log --grep 'MPI_ABORT|Segmentation fault'
   solver.np=4:canary-out.txt:212:Segmentation fault (core dumped)
   $ canary log --grep 'converged in' --context 2 solver.np=4

Find a job's files
------------------

By default ``canary location`` prints the job's execution directory:

.. code-block:: console

   cd $(canary location ID)

Options select another location:

``-i``
   The job's input file, the file it was generated from.
``-s``
   The job's source directory.
``-l``
   The job's log file.
``-x``
   The execution directory (the default).

``canary location`` accepts several jobs, and ``--json`` prints the locations as JSON.
The source paths of a job are outside the workspace.  If you moved the workspace, they
are remapped according to the ``paths:remap`` rules (see :ref:`moving-a-workspace`);
``--remap none`` prints them as recorded.
