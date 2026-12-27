.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial:

Tutorial
========

This tutorial walks through Canary from a first test to running under a batch
scheduler, analyzing results with hooks, and a mesh refinement pipeline that uses all of it. Each chapter builds on the previous one and
uses the runnable examples that ship with Canary. The :doc:`/user-guide` covers each
topic in more depth, and the :doc:`/reference/index` lists every command and
directive.

Before you start
----------------

Install Canary into a virtual environment:

.. code-block:: console

   python3 -m venv venv
   source venv/bin/activate
   python3 -m pip install canary-wm
   canary --help

Then fetch the examples into the directory you will work in:

.. code-block:: console

   canary fetch examples

This creates ``./examples``. Every chapter runs its commands from there.

Chapters
--------

.. toctree::
   :maxdepth: 1

   /start/tutorial/first-test
   /start/tutorial/programs-and-files
   /start/tutorial/parameterize
   /start/tutorial/dependencies
   /start/tutorial/results
   /start/tutorial/resources
   /start/tutorial/hpc
   /start/tutorial/analysis
   /start/tutorial/refinement

Where to go next
----------------

* :doc:`/integrations/cmake/index` covers running CMake/CTest suites and reporting to CDash.
* :doc:`/integrations/vvtest/guide-vvtest` covers running existing ``.vvt`` suites.
* :doc:`/results/tui` covers the interactive results explorer.
* :doc:`/automation/server/index` covers driving a workspace from other programs and
  agents through its request server.
