.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

:html_theme.sidebar_secondary.remove: true

Canary
======

Canary finds your tests, works out how they depend on each other and what resources
they need, runs them as fast as your hardware allows, and tells you what happened.
The same tool runs a handful of tests on a laptop and thousands of jobs across an HPC
allocation.

A test is an ordinary script.  This one runs three times, on one, two, and four CPUs:

.. code-block:: python

   import canary_pyt

   canary_pyt.directives.keywords("fast")
   canary_pyt.directives.parameterize("cpus", [1, 2, 4])


   def test():
       ...  # run your code and check the answer; raise or exit nonzero to fail


   if __name__ == "__main__":
       test()

.. code-block:: console

   $ python3 -m pip install canary-wm
   $ canary run ./tests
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

Why Canary
----------

.. grid:: 1 2 3 3
   :gutter: 2

   .. grid-item-card:: Tests are Python

      A ``.pyt`` test is a Python script with a few directives at the top.  Setup,
      checking, and analysis use whatever Python you already know.  Existing
      ``.vvt`` and CTest suites run unchanged.

   .. grid-item-card:: Built for HPC

      CPUs, GPUs, and nodes are real resources, and Canary packs jobs onto them.  Run
      directly, submit batches through Slurm, PBS, or Flux, or spread work over a
      pool of machines.

   .. grid-item-card:: Sweeps and pipelines

      One file can expand into a full parameter study, with analysis jobs that wait
      for the runs they need.  A job doesn't have to be a test: simulations and
      post-processing steps run the same way.

   .. grid-item-card:: Results that last

      Every run is kept in a workspace with a results database.  Ask what failed last
      time, which jobs got slower, or what a solver reported, and rerun only what
      didn't pass.

   .. grid-item-card:: Fits your toolchain

      Run CTest suites from CMake builds, post results to CDash and GitLab merge
      requests, and write JUnit, HTML, Markdown, or JSON reports for CI.

   .. grid-item-card:: Ready for agents

      Every command has structured output, a workspace can serve requests to other
      programs, and ``canary agent bootstrap`` sets up coding agents to use Canary
      the way you would.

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
