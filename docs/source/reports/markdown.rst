.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reporting-markdown:

Multi-page markdown report
==========================

``canary markdown`` writes a multi-page `Markdown <https://en.wikipedia.org/wiki/Markdown>`_ report of the latest result of every job in the workspace.  Use it where HTML is awkward, such as a repository's web interface or a merge request.

:Commands: :ref:`canary markdown <canary-markdown>`, :ref:`canary run <canary-run>`
:See also: :doc:`/reports/html`, :doc:`/reports/json`

``canary run --markdown`` writes the report to ``./MARKDOWN`` when the session finishes.  ``canary markdown -o DIR`` writes it to another directory.  An existing report is updated in place:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "ellipsis": 0, "cwd": "examples"}, {"args": "canary markdown", "cwd": "examples"}, {"args": "cat MARKDOWN/index.md", "cwd": "examples"}]

Report structure
----------------

The report directory holds an index, one file for each result group that has jobs in it, and a detail page for each job.  Groups are the same as in the :doc:`HTML report </reports/html>`:

.. list-table::
   :widths: 30 70
   :header-rows: 1

   * - File
     - Contents
   * - ``index.md``
     - Summary table with site, project name, and per-group counts linked to group files
   * - ``Total.md``
     - All tests sorted by duration (Test, ID, Duration, Status)
   * - ``Pass.md``
     - Jobs that passed: ``success``, ``xfail``, ``xdiff``
   * - ``Fail.md``
     - Jobs that ``failed``
   * - ``Diff.md``
     - Jobs that ``diffed``
   * - ``Timeout.md``
     - Jobs that hit their ``timeout``
   * - ``NotRun.md``
     - Jobs that did not run: ``skipped``, ``blocked``, or no result
   * - ``Cancelled.md``
     - Jobs that were ``cancelled``
   * - ``Invalid.md``
     - Jobs with an invalid result
   * - ``<job_id>.md``
     - Per-test detail: status, exit code, ID, location, duration, reason, notes, measurements, and console output

