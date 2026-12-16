.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-finding:

Finding and filtering jobs
==========================

``canary find`` searches paths for job files and prints the jobs it would generate,
without running anything.  It takes the same pathspecs and filters as ``canary run`` and
``canary collect``, so it is the quick way to check what a filter selects before you
use it.  ``canary describe`` prints what one job file contains.

:Commands: :ref:`canary find <canary-find>`, :ref:`canary describe <canary-describe>`, :ref:`canary run <canary-run>`, :ref:`canary collect <canary-collect>`
:Directives: :ref:`keywords <directive-keywords>`, :ref:`parameterize <directive-parameterize>`, :ref:`enable <directive-enable>`
:See also: :doc:`/running/run`, :doc:`/running/selecting`, :doc:`/running/rerun`

Finding jobs
------------

Pass ``canary find`` one or more pathspecs.  With none, it searches the current
directory.

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find .", "cwd": "examples"}]

Other output modes replace the job listing:

.. list-table::
   :widths: 20 80
   :header-rows: 1

   * - Option
     - Prints
   * - ``--paths``
     - The file paths, grouped by root
   * - ``--files``
     - The file paths
   * - ``-g``, ``--graph``
     - The dependency graph of the jobs
   * - ``--keywords``
     - The keywords found, by root
   * - ``-l``, ``--lock``
     - Writes the jobs to ``testspecs.lock``
   * - ``--testpaths [FILE]``
     - Writes a testpaths file (see :doc:`/running/run`) naming each job found, to run with
       ``canary run -f FILE`` (``testpaths.json`` by default)

``--testpaths`` names each job by a ``path::name`` test case selector, so the file runs
exactly the jobs the filters found, and their dependencies:

.. code-block:: console

   $ canary find --testpaths -k fast .
   $ canary run -f testpaths.json

For example, the dependency graph:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -g .", "cwd": "examples"}]

and the keywords in use:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find --keywords .", "cwd": "examples"}]

Describing a job file
---------------------

.. _usage-describe:

``canary describe`` takes a job file, or a job, and prints its keywords and the jobs it
generates:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe execute_and_analyze/execute_and_analyze.pyt", "cwd": "examples"}]

.. _usage-filter:

Filtering jobs
--------------

``canary find``, ``canary run``, ``canary collect``, and ``canary tag`` accept the same
filters.  A job
must pass every filter you give.  The examples below use ``canary find`` so you can see
the selection without running it; replace it with ``canary run`` to run the jobs.

.. _filter-kwd:

Filter by keyword
~~~~~~~~~~~~~~~~~

``-k`` selects jobs by the :ref:`keywords <directive-keywords>` they declare.  The
argument is a Python expression in which each name is true if the job has that keyword:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -k basic .", "cwd": "examples"}]

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -k 'basic and second' .", "cwd": "examples"}]

Use ``not`` to exclude: ``-k 'not conduction'`` selects the jobs without the
``conduction`` keyword.  After a first run, a job's previous status is also a keyword,
which is how you select jobs by result (see :doc:`/running/rerun`).

.. _filter-parameters:

Filter by parameter
~~~~~~~~~~~~~~~~~~~

``-p`` selects jobs by the parameters that :ref:`parameterize <directive-parameterize>`
gives them.  A bare name selects the jobs that define the parameter; ``name=value``
selects the jobs where it has that value.  The operators ``=``, ``!=``, ``<``, ``<=``,
``>``, and ``>=`` work on numbers:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -p 'cpus>1' parameterize", "cwd": "examples"}]

Write the expression in quotes so the shell does not treat ``<`` and ``>`` as
redirection.  ``runtime``, the job's expected runtime in seconds, can also be used in
the expression: ``-p 'runtime<=30'``.

.. _filter-platform:

Platforms and options
~~~~~~~~~~~~~~~~~~~~~

There is no command-line platform filter.  A job file restricts itself with the
:ref:`enable <directive-enable>` directive, for example
``canary_pyt.directives.enable(when="platforms='Darwin or Linux'")``, and Canary leaves
the job out of the selection on other platforms.  ``-o OPTION`` turns on an option that a
job's ``when`` expression can test (``-o dbg``).

.. _filter-owner:

Filter by owner
~~~~~~~~~~~~~~~

``--owner`` selects jobs that name a person with the ``owners`` directive.  Repeat it
for several owners:

.. code-block:: console

   canary find --owner alice --owner bob .

.. _filter-regex:

Filter by file contents
~~~~~~~~~~~~~~~~~~~~~~~

``--regex`` selects jobs whose job file, or any file the job lists as a resource,
contains a match for a Python regular expression:

.. code-block:: console

   canary find --regex 'restart|checkpoint' .

Canary reads every candidate file, so this is slow on a large tree.  It does not match
job names or paths; use ``-k`` or a pathspec for those.

.. _filter-id:

Select by job ID
~~~~~~~~~~~~~~~~

Give ``canary run`` job IDs instead of paths to run those jobs.  IDs are the 7-character
prefixes ``canary status`` prints:

.. code-block:: console

   canary run a1b2c3d e4f5a6b

Naming a job by ID means you want it to run, so ``--only`` defaults to ``all`` here (see
:doc:`/running/rerun`).

Tagging tests
-------------

``canary collect`` adds the tests a filter keeps to the workspace, and ``canary tag``
names a filtered subset of them to run with ``canary run ^TAG``; see
:doc:`/running/selecting`.
