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
(``canary query session latest``):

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
          "dir": ".canary/sessions/2026-12-01T07-51-55.087502/bad"}
       ]
     },
     "excluded": {"previous result = SUCCESS": 1},
     "jobs": [{"id": "787224...", "name": "bad"}],
     "request": {"command": "run", "pathspec": ["."], "only": "not_pass"},
     "environment": {"canary_version": "26.12.1", "host": "node01", "user": "me",
                     "pid": 210239, "cwd": "/work"},
     "argv": ["canary", "run", "."],
     "config": {"...": "..."},
     "measurements": {}
   }

- ``state`` is ``running`` until the session ends, then ``finished``, or ``crashed`` if
  canary itself raised (``error`` says what).  ``returncode``, ``finished_on``,
  ``duration`` and ``summary`` are ``null`` while it runs.
- ``summary.not_passed`` lists every job that did not pass, with its outcome, reason and
  directory.  ``excluded`` counts the selected jobs that were not run, by reason.
- ``request`` holds the options the command ran with (unset ones omitted);
  ``environment`` says who ran the session, where, and with which canary.

This file is written by ``canary`` and should not be edited manually.

The latest session
------------------

``latest`` (as in ``canary query --session latest``) names the session that finished
most recently, read from the ``finished_on`` time in each ``session.lock``.  Nothing
else is stored.  Sessions still running are skipped, so runs started from several
terminals at once each leave their finished results reachable as ``latest`` in turn.
Commands such as ``canary status`` and ``canary log`` use it when no session is
requested.

Removing a session
------------------

``canary rm --session NAME`` deletes one session: its directory and the results it
recorded.  ``NAME`` is a session name, a unique prefix, or ``latest``, and the option
can be repeated.  The jobs the session ran fall back to their previous results, and
the ``TestResults`` view is rebuilt.  Like ``canary rm``, it refuses while another
``canary`` command or the request server is using the workspace.

.. code-block:: console

   canary rm --session latest

Session lifecycle
-----------------

Sessions progress through a well-defined sequence:

1. **Creation** — session object instantiated with the resolved job list
2. **Initialization** — workspace directory prepared; jobs validated
3. **Hook invocation** — ``canary_sessionstart`` hooks called
4. **Execution** — jobs dispatched, monitored, and managed
5. **Result collection** — job status and measurements gathered
6. **Database update** — results persisted to ``workspace.sqlite3``
7. **View update** — ``TestResults/`` view refreshed
8. **Hook invocation** — ``canary_sessionfinish`` hooks called
9. **Completion** — ``session.lock`` written

Session return codes
--------------------

Sessions report overall status through their return code:

- **0** — all jobs completed successfully
- **1** — one or more jobs failed
- **2** — configuration or setup error
- **3** — resource allocation failure
- **4** — dependency resolution failure
- **7** — session timeout
- **other** — specific codes from plugins or extensions

The return code is stored in ``session.lock`` and is also the process exit code of
``canary run``.

Rerun strategies
----------------

When re-running tests, the ``--only`` option controls which jobs from a previous
session are included:

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Strategy
     - Behaviour
   * - ``not_pass`` *(default)*
     - Run jobs that did not pass in the previous session
   * - ``all``
     - Run all jobs regardless of previous status
   * - ``failed``
     - Run only jobs that failed previously
   * - ``not_run``
     - Run only jobs that were not executed previously

See :ref:`usage-rerun` for rerun examples.

Session management commands
---------------------------

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Command
     - Purpose
   * - ``canary run``
     - Execute jobs in a new session
   * - ``canary status``
     - Query session and job status
   * - ``canary info``
     - Show workspace and session information
   * - ``canary junit``, ``canary json``, ``canary html``, ``canary markdown``
     - Generate reports from the latest result of every job

Session hooks
-------------

Plugins can participate in the session lifecycle through hooks:

- **canary_sessionstart** — called when session execution begins
- **canary_sessionfinish** — called when session execution completes

These hooks can initialize resources, monitor progress, collect session-level
measurements, generate custom reports, or clean up after execution.

Session isolation
-----------------

Each session has a dedicated subdirectory under ``.canary/sessions/``, ensuring that
concurrent or sequential sessions do not interfere with one another.  The resource
pool and database transactions also enforce isolation at the runtime and storage
levels.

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
     - Check that the session completed normally; re-run with ``canary view --rebuild``
   * - Unexpected high return code
     - Inspect ``session.lock`` and individual job logs with ``canary log``
   * - Missing results after crash
     - Jobs with written ``testcase.lock`` files were recorded; re-run with ``--only not_run``
