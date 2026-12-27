.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _user-guide:

User guide
==========

The user guide explains how to write, run, and inspect Canary jobs.  Each section
covers one part of the work, and each page links to the commands, directives, and
configuration it uses in the :doc:`/reference/index`.  If you are new to Canary, work
through the :doc:`/start/tutorial/index` first.  If you are moving from a 26.x release, read
:doc:`/release/migration-26.12-to-27.1`.

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - To do this
     - Start with
   * - Write a test or analysis job
     - :doc:`/writing/pyt-file`
   * - Run a parameter sweep
     - :doc:`/writing/parameterize`
   * - Run only some of the tests
     - :doc:`/running/finding-tests`
   * - Rerun what failed
     - :doc:`/running/rerun`
   * - Run on a batch scheduler
     - :doc:`/running/hpc/index`
   * - Find out why a job failed
     - :doc:`/results/debugging`
   * - Record solver metrics and query them later
     - :doc:`/results/measurements`
   * - Run a mesh, solve and post-process pipeline
     - :doc:`/start/tutorial/refinement`
   * - Run an existing CTest or VVTest suite
     - :doc:`/integrations/cmake/index`, :doc:`/integrations/vvtest/index`
   * - Send results to CDash or a GitLab merge request
     - :doc:`/integrations/cdash/index`, :doc:`/integrations/gitlab/index`
   * - Write a JUnit, HTML, or Markdown report
     - :doc:`/reports/index`
   * - Drive Canary from scripts or agents
     - :doc:`/automation/index`
   * - Add your own hooks, commands, or test formats
     - :doc:`/automation/extending/index`

.. toctree::
   :maxdepth: 2

   /concepts/index
   /writing/index
   /running/index
   /results/index
   /integrations/index
   /reports/index
   /automation/index
