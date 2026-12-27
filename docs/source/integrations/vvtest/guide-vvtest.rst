.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary-vvtest:

Running vvtest tests
====================

Canary discovers, interprets, and runs tests written in the vvtest format, so an existing
vvtest suite can use Canary's filtering, reporting, and scheduled or HPC execution without
being rewritten.  Point ``canary run`` at a directory that contains ``.vvt`` files.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary rebaseline <canary-rebaseline>`
:Directives: :doc:`/integrations/vvtest/vvtest-directives`
:Environment: ``VVTEST_CONFIGDIR``
:See also: :doc:`/integrations/vvtest/vvtest-compatibility`, :doc:`/running/run`

Running a suite
---------------

Canary ships a small vvtest suite with its examples.  ``include.vvt`` pulls its directives
from a shared file, ``refine.vvt`` has an analyze job that compares the results of its parameters, and
``test_exec_dir.vvt`` is parameterized over ``np`` and ``x``:

.. literalinclude:: /examples/vvtest/test_exec_dir.vvt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./vvtest", "cwd": "examples"}]

Everything else in ``canary run`` works on ``.vvt`` jobs as it does on ``.pyt`` jobs: ``-k``
selects by keyword, ``-o`` turns on options, and ``-r`` and ``--workers`` control resources.
A directory that holds both kinds of file runs both.

.. _coming-from-vvtest:

Equivalents of vvtest options
-----------------------------

``-k``, ``-p``, ``-o``, ``-R``, ``-a`` and ``-w`` mean what they do in vvtest.  In Canary they go before the
path, as in ``canary run -k fast tests``.  For the others:

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - ``vvtest``
     - ``canary``
   * - ``-k fail/diff``
     - ``canary run FAILED or DIFFED``.  Between keywords, or in ``-p``, write ``or``: ``-k 'fast or medium'``.
   * - ``-K long``, ``-P np``
     - ``-k 'not long'``, ``-p '!np'``
   * - ``-n 8``, ``--devices 2``
     - ``canary -r cpus=8 -r gpus=2 run tests``
   * - ``-T 10m``
     - ``--timeout all=10m``
   * - ``--timeout-multiplier 2``, ``--total-timeout 1h``
     - ``--timeout multiplier=2``, ``--timeout session=1h``
   * - ``--search REGEX``
     - ``--regex REGEX``
   * - ``--config DIR``
     - ``--vvtest-config DIR``
   * - ``--test-args ARGS``
     - ``canary run tests -- ARGS``
   * - ``-i``
     - ``canary status``
   * - ``--files``, ``--keys``
     - ``canary find --files tests``, ``canary find --keywords tests``
   * - ``-b``
     - ``canary rebaseline JOB...``, naming the jobs that diffed
   * - ``-B``
     - ``canary rebaseline``
   * - ``--batch``
     - ``canary hpc run --backend slurm tests``
   * - ``--batch-limit 5``, ``--batch-length 1h``
     - ``--workers 5``, ``--batch-spec duration=1h``, both of ``canary hpc run``
   * - ``--junit``, ``--json``, ``--html``, ``--cdash``
     - ``canary junit``, ``canary json``, ``canary html``, ``canary cdash create`` and ``post``, after the run

Results are in ``TestResults``, which is a view of the latest run of each job; Canary keeps the earlier
runs too.

How a ``.vvt`` job runs
-----------------------

Canary runs the ``.vvt`` file itself with Python, in a job directory it creates under the
session.  The directory is named for the test and its parameters, with the parameters sorted
by name and written as you spelled them in the file::

   test_exec_dir.np=3.x=1.234e6

Standard output and standard error go to ``execute.log`` in that directory; read it with
:ref:`canary log <canary-log>`.  (``.pyt`` jobs write ``canary-out.txt``.)

The parameters ``np``, ``ndevice``, and ``nnode`` set the number of CPUs, GPUs, and nodes
the job requests, as ``cpus``, ``gpus``, and ``nodes`` do for a ``.pyt`` job.  Canary
always reads these three as integers.

A job that exits with ``vvtest_util.diff_exit_status`` is diffed, and one that exits with
``vvtest_util.skip_exit_status`` is skipped.  The values are Canary's, 64 and 80; vvtest's
skip code is 63, so exit with the variable rather than the number.

In CDash reports the name of a parameterized ``.vvt`` job is ``family[param1=val1,param2=val2]``.

Options
-------

``canary run`` adds three options for vvtest suites.

``-a``, ``--analyze``
   Run only the analysis sections of each test.  Canary appends
   ``--execute-analysis-sections`` to every test's command line, which sets
   ``vvtest_util.opt_analyze`` and ``vvtest_util.is_analysis_only``.  A test must check
   one of them to honor the option; a test that does not runs in full.

``-R``
   Rerun every job, including those that already completed.  This is ``--only all``.

``--vvtest-config DIR``
   Add a vvtest configuration directory.  See :ref:`vvtest-config-dirs`.

.. _vvtest-util:

vvtest_util
-----------

Before a ``.vvt`` job starts, Canary writes ``vvtest_util.py`` into its directory, one
``NAME = value`` line per attribute, as vvtest does.  A test imports it:

.. code-block:: python

   import vvtest_util as vvt

   print(vvt.NAME, vvt.PARAM_DICT, vvt.DEPDIRS)

Each parameter is also an attribute, so ``vvt.np`` is the value of ``np``.

.. list-table::
   :widths: 30 70
   :header-rows: 1

   * - Attribute
     - Value
   * - ``NAME``, ``TESTID``
     - The test family name, and the full name including parameters.
   * - ``JOBID``, ``CASEID``
     - The job id.
   * - ``PARAM_DICT``
     - The job's parameters as a dictionary.  Empty in an analyze job.
   * - ``PARAM_<names>``
     - In an analyze job, the table of values of each ``parameterize`` directive, for
       example ``PARAM_n_m = [[1, 'a'], [2, 'b']]``.  A directive with one name gives a
       flat list.
   * - ``KEYWORDS``, ``TIMEOUT``
     - The job's keywords and timeout in seconds.
   * - ``OPTIONS``
     - The ``-o`` options the job's directives used, not every option on the command line.
       ``OPTIONS_OFF`` is always empty.
   * - ``PLATFORM``
     - Python's ``sys.platform``, such as ``linux``.
   * - ``COMPILER``
     - ``vendor@version`` when Canary knows the compiler, else ``UNKNOWN@UNKNOWN``.
   * - ``SRCDIR``, ``file_dir``, ``file_root``, ``file_path``
     - The directory of the test file, and the root and relative path it was found under.
   * - ``exec_dir``, ``exec_root``, ``exec_path``
     - The job directory, the root it lies under, and its path relative to that root.
   * - ``TESTROOT``
     - The same as ``exec_root``.
   * - ``DEPDIRS``
     - The sorted execution directories of the job's dependencies.
   * - ``DEPDIRMAP``
     - Each ``depends on`` pattern, as written, mapped to the sorted execution directories
       it matched.
   * - ``RESOURCE_np``, ``RESOURCE_IDS_np``, ``RESOURCE_ndevice``, ``RESOURCE_IDS_ndevice``
     - The number and ids of the CPUs and GPUs the job was given.
   * - ``RESOURCE_TOTAL_np``, ``RESOURCE_TOTAL_ndevice``
     - The CPUs and GPUs in the resource pool the job runs in, 0 for a type the pool lacks.
       In a batch on a scheduler, this is the batch's pool.
   * - ``opt_analyze``, ``is_analysis_only``
     - True when ``--execute-analysis-sections`` is on the command line (``-a``).
   * - ``is_analyze``
     - True in the analyze job of a parameterized test.
   * - ``is_baseline``
     - True when the job is run to rebaseline.
   * - ``diff_exit_status``, ``skip_exit_status``
     - 64 and 80, the codes Canary reads as diffed and skipped.
   * - ``CONFIGDIR``
     - The list of configuration directories, below.
   * - ``VVTESTSRC``, ``PROJECT``
     - Empty strings, kept for scripts that read them.

``DEPDIRMAP`` follows vvtest with two differences.  A dependency that two patterns match is
listed under the last of them, and the children of an analyze job, which no pattern names,
are not listed.  Also, unlike vvtest, the patterns of one ``depends on`` are a single
dependency, so ``expect`` counts the matches of all of them (see
:ref:`vvtest-directive-depends-on`).

.. _vvtest-config-dirs:

script_util and configuration directories
-----------------------------------------

Canary supplies vvtest's ``script_util`` Python package, so ``import script_util`` works in
a ``.vvt`` test.  It includes ``save_test_data``, ``read_test_data``, ``find_depdir``,
``simple_aprepro``, ``platform_expr``, ``parameter_expr``, ``option_expr``, ``runcmd``,
``unixdiff``, and the rest of the vvtest module.  vvtest's shell ``script_util.sh`` is not
provided, because Canary runs ``.vvt`` files with Python.

``script_util`` lives in a configuration directory, as in vvtest.  The configuration
directories are those you give with ``canary run --vvtest-config DIR``, which you can
repeat and which accepts a colon-separated list, or else those in ``$VVTEST_CONFIGDIR``.
Canary's own directory, which holds ``script_util``, comes last.  The directories are
``vvtest_util.CONFIGDIR`` and are added to the ``PYTHONPATH`` and ``PATH`` of each ``.vvt``
job, after the job's directory and the directory of its test file.  A project can put its
own modules, or its own ``script_util``, in front of Canary's:

.. code-block:: console

   $ canary run --vvtest-config ./vvtest-config ./tests

Rebaselining
------------

``#VVT: baseline`` declares how to update a test's reference files, and
:ref:`canary rebaseline <canary-rebaseline>` carries it out.  See
:doc:`/writing/rebaseline` for the command and
:ref:`vvtest-directive-baseline` for the directive.  When Canary reruns a script to rebaseline
it, ``vvtest_util.is_baseline`` is true.
