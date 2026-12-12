.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _cdash-dashboard:

Summarizing the dashboard and filing issues
===========================================

Two commands read results back from a CDash server instead of sending them:
``canary cdash summary`` renders the day's dashboard as an HTML page, and
``canary cdash make-gitlab-issues`` keeps a GitLab issue for each test that fails on the
dashboard.  Both query the server for today's builds, so run them after the day's
reports have been posted, from a scheduled CI job for example.

:Commands: :ref:`canary cdash summary <canary-cdash>`, :ref:`canary cdash make-gitlab-issues <canary-cdash>`
:Environment: ``CDASH_URL``, ``CDASH_PROJECT``, ``ACCESS_TOKEN``, ``CI_PROJECT_URL``, ``CI_PROJECT_ID``, ``CI_API_V4_URL``
:See also: :doc:`/integrations/cdash/reporting`, :doc:`/integrations/gitlab/index`

.. _cdash-summary:

HTML summary
------------

.. code-block:: console

   canary cdash summary --project PROJECT --url https://cdash.example.org -o summary.html

The page lists the builds in each build group and their failing tests.  Without ``-o``
the page is written to standard output.  ``-m ADDRESS`` emails it instead; both options
can be repeated or combined.

``--project`` and ``--url`` are optional if ``CDASH_PROJECT`` and ``CDASH_URL`` are set,
as they are in many CI environments.  Narrow the summary with:

``-t GROUP``
   Include only the build group ``GROUP``, such as ``Nightly``.  Repeat for several.
   The default is every group.

``-s REGEX``
   Skip sites whose name matches the Python regular expression.  Repeat for several.

.. _cdash-gitlab-issues:

GitLab issues for failing tests
-------------------------------

.. code-block:: console

   canary cdash make-gitlab-issues \
       --cdash-url https://cdash.example.org --cdash-project PROJECT \
       --gitlab-url https://gitlab.example.org/group/project \
       --gitlab-api-url https://gitlab.example.org/api/v4 \
       --gitlab-project-id 12345 \
       -a "$GITLAB_TOKEN"

The command collects the tests that failed, timed out, or diffed on the dashboard and
groups them by test name and status.  For each group it opens an issue titled
``NAME: STATUS`` (``Failed``, ``Diffed``, or ``Timeout``) labeled ``test::failed``,
``test::diffed``, or ``test::timeout``, ``Stage::To Do``, and ``system: SITE`` for each
site where the test failed.  The issue lists each failing build with a link to it on
CDash.

On later runs the command keeps the issues in step with the dashboard:

- An issue that already exists for the test and status is updated, and its ``Stage::``
  label is reset to ``Stage::To Do``.
- A closed issue whose test fails again is reopened.
- An open issue whose test no longer fails is closed and labeled ``test::fixed``.
  ``--dont-close-missing`` turns this off.

Canary manages only issues that carry a ``test::`` label, and leaves issues labeled
``test::blacklisted`` alone.

The options select the dashboard data and the GitLab project:

``-d DATE``
   The date to read from CDash, as ``YYYY-MM-DD``.  The default is the current day.

``-f GROUP``
   The build group to read.  The default is ``Nightly``.  Repeat for several.

``--skip-site REGEX``
   Ignore sites whose name matches the regular expression.

``-a TOKEN``
   A GitLab access token with API read and write permission.  If you omit it, Canary
   uses the environment variable ``ACCESS_TOKEN``.

The ``--cdash-*`` and ``--gitlab-*`` options are required on the command line.  In
GitLab CI, ``CI_PROJECT_URL``, ``CI_PROJECT_ID``, and ``CI_API_V4_URL`` hold the values
for the last three, so you can pass them as ``"$CI_PROJECT_URL"`` and so on.
