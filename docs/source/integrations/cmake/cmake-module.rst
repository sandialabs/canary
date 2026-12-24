.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _integrations-cmake:

Writing Canary tests from CMake
===============================

``Canary.cmake`` is a CMake module whose functions write Canary test files (``.pyt``)
into your build directory.  Use it when you want a project's tests to be Canary jobs
with keywords, dependencies, and parameters, rather than plain CTest tests.

:Commands: :ref:`canary fetch <canary-fetch>`, :ref:`canary run <canary-run>`
:Directives: :ref:`link <directive-link>`, :ref:`keywords <directive-keywords>`, :ref:`depends_on <directive-depends-on>`
:Configuration: :doc:`/reference/configuration`
:See also: :doc:`/integrations/cmake/ctest`, :doc:`/concepts/configuration/index`

Setup
-----

Copy ``Canary.cmake`` into your project's CMake modules directory and include it:

.. code-block:: console

   canary fetch canary.cmake

.. code-block:: cmake

   include(Canary)

``canary fetch`` takes the asset name in lower case and writes ``Canary.cmake`` to the
current directory.  Run ``canary fetch --help`` to list the assets.

Adding tests
------------

``add_canary_test``
~~~~~~~~~~~~~~~~~~~

.. code-block:: cmake

   add_canary_test(
     NAME <name>
     <COMMAND <command>|SCRIPT <script>>
     [LINK link1 [link2...]]
     [KEYWORDS kwd1 [kwd2...]]
     [DEPENDS_ON dep1 [dep2...]]
   )

Writes ``<name>.pyt`` to the current binary directory.  It is the Canary counterpart
of CMake's ``add_test``, and CMake generator expressions are supported.

``NAME``
   The test name.
``COMMAND``
   The command line to run.  The generated job links its first word, the program, into
   its execution directory, runs the command, and fails if the return code is not 0.
``SCRIPT``
   A ``.pyt`` file to copy to the binary directory instead of generating one.
``LINK``
   Further files to :ref:`link <directive-link>` into the job's execution directory.
``KEYWORDS``
   The job's :ref:`keywords <directive-keywords>`.
``DEPENDS_ON``
   Jobs this job :ref:`depends on <directive-depends-on>`.

Give exactly one of ``COMMAND`` and ``SCRIPT``.

.. code-block:: cmake

   add_executable(my_test my_test.cxx)
   add_canary_test(NAME my_test COMMAND my_test --option=value KEYWORDS fast unit_test)

This writes ``my_test.pyt`` with the keywords ``fast`` and ``unit_test``, a link to the
``my_test`` executable, and a ``test`` function that runs ``my_test --option=value``.

``add_parallel_canary_test``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: cmake

   add_parallel_canary_test(
     NAME <name>
     COMMAND <command>
     NPROC <np1 [np2...]>
     [LINK link1 [link2...]]
     [KEYWORDS kwd1 [kwd2...]]
     [DEPENDS_ON dep1 [dep2...]]
   )

Writes a job that is parameterized on the number of processes, ``cpus``, and runs the
command under MPI.  The arguments are those of ``add_canary_test``, plus ``NPROC``, the
process counts to run with.  The module needs MPI, so call ``find_package(MPI)`` first.

.. code-block:: cmake

   add_executable(my_parallel_test my_parallel_test.cxx)
   add_parallel_canary_test(
     NAME my_parallel_test
     COMMAND my_parallel_test --option=value
     NPROC 1 4
     KEYWORDS fast unit_test
   )

This writes ``my_parallel_test.pyt``, which has the parameter ``cpus`` with the values 1
and 4.  Each job runs ``${MPIEXEC_EXECUTABLE} ${MPIEXEC_NUMPROC_FLAG} <cpus>
my_parallel_test --option=value``, with the variables' values from CMake expanded into
the file.

If ``MPIEXEC_EXECUTABLE_OVERRIDE`` or ``MPIEXEC_NUMPROC_FLAG_OVERRIDE`` is defined, it
replaces the corresponding standard variable.  Use this when tests must run through
``srun`` or ``jsrun``, for example.  ``MPIEXEC_PREFLAGS_OVERRIDE`` likewise replaces
``MPIEXEC_PREFLAGS``, and may use ``%(cpus)d`` for the process count.

Running the tests from make
---------------------------

``add_canary_test_target``
~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: cmake

   add_canary_test_target()

Adds a ``canary`` target, left out of ``all``, that runs ``canary run -w .`` in the
project's build directory.  The ``-w`` removes the build directory's previous workspace
first.

.. code-block:: console

   cd BUILD_DIR
   cmake [OPTIONS] $SOURCE_DIR
   make
   make canary

Recording build information
---------------------------

.. _cdash-write-config:

``write_canary_config``
~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: cmake

   write_canary_config()

Writes ``canary.yaml`` to the project's build directory.  The file records the project
name and version, the build type, the date, the source and build directories, the
compiler, and the options set with ``add_canary_test_options``, in the ``cmake``
section.  It is a Canary configuration file; give it to Canary with ``-f``:

.. code-block:: console

   canary -f build/canary.yaml run .

Reports read the project name and compiler from this section.  See
:doc:`/reference/configuration` for the other settings Canary reads.

Call ``write_canary_config`` after the options are set.

``add_canary_test_options``
~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: cmake

   add_canary_test_options(ON_OPTION <opt1 [opt2...]>)

Turns on build options, which ``write_canary_config`` writes under ``options``.

.. code-block:: cmake

   add_canary_test_options(ON_OPTION feature1 feature2)
   write_canary_config()

writes this to ``canary.yaml``:

.. code-block:: yaml

   cmake:
     options:
       feature1: true
       feature2: true

(The file also holds the project and compiler entries.)
