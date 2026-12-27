.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reports:

Reports
=======

Canary keeps every result in the workspace, so a report can be written at any time after a run.  Each format has its own command, and each reads the latest results unless told otherwise.  CDash and GitLab reporting are covered under :doc:`/integrations/index`.

The formats differ in what they say about a job besides its result:

.. list-table::
   :header-rows: 1
   :widths: 30 35 35

   * - Report
     - Measurements
     - Notes
   * - HTML
     - Yes
     - Yes
   * - Markdown
     - Yes, as a JSON block
     - Yes
   * - CDash
     - Yes
     - Yes, as the test's ``Notes`` measurement
   * - JSON
     - Yes
     - Yes
   * - JUnit
     - No
     - No

No report has the measurements of a session.  Read them with ``canary query -s SESSION measurements``, and
the notes on a job with ``canary annotate JOB``.

.. toctree::
   :maxdepth: 1

   /reports/json
   /reports/junit
   /reports/html
   /reports/markdown
