.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-workspace:

Workspaces
==========

A workspace is the ``.canary`` directory where Canary keeps a project's jobs, the directories they
ran in, and their results.  Commands find it from the current directory or one above it.

:Commands: :ref:`canary init <canary-init>`, :ref:`canary add <canary-add>`, :ref:`canary info <canary-info>`, :ref:`canary rm <canary-rm>`
:Configuration: :ref:`workspace <config-workspace>`
:See also: :doc:`/concepts/sessions`, :doc:`/running/selecting`, :doc:`/results/query`

Creating the workspace
----------------------

At the command line, type:

.. doc-run::
   :script: [{"args": "canary init ."}]

This creates a new folder named ``.canary`` that contains all of the necessary workspace files.

.. note::

   Job IDs use each test file's path relative to its version-control checkout (``.git``,
   ``.hg``, and other distributed VCS roots), so IDs match across machines.  Outside a checkout
   the absolute path is used.  See :ref:`spec-id-anchor`.

The workspace can be inspected via ``canary info``:

.. doc-run::
   :before_script: [{"args": "canary init ."}]
   :script: [{"args": "canary info"}]

At this point, the workspace is empty.  ``canary add`` adds tests to the workspace
(and creates the workspace if there is none), and ``canary tag`` names a set of them:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary init .", "cwd": "examples"}]
   :script: [{"args": "canary add ./basic", "cwd": "examples"}, {"args": "canary tag basic ./basic", "cwd": "examples"}]

Running ``canary info`` now reports the tests and the tag:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary init .", "cwd": "examples"}, {"args": "canary add ./basic", "cwd": "examples"}, {"args": "canary tag basic ./basic", "cwd": "examples"}]
   :script: [{"args": "canary info", "cwd": "examples"}]

``canary info -s SESSION`` shows one session and the jobs that ran in it, and
``canary info -j JOB`` shows a job and each of its runs (see :doc:`/results/query`).

Running tests
-------------

A bare ``canary run`` runs the workspace's tests that have not passed.  The tests of a
tag are run by ``canary run TAGNAME``.  To run the tests tagged "basic", execute:


.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary init .", "cwd": "examples"}, {"args": "canary add ./basic", "cwd": "examples"}, {"args": "canary tag basic ./basic", "cwd": "examples"}]
   :script: [{"args": "canary run basic", "cwd": "examples"}]


Status
------

To get the status of tests in the workspace, type:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic", "cwd": "examples"}]
   :script: [{"args": "canary status --outcome all", "cwd": "examples"}]

``canary status`` tells you the ID and name of the test, which session that test was run in, exit code, duration, and status.

The workspace view
------------------

On completion of ``canary run``, a "view" of the latest test results is created in a folder named ``TestResults``.  The view is a directory structure mirroring the test source tree.  After running the basic tag, the view contains entries for the ``basic/first`` and ``basic/second`` tests:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic", "cwd": "examples"}]
   :script: [{"args": "ls -F TestResults", "cwd": "examples"}]

Workspace directory structure
------------------------------

The ``.canary/`` directory follows the Linux filesystem hierarchy: ``etc`` holds the
configuration, ``var/lib`` the state that cannot be rebuilt, ``var/cache`` what can be
deleted at the cost of recomputing it, ``var/log`` the logs and ``run`` the locks of live
commands:

.. code-block:: text

   .canary/
   ├── WORKSPACE.TAG          # Workspace anchor (do not edit)
   ├── VERSION                # Workspace layout version (do not edit)
   ├── etc/
   │   └── config.json        # Workspace-specific configuration (safe to edit)
   ├── var/
   │   ├── lib/
   │   │   ├── journal/       # What happened to each job, append-only (do not edit)
   │   │   ├── workspace.sqlite3   # Database (do not edit manually)
   │   │   └── view.json      # Where the latest TestResults view is
   │   ├── cache/             # Job timing history, for scheduling (may be deleted)
   │   └── log/               # Canary diagnostic logs
   ├── run/                   # Locks held while commands use the workspace
   ├── sessions/              # One subdirectory per execution run
   │   └── {session_name}/
   │       ├── session.lock   # Session manifest
   │       ├── canary-events.log  # What canary logged running it (canary log -s)
   │       └── {job_dirs}/    # Per-job execution directories
   └── tmp/                   # Temporary files (managed automatically)

Key files and directories:

``WORKSPACE.TAG``
  Marks this directory as a ``canary`` workspace.  Enables workspace discovery
  when traversing directory trees.  Do not edit.

``VERSION``
  The layout's version.  From the first release of 2027 on, a newer canary brings the
  workspace of an earlier 2027 release up to date when it opens it.  No other canary may be
  using the workspace then.  An older canary refuses a workspace of a newer major version.

  If canary refuses a workspace, use the canary that made it, or start a new one with
  ``canary run -w``.  ``canary rm`` removes a workspace of any version.

``var/lib/journal/``
  The record of every added spec, tag, job state, measurement and record, one file per
  process that wrote them.  It is the workspace's history: the whole database is folded
  from it.

``var/lib/workspace.sqlite3``
  The SQLite database, an index of the journal that makes queries fast.  It holds job
  specifications (the ``specs`` and ``specs_meta`` views), results (``results``), tags (``tags``
  and ``selections``) and dependencies (``spec_deps``).  Read it with ``canary status`` and
  ``canary query``.  Do not edit it.

  It can always be made again from the journal.  ``canary reindex`` does so, even after the file
  is deleted, and a newer canary does it by itself when its tables have changed.  ``canary
  verify`` checks the journal, the index and each session's seal.

``var/cache/``
  Per-job timing history files used for adaptive scheduling and runtime estimation
  (``jobs/``, by ID prefix), and the submit directories of Flux jobs.

``etc/config.json``
  Workspace-specific configuration that overrides global settings, in JSON.  Safe to
  edit (or set values with ``canary config set --local``).  Commit it to version control to
  share the settings with your team.
  See :ref:`configuration-file`.

.. _canary-reindex-ids:

Giving jobs new IDs
~~~~~~~~~~~~~~~~~~~

You need this for a workspace that a canary before 26.12.20 made, outside a version-control
checkout, and that is used from hosts that mount it at different places.  Those versions hashed
the absolute path of such a file into its job's ID (see :ref:`spec-id-anchor`).  Each host then gave
the job an ID of its own, and ran again what the other had run.

``canary reindex --ids`` gives every job the ID this canary computes.  The jobs that the hosts added
for one file *merge* into one, which keeps the runs, records and annotations of both.

First look at what it would do:

.. code-block:: console

   $ canary reindex --ids --dry-run
   4 job(s) get new IDs:
     f29c61f -> f6015eb  build
     fa23d98 -> f6015eb  build
     ...

   build (f6015eb) merges 2 jobs:
     2026-12-20T06-41-57.164773  f29c61f  SUCCESS
     2026-12-20T06-41-59.394642  fa23d98  FAILED
     latest after: FAILED (session 2026-12-20T06-41-59.394642, was fa23d98)
     to set that run aside first: canary rm -s 2026-12-20T06-41-59.394642

A merged job's latest result is that of its latest run, whichever host ran it.  If that run should not
count, as here, where the build ran again by mistake, remove its session with ``canary rm -s
SESSION`` (see :ref:`session-remove`) and look again.

Then run ``canary reindex --ids``.  It keeps the old journal, as
``var/lib/journal.before-ids-<time>``.  The old IDs still name the jobs: ``canary info -j f29c61f``
shows ``build (f6015eb)``.  The ``env.json`` of each run is not changed, so it has the old ID.

The command refuses if a canary is running in the workspace, or if two of the jobs it would merge
ran in one session.
