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

* ``parameterize1[a=1]``
* ``parameterize1[a=4]``

Job execution
-------------

During a test session, ``canary`` creates a :ref:`unique test execution directory <test-exec-dir>` for each job and executes the script with the current python interpreter in its own subprocess.  Test parameters and other test-specific and runtime-specific information are accessed from the ``canary.test.instance`` object which is accessible via ``canary.get_instance()``:

.. literalinclude:: /examples/parameterize/parameterize1.pyt
    :language: python
    :pyobject: test

The job object defines the following attributes and methods:

``file_root: str``:
  The job file's root search path, as passed to the ``canary run`` or ``canary add`` that first
  added it to the workspace.

``file_path: str``:
  Path to the job's file, relative to ``file_root``.

``file: str``:
  Full path to the job's file.

``name: str``:
  The job's name.

``cpu_ids: list[int]``:
  List of CPUs reserved for this job [1]_.

``gpu_ids: list[int]``:
  List of GPUs reserved for this job [1]_.

``node_ids: list[str]``:
  List of the nodes the job's resources are on, in allocation order.

``resources_by_node: dict[str, dict[str, list[str]]]``:
  The IDs of the job's resources on each node, by resource type.

``family: str``:
  The job family is the basename of ``test_path``

``keywords: list[str]``:
  The test file's :ref:`keywords  <directive-keywords>`.

``parameters: dict[str, Union[str, float, int]]``:
  The expanded :ref:`parameters <directive-parameterize>` for this job.

``timeout: float``:
  The job's :ref:`timeout <directive-timeout>`.

``runtime: float``:
  The approximate :ref:`run time <basics-runtimes>`.

``baseline: list[str]``:
  List of :ref:`baseline <directive-baseline>` assets.

``exec_root: str``:
  The root :ref:`session <basics-workspace>` execution directory.

``exec_dir: str``:
  The job's execution directory.

``id: str``:
  The job's stable, content-independent ID.  See :ref:`basics-spec-id-stability`.

``cmd_line: str``:
  The command line used to launch this test.

``variables: dict[str, str]``:
  Extra environment variables defined for this test.

``dependencies: list[Job]``:
  List of dependencies.

``cpus: int``:
  Number of cpus.

``gpus: int``:
  Number of gpus.

``get_dependency(name=None, /, **params) -> Job | None``:
  Returns the dependency whose name or family is ``name`` and whose parameters include
  ``params``.  Parameters not given, such as ``cpus``, are ignored.  Returns ``None`` if
  none match; raises ``ValueError`` if more than one does.  Numbers and numeric strings
  compare by value within a small tolerance, so ``ns=1`` matches a vvtest ``ns="1"``
  and ``dt=0.1`` matches ``dt=".1"``.

Job identity
------------

Each job has multiple identifiers that serve different purposes:

- **ID** — unique SHA256-based identifier (e.g., ``"a1b2c3..."``).  Used for database
  storage, result tracking, and stable cross-machine references.
- **Name** — parameterized job name (e.g., ``"test_case[a=1,b=2]"``).
  Human-readable identifier with parameters.
- **Fullname** — path-based name including the relative path from workspace root
  (e.g., ``"path/to/test_case[a=1,b=2]"``).  Used for display and reporting.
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

.. [1] The CPU and GPU ids are the ids of the resource pool.  They are Canary's own numbering unless the pool was built from the hardware; see :ref:`resource IDs <id-map>`.

.. _test-exec-dir:

Test execution directory
------------------------

.. note::

    The test execution directory is an implementation detail and could change.  Do not rely on it for dependent tests.  Instead, use the ``canary.test.instance.dependencies`` object to get the ``exec_dir`` of each dependency.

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
