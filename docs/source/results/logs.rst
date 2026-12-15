.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-log-files:

Logs and job locations
======================

``canary log`` prints a job's output, or without a job the workspace's history.
``canary location`` prints where a job's directories and files are, so you can ``cd`` to
them or hand them to another tool.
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

Other files of the job:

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

History
-------

Without a job, ``canary log`` lists what changed the workspace, in the order it started:
each ``run``, ``rm``, ``rebaseline``, ``annotate``, ``select``, ``reindex`` and ``runhook``.  For each it
shows when it started, how long it took, whether it is ``running``, ``finished`` or
``interrupted`` (its canary exited before it ended), its return code, who ran it, the
command, and for a run its session and the outcomes of the session's jobs, or for another
command the number of jobs it acted on.  Under a run,
each session a batch launched is listed with the batch's id, and so on for the sessions
their batches launched.  ``--tail N`` shows the last ``N`` and ``--json`` prints them as
JSON, each with its sessions and theirs as ``children``.

.. code-block:: console

   $ canary log
   STARTED              DURATION  OPERATION         STATE     RC  USER  SESSION                     JOBS  OUTCOMES              COMMAND
   2026-12-12 09:14:02  0:00:41   run               finished  1   ann   2026-12-12T09-14-02.118204  12    1 FAILED, 11 SUCCESS  canary run tests
   2026-12-12 09:20:37  0:00:05   run               finished  0   ann   2026-12-12T09-20-37.904511  1     1 SUCCESS             canary run --only failed tests
   2026-12-12 09:22:10  0:00:00   annotate          finished  0   ann   -                           -     -                     canary annotate --job solver -m verdict=ok
   2026-12-12 09:30:00  0:03:12   run               finished  0   ann   2026-12-12T09-30-00.250193  8     8 SUCCESS             canary run -b scheduler=slurm tests
   2026-12-12 09:30:04  0:01:30   ├─ slurm-84719ff  finished  0   ann   2026-12-12T09-30-01.351224  4     4 SUCCESS             python3 -m canary_hpc.exec ...
   2026-12-12 09:31:40  0:01:28   └─ slurm-1d0f5bd  finished  0   ann   2026-12-12T09-30-01.351231  4     4 SUCCESS             python3 -m canary_hpc.exec ...

On a terminal too narrow for the table, the command, then the outcomes, the user and the
session are cut to fit, ending in ``…``; ``--json`` has them whole.  Piped, nothing is
cut.

A run whose canary is on another host is ``running on HOST``, as ``canary status`` shows a
job running there as ``RUNNING on HOST``: only that host can see the canary exit.  If it
died, ``canary reindex --close SESSION`` ends the session as ``canary run`` would on that
host: its unfinished jobs, and those of the sessions its batches launched, become
``INTERRUPTED``.

``canary log --events`` prints the events canary logged instead, the record of what canary
did (``--raw`` for its JSON lines, ``--tail N`` for the last ``N``).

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
