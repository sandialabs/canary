.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-cdash:

Creating and posting reports
============================

``canary cdash create`` writes CDash XML for every job in the workspace, and
``canary cdash post`` uploads it.  Create the report after the session has finished.

:Commands: :ref:`canary cdash create <canary-cdash>`, :ref:`canary cdash post <canary-cdash>`
:Environment: ``CDASH_URL``, ``CDASH_PROJECT``, ``http_proxy``, ``https_proxy``, ``no_proxy``
:See also: :doc:`/integrations/cdash/report-contents`, :doc:`/integrations/gitlab/index`

Creating a report
-----------------

Run ``canary cdash create`` in the workspace, or any directory below it:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic", "cwd": "examples"}]
   :script: [{"args": "canary cdash create --build demo --site mysite --track Nightly", "cwd": "examples"}, {"args": "ls TestResults/CDASH", "cwd": "examples"}]

``create`` reads the latest result of every job in the workspace and writes ``Test-0.xml``
to the ``CDASH`` directory of the workspace's latest view (``-d DIR`` writes elsewhere).
Because Canary writes the report from saved results, you can create it again, with a
different build name or track, without rerunning anything.

``--build`` is the name of the build on the CDash dashboard and ``--site`` the name of the
machine.  The site defaults to the host name.  The build, the site, and the build stamp
together identify the build within a CDash project.

Tracks and build stamps
~~~~~~~~~~~~~~~~~~~~~~~

``--track`` is the CDash group the build appears in.  It defaults to ``Experimental``.  The
build stamp is the start time of the session and the track, formatted
``%Y%m%d-%H%M-<track>``, for example ``20261212-1443-Nightly``.  To choose the stamp
yourself, for example so that several reports land in one CDash build, give
``--build-stamp`` in the same format.  ``--track`` and ``--build-stamp`` are mutually
exclusive.

To reuse the site, build name, and stamp from an existing CDash XML file such as
``Build.xml`` or ``Configure.xml`` written by CTest, pass it with ``-f FILE``.  ``-f`` cannot
be combined with ``--build``, ``--track``, or ``--build-stamp``.

Reporting a CTest suite
~~~~~~~~~~~~~~~~~~~~~~~

The build directory of a CMake project that calls ``include(CTest)`` already says how to
report to CDash, so a CTest suite needs no options:

.. code-block:: console

   canary run path/to/build
   canary cdash create
   canary cdash post

Canary finds the build directory from the tests in the workspace and reads:

* ``DartConfiguration.tcl``, which CMake writes when it configures the project: the site, the
  build name, the labels that are subprojects (``CTEST_LABELS_FOR_SUBPROJECTS``), and the
  server and project of ``CTEST_SUBMIT_URL`` (or of ``CTEST_DROP_SITE`` and
  ``CTEST_DROP_LOCATION``).
* ``Testing/TAG``, which CTest writes when a dashboard run starts (``ctest -D
  ExperimentalStart``, or ``ctest_start`` in a script): the build stamp.  With it, the tests
  Canary ran join the CDash build that holds CTest's configure and build results.  The site
  and build name are then the ones in the files CTest wrote for that run, which a dashboard
  script can set for itself.

A ``Testing/TAG`` is used only if the dashboard run began in the 24 hours before the first
test started.  Without one, the build stamp is made as described above.

Options come first, then ``CDASH_URL`` and ``CDASH_PROJECT`` (for ``post``), then the build
directory.  ``--track`` and ``--build-stamp`` replace the stamp of ``Testing/TAG``.  If the
workspace holds tests from several build directories that disagree, Canary does not choose
between them: ``create`` warns and uses its own defaults, and ``post`` asks for ``--url`` and
``--project``.  A ``CTEST_SUBMIT_URL`` that contains a user name or password is not used.

Splitting a report
~~~~~~~~~~~~~~~~~~

Canary writes at most 500 jobs to each XML file, ``Test-0.xml``, ``Test-1.xml``, and so on.
``-n N`` changes the size; ``-n -1`` writes a single
file.  Running ``create`` again into the same directory adds new files; it does not
overwrite the old ones.

Posting a report
----------------

Post the files, giving the project and the base URL of the CDash server, without the
project name.  ``CDASH_PROJECT`` and ``CDASH_URL`` can give them instead, and
`Reporting a CTest suite`_ needs neither:

.. code-block:: console

   canary cdash post --project PROJECT --url https://cdash.example.org FILE [FILE ...]

Without file names, ``post`` uploads the ``*.xml`` files in the workspace's
``CDASH`` directory.  The site, build name, and build stamp are read from the first file, so
files from one ``create`` belong to one build.  On success, ``post`` prints the URL of the
build's summary page on standard output, so you can capture it:

.. code-block:: console

   url=$(canary cdash post --project PROJECT --url https://cdash.example.org)

``--done`` also posts a ``Done.xml`` after the files, which marks the build as finished.

Each file is uploaded with ``curl``, which must be on your ``PATH``.  Canary removes the
proxy variables (``http_proxy``, ``https_proxy``, ``ftp_proxy``, ``all_proxy``, ``no_proxy``,
and their upper-case forms) from the environment of the upload, so that a submission
to a CDash server on your own network is not routed through a proxy.  A file that fails to
upload is logged as an error and Canary continues with the next one, then warns how many files
failed.

Marking subprojects
-------------------

A CDash project can be divided into subprojects.  ``-L LABEL`` declares that the label
``LABEL`` is a subproject, and ``--subproject-labels A,B,C`` declares several.  Both can
be repeated.  Canary writes a subproject for each label to the report, and CDash groups
the tests that carry the label under it.  A job's labels are its keywords.

.. code-block:: console

   canary cdash create --build demo -L unit -L integration

See also
--------

:doc:`/integrations/cdash/report-contents`, :doc:`/integrations/cdash/dashboard`
