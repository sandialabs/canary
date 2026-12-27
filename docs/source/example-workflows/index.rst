.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _examples:

Examples
========

Canary installs a set of runnable examples with the package.  Copy them into the
current directory with

.. code-block:: console

   canary fetch examples

which creates ``./examples``.  Start with the one nearest to your work:

.. list-table::
   :header-rows: 1
   :widths: 40 30 30

   * - You want to
     - Example
     - Read
   * - Run a regression suite, from CTest, vvtest or your own test files
     - ``ctest/``, ``vvtest/``, ``basic/``
     - :doc:`/integrations/cmake/ctest`, :doc:`/integrations/vvtest/guide-vvtest`,
       :doc:`/start/tutorial/first-test`
   * - Develop a simulation code: mesh, solve and post-process at several resolutions, on a cluster
     - ``refinement/``
     - :doc:`/start/tutorial/refinement`
   * - Study results: say what was run, judge it, and draw a conclusion across jobs
     - ``analysis/``
     - :doc:`/start/tutorial/analysis`

All the examples
----------------

The tutorial and many pages of the user guide run
their commands from ``./examples``, so you can repeat anything the manual shows.  Run the
whole set with ``canary run ./examples``; some of the examples are meant to fail or
diff, to show those statuses.

Each directory's tests carry a topic keyword, so one topic runs on its own, for example
``canary run -k dependencies ./examples``.

.. list-table::
   :header-rows: 1
   :widths: 22 18 60

   * - Directory
     - Keyword
     - Shows
   * - ``basic/``
     - ``basic``
     - The smallest tests, and a test that runs a helper program.
       See :doc:`/start/tutorial/first-test`.
   * - ``pyt_file/``
     - ``directives``
     - Single directives, one file each: attributes, owners, test names, setup and
       teardown, ``skipif``.  See :doc:`/writing/pyt-file`.
   * - ``parameterize/``
     - ``parameterize``
     - Parameter sweeps and generated parameter spaces.  See :doc:`/writing/parameterize`.
   * - ``dependencies/``
     - ``dependencies``
     - Jobs that depend on other jobs.  See :doc:`/writing/dependencies`.
   * - ``aggregate/``
     - ``aggregate``
     - A sweep followed by an aggregate job over all of its results.
       See :doc:`/writing/aggregate`.
   * - ``copy_and_link/``
     - ``files``
     - Copying and linking input files into the job directory, and saving artifacts.
       See :doc:`/writing/copy-and-link`.
   * - ``enable/``
     - ``conditional``
     - A test enabled only by a command line option.  See :doc:`/writing/enable`.
   * - ``status/``
     - ``status``
     - Every status a job can end in.  See :doc:`/concepts/status`.
   * - ``expected_status/``
     - ``expected_status``
     - Tests expected to fail or diff.  See :doc:`/writing/expected-status`.
   * - ``rebaseline/``
     - ``baseline``
     - Updating baseline files from a run.  See :doc:`/writing/rebaseline`.
   * - ``resources/``
     - ``resources``
     - Requesting CPUs, GPUs and nodes, running an MPI program, and running a job
       alone.  The GPU, node and MPI tests are off unless turned on with ``-o gpus``,
       ``-o nodes`` or ``-o mpi``.  See :doc:`/concepts/resources` and
       :doc:`/running/gpus`.
   * - ``environment/``
     - ``environment``
     - Sourcing a setup script for a job.  See :doc:`/writing/environment`.
   * - ``measurements/``
     - ``measurements``
     - Recording measurements from a job and querying them.
       See :doc:`/results/measurements`.
   * - ``canaryconf/``
     - ``canaryconf``
     - A study whose measurements come from a ``canaryconf.py`` hook.
       See :doc:`/automation/extending/customization`.
   * - ``analysis/``
     - ``analysis``
     - An analysis study: notes, measurements and a conclusion from hooks in a
       ``canaryconf.py``.  See :doc:`/start/tutorial/analysis`.
   * - ``refinement/``
     - ``refinement``
     - A pipeline: meshes, solves and a convergence check, for a small finite element code.
       See :doc:`/start/tutorial/refinement`.
   * - ``ctest/``
     - ``ctest``
     - A CTest suite run by Canary.  See :doc:`/integrations/cmake/index`.
   * - ``vvtest/``
     - ``vvtest``
     - ``.vvt`` tests.  See :doc:`/integrations/vvtest/index`.
   * - ``plugins/``
     -
     - Plugins loaded with ``canary -p``: commands, a report, a session hook, CDash
       labels, and a test generator.  See :doc:`/automation/extending/index`.
