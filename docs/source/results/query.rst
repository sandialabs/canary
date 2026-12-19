.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-query:

Querying results
================

``canary query`` returns structured data about the jobs, sessions, and failures in a
workspace.  Use it instead of ``canary status`` and ``canary log`` when a script or an
agent will read the output, or when you want to filter or compare across sessions.  It
prints JSON.

:Commands: :ref:`canary query <canary-query>`
:See also: :doc:`/results/status`, :doc:`/results/debugging`, :doc:`/results/measurements`, :doc:`/automation/learn`

Inspect one job
---------------

``canary query job`` takes a job ID and, optionally, a dotted path into the job's
data:

.. code-block:: console

   canary query job JOB_ID
   canary query job JOB_ID status.outcome
   canary query job JOB_ID measurements
   canary query job JOB_ID env.CUDA_VISIBLE_DEVICES

``--list`` shows which keys exist at the path you gave.  Other options:

``--all-runs``
   Show every run of the job, from every session.
``--blockers``
   Explain which failed dependencies kept the job from running.
``--missing-inputs``
   List the inputs whose source files are gone (see :ref:`moving-a-workspace`).

``-j JOB_ID [PATH]`` is a shorthand for ``canary query job``.

Inspect a session
-----------------

``canary query session`` shows a session's metadata, or, with ``--expand-jobs``, one
row for every job in it.  ``latest`` names the most recent session:

.. code-block:: console

   canary query session latest
   canary query session latest --expand-jobs --where status.outcome==FAILED
   canary query session latest --digest
   canary query session latest --watch

``--digest`` prints one line per job.  ``--watch`` keeps updating while the session
runs.  ``-s SESSION [PATH]`` is a shorthand.  ``canary query sessions`` lists every
session with summary counts.

List jobs across sessions
-------------------------

``canary query jobs`` lists the latest result of each job in the workspace.  Restrict
it to one session with ``--session``, and filter with ``--where``:

.. code-block:: console

   canary query jobs --where status.category==FAIL
   canary query jobs --where timings.running>60
   canary query jobs --session latest --digest
   canary query jobs --with logs:40

``--with logs:40`` adds the last 40 lines of each job's log to its row.

Group failures
--------------

``canary query failures`` collapses many failed jobs into the few distinct causes behind
them:

.. code-block:: console

   canary query failures --session latest
   canary query failures --group-by exception --terse

Each failed job (including ``TIMEOUT`` and ``INVALID``), blocked job, and
``PASS_WITH_ERRORS`` job is in exactly one group.  A job with no traceback, known
error line, or status reason goes to the ``unattributed`` group.  A blocked job takes
the most common signature of its failed upstream jobs, or goes to ``blocked: no failing
upstream`` when none failed, for example when an upstream was skipped.
``--include-pass-with-errors`` adds the passing jobs whose logs hold a traceback or a
known error line.

.. _query-compare-sessions:

Compare two sessions
--------------------

``canary query compare BASE NEW`` compares two sessions job by job and reports which
jobs changed result:

.. code-block:: console

   canary query compare 2026-11-04T11-34 latest --digest

Name sessions by their full name, a prefix, or ``latest``.  ``--digest`` prints one line
per job; without it the output is JSON.  ``--signatures`` adds the failure signature of
jobs that newly fail or still fail.  ``--where EXPR`` filters the rows, and ``--by
name`` matches jobs by name instead of by ID, which helps when a job's ID changed
between the sessions.

When a passing job's log holds a traceback, Canary adds a ``warning`` record to its
result.  The comparison lists the passing jobs whose warning appeared or went away under
``warnings_changed``.

.. _moving-a-workspace:

Moving a workspace
------------------

You can move or copy a workspace to another host.  Its lock files name sessions and jobs
by relative path, so execution directories, logs, and ``canary location`` resolve in the
new place.  Source paths (the job files and the inputs staged from them) are outside the
workspace.  When the workspace was inside the source tree and the tree moved with it,
Canary finds them.  Otherwise, say where they went in the workspace's
``.canary/etc/config.json``:

.. code-block:: json

   {
     "canary": {
       "paths": {
         "remap": [{"from": "/old/checkout", "to": "/new/checkout"}]
       }
     }
   }

``canary location --input`` and ``--source`` use these rules, as does ``--missing-inputs``.
``canary location --remap none`` shows paths as recorded.

Query the database
------------------

``canary query db`` runs SQL against the workspace database:

.. code-block:: console

   canary query db stats
   canary query db schema
   canary query db "SELECT spec_name, status_outcome FROM results LIMIT 10"
   canary query db "SELECT spec_name, session, author, record FROM records WHERE kind = 'note'"

``results`` has one row per job per session.  ``records`` has one row per record added to
a run (see :ref:`extending-measurements`).  Use it when no other ``canary query``
subcommand has what you need.

Capabilities and skills
-----------------------

``canary query -c TOPIC`` and ``canary query --skills NAME`` are shorthands for
``canary learn capabilities`` and ``canary learn skills``, which describe what the
installed Canary can do.  Each needs a query argument, and ``--list`` lists the
available keys:

.. code-block:: console

   canary query -c overview
   canary query --skills . --list

See :doc:`/automation/learn`.
