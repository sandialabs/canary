.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _getting-started:

Getting started
===============

Canary finds test files, runs each test in its own execution directory, and records the test's exit code.  An exit code of ``0`` is ``success``; any other code is a failure of some kind.  The examples here use ``.pyt`` files, Canary's native test format: Python scripts with directives at the top.

If Canary is not installed, see :doc:`/start/installing`.

The examples in this manual are fetched with ``canary fetch examples``, which creates an ``examples`` directory in the current directory.

.. _getting-started-first:

A first test
------------

The test file ``first.pyt`` defines a function that adds two numbers and verifies it for correctness:

.. literalinclude:: /examples/basic/first/first.pyt
   :language: python

To run the test, navigate to the fetched ``examples`` directory and run ``canary run -k first ./basic`` which tells ``canary`` to run tests found in the path ``./basic`` and to filter tests to include only those tests with the keyword ``first``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -k first ./basic/first", "cwd": "examples"}]

A test is considered to have successfully completed if its exit code is ``0``.  See
:ref:`basics-status` for more details on test statuses.

.. note::

   This test uses an optional :ref:`keyword directive<directive-keywords>` to aid in identifying the test and is used to :ref:`filter tests<usage-filter>` (``-k first`` on the command line).

Canary creates an isolated workspace at the start of each run inside the ``.canary`` folder.  All inputs, intermediate files, and outputs are contained within the workspace.  Once test execution completes, a "view" of the most recent results is created in the ``TestResults`` directory.  Details of the latest results are seen by :ref:`canary status<canary-status>`:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run -k first ./basic/first", "cwd": "examples"}]
   :script: [{"args": "canary status", "cwd": "examples"}]

By default, only failed tests appear in the output.  To see the results of each test in the session, including passed tests, pass ``-rA``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run -k first ./basic/first", "cwd": "examples"}]
   :script: [{"args": "canary status --outcome all", "cwd": "examples"}]

.. _getting-started-second:

A second test
-------------

In this second example, the external program "``add.py``" adds two numbers and writes the result to the console's stdout is tested.

.. literalinclude:: /examples/basic/second/add.py
   :language: python

In the test, ``add.py`` is linked to the execution directory, is executed, and output verified for correctness:

.. literalinclude:: /examples/basic/second/second.pyt
   :language: python

This test introduces two new features:

* :func:`canary_pyt.directives.link`: links ``add.py`` into the execution directory (see :ref:`test-directives` for more directives); and
* ``canary.Executable``: creates a callable wrapper around executable scripts.

To run the test, navigate to the fetched ``examples`` directory and run:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic/second", "cwd": "examples"}]

Inspecting test output
----------------------

When a test is run, its output is captured to the file ``canary-out.txt`` in its execution directory.  The :ref:`canary log<canary-log>` command can find and print the contents of this file to the console:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic/second", "cwd": "examples"}]
   :script: [{"args": "canary log -j second", "cwd": "examples"}]
