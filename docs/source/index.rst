.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

:html_theme.sidebar_secondary.remove: true

Canary
======

A workspace for long-running computational studies
--------------------------------------------------

Agents come and go.  The questions, jobs, measurements and conclusions stay.

.. image:: /static/workspace.gif
   :alt: A question splits into epics, jobs and measurements, which come back together as an answer
   :align: center

An :doc:`epic </concepts/epics>` is a question and the jobs that bear on it, or smaller epics under it.  A
person or an AI agent opens one, runs its jobs on a laptop or a cluster, and writes down what they
showed.  The next one to open the workspace starts from there.  The study above is invented; the
commands are real.

.. button-ref:: /start/getting-started
   :color: primary

   Get started

.. button-ref:: /start/tutorial/index
   :color: secondary
   :outline:

   Follow the tutorial

Three scripts, nine jobs
------------------------

The ``refinement`` example makes a mesh, solves on it at four resolutions, and checks the order of
convergence:

.. code-block:: console

   $ python3 -m pip install canary-wm
   $ canary fetch examples && cd examples

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -g ./refinement", "cwd": "examples"}]

Run it, then ask for the observed order:

.. code-block:: console

   $ canary run ./refinement

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./refinement", "cwd": "examples"}]
   :script: [{"args": "canary query convergence measurements.fem1d.order_l2", "cwd": "examples"}]

Linear elements should converge at second order, and they do.  :doc:`/start/tutorial/refinement` builds
this example step by step.

The same files on a cluster
---------------------------

.. code-block:: console

   $ canary hpc run --backend slurm --batch-spec atomic ./refinement

Thousands of short jobs should not wait in the queue thousands of times.  Canary packs them into batches,
submits the batches to Slurm, Flux or PBS, and runs the jobs of a batch side by side on the CPUs and GPUs
it was given.  With ``atomic``, jobs that depend on each other share a batch and wait once.  See
:doc:`/running/hpc/index`.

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

   .. grid-item-card:: Studies with an agent
      :link: /automation/agents
      :link-type: doc

      The agent opens an epic, runs its jobs and notes what they showed, and
      reads results as JSON. ``canary install-skills`` teaches it how.

   .. grid-item-card:: Developing a simulation code
      :link: /start/tutorial/refinement
      :link-type: doc

      Mesh, solve and post-process at several resolutions, each step a job
      that waits for the ones it needs, locally or through Slurm, PBS or Flux.

   .. grid-item-card:: Regression testing
      :link: /integrations/cmake/ctest
      :link-type: doc

      Run a CTest or vvtest suite as it is, on a laptop or in CI. Rerun what
      failed, group failures by cause, and post to CDash or GitLab.

Already use Canary?  See :doc:`/release/whats-new-2027`.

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
