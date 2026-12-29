.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-log-files:

Logs and job locations
======================

``canary log`` prints a job's output, what canary logged for a session, or without either
the workspace's history.  ``canary location`` prints where a job's directories and files
are, or a session's directory, so you can ``cd`` to them or hand them to another tool.
Name a job by its name or the ID that ``canary status`` prints, and a session by its name, a unique
prefix, or ``LATEST``.  ``JOB@SESSION`` is the job's run in that session.

:Commands: :ref:`canary log <canary-log>`, :ref:`canary location <canary-location>`
:See also: :doc:`/results/status`, :doc:`/results/query`, :doc:`/results/debugging`

Read a job's log
----------------

A job's standard output and error are written to ``canary-out.txt`` in its execution
directory.  ``canary log JOB`` prints the file:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic/first", "ellipsis": 0, "cwd": "examples"}, {"args": "canary log first", "cwd": "examples"}]

Options:

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Option
     - Prints
   * - ``-e``
     - The job's stderr, if it keeps it apart from its output
   * - ``--tail N``
     - Only the last ``N`` lines
   * - ``--json``
     - JSON instead of text

You can name several jobs, and ``-`` reads job IDs from stdin, one per line.
A job that does not exist is an error on stderr, and ``canary log`` exits 3 after showing
the others.  To read the logs of many jobs from a script, give their IDs on stdin, for example the
last 40 lines of every failed job: ``canary status --json | jq -r
'.[].id' | canary log - --tail 40``.

Any other file of the job is in its directory: ``cat "$(canary location ID)/PATH"``.
``canary query ID`` prints its ``testcase.lock``.

``canary info ID`` lists the job's runs across sessions.  ``canary run --history-mode``
is unrelated: it says whether a run reads and writes the timing history the scheduler
orders jobs by.

Search the output
-----------------

On a terminal ``canary log JOB`` prints a ``<path>:`` header before each file and pages
the result.  Piped, it prints the files as they are: no header, no pager, no markup, and
the ``--tail`` note on stderr.  So ``grep`` searches it:

.. code-block:: console

   $ canary log solver.np=4 | grep -nE 'MPI_ABORT|Segmentation fault'
   212:Segmentation fault (core dumped)
   $ canary log solver.np=4 | grep -C 2 'converged in'

With more than one job, each line starts with the job as it was named, ``JOB:``, as
``grep`` does for several files:

.. code-block:: console

   $ canary log solver.np=4 solver.np=8 | grep 'converged in'
   solver.np=4:converged in 12 iterations
   solver.np=8:converged in 15 iterations
   $ canary status --json | jq -r '.[].id' | canary log - | grep Traceback

The file is read a chunk at a time, ``--tail`` reads back from its end, and ``canary
log`` stops quietly when the reader closes the pipe (``| head``).

History
-------

Without a job or a session, ``canary log`` lists what changed the workspace, in the order it started:
each ``run``, ``add``, ``rebaseline``, ``annotate``, ``measurement``, ``tag``, ``epic``, ``reindex`` and
``runhook``.  For each it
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
   2026-12-12 09:14:02  0:00:41   run               finished  8   ann   2026-12-12T09-14-02.118204  12    1 FAILED, 11 SUCCESS  canary run tests
   2026-12-12 09:20:37  0:00:05   run               finished  0   ann   2026-12-12T09-20-37.904511  1     1 SUCCESS             canary run --only failed tests
   2026-12-12 09:22:10  0:00:00   measurement       finished  0   ann   -                           1     -                     canary measurement 3f1c9a2 '{"verdict": "ok"}'
   2026-12-12 09:30:00  0:03:12   run               finished  0   ann   2026-12-12T09-30-00.250193  8     8 SUCCESS             canary hpc run --backend slurm tests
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

What canary logged
------------------

``canary log SESSION`` prints what canary logged while it ran the session, one record
a line (``--tail N`` for the last ``N``, ``--json`` for the records as JSON):

.. code-block:: console

   $ canary log LATEST --tail 2
   [2026-12-12 09:20:42.118] INFO: 09:20:42.11  job   3f2a91c  finished   rank=1/1 ...
   [2026-12-12 09:20:42.130] INFO: 09:20:42.13  progress       unit=job done=1/1 ...

While canary runs a session it writes every record, its job processes' too, to
``canary-events.log`` in the session's directory (``canary location SESSION``), as
JSON lines; ``canary log SESSION`` prints that file.  ``-e`` does not apply to a session.

When a job's setup or runner hook raises an error, the screen shows only its message;
``canary log SESSION`` prints the traceback too.  If ``canary run`` stops before the session
starts, the traceback is in the workspace's log, which all runs share (the last is the latest):

.. code-block:: console

   $ jq -r '.exception // empty' .canary/var/log/canary.0.log

A session written by an older canary has no log of its own.  For one a batch launched,
``canary log SESSION`` prints the batch's ``canary-events.log`` instead; for any other, the
records of the workspace log, ``canary.0.log``, written from the start of the operation
that made the session to its end.  If another operation ran in the workspace at the same
time, its records cannot be told apart, and a warning on stderr names it.

Find a job's files
------------------

By default ``canary location JOB`` prints the job's execution directory:

.. code-block:: console

   cd $(canary location ID)

Options select another location:

``--input``
   The job's input file, the file it was generated from.
``--source``
   The job's source directory.
``--log``
   The job's log file.
``--workdir``
   The execution directory (the default).

``canary location SESSION`` prints the session's directory.  You can name
several jobs, and ``--json`` prints the locations as JSON.
The source paths of a job are outside the workspace.  If you moved the workspace, they
are remapped according to the ``paths:remap`` rules (see :ref:`moving-a-workspace`);
``--remap none`` prints them as recorded.
