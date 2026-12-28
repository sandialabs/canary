.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-run-basic:

Running jobs
============

``canary run PATH`` finds the test files under ``PATH`` and runs their jobs on the machine you
are on.  The options on this page choose which jobs run, and how.

:Commands: :ref:`canary run <canary-run>`
:See also: :doc:`/running/finding-tests`, :doc:`/running/rerun`, :doc:`/running/timeouts`, :doc:`/running/hpc/index`

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "cwd": "examples"}]

Filter by keyword
-----------------

.. code-block:: console

   canary run -k KEYWORD_EXPR PATH [PATHS...]

where ``KEYWORD_EXPR`` is a Python expression such as ``-k 'fast and regression'``.
:doc:`/running/finding-tests` describes the other filters.  For example

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -k first ./basic", "cwd": "examples"}]

Limit the number of jobs at once
--------------------------------

.. code-block:: console

   canary run --workers=N PATH [PATHS...]

runs at most ``N`` jobs at a time:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run --workers=1 ./basic", "cwd": "examples"}]

Name what to run
----------------

One file
~~~~~~~~

``canary run`` takes files as well as directories:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic/first/first.pyt", "cwd": "examples"}]

Write ``root:path``, with a colon in place of a path separator, to choose the root that the
job's directory is relative to:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run .:basic/first/first.pyt", "cwd": "examples"}, {"args": "ls -F TestResults", "cwd": "examples"}]

A job keeps the root it was first added from.  After ``canary run A``, the job in
``A/B/C/spam.pyt`` runs in ``B/C/spam``, and it still does when you run ``canary run A/B/C``.
In the other order, after ``canary run A/B/C`` it runs in ``spam``, and a later ``canary run A``
leaves it there.  A new job whose directory another job already has is an error.

.. _run-case-selectors:

Some jobs of a file
~~~~~~~~~~~~~~~~~~~

To run some of the jobs a file makes, add a selector, ``file::family.p1=v1.p2=v2``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run parameterize/parameterize2.pyt::parameterize2.a=5.b=6", "cwd": "examples"}]

A job matches when its family does and each parameter you give has that value.  The order of the
parameters does not matter, and one you leave out matches any value: ``file::family`` selects
every job of ``family``, and ``file::family.a=5`` those with ``a=5``.  The jobs they depend on
run too.  A selector that matches nothing is an error.  If you also name the file without a
selector, or a directory that holds it, all of its jobs run.

A list of paths
~~~~~~~~~~~~~~~

``canary run -f FILE`` reads the paths from a file; see :doc:`/running/testpaths`.

See what a run would do
-----------------------

``--dry-run`` prints the jobs that would run and runs nothing:

.. code-block:: console

   canary run --dry-run PATH

Each line has a job's ID, its name, and its latest outcome, or ``-`` if it never ran.  Standard
error says how many jobs are left out and why.  It takes every option ``canary run`` does,
except ``-w``, and needs a workspace.  ``canary find PATH`` lists jobs without one.

Allow a run of nothing
----------------------

``canary run`` exits with code 7 if no job is selected, and with 0 if every job selected passed in an
earlier run.  With ``--empty-ok`` it exits with 0 in both cases:

.. code-block:: console

   canary run --empty-ok -k "nonexistent_keyword" .

Stop at the first failure
-------------------------

``--fail-fast`` stops the session as soon as a job fails.  The jobs running or waiting then
end ``interrupted``:

.. code-block:: console

   canary run --fail-fast .

Pass arguments to the scripts
-----------------------------

Every job's script gets the arguments after ``--``:

.. code-block:: console

   canary run . -- --verbose --debug-level=2

Start over
----------

``-w`` removes the workspace in the current directory, with its results, and starts a new one:

.. code-block:: console

   canary run -w .

``-w`` works only with paths to scan.  Job IDs, tags and results directories name jobs of the
workspace it would remove, so Canary refuses it with those.

Run a job where it ran
----------------------

Give a path inside the ``TestResults`` view to run the jobs there again, in their directories as
they are (see :ref:`rerun-in-place`):

.. code-block:: console

   canary run ./TestResults/path/to/subdirectory/
