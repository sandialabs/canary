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

The hooks a project implements to change a report, and an example, are in
:ref:`cdash-hooks`.  Their specifications are in ``canary_cdash.CDashHooks``.

Report generation
-----------------

``create`` runs these steps:

#. Load the jobs from the workspace; fail if there are none.
#. For CTest tests, read the site, build name, build stamp, and subproject labels the options
   leave out from the build directory (``canary_cdash.ctest_settings``).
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
