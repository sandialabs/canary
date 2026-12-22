.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-first-test:

1. A first test
===============

This chapter runs the smallest example test and shows where Canary puts the
results.

The test file
-------------

A ``.pyt`` file is a Python script with two parts: *directives* at module
scope, which tell Canary about the test, and a test body that runs when the
file is executed:

.. literalinclude:: /examples/basic/first/first.pyt
   :language: python

:func:`canary_pyt.directives.keywords` labels the test so you can select it
later with ``-k``. Canary imports the file to read its directives, so keep the
body inside a function and call it under ``if __name__ == "__main__"``.

The test passes when the script exits with code ``0``. Any other exit code, or
an uncaught exception, gives it a non-passing :ref:`status <basics-status>`.

Run it
------

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run .", "cwd": "examples/basic/first"}]

``canary run PATH`` scans ``PATH`` for test files, turns each one into one or
more *job specs*, and runs a *job* for each spec in a new *session*.

Where the results go
--------------------

The first run creates a *workspace* in ``.canary`` next to where you ran it.
The workspace holds every session's jobs and a database of their results.
After each run, Canary refreshes ``TestResults``, a view of the latest results
that mirrors your source tree:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run .", "cwd": "examples/basic/first"}]
   :script: [{"args": "find TestResults -not -name '.*' | sort", "cwd": "examples/basic/first"}]

``canary status`` summarizes the latest results. It lists the jobs that
did not pass and the first 10 that passed; ``--outcome all`` lists every job:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run .", "cwd": "examples/basic/first"}]
   :script: [{"args": "canary status --outcome all", "cwd": "examples/basic/first"}]

See also
--------

* :doc:`/concepts/workspaces` for the workspace layout.
* :doc:`/concepts/status` for statuses and exit codes.
