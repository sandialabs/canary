.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-job:

The Job object
==============

Canary represents a job in three forms as it moves from a file to a run:

* The **intermediate specification** comes from reading the job file.  It is temporary, may still contain unresolved dependencies, and is discarded once they are resolved.
* The **job specification** is the resolved, immutable description of the job.  It has a deterministic, SHA256-based ID and is stored in the workspace database (``.canary/var/lib/workspace.sqlite3``), where later sessions reuse it.
* The **job** is the specification being run in a session.  It manages the command's execution, its resources, and its results.

A job is a concrete instantiation of a :ref:`test file <basics-testfile>` with a unique set of parameters.  In the simplest case, a test file defines a single job whose name is the basename of the test file.  In more complex cases, a test file defines :ref:`parameters<usage-parameterize>` that expand to define multiple jobs whose names are a combination of the test name (default: ``basename testfile``) and parameter ``name=value`` pairs.  For example, the test file ``parameterize1.pyt``:

.. literalinclude:: /examples/parameterize/parameterize1.pyt
    :language: python
    :start-at: import canary
    :end-at: parameterize("a", (1, 4))

would expand into two test instances with names

* ``parameterize1.a=1``
* ``parameterize1.a=4``

Job execution
-------------

During a test session, ``canary`` creates a :ref:`unique test execution directory <test-exec-dir>` for each job and executes the script with the current python interpreter in its own subprocess.  The script reads its parameters and other job data from the instance ``canary.get_instance()`` returns:

.. literalinclude:: /examples/parameterize/parameterize1.pyt
    :language: python
    :pyobject: test

:ref:`writing-instance` lists what the instance holds.

Job identity
------------

Each job has multiple identifiers that serve different purposes:

- **ID** — unique SHA256-based identifier (e.g., ``"a1b2c3..."``).  Used for database
  storage, result tracking, and stable cross-machine references.
- **Name** — parameterized job name (e.g., ``"test_case.a=1.b=2"``).
  Human-readable identifier with parameters.
- **Fullname** — path-based name including the relative path from workspace root
  (e.g., ``"path/to/test_case.a=1.b=2"``).  Used for display and reporting.
- **Family** — base job name without parameters (e.g., ``"test_case"``).  Shared
  by all parameterized variants of the same job definition.

Assets and artifacts
--------------------

Jobs manage file resources through two categories:

**Assets** are input files required before execution begins:

- Copied or linked from source locations into the job's execution directory
- Specified via the ``canary_pyt.directives.copy`` or ``canary_pyt.directives.link``
  directives, or the ``baseline`` attribute
- Availability is checked before the job starts

**Artifacts** are output files produced by execution and collected afterwards:

- Collected based on glob patterns defined by the job
- Collection can be conditional: ``always``, ``never``, ``on_failure``,
  ``on_success``
- Preserved in the job's execution directory for result analysis and reporting

.. _test-exec-dir:

Test execution directory
------------------------

.. note::

    The test execution directory is an implementation detail and could change.  Do not rely on it for dependent tests.  Instead, read the ``working_directory`` of each of ``canary.get_instance().dependencies``.

A job runs in ``<session>/<path>/<name>``, where ``path`` is the test file's path
*relative* to the search root.  If ``/the/search/root`` is passed to ``canary run`` and
the test file is ``some/sub_directory/file.pyt`` below it, the job runs in
``<session>/some/sub_directory/<name>``, and its results view entry is
``TestResults/some/sub_directory/<name>``.

A job whose generation used ``-o`` options (an ``options=`` condition in its file held,
or one of its upstreams used them) runs under a directory named for those options,
``+`` before each, sorted: ``canary run -o spam -o baz`` puts such a job in
``<session>/+baz+spam/some/sub_directory/<name>`` and ``TestResults/+baz+spam/...``.  A
test added with and without options is then two jobs that can be run together,
even in one session, without sharing a directory.  The job's name, the path that
reports and names use, and its dependencies do not change, and a job that ignores
``-o`` stays where it was.  An option may not contain
``/`` or ``+``.
