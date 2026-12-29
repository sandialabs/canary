.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-query:

Querying results
================

``canary query`` prints the record of one job or one session as JSON, or part of it.  Use
it instead of ``canary status`` and ``canary log`` when a script or an agent will read
the output.  It takes no subcommands.

:Commands: :ref:`canary query <canary-query>`
:See also: :doc:`/results/status`, :doc:`/results/debugging`, :doc:`/results/measurements`, :doc:`/automation/learn`

Inspect one job
---------------

Name the job by its ID, an ID prefix, or its name, and optionally give ``PATH``, a dotted path into
the job's record: its ``testcase.lock``, with measurements by name and, under ``env``, its
``env.json``.  Without ``PATH`` the whole record is printed.

.. code-block:: console

   canary query JOB_ID
   canary query JOB_ID status.outcome
   canary query JOB_ID measurements
   canary query JOB_ID env.CUDA_VISIBLE_DEVICES

``--list`` shows which keys exist at ``PATH`` instead of printing it, and ``--terse`` prints
compact single-line JSON.  A missing job is an error on stderr with exit status 3; running
``canary query`` without a job or a session exits with status 5.

For several jobs, give a glob pattern, or ``-`` to read IDs or names from stdin, one per line.
With more than one job the output is an object, keyed by the IDs of the jobs a pattern matches, or by
each job as stdin named it:

.. code-block:: console

   canary query 'rod.*' measurements.error
   canary status --json | jq -r '.[].id' | canary query - status.reason

What is not in the record is in ``canary info JOB``: the outcome of each dependency,
the failures upstream that blocked the job, and its inputs whose source files are gone (see
:ref:`moving-a-workspace`).

Inspect a session
-----------------

Name a session to print its record: what was asked for, its environment, its
measurements, its jobs, and its outcome counts.  ``LATEST`` names the most recent
session; otherwise give its name or a unique prefix.  ``PATH`` and ``--list`` work as for
a job.

.. code-block:: console

   canary query LATEST
   canary query LATEST --list

``JOB@SESSION`` shows the job's record from its run in that session, as the job looked then:

.. code-block:: console

   canary query JOB_ID@SESSION status

For a job that ran in a batch, ``LATEST`` is not that session: see :ref:`hpc-latest`.

Sessions and runs
-----------------

``canary info`` prints the tree that ``canary query`` shows one record at a time.
``canary info SESSION`` shows the session (its state, times, command and outcome
counts) and a table of the jobs that ran in it.  A job that ran other jobs in sessions of
its own, such as an HPC batch, is listed with those jobs indented beneath it.
``canary info JOB`` shows the job's definition (file, keywords, parameters, timeout,
dependencies) and one row per run: the session, the batch that launched it, the outcome,
the duration, the exit code and the reason.  It takes several jobs, and ``-`` reads IDs
from stdin; ``JOB@SESSION`` shows only the run in that session.  ``--json`` prints
the same as JSON.

.. code-block:: console

   canary info LATEST
   canary info JOB_ID
   canary info JOB_ID --json | jq '.runs[] | [.session, .outcome]'

.. _json-times:

Times
-----

Times in the JSON that commands print, and in ``testcase.lock`` and ``session.lock``, are local, in
ISO 8601 with the UTC offset, such as ``2026-12-12T14:47:37.861204-07:00``.  A time that is not known
is ``null``.  Durations are in seconds, and a phase of ``timings`` that is not known is ``-1.0``.

Lists and filters
-----------------

``canary query`` shows one record at a time.  For lists, use the commands that print rows,
and filter their JSON with ``jq`` or a short script.

A row per job comes from ``canary status --json --outcome all`` (every result; naming a session
limits it to that one, and without ``--outcome all`` it lists the jobs that did not
pass).  JSON has whole job IDs; tables print the first seven characters, and commands accept
either.

.. code-block:: console

   canary status --json --outcome all | jq '.[] | select(.timings.running > 60) | .name'
   canary status --json --outcome all LATEST | jq -r '.[] | select(.status.category=="FAIL") | .id'

A row per session comes from ``canary info --json``: its ``sessions``, oldest first, each
with the job that launched it (``parent``), its times, state, command and outcome counts.

.. code-block:: console

   canary info --json | jq -r '.sessions[].name'

Failed jobs grouped by their cause come from ``canary status --group``, and
``canary status --group --json`` prints the same groups as JSON.  Each failed job
(including ``TIMEOUT`` and ``INVALID``) and blocked job is in exactly one group.  A job
with no traceback, known error line, or status reason goes to the ``unattributed`` group.
A blocked job takes the most common signature of its failed upstream jobs.

To feed a list into ``canary query``, write the IDs to stdin.  This prints the measurements of
every job in the latest results as one object keyed by ID:

.. code-block:: console

   canary status --json --outcome all | jq -r '.[].id' | canary query - measurements

Measurements of many jobs are already in the ``measurements`` field of the
``canary status --json`` rows.  The runs of one job across sessions are ``canary info JOB_ID``; one run's
measurements are ``canary query JOB_ID@SESSION``, and its notes ``canary annotate JOB``.  To read the logs of
the failed jobs, see :doc:`/results/logs`.

.. _moving-a-workspace:

Moving a workspace
------------------

You can move or copy a workspace to another host.  Its lock files name sessions and jobs
by relative path, so execution directories, logs, and ``canary location`` resolve in the
new place.  Source paths (the test files and the inputs staged from them) are outside the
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

``canary location --input`` and ``--source`` use these rules, as do the missing inputs that
``canary info`` lists for a job or a session, and the search for a job's ``canaryconf.py``
files (``canary runhook`` replaying a hook on another host).  ``canary runhook`` warns of a
job directory not found here either way: its ``canaryconf.py`` hooks cannot run.  Map a
whole test tree with one rule, not a directory inside it: the ``canaryconf.py`` files above
a job's directory are looked for under the mapped tree.
``canary location --remap none`` shows paths as recorded.
