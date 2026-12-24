.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-run-basic:

Running tests
=============

Use :ref:`canary run<canary-run>` to run tests.

Basic usage
-----------

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "cwd": "examples"}]

See what a run would run
------------------------

.. code-block:: console

   canary run --dry-run PATH

prints the jobs ``canary run PATH`` would run, one a line (ID, name, latest outcome, ``-``
if it never ran), and on stderr why the others are excluded: their previous result (see
``--only``), a resource the pool lacks, an excluded dependency.  Nothing runs, nothing is
added to the workspace, and no session is made; the exit code is 0.  It takes every option
``canary run`` does, so ``canary run --dry-run --only not_run PATH | wc -l`` counts what
``--only not_run`` would run.  There must be a workspace (``canary find PATH`` lists the
jobs of a tree without one), and it cannot be combined with ``-w``.

Filter tests to run by keyword
------------------------------

.. code-block:: console

   canary run -k KEYWORD_EXPR PATH [PATHS...]

where ``KEYWORD_EXPR`` is a Python expression such as ``-k 'fast and regression'``.  For example

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -k first ./basic", "cwd": "examples"}]

Limit the number of concurrent tests
------------------------------------

.. code-block:: console

   canary run --workers=N PATH [PATHS...]

where ``N`` is a number of workers.  For example,

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run --workers=1 ./basic", "cwd": "examples"}]

Set a timeout on the test session
---------------------------------

.. code-block:: console

   canary run --timeout session=T PATH [PATHS...]

where ``T`` is a duration in Go's duration format (``40s,``, ``1h20m``, ``2h``, ``4h30m30s``, etc.)  For example,

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run --timeout session=10m ./basic", "cwd": "examples"}]

A job whose own timeout (times ``timeout:multiplier``) is not shorter than the session's
is left out of the session, with the reason ``runtime of job exceeds session timeout``.
The default job timeout is 5 minutes, so with ``--timeout session=1m`` no job runs.

Run specific test files
-----------------------

Run a file directly
~~~~~~~~~~~~~~~~~~~

Test files can be run directly by passing their paths to ``canary run``

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic/first/first.pyt", "cwd": "examples"}]

If a path separator is replaced with a colon ``:``, the path is interpreted as ``root:path``.  ie, path segments after the ``:`` are used as the relative path to the test execution directory:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run .:basic/first/first.pyt", "cwd": "examples"}, {"args": "ls -F TestResults", "cwd": "examples"}]

The root a job is first added from in a workspace stays its root.  After ``canary run A``,
``canary run A/B/C`` or ``canary run A/B/C/spam.pyt`` runs ``spam`` with the same ``file_root``,
``file_path`` and execution directory (``B/C/spam``); and after ``canary run A/B/C``, a later
``canary run A`` adds the other tests under ``A`` but leaves ``spam`` in ``spam``.  A new test
whose execution directory is already taken by a previously added test is an error.

Run specific test cases
~~~~~~~~~~~~~~~~~~~~~~~

A file generating several test cases can be restricted to some of them by appending a test case selector, ``file::family.p1=v1.p2=v2``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run parameterize/parameterize2.pyt::parameterize2.a=5.b=6", "cwd": "examples"}]

A case matches when its family matches and each given parameter equals the case's value.  Parameter order does not matter and omitted parameters match any value, so ``file::family`` selects every case in ``family`` and ``file::family.a=5`` selects every case with ``a=5``.  Upstream dependencies of the selected cases are also run.  If the same file is also given without a selector (directly or through a parent directory), all of its cases run.  A selector that matches no case is an error.  Selectors may also be used in the ``paths`` of a testpaths file (below).

Running tests from a file
~~~~~~~~~~~~~~~~~~~~~~~~~

Select tests can be executed by specifying their paths in a ``json`` or ``yaml`` configuration file with the following layout:

.. code-block:: yaml

    testpaths:
    - root: <root>
      paths:
      - <path_1>
      - <path_2>
      ...
      - <path_n>

where ``<root>`` is a parent directory of the tests and ``<path_i>`` are files, directories, or glob patterns relative to ``<root>``; a file may carry a test case selector (``file::family.p1=v1``, see above).  If ``<root>`` is a relative path, it is considered relative to the path of the configuration file.  ``paths`` is optional: if it is omitted, ``null``, or empty, all of ``<root>`` is scanned.  An optional top-level ``description`` string may record how the list was made.  Every root and path must exist; otherwise canary lists each missing entry and stops before running anything.  Consider, for example, the examples directory tree:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "find . -type f -not -path '*/.*' | sort", "cwd": "examples"}]

To run only ``parameterize/centered_space.pyt`` and ``parameterize/parameterize2.pyt``, write the following to ``tests.json``

.. literalinclude:: /examples/tests.json
    :language: json

and pass it to ``canary run``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -f tests.json", "cwd": "examples"}]

Additional run options
-----------------------

Allow an empty test set
~~~~~~~~~~~~~~~~~~~~~~~

By default ``canary run`` exits with code 7 if no tests match the given criteria.
Pass ``--empty-ok`` to treat an empty match as a normal (zero-exit) result:

.. code-block:: console

   canary run --empty-ok -k "nonexistent_keyword" .

Stop at the first failure
~~~~~~~~~~~~~~~~~~~~~~~~~

Use ``--fail-fast`` to stop the session as soon as any job fails:

.. code-block:: console

   canary run --fail-fast .

This is useful during development for fast feedback when a failure early in the
dependency graph would make subsequent failures meaningless.

Pass arguments to test scripts
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Arguments placed after ``--`` on the command line are forwarded to every test
script that is executed:

.. code-block:: console

   canary run . -- --verbose --debug-level=2

Clean work directories before running
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Use ``-w`` to remove the workspace in the current directory, along with its results,
and start a new one:

.. code-block:: console

   canary run -w .

``-w`` works only with paths to scan.  Canary refuses it when you name job IDs, view
paths, or a selection tag, which refer to jobs in the workspace it would delete.

Run from view paths
~~~~~~~~~~~~~~~~~~~~

A path inside the ``TestResults/`` view can be passed directly to ``canary run``
to run the jobs whose results live at that location again, in their directories as they are
(see :ref:`rerun-in-place`):

.. code-block:: console

   canary run ./TestResults/path/to/subdirectory/

Run several sessions at once
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Several ``canary run`` (or ``canary hpc run``) sessions may run in the same
workspace at the same time, from the same or different machines sharing the
filesystem.  For example, to start more jobs while a long session is running:

.. code-block:: console

   # terminal 1
   canary run analysis/

   # terminal 2 (possibly on another machine)
   canary -C /path/to/workspace run more_analysis/

Each session reports its own jobs; all results are recorded in the workspace
and shown by ``canary status``.  Sessions on the same machine do not share
resources: limit each one (e.g. with ``--workers``) to avoid oversubscribing it.

Run configuration summary
--------------------------

.. list-table:: Common ``canary run`` options
   :widths: 30 70
   :header-rows: 1

   * - Option
     - Purpose
   * - ``--only {all,changed,failed,not_pass,not_run,stale}``
     - Rerun strategy (see :ref:`usage-rerun`)
   * - ``--include-downstream``
     - Also run the jobs that depend on those named
   * - ``--empty-ok``
     - Allow empty test set (no error on zero matches)
   * - ``--fail-fast``
     - Stop at first job failure
   * - ``--workers N``
     - Limit concurrent workers
   * - ``--timeout session=T``
     - Limit total session duration
   * - ``--timeout default=T``
     - Set default per-job timeout
   * - ``-w``
     - Remove the workspace in the current directory and start over
   * - ``--``
     - Pass remaining arguments to test scripts
   * - ``-f FILE``
     - Read test paths from a JSON/YAML file
   * - ``-k EXPR``
     - Filter by keyword expression
