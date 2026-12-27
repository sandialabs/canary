.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

:html_theme.sidebar_secondary.remove: true

Canary
======

Define the work. Canary handles the execution
---------------------------------------------

Canary runs tests, simulations, parameter sweeps, and analysis jobs. It tracks
dependencies, schedules work around available CPUs, GPUs, and nodes, and keeps
the results. The same tool runs a few jobs on your laptop or thousands across
an HPC allocation.

.. button-ref:: /start/getting-started
   :color: primary

   Get started

.. button-ref:: /start/tutorial/index
   :color: secondary
   :outline:

   Follow the tutorial

One script. Three runs.
-----------------------

A job is an ordinary script. This test runs three times, on one, two, and four
CPUs. Canary schedules each run when the CPUs it needs are available.

.. code-block:: python

   import canary_pyt

   canary_pyt.directives.parameterize("cpus", [1, 2, 4])


   def test():
       ...  # run your code and check the answer; raise or exit nonzero to fail


   if __name__ == "__main__":
       test()

Install Canary and try the examples:

.. code-block:: console

   $ python3 -m pip install canary-wm
   $ canary fetch examples
   $ canary run ./examples
   $ canary status

.. toctree::
   :maxdepth: 2
   :hidden:

   /start/index
   /user-guide
   /example-workflows/index
   /reference/index
   /developer/index
   /release/index

What people use it for
----------------------

.. grid:: 1 1 3 3
   :gutter: 2

   .. grid-item-card:: Regression testing
      :link: /integrations/cmake/ctest
      :link-type: doc

      Run a CTest or vvtest suite as it is, on a laptop or in CI. Rerun what
      failed, group failures by cause, and post to CDash.

   .. grid-item-card:: Developing a simulation code
      :link: /start/tutorial/refinement
      :link-type: doc

      Mesh, solve and post-process at several resolutions, each step a job
      that waits for the ones it needs, locally or through Slurm, PBS or Flux.

   .. grid-item-card:: Studying results
      :link: /start/tutorial/analysis
      :link-type: doc

      Record what each job ran with and what it measured, judge it, and draw
      a conclusion across jobs, without running them again.

Moving from an earlier release? Read :doc:`/release/migration-26.12-to-27.1`.

Why Canary
----------

.. grid:: 1 2 3 3
   :gutter: 2

   .. grid-item-card:: Start with a script

      A ``.pyt`` file is a Python script with a few directives at the top.
      Setup, execution, and analysis use whatever Python you already know.
      Existing ``.vvt`` and CTest suites run unchanged.

   .. grid-item-card:: Built for HPC

      Tell Canary what each job needs, and it fits the work onto available
      CPUs, GPUs, and nodes. Run directly, submit batches through Slurm, PBS,
      or Flux, or spread work over a pool of machines.

   .. grid-item-card:: Sweeps and pipelines

      Expand one script into a parameter study. Connect simulations, checks,
      and post-processing through dependencies so each job waits for the
      work it needs.

   .. grid-item-card:: Results that last

      Every run is kept in a workspace with a results database. Ask what
      failed last time, which jobs got slower, or what a solver reported,
      and rerun only what didn't pass.

   .. grid-item-card:: Built for testing, too

      Canary began as a test runner. Run CTest suites from CMake builds,
      post results to CDash and GitLab merge requests, and write JUnit,
      HTML, Markdown, or JSON reports for CI.

   .. grid-item-card:: Ready for agents

      Every command has structured output, and a workspace can serve requests
      from other programs. Use ``canary install-skills`` to set up coding
      agents to work with Canary.

Find your way
-------------

.. grid:: 1 2 3 3
   :gutter: 2 3 4 4

   .. grid-item-card::
      :text-align: center

      :octicon:`paper-airplane;2em`

      .. button-ref:: /start/getting-started
         :expand:
         :color: primary
         :click-parent:

         Quick start

   .. grid-item-card::
      :text-align: center

      :octicon:`mortar-board;2em`

      .. button-ref:: /start/tutorial/index
         :expand:
         :color: primary
         :click-parent:

         Tutorial

   .. grid-item-card::
      :text-align: center

      :octicon:`book;2em`

      .. button-ref:: /user-guide
         :expand:
         :color: primary
         :click-parent:

         User guide

   .. grid-item-card::
      :text-align: center

      :octicon:`workflow;2em`

      .. button-ref:: /automation/index
         :expand:
         :color: primary
         :click-parent:

         Automation and agents

   .. grid-item-card::
      :text-align: center

      :octicon:`file-code;2em`

      .. button-ref:: /reference/index
         :expand:
         :color: primary
         :click-parent:

         Reference

   .. grid-item-card::
      :text-align: center

      :octicon:`code;2em`

      .. button-ref:: /developer/index
         :expand:
         :color: primary
         :click-parent:

         Developer guide
