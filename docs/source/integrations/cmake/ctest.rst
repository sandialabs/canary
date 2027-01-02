.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _integrations-ctest:

Running CTest tests
===================

Canary runs the tests in a CMake build directory using the instructions CTest
recorded for them.

:Commands: :ref:`canary run <canary-run>`
:See also: :doc:`/integrations/cmake/ctest-resources`, :doc:`/integrations/cmake/cmake-module`

Pass the path to the build directory:

.. code-block:: console

   canary run CMAKE_BINARY_DIR

Canary finds ``CTestTestfile.cmake`` in the directory and creates one job for each
test added with ``add_test``.  It asks CMake for the test definitions
(``ctest --show-only=json-v1``), so ``cmake`` must be on your ``PATH`` and newer than
3.20.  Otherwise Canary warns ``cmake not found, jobs cannot be generated`` or
``canary ctest integration requires cmake > 3.20`` and finds no tests.  Point Canary
at the build tree, not the source tree: only the build tree has a
``CTestTestfile.cmake``.

Each job runs the test's command through ``sh``, in the test's working directory
(the ``WORKING_DIRECTORY`` property, or the directory containing its
``CTestTestfile.cmake``).  Every job gets the keyword ``ctest`` in addition to the
test's ``LABELS``, so ``canary run -k ctest`` and ``-k LABEL`` select CTest tests.

A CTest test name may contain ``/`` or ``\``.  Canary uses those characters in
paths, so it replaces them with ``_`` in the job name and warns.

A suite on one machine
----------------------

Build the project as usual, then run the build directory.  Here ``solve`` has the property ``DEPENDS
mesh`` and ``solve_mpi`` has ``PROCESSORS 2``:

.. code-block:: console

   $ cmake -S . -B build && cmake --build build
   $ canary run build
   ┌──────────────────┬─────────┬────────────────┬─────────────┬──────────────────┐
   │ Job              │ ID      │ Status         │       Total │ Details          │
   ├──────────────────┼─────────┼────────────────┼─────────────┼──────────────────┤
   │ compare          │ c229c94 │ FAIL (FAILED)  │ 00:00:00.04 │ Test exited with │
   │                  │         │                │             │ exit code = 1    │
   │ mesh             │ 2600613 │ PASS (SUCCESS) │ 00:00:00.06 │                  │
   │ solve_mpi.cpus=2 │ 3afba63 │ PASS (SUCCESS) │    00:00:01 │                  │
   │ solve            │ 37d3312 │ PASS (SUCCESS) │ 00:00:00.06 │                  │
   └──────────────────┴─────────┴────────────────┴─────────────┴──────────────────┘

Canary keeps the machine's CPUs and GPUs busy without giving any to two tests at once, so there is no
``-j`` to choose.  A test with ``PROCESSORS`` has the CPU count in its job name.

Read the output of the failure, fix it, rebuild, and run what failed:

.. code-block:: console

   $ canary log compare
   $ canary run --only failed

When the project calls ``include(CTest)``, its results go to CDash with no options.  They join the
CDash build that CTest started for the configure and build steps, if it did
(:doc:`/integrations/cdash/reporting`):

.. code-block:: console

   $ canary cdash create
   $ canary cdash post

.. _coming-from-ctest:

Equivalents of ctest options
----------------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - ``ctest``, in the build directory
     - ``canary``
   * - ``ctest``
     - ``canary run build``.  The options of ``canary run`` go before the path.
   * - ``ctest -N``
     - ``canary find build``
   * - ``ctest -j 8``
     - ``canary -r cpus=8 run build``
   * - ``ctest -L solver``, ``ctest -LE slow``
     - ``canary run -k solver build``, ``canary run -k 'not slow' build``
   * - ``ctest -R '^mesh$'``
     - ``canary run -k mesh build``.  ``-k`` takes whole names and labels, not regular expressions.
   * - ``ctest --rerun-failed``
     - ``canary run --only failed``
   * - ``ctest --output-on-failure``
     - ``canary run --output-on-failure build``, or ``canary log TEST`` afterward
   * - ``ctest --stop-on-failure``
     - ``canary run --fail-fast build``
   * - ``ctest --repeat until-pass:3``
     - ``canary run --repeat-until-pass 2 build``.  Canary counts the reruns, and ``ctest`` every attempt.
   * - ``ctest --timeout 60``
     - ``canary run --timeout ctest=60 build``, for tests without a ``TIMEOUT``
   * - ``ctest -C Release``
     - ``canary run --ctest-config Release build``
   * - ``ctest --resource-spec-file FILE``
     - ``canary run --ctest-resource-spec-file FILE build``
   * - ``ctest --output-junit FILE``
     - ``canary run --junit build``, or ``canary junit -o FILE`` afterward
   * - ``ctest -D ExperimentalTest``, ``ctest -D ExperimentalSubmit``
     - ``canary cdash create``, ``canary cdash post``

Two differences matter when you select tests.  ``canary run build`` skips the tests that passed when it
last ran them; ``--only all`` runs every test.  And a test whose ``DEPENDS`` or fixture is not selected
does not run: ``-k solver`` leaves out ``solve`` above unless it also selects ``mesh``, as ``-k 'solver or
mesh'`` does.  ``canary run --dry-run`` lists what would run.

Options
-------

These options apply to ``canary run`` and ``canary find``:

``--ctest-config cfg``
   Test the CTest configuration ``cfg`` (``Debug``, ``Release``, ...).

``--recurse-ctest``
   Search the whole directory tree for ``CTestTestfile.cmake`` files.  Canary reads the
   root ``CTestTestfile.cmake``, which lists every test, so this is needed only when the
   build directory also holds other kinds of test files.

``--ctest-resource-spec-file FILE``
   Fill the resource pool from a CTest resource specification file.  See
   :doc:`/integrations/cmake/ctest-resources`.

To see the jobs without running them, use ``canary find``:

.. code-block:: console

   canary find CMAKE_BINARY_DIR

.. _ctest-timeouts:

Timeouts
--------

A test's timeout is, in order of preference, its ``TIMEOUT`` property, the
``CTEST_TEST_TIMEOUT`` environment variable, and
the ``timeout:ctest`` configuration value, which defaults to 1500 seconds.  A job that
runs past its timeout is killed and given the status ``timeout``.  A ``TIMEOUT`` of 0, which
CTest takes for no limit, is a week, as ``inf`` is for any test.

Supported properties
--------------------

Canary supports these `CTest test properties
<https://cmake.org/cmake/help/latest/manual/cmake-properties.7.html#properties-on-tests>`_:

.. list-table::
   :widths: 35 65
   :header-rows: 1

   * - Property
     - Effect
   * - ``ATTACHED_FILES``, ``ATTACHED_FILES_ON_FAIL``
     - Saved with the job as artifacts, always or only when the job fails
   * - ``DEPENDS``
     - Runs the test after the named tests (see below)
   * - ``DISABLED``
     - Masks the job so it does not run
   * - ``ENVIRONMENT``, ``ENVIRONMENT_MODIFICATION``
     - Sets the job's environment (see below)
   * - ``FIXTURES_SETUP``, ``FIXTURES_REQUIRED``, ``FIXTURES_CLEANUP``
     - Orders setup, test, and cleanup jobs (see below)
   * - ``LABELS``
     - Added to the job's keywords
   * - ``PASS_REGULAR_EXPRESSION``, ``FAIL_REGULAR_EXPRESSION``, ``SKIP_REGULAR_EXPRESSION``, ``SKIP_RETURN_CODE``, ``WILL_FAIL``
     - Decide the job's status (see below)
   * - ``PROCESSORS``
     - The number of CPUs the job needs.  Without it, Canary reads the process count
       from an MPI launcher in the command (``mpiexec -n 4``, ``srun -n 4``, ...) and
       otherwise uses 1.
   * - ``REQUIRED_FILES``
     - If one does not exist when the job starts, the command is not run and the job is
       ``broken``.  A relative path is taken from the directory the command runs in.
   * - ``RESOURCE_GROUPS``
     - The job's resource requirements
   * - ``RUN_SERIAL``
     - The job runs with exclusive use of the machine
   * - ``TIMEOUT``
     - The job's timeout
   * - ``WORKING_DIRECTORY``
     - The directory the command runs in.  A relative path is taken from the directory of the
       top ``CTestTestfile.cmake``, as when ``ctest`` runs there.  If it does not exist when the job starts, the
       command is not run and the job is ``broken``.

These properties are not supported: ``COST``, ``GENERATED_RESOURCE_SPEC_FILE``,
``MEASUREMENT``, ``PROCESSOR_AFFINITY``, ``RESOURCE_LOCK``, ``TIMEOUT_AFTER_MATCH``,
``TIMEOUT_SIGNAL_GRACE_PERIOD``, and ``TIMEOUT_SIGNAL_NAME``.
Canary warns once for each unsupported property it finds and ignores it.

Dependencies and fixtures
-------------------------

As in CTest, ``DEPENDS`` only orders tests.  A test runs after the tests it names
whether or not they pass.  An entry that names a test that does not exist is ignored
with a warning.  A disabled test is passed over: a test that names it runs after the tests that
the disabled one depends on.  A listed test that is not selected for the run still masks the
test that depends on it, which CTest does not do.

Fixtures carry result semantics:

- A test with ``FIXTURES_REQUIRED`` runs after the tests that set up the fixture and
  does not run if one of them fails.  A setup test that is skipped or disabled does not stop it.
- A test with ``FIXTURES_CLEANUP`` runs after the fixture's setup tests and the tests
  that require it, whatever their results.

.. code-block:: cmake

   add_test(setup_database create_test_db)
   set_tests_properties(setup_database PROPERTIES FIXTURES_SETUP db)

   add_test(test_queries run_queries)
   set_tests_properties(test_queries PROPERTIES FIXTURES_REQUIRED db)

   add_test(cleanup_database drop_test_db)
   set_tests_properties(cleanup_database PROPERTIES FIXTURES_CLEANUP db)

If ``setup_database`` fails, ``test_queries`` does not run and ``cleanup_database``
does.

Environment
-----------

``ENVIRONMENT`` sets variables in the job's environment.  ``ENVIRONMENT_MODIFICATION``
is applied after it, with its operations applied in order:

.. code-block:: cmake

   set_tests_properties(my_test PROPERTIES
     ENVIRONMENT "MODE=fast"
     ENVIRONMENT_MODIFICATION
       "PATH=path_list_prepend:/opt/tools/bin;LD_LIBRARY_PATH=path_list_append:/opt/lib;TMPVAR=unset:")

The operations are ``set``, ``unset``, ``reset``, ``string_append``,
``string_prepend``, ``path_list_append``, ``path_list_prepend`` (``:`` separated),
``cmake_list_append``, and ``cmake_list_prepend`` (``;`` separated).  A test with any
other operation is not run and is ``broken``.

Unlike CTest, Canary replaces ``$NAME`` in these values when the test starts (with nothing
if ``NAME`` is not set).  An ``ENVIRONMENT`` entry without ``=``, which unsets the variable
in CTest, is ignored with a warning.

Status from output and return code
----------------------------------

After a test's command exits, its status is ``success`` if the return code is 0 and ``failed``
if not.  The codes that mean a skip (80), a diff (64) or a timeout (68) in other tests are
failures here, as in CTest.  Canary then checks, in this order:

1. If ``SKIP_RETURN_CODE`` is set and the return code equals it, the status is
   ``skipped`` and nothing below is checked.
2. If ``PASS_REGULAR_EXPRESSION`` is set, the status is ``success`` when any
   expression matches the output and ``failed`` otherwise.  The return code no longer
   matters.
3. If ``SKIP_REGULAR_EXPRESSION`` is set and any expression matches, the status is
   ``skipped`` and nothing below is checked.
4. If ``FAIL_REGULAR_EXPRESSION`` is set and any expression matches, the status is
   ``failed``.
5. If ``WILL_FAIL`` is true, ``success`` becomes ``failed`` and ``failed`` becomes
   ``success``.

Because the fail expressions are checked after the pass expressions, a test whose output
matches both ``PASS_REGULAR_EXPRESSION`` and ``FAIL_REGULAR_EXPRESSION`` fails.

The expressions are CMake's, not Python's, and match as in CTest: ``^`` and ``$`` match
only at the start and end of the whole output, ``.`` also matches a newline, and ``\d``
is the letter ``d``. An expression that does not compile never matches, and Canary warns
about it. The lines Canary writes before the test starts are not searched. A job that
ends in ``timeout``, ``error`` or ``broken`` keeps that status, and one killed by a
signal is ``failed`` whatever its properties.

Limitations
-----------

- A test whose executable CMake could not locate is given the status ``invalid``.  So is
  every test of a multi-configuration build that is run without ``--ctest-config``, or with a
  configuration the build does not have.  A test limited to other ``CONFIGURATIONS`` is left
  out, as in CTest.
- A test's program must exist when Canary starts.  One that an earlier test builds makes the
  test ``invalid``, though ``ctest`` would run it: build it first.
- The unsupported properties above are ignored.
