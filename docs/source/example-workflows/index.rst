.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _examples:

Examples
========

Canary installs a set of runnable examples with the package.  Copy them into the
current directory with

.. code-block:: console

   canary fetch examples

which creates ``./examples``.  The tutorial and many pages of the user guide run
their commands from there, so you can repeat anything the manual shows.  Run the
whole set with ``canary run ./examples``; some of the examples are meant to fail or
diff, to show those statuses.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Directory or file
     - Shows
   * - ``basic/``
     - The smallest tests, and a test that runs a helper program.
       See :doc:`/start/tutorial/first-test`.
   * - ``parameterize/``, ``centered_space/``, ``random_space/``
     - Parameter sweeps and generated parameter spaces.  See :doc:`/writing/parameterize`.
   * - ``depends_on/``
     - Jobs that depend on other jobs.  See :doc:`/writing/dependencies`.
   * - ``execute_and_analyze/``, ``analyze_only/``
     - A sweep followed by an analysis job over all of its results.
       See :doc:`/writing/aggregate`.
   * - ``copy_and_link/``
     - Copying and linking input files into the job directory.
       See :doc:`/writing/copy-and-link`.
   * - ``enable/``, ``skipif.pyt``
     - Enabling, disabling, and skipping tests.  See :doc:`/writing/enable`.
   * - ``xstatus/``, ``status/``
     - Tests expected to fail or diff, and every status a job can end in.
       See :doc:`/writing/expected-status` and :doc:`/concepts/status`.
   * - ``rebaseline/``
     - Updating baseline files from a run.  See :doc:`/writing/rebaseline`.
   * - ``resources/``, ``exclusive.pyt``
     - Requesting CPUs and GPUs, and running a job alone.
       See :doc:`/concepts/resources`.
   * - ``timeoutx/``
     - Per-test timeouts and timeout multipliers.
   * - ``measurements/``
     - Recording measurements from a job and querying them.
       See :doc:`/results/measurements`.
   * - ``ctest/``
     - A CTest suite run by Canary.  See :doc:`/integrations/cmake/index`.
   * - ``vvt/``
     - ``.vvt`` tests.  See :doc:`/integrations/vvtest/index`.
   * - ``plugin/``
     - A project ``canaryconf.py`` plugin.  See :doc:`/automation/extending/index`.
   * - ``setup_teardown.pyt``, ``testname.pyt``, ``owners.pyt``, ``attributes.pyt``,
       ``artifact.pyt``
     - Single directives, one file each.  See :doc:`/reference/directives/index`.
