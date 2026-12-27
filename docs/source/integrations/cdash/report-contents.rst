.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _cdash-report-contents:

What a CDash report contains
============================

Each job becomes one test in the report.  This page lists what Canary writes for it, so
you can find a result on the dashboard or change how it is named and labeled.

:Commands: :ref:`canary cdash create <canary-cdash>`
:See also: :doc:`/integrations/cdash/reporting`, :doc:`/concepts/status`, :doc:`/results/measurements`

Status
------

CDash knows only that a test passed, failed, or did not run.  Canary maps its job
statuses like this:

.. list-table::
   :widths: 40 30 30
   :header-rows: 1

   * - Job status
     - CDash status
     - Exit Code
   * - ``success``
     - ``passed``
     - ``Passed``
   * - ``timeout``
     - ``failed``
     - ``Timeout``
   * - any other failure (``failed``, ``diffed``, ...)
     - ``failed``
     - the status name, for example ``Failed``
   * - ``cancelled``
     - ``failed``
     - ``Cancelled``
   * - ``skipped``
     - ``notrun``
     - ``Skipped``
   * - not finished
     - ``notrun``
     - ``Not Run``

A job that failed or was cancelled also gets a ``Fail Reason`` measurement holding the reason Canary recorded.

Name
----

A test is named after its job: the job name, or ``name[param=value,...]`` for a
parameterized job.  The test's ``FullName`` also includes the job's directory.  With
``canary cdash create --name-format long``, the directory is part of ``Name`` as
well; the default, ``short``, omits it.

Measurements and output
-----------------------

Every test carries these named measurements: ``Exit Code``, ``Exit Value``,
``Command Line``, ``Execution Time`` (seconds), ``Completion Status``, and
``Processors``, plus ``GPUs`` when the job used any.  Every measurement saved with the
job (see :doc:`/results/measurements`) is added as well, with its name capitalized
(``cpu_percent`` becomes ``Cpu Percent``).  Dictionaries and lists are written as
comma-separated text.  A job with :doc:`notes </results/notes>` gets a ``Notes`` measurement:
each note, oldest first, under its date, author and the session of its run.

The job's output is attached to the test, compressed.  To keep reports small, a job that
passed keeps the first 1 KB and the last part of its output up to 2 KB in all, and a job
that did not pass keeps up to 300 KB.  Canary marks the cut with the line "Output
truncated".  The full output stays in the workspace; see :doc:`/results/logs`.

Labels
------

Every keyword of a job becomes a CDash label on its test, so you can filter the
dashboard by ``fast`` or ``long``.  For jobs run from CTest, the keywords include the
test's ``LABELS`` and ``ctest``.  Labels named with ``-L`` or ``--subproject-labels``
also define subprojects; see :doc:`/integrations/cdash/reporting`.

Site information
----------------

The ``Site`` element of each file records the build name, site name, build stamp, and
generator (``canary version X.Y.Z``), together with the host name and the operating
system's name, release, version, and platform.  When the project was configured with
CMake and Canary has the compiler's vendor and version in its configuration (see
:doc:`/integrations/cmake/cmake-module`), the compiler's name and version are recorded
too.

.. _cdash-hooks:

Customizing a report
--------------------

Projects change test names, labels, subprojects, measurements, and attached files with
hooks, which ``canary cdash create`` calls while it writes each test.  ``case`` is the
:class:`canary.Job`.

.. list-table::
   :widths: 35 20 45
   :header-rows: 1

   * - Hook
     - Kind
     - Meaning
   * - ``canary_cdash_name(case) -> str | None``
     - first result
     - The test's name.  The default is the job's family, followed by ``[param=value,...]``
       for a parameterized job.
   * - ``canary_cdash_labels(case) -> list[str] | None``
     - first result
     - The test's labels.  The default, which runs last, returns the job's keywords, so an
       implementation that returns a list **replaces** the keywords.
   * - ``canary_cdash_subproject_label(case) -> str | None``
     - first result
     - A subproject for the test.  The label is added to the test's labels and to the
       report's subprojects.
   * - ``canary_cdash_labels_for_subproject() -> list[str] | None``
     - all results
     - Labels to declare as subprojects, in addition to ``-L`` and
       ``--subproject-labels``.  Each implementation returns a flat list of labels.
   * - ``canary_cdash_artifacts(case) -> list[str] | None``
     - all results
     - Files to attach to the test.  Paths that exist, absolute or relative to the job's
       directory, are collected into one ``artifacts`` tar archive attached to the test;
       others are dropped.
   * - ``canary_cdash_named_measurements(case) -> dict[str, Any] | None``
     - all results
     - Extra named measurements, merged into one mapping; names are title-cased.

Every measurement a job recorded is already posted.  This plugin labels each test with
its family, puts the analysis jobs (:doc:`/start/tutorial/analysis`) under an
``Analysis`` subproject, and posts each job's verdict under a name of its own:

.. literalinclude:: /examples/plugins/cdash_report.py
   :language: python
   :lines: 5-

Load the plugin before the subcommand, because the hooks run during ``create``.  The
same hooks work in a ``canaryconf.py``, where they apply to the jobs in its directory.

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run examples/analysis"}]
   :script: [{"args": "canary -p examples/plugins/cdash_report.py cdash create --build docs --site host -d cdash"}, {"args": "grep -hoE '<Subproject name=[^ >]*|<Label>[^<]*</Label>' cdash/Test-0.xml | sort | uniq -c"}, {"args": "grep -hA1 'name=.Verdict.' cdash/Test-0.xml | grep -oE '<Value>[^<]*</Value>'"}]
