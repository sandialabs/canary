.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial:

Tutorial
========

This tutorial walks through Canary from a first test to running under a batch
scheduler and writing a plugin. Each chapter builds on the previous one and
uses the runnable examples that ship with Canary. For reference material, see
the :doc:`/user/index`.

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

   first-test
   programs-and-files
   parameterize
   dependencies
   results
   resources
   hpc
   extending

Where to go next
----------------

* :doc:`/user/usage.cmake` covers running CMake/CTest suites and reporting to CDash.
* :doc:`/user/usage.vvtest` covers running existing ``.vvt`` suites.
* :doc:`/user/usage.tui` covers the interactive results explorer.
* :doc:`/user/usage.server` covers driving a workspace from other programs and
  agents through its request server.
