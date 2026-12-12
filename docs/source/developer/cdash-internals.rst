.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT


.. _developer-cdash:

CDash reporter internals
========================

The ``canary cdash`` command is provided by the ``canary_cdash`` package.  ``canary
cdash create`` builds the XML in ``canary_cdash.xmlreporter.CDashXMLReporter``, and
calls the hooks below while it writes each test.  A project changes a report by
implementing them in a plugin; see :doc:`/developer/plugin-system` for how plugins are
loaded.  The user-visible behavior is described in
:doc:`/integrations/cdash/report-contents`.

Load the plugin before the subcommand, because the hooks run during ``create``:

.. code-block:: console

   canary -p my_cdash_plugin cdash create --build BUILD

Hooks
-----

The hook specifications are in ``canary_cdash.CDashHooks``.  ``case`` is a
``canary.Job``.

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

For example, a plugin that attaches a log from failing jobs and puts jobs under a
subproject by name:

.. code-block:: python

   import canary


   @canary.hookimpl
   def canary_cdash_artifacts(case):
       if case.status.is_failure():
           return ["debug.log"]


   @canary.hookimpl
   def canary_cdash_subproject_label(case):
       if case.spec.family.startswith("unit_"):
           return "UnitTests"

Report generation
-----------------

``create`` runs these steps:

#. Load the jobs from the workspace; fail if there are none.
#. Collect the subproject labels from ``-L``, ``--subproject-labels``,
   ``canary_cdash_labels_for_subproject``, and ``canary_cdash_subproject_label`` for
   each job.
#. Write ``Test-N.xml`` for each chunk of jobs (the next unused ``N``), and validate
   each file against ``Test.xsd``.
#. Write ``Notes.xml`` if the reporter collected notes.

A test's output is stored as a base64 zlib stream, which is what CDash's
``gzuncompress`` expects.  CDash discards a whole file when one payload does not decode,
so every payload, including placeholder text, is encoded this way.

``post`` uploads with ``curl --upload-file`` to ``<url>/submit.php`` with the project,
build, site, and stamp as query parameters, and reads the build id from the XML reply.
The upload runs with the proxy environment variables removed.  ``--done`` writes
``Done.xml`` to the current directory, validates it against ``Done.xsd``, uploads it, and
deletes it.
