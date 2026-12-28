.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-query:

Querying results
================

``canary query`` prints the record of one job or one session as JSON, or part of it.  Use
it instead of ``canary status`` and ``canary log`` when a script or an agent will read
the output.  It takes no subcommands: ``-j`` names the job, ``-s`` the session.

:Commands: :ref:`canary query <canary-query>`
:See also: :doc:`/results/status`, :doc:`/results/debugging`, :doc:`/results/measurements`, :doc:`/automation/learn`

Inspect one job
---------------

``-j JOB`` takes a job ID, an ID prefix, or a name, and optionally a dotted path into
the job's record: its ``testcase.lock``, with measurements by name and, under ``env``, its
``env.json``.  Without ``PATH`` the whole record is printed.

.. code-block:: console

   canary query -j JOB_ID
   canary query -j JOB_ID status.outcome
   canary query -j JOB_ID measurements
   canary query -j JOB_ID env.CUDA_VISIBLE_DEVICES

``--list`` shows which keys exist at ``PATH`` instead of printing it, ``--terse`` prints
compact single-line JSON, and ``--clean`` strips the ``__type__`` wrappers.  A missing job
is an error on stderr with exit status 3; running ``canary query`` with neither ``-j`` nor
``-s`` exits with status 5.

``-j`` is repeatable, and ``-j -`` reads job IDs from stdin, one per line.  With more than
one job the output is an object keyed by each job as you named it:

.. code-block:: console

   canary query -j rod.n=10 -j rod.n=20 measurements.error

What is not in the record is in ``canary info -j JOB``: the outcome of each dependency,
the failures upstream that blocked the job, and its inputs whose source files are gone (see
:ref:`moving-a-workspace`).

Inspect a session
-----------------

``-s SESSION`` alone shows a session's record: what was asked for, its environment, its
measurements, its jobs, and its outcome counts.  ``LATEST`` names the most recent
session; otherwise give its name or a unique prefix.  ``PATH`` and ``--list`` work as for
a job.

.. code-block:: console

   canary query -s LATEST
   canary query -s LATEST --list

With both, ``-j JOB -s SESSION`` shows the job's record from that session's run of it, as
the job looked then:

.. code-block:: console

   canary query -j JOB_ID -s SESSION status

For a job that ran in a batch, ``-s LATEST`` is not that session: see :ref:`hpc-latest`.

Sessions and runs
-----------------

``canary info`` prints the tree that ``canary query`` shows one record at a time.
``canary info -s SESSION`` shows the session (its state, times, command and outcome
counts) and a table of the jobs that ran in it.  A job that ran other jobs in sessions of
its own, such as an HPC batch, is listed with those jobs indented beneath it.
``canary info -j JOB`` shows the job's definition (file, keywords, parameters, timeout,
dependencies) and one row per run: the session, the batch that launched it, the outcome,
the duration, the exit code and the reason.  ``-j`` is repeatable and ``-j -`` reads IDs
from stdin; ``-j JOB -s SESSION`` shows only the run in that session.  ``--json`` prints
the same as JSON.

.. code-block:: console

   canary info -s LATEST
   canary info -j JOB_ID
   canary info -j JOB_ID --json | jq '.runs[] | [.session, .outcome]'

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

A row per job comes from ``canary status --json --outcome all`` (every result; ``-s SESSION``
limits it to one session, and without ``--outcome all`` it lists the jobs that did not
pass).  JSON has whole job IDs; tables print the first seven characters, and commands accept
either.

.. code-block:: console

   canary status --json --outcome all | jq '.[] | select(.timings.running > 60) | .name'
   canary status --json --outcome all -s LATEST | jq -r '.[] | select(.status.category=="FAIL") | .id'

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

   canary status --json --outcome all | jq -r '.[].id' | canary query -j - measurements

Measurements of many jobs are already in the ``measurements`` field of the
``canary status --json`` rows.  The runs of one job across sessions are ``canary info -j JOB_ID``; one run's
measurements are ``canary query -j JOB_ID -s SESSION``, and its notes ``canary annotate JOB``.  To read the logs of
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
``canary info -j`` and ``canary info -s`` list, and the search for a job's ``canaryconf.py``
files (``canary runhook`` replaying a hook on another host).  ``canary runhook`` warns of a
job directory not found here either way: its ``canaryconf.py`` hooks cannot run.  Map a
whole test tree with one rule, not a directory inside it: the ``canaryconf.py`` files above
a job's directory are looked for under the mapped tree.
``canary location --remap none`` shows paths as recorded.
