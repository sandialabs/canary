.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-session:

Sessions
========

A **session** represents a single execution run of ``canary`` jobs.  It coordinates
job execution, manages runtime state, and tracks results within a
:ref:`workspace <basics-workspace>`.

What a session is
-----------------

A ``canary`` session is:

- A coordinated execution of one or more jobs
- A runtime context with shared configuration and resources
- A container for job results and measurements
- An atomic unit of work for reporting and analysis

Sessions are created within workspaces and manage the complete execution lifecycle
from job dispatch through result persistence.  Each ``canary run`` invocation creates
a new session.

Session directory layout
------------------------

Sessions are stored in the workspace ``sessions/`` directory:

.. code-block:: text

   .canary/
   └── sessions/
       └── {session_name}/
           ├── session.lock        # Session manifest
           ├── config.json         # The configuration the session runs with
           ├── job1_dir/           # Job execution directories
           │   ├── testcase.lock   # Job state
           │   ├── canary-out.txt  # stdout
           │   └── artifacts/      # Output files
           ├── job2_dir/
           │   └── ...
           └── ...

Session names are ISO-format timestamps by default
(e.g., ``2024-01-15T12-34-56.789012``), ensuring uniqueness and providing a
human-readable creation time.

session.lock
------------

The ``session.lock`` file is the session's record.  It is written when the session is
prepared, so it fixes what was asked for before any job runs, and rewritten as the
session starts and ends.  Like ``testcase.lock`` for a job, it can be read on its own
(``canary query -s LATEST``):

.. code-block:: json

   {
     "name": "2026-12-01T07-51-55.087502",
     "state": "finished",
     "returncode": 8,
     "error": null,
     "started_on": "2026-12-01T07:51:55.123275",
     "finished_on": "2026-12-01T07:51:55.815927",
     "duration": 0.69,
     "summary": {
       "total": 1,
       "outcomes": {"FAILED": 1},
       "not_passed": [
         {"id": "787224...", "name": "bad", "outcome": "FAILED",
          "reason": "Test exited with exit code = 1",
          "exec_path": "bad"}
       ]
     },
     "excluded": {"previous result = SUCCESS": 1},
     "jobs": [{"id": "787224...", "name": "bad"}],
     "request": {"command": "run", "pathspec": ["."], "only": "not_pass"},
     "environment": {"canary_version": "26.12.1", "host": "node01", "user": "me",
                     "pid": 210239, "cwd": "/work"},
     "argv": ["canary", "run", "."],
     "config": "config.json",
     "measurements": {}
   }

- ``state`` is ``running`` until the session ends, then ``finished``, or ``crashed`` if
  canary itself raised or was killed (``error`` says what).  A session whose canary was
  killed is marked so by the next ``canary run`` or ``canary reindex`` on its host, or by
  ``canary reindex --close SESSION`` on another, which marks its unfinished jobs
  ``INTERRUPTED`` and sets ``finished_on``; its ``returncode``
  and ``summary`` stay ``null``.  ``returncode``, ``finished_on``,
  ``duration`` and ``summary`` are ``null`` while it runs.
- ``summary.not_passed`` lists every job that did not pass, skipped ones included, with
  its outcome, reason and ``exec_path``, its directory relative to the session's.  ``excluded`` counts the selected jobs that were not run, by reason.
- ``request`` holds the options the command ran with (unset ones omitted);
  ``environment`` says who ran the session, where, and with which canary.
- ``argv`` is the command that started the session, as it would be typed: ``canary ...``,
  or for a batch's session ``python3 -m canary_hpc.exec DIR``.  ``canary log`` shows it.
- ``config`` names the session's configuration file, beside it.

This file is written by ``canary`` and should not be edited manually.

config.json
-----------

The configuration the session runs with, written once, when the session is prepared:
every scope, ``-f``, ``-c`` and the options merged, with the resource pool canary built
as its ``resource_pool``.
Each job's environment names it in ``CANARYCFGFILE``, so a ``canary`` run inside a job
loads it.  An HPC batch writes its own ``config.json``, a layer over the session's that
sets only the batch's pool (see :ref:`the HPC execution model <hpc-config-layer>`).

The latest session
------------------

``LATEST`` (as in ``canary query -s LATEST``) names the session that finished
most recently, read from the ``finished_on`` time in each ``session.lock``.  Nothing
else is stored.  Sessions still running, and removed ones, are skipped, so runs started from several
terminals at once each leave their finished results reachable as ``LATEST`` in turn.
Commands such as ``canary status`` and ``canary log`` use it when no session is
requested.

.. _session-remove:

Removing and deleting a session
-------------------------------

Rerunning a job supersedes its earlier run.  A run that should not count at all (a run
against the wrong build, an accidental rerun) is taken out of view and out of future use
by removing its session:

.. code-block:: console

   $ canary rm -s 2026-12-20T05-36-34.025297
   [info] Removed session 2026-12-20T05-36-34.025297 (canary rm -s 2026-12-20T05-36-34.025297 --undo restores it)

None of a removed session's runs is its job's latest result any more: ``canary status``,
``canary run --only`` and ``LATEST`` see each job's run before it, or none, in which case
the job has not run.  The session stays recorded, in ``canary log`` and ``canary info``
(marked *removed*), and its directory stays, so a later job that used its files still finds
them.  The removal is a record in the journal, so it survives ``canary reindex``, and
``canary rm -s SESSION --undo`` restores the session.

``canary rm -s SESSION --hard`` deletes the session instead: its journal, its runs in the
index, and its directory, with the links later sessions made to it.  It cannot be undone.
It is refused while a later run used what the session ran (a job rerun alone, whose
upstream's latest run was in the session): the refusal lists those runs, and ``--force``
deletes the session anyway.
Either way the sessions the session's batches launched go with it, and a running session
is refused.  ``canary rm PATH`` removes the whole workspace at ``PATH``.

Session lifecycle
-----------------

A session goes through these steps:

1. Canary resolves the selected jobs into a dependency graph and writes ``session.lock`` and ``config.json``.
2. Jobs run as their dependencies finish and the resources they need are free.
3. Each job's status and measurements are journaled as the job runs, and indexed in the workspace database.
4. The ``TestResults`` view is refreshed.
5. ``session.lock`` is rewritten with the final state, return code, and summary.

Session return codes
--------------------

``canary run`` exits with the session's return code, which ``session.lock`` also records.  It is ``0`` when every job passed or was skipped.  Otherwise it is the sum of one bit for each kind of job that did not pass:

======  ====================================
Bit     Jobs
======  ====================================
``2``   ``diffed``
``4``   ``timeout``
``8``   ``failed``
``16``  ``cancelled``
``32``  did not finish
``64``  any other status
======  ====================================

A session with one failed job returns ``8``; with a failed job and a timed-out job, ``12``.

An odd return code is about Canary, not the jobs: it is a single value, not a sum of bits.

==============  ====================================================================
Code            Meaning
==============  ====================================================================
``1``, ``3``    Canary failed, or the session crashed; read stderr
``5``           a usage or configuration error
``7``           no job was selected, for example when you rerun jobs that all passed
``9``           an operation of Canary's own timed out
==============  ====================================================================

Codes from ``128`` up are ``128`` plus the number of the signal that stopped Canary: ``130`` for Ctrl-C.  So test for a kind of job only when the code is even and below ``128``.
A session that reaches its timeout returns its jobs' bits.

Rerun strategies
----------------

``canary run --only STRATEGY`` chooses which jobs among those selected run again:

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Strategy
     - Jobs that run
   * - ``not_pass`` *(default)*
     - Jobs whose latest result did not pass, and jobs that never ran
   * - ``all``
     - All selected jobs, even if they passed
   * - ``failed``
     - Jobs whose latest result failed
   * - ``not_run``
     - Jobs that have never run
   * - ``changed``
     - Jobs whose source file or copied or linked files changed since their last run
   * - ``stale``
     - Jobs that depend on a job that ran again after them

The default is ``all`` when you name jobs by ID or run from a view.  See :doc:`/running/rerun` for examples.

Commands that work on sessions
------------------------------

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Command
     - Purpose
   * - ``canary run``
     - Run jobs in a new session
   * - ``canary status``
     - Show each job's latest result, from whichever session; ``-s LATEST`` shows the
       latest session's
   * - ``canary info``, ``canary info -s``, ``canary query -s``
     - List the sessions; show one, with its jobs; read one session's record
   * - ``canary junit``, ``canary json``, ``canary html``, ``canary markdown``
     - Write a report of the latest result of every job

Session isolation
-----------------

Each session has its own directory under ``.canary/sessions/``, so concurrent or
successive sessions do not interfere with one another.  The resource pool and
database transactions keep them apart at run time and in storage.

Session troubleshooting
-----------------------

.. list-table::
   :widths: 35 65
   :header-rows: 1

   * - Issue
     - Resolution
   * - Session fails to start
     - Check workspace configuration and job validity
   * - Jobs stuck in ``pending``
     - Verify resource availability and check for unresolved dependencies
   * - Database locked errors
     - Ensure no other ``canary`` process is accessing the workspace
   * - ``TestResults/`` view not updated
     - Check that the session completed normally; run ``canary view refresh``
   * - Unexpected high return code
     - An even code below 128 is a sum of bits (see above); inspect ``session.lock`` and individual job logs with ``canary log``
   * - Missing results after crash
     - Jobs with written ``testcase.lock`` files were recorded; rerun with ``--only not_run``
