.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-session:

Sessions
========

A session is one ``canary run``: the jobs it ran, the configuration they ran with, and their
results.  Each run makes a new one in the :ref:`workspace <basics-workspace>`, and sessions
running at the same time do not affect each other's files.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary info <canary-info>`, :ref:`canary query <canary-query>`, :ref:`canary gc <canary-gc>`, :ref:`canary rm <canary-rm>`
:See also: :doc:`/concepts/workspaces`, :doc:`/running/rerun`, :doc:`/running/concurrent`

``canary info`` lists the sessions, ``canary info -s SESSION`` shows one with its jobs, and
``canary query -s SESSION`` reads its record.  ``canary status`` shows each job's latest result,
whichever session it is from; ``canary status -s SESSION`` shows the results of one session.

Session directory
-----------------

A session's files are in ``.canary/sessions/``, in a directory named for the time it was made:

.. code-block:: text

   .canary/sessions/
   └── 2026-12-01T07-51-55.087502/
       ├── session.lock        # The session's record
       ├── config.json         # The configuration the session runs with
       ├── job1/               # One directory for each job
       │   ├── testcase.lock   # The job's record
       │   ├── canary-out.txt  # Its output
       │   └── ...             # The files it used and wrote
       └── ...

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
     "started_on": "2026-12-01T07:51:55.123275-07:00",
     "finished_on": "2026-12-01T07:51:55.815927-07:00",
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
  canary itself raised or was killed (``error`` says what).
- ``returncode``, ``finished_on``, ``duration`` and ``summary`` are ``null`` while the session
  runs.  :ref:`run-exit-codes` explains the code.
- ``summary.not_passed`` lists every job that did not pass, skipped ones included, with
  its outcome, its reason, and its directory relative to the session's (``exec_path``).
- ``excluded`` counts the selected jobs that were not run, by reason.
- ``request`` holds the options the command ran with (unset ones omitted);
  ``environment`` says who ran the session, where, and with which canary.
- ``argv`` is the command that started the session, as it would be typed: ``canary ...``,
  or for a batch's session ``python3 -m canary_hpc.exec DIR``.  ``canary log`` shows it.
- ``config`` names the session's configuration file, beside it.

Canary writes this file; do not edit it.

If canary is killed, nothing is left to write the end of the session.  The next ``canary run``
or ``canary reindex`` on the same host marks it ``crashed``, sets ``finished_on``, and marks
its unfinished jobs ``INTERRUPTED``.  Its ``returncode`` and ``summary`` stay ``null``.  From
another host, use ``canary reindex --close SESSION``.
The jobs that had finished keep their results, and ``canary run`` runs the others again.

config.json
-----------

The configuration the session runs with, written once, when the session is prepared.  It
merges every configuration file, ``-f``, ``-c`` and the options, and holds the resource pool
canary built as its ``resource_pool``.
Each job's environment names it in ``CANARYCFGFILE``, so a ``canary`` run inside a job
loads it.  An HPC batch writes its own ``config.json``, a layer over the session's that
sets only the batch's pool (see :ref:`the HPC execution model <hpc-config-layer>`).

The latest session
------------------

``LATEST``, as in ``canary query -s LATEST``, names the session that finished most recently.
Sessions still running are skipped, and so are removed ones.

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

Freeing disk space
------------------

A job run many times can fill a disk.  ``canary gc`` removes the files of all but each job's
latest run:

.. code-block:: console

   $ canary gc --dry-run
   Would remove 2 files (3.0 GB) of solve.h=0.1 (93cbb4f) in session 2026-12-20T05-36-34.025297
   Would remove 3.0 GB from 1 run

An earlier run keeps its inputs, lock file, logs and artifacts, so ``canary query`` and
``canary log`` still work on it.  A note on the job says what was removed.  This cannot be undone.

To keep an output, name it with the ``artifact`` directive before the job runs.

A run keeps all its files if:

* no later run of the job passed or failed: a rerun that was interrupted, or that could not run
  (a missing input), does not count; or
* another job's latest run used them.

``canary gc`` is refused while another canary command is using the workspace; ``--dry-run`` is
not.
