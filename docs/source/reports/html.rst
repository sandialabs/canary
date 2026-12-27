.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reporting-html:

Multi-page HTML report
======================

``canary html`` writes a multi-page HTML report of the latest result of every job in the workspace.  Open ``HTML/index.html`` in a browser, or publish the directory from CI.

:Commands: :ref:`canary html <canary-html>`, :ref:`canary run <canary-run>`
:See also: :doc:`/reports/markdown`, :doc:`/reports/json`

``canary run --html`` writes the report to ``./HTML`` when the session finishes.  ``canary html -o DIR`` writes it to another directory.  An existing report is updated in place, so jobs from earlier runs keep their pages.  ``canary html --serve`` writes nothing: it serves the report already in the output directory from a local HTTP server, prints the URL, and runs until you interrupt it.  Forward the port to view the report on a remote machine.

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "cwd": "examples", "ellipsis": 0}, {"args": "canary html", "cwd": "examples"}, {"args": "cat HTML/index.html", "cwd": "examples"}]

Report structure
----------------

The report directory holds a summary page, one page per result group that has jobs in it, and a detail page for each job.  A job falls into the group its outcome maps to:

.. list-table::
   :widths: 30 70
   :header-rows: 1

   * - File
     - Contents
   * - ``index.html``
     - Summary page with a card for each result group and a link to ``Total.html``
   * - ``Total.html``
     - Sortable table of all tests (Status, Test, ID, Duration)
   * - ``Pass.html``
     - Jobs that passed: ``success``, ``xfail``, ``xdiff``
   * - ``Fail.html``
     - Jobs that ``failed``
   * - ``Diff.html``
     - Jobs that ``diffed``
   * - ``Timeout.html``
     - Jobs that hit their ``timeout``
   * - ``NotRun.html``
     - Jobs that did not run: ``skipped``, ``blocked``, or no result
   * - ``Cancelled.html``
     - Jobs that were ``cancelled``
   * - ``Invalid.html``
     - Jobs with an invalid result
   * - ``jobs/<job_id>.html``
     - Per-test detail page: metadata panel, measurements panel, notes, and raw test output
   * - ``files/<job_id>/index.html``
     - File browser for the test's workspace artifacts
   * - ``files/<job_id>/text/<name>.html``
     - Rendered plain-text view of individual artifacts (stdout, testcase.lock, etc.)

