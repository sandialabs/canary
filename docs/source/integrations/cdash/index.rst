.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _integrations-cdash:
.. _canary-cdash-overview:

CDash
=====

Canary turns the results of a session into the XML files that `CDash
<https://www.cdash.org/>`_ accepts, uploads them to a CDash server, and reads the
dashboard back to summarize it or to open GitLab issues for failing tests.

The usual sequence is to run the tests, create the report in the workspace the
tests ran in, and post it:

.. code-block:: console

   canary run PATH
   canary cdash create --build BUILD --site SITE
   canary cdash post --project PROJECT --url https://cdash.example.org

For a CTest suite, Canary reads the build, site, project, and server from the CMake build
directory, and the options can be left out; see :ref:`usage-cdash`.

:Commands: :ref:`canary cdash <canary-cdash>`
:Environment: ``CDASH_URL``, ``CDASH_PROJECT``
:See also: :doc:`/integrations/cmake/index`, :doc:`/integrations/gitlab/index`, :doc:`/reports/index`

.. toctree::
   :maxdepth: 1

   /integrations/cdash/reporting
   /integrations/cdash/report-contents
   /integrations/cdash/dashboard
