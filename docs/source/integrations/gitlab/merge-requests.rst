.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-gitlab-mr:

Merge request comments
======================

``canary gitlab-mr`` reads the latest result of every job in the workspace and posts a
comment on the merge request that the current GitLab CI pipeline belongs to.  Run it at
the end of the job that ran the tests.

:Commands: :ref:`canary gitlab-mr <canary-gitlab-mr>`, :ref:`canary cdash post <canary-cdash>`
:Environment: ``GITLAB_ACCESS_TOKEN``, ``ACCESS_TOKEN``, ``GITLAB_CI``, ``CI_MERGE_REQUEST_IID``, ``CI_PROJECT_ID``, ``CI_API_V4_URL``, ``CI_JOB_NAME``
:See also: :doc:`/integrations/cdash/reporting`

Posting a comment
-----------------

.. code-block:: console

   canary gitlab-mr

If every job passed, the comment reads "Merge request pipeline ``NAME`` finished
successfully".  If any did not, it reads "Merge request pipeline ``NAME`` failed" and
lists the failing jobs with their statuses in a table.  Beyond five failures the table is
collapsed under a "Failed test summary" heading.  ``NAME`` is the CI job name
(``CI_JOB_NAME``) with ``:build``, ``:test``, and ``:report`` removed.

Canary posts the comment through the GitLab API, so it needs an access token with API
read and write permission.  Give the token with ``-a TOKEN``, or set ``GITLAB_ACCESS_TOKEN``
(or ``ACCESS_TOKEN``) in the runner's environment, as a masked CI variable.

``canary gitlab-mr`` runs only in a pipeline for a merge request.  It needs the
variables GitLab sets there: ``GITLAB_CI``, ``CI_MERGE_REQUEST_IID``, ``CI_PROJECT_ID``,
and ``CI_API_V4_URL``.  A missing variable stops the command with an error naming it.
Merge request variables exist only in merge request pipelines, so give the job
``rules: - if: $CI_MERGE_REQUEST_IID``.

Linking to CDash
----------------

``--cdash-url URL`` adds the line "See the CDash entry for details" to the comment, linking
to ``URL``.  ``canary cdash post`` prints the URL of the build it posted, so one job can
post the results to CDash and link them:

.. code-block:: yaml

   tests:
     rules:
       - if: $CI_MERGE_REQUEST_IID
     script:
       - canary run tests || status=$?
       - canary cdash create --build "$CI_COMMIT_REF_NAME" --site "$CI_RUNNER_DESCRIPTION"
       - url=$(canary cdash post --project PROJECT --url "$CDASH_URL")
       - canary gitlab-mr --cdash-url "$url"
       - exit ${status:-0}

``canary run`` exits non-zero when a job fails.  The script saves the exit status so the
reports are still posted, and exits with it at the end so the pipeline fails.
