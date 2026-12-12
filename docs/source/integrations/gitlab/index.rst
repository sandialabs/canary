.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary-gitlab:

GitLab
======

Canary reports to GitLab from a CI pipeline.  ``canary gitlab-mr`` posts the outcome of a
session as a comment on the merge request the pipeline runs for, and
:ref:`canary cdash make-gitlab-issues <cdash-gitlab-issues>` opens and closes issues for
tests that fail on a CDash dashboard.

:Commands: :ref:`canary gitlab-mr <canary-gitlab-mr>`, :ref:`canary cdash make-gitlab-issues <cdash-gitlab-issues>`
:Environment: ``GITLAB_ACCESS_TOKEN``, ``ACCESS_TOKEN``
:See also: :doc:`/integrations/cdash/index`

.. toctree::
   :maxdepth: 1

   /integrations/gitlab/merge-requests
