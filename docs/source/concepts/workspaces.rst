.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-workspace:

Canary basics: the Canary workspace
===================================

The Canary workspace is a folder in which all inputs, intermediate files, and outputs are contained.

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

At this point, the workspace is empty.  Tests are added to the workspace by collecting test case generators and creating a "selection":

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary init .", "cwd": "examples"}]
   :script: [{"args": "canary collect ./basic", "cwd": "examples"}, {"args": "canary select basic", "cwd": "examples"}]

Running ``canary info`` now reports the addition of this tag:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary init .", "cwd": "examples"}, {"args": "canary collect ./basic", "cwd": "examples"}, {"args": "canary select basic", "cwd": "examples"}]
   :script: [{"args": "canary info", "cwd": "examples"}]

Running tests
-------------

A tagged selection is run by ``canary run TAGNAME``.  To run the previously tagged "basic" selection, execute:


.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary init .", "cwd": "examples"}, {"args": "canary collect ./basic", "cwd": "examples"}, {"args": "canary select basic", "cwd": "examples"}]
   :script: [{"args": "canary run basic", "cwd": "examples"}]


Status
------

To get the status of tests in the workspace, type:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic", "cwd": "examples"}]
   :script: [{"args": "canary status -rA", "cwd": "examples"}]

``canary status`` tells you the ID and name of the test, which session that test was run in, exit code, duration, and status.

The workspace view
------------------

On completion of ``canary run``, a "view" of the latest test results is created in a folder named ``TestResults``.  The view is a directory structure mirroring the test source tree.  After running the basic tag, the view contains entries for the ``basic/first`` and ``basic/second`` tests:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic", "cwd": "examples"}]
   :script: [{"args": "ls -F TestResults", "cwd": "examples"}]

Workspace directory structure
------------------------------

The ``.canary/`` directory has the following internal layout:

.. code-block:: text

   .canary/
   ├── WORKSPACE.TAG          # Workspace anchor (do not edit)
   ├── VERSION                # Workspace format version (do not edit)
   ├── config.json            # Workspace-specific configuration (safe to edit)
   ├── workspace.sqlite3      # Main database (do not edit manually)
   ├── journal/               # What happened to each job, append-only (do not edit)
   │   ├── inflight/          # Sessions being written now
   │   └── completed/         # Finished sessions, one file each
   ├── sessions/              # One subdirectory per execution run
   │   └── {session_name}/
   │       ├── session.lock   # Session manifest
   │       └── {job_dirs}/    # Per-job execution directories
   ├── cache/
   │   ├── jobs/              # Job timing history (for adaptive scheduling)
   │   └── view               # Reference to latest TestResults view
   ├── in-use/                # Lock held while a command uses the workspace
   ├── logs/                  # Canary diagnostic logs
   ├── tmp/                   # Temporary files (managed automatically)
   └── var/                   # Runtime state, such as event spools (managed automatically)

Key files and directories:

``WORKSPACE.TAG``
  Marks this directory as a ``canary`` workspace.  Enables workspace discovery
  when traversing directory trees.  Do not edit.

``workspace.sqlite3``
  The SQLite database storing all persistent ``canary`` data: job specifications
  (``specs`` table), execution results (the ``results`` view, an index of
  ``journal/`` that ``canary`` rebuilds when it needs to), tagged selections
  (``selections`` table), dependency relationships (``spec_deps`` table), and
  source-file/view mappings (``specs_meta`` table).  Use ``canary`` commands to
  query or modify this data — do not edit the file directly.

``cache/jobs/``
  Per-job timing history files used for adaptive scheduling and runtime estimation.
  Organized by ID prefix for efficient lookup.

``config.json``
  Workspace-specific configuration that overrides global settings, in JSON.  Safe to
  edit (or set values with ``canary config set --local``) and commit to version control.
  See :ref:`configuration-file`.  Workspaces created before 26.12.3 have a
  ``config.yaml`` instead; canary converts it to ``config.json`` the first time it opens
  the workspace.

What not to edit manually
~~~~~~~~~~~~~~~~~~~~~~~~~

The following should only be modified through ``canary`` commands:

- ``WORKSPACE.TAG``, ``VERSION`` — workspace metadata
- ``workspace.sqlite3`` — use ``canary status``, ``canary query``, etc.
- ``session.lock``, ``testcase.lock`` — written by the execution engine
- ``cache/`` — managed automatically for scheduling purposes
- ``tmp/`` — transient files, cleaned automatically

Workspace best practices
~~~~~~~~~~~~~~~~~~~~~~~~

1. Create one workspace per project root
2. Commit ``.canary/config.json`` to version control for team-wide settings
3. Back up ``workspace.sqlite3`` if historical result data is important
