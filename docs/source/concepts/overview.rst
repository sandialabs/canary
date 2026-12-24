.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-concepts:

Core concepts
=============

This page names the parts of Canary and how a job moves through them.  Each part has a page of its own.

:Commands: :ref:`canary run <canary-run>`
:See also: :doc:`/start/tutorial/index`, :doc:`/writing/index`, :doc:`/running/index`

A ``canary run`` goes through these stages:

.. code-block:: text

   test file
     -> job specification
       -> dependency graph
         -> jobs, run in a session
           -> persisted results
             -> queries and reports

.. _basics-concepts-generators:

Test files and jobs
-------------------

A **test file** defines work, and a **job** is what runs.  You describe jobs in files, and Canary reads them when it searches a path.  It reads ``.pyt`` files (see :doc:`/writing/pyt-file`), ``CTestTestfile.cmake`` files (see :ref:`canary-cmake`), and ``vvtest`` ``.vvt`` files (see :ref:`canary-vvtest`).  A file can define one job or, with parameters, many.

.. _basics-jobspecir:

.. _basics-jobspec:

Job specification
-----------------

From each test file Canary builds a **job specification**: the job's name, command, parameters, resource requirements, dependencies, timeout, and environment.  A specification has a deterministic, content-independent ID (see :ref:`basics-spec-id-stability`), is immutable, and is stored in the workspace database, so later sessions reuse it.  Canary builds an intermediate form first, with dependencies still unresolved, and discards it once dependencies are resolved.  You never see it.

Job
---

A **job** is a specification being run.  Canary runs it in its own directory, enforces its timeout, captures its output, and assigns its :ref:`status <basics-status>`.  See :ref:`basics-job`, and :doc:`/writing/instance` for what a running job can read.

Workspace
---------

The **workspace** is the ``.canary`` directory where Canary keeps the job specifications, session directories, results, and configuration of a project.  See :ref:`basics-workspace`.

Session
-------

A **session** is one ``canary run``.  It resolves dependencies, schedules jobs on the available resources, runs them, and saves the results.  See :ref:`basics-session`.

Resource pool
-------------

The **resource pool** lists the CPUs, GPUs, and other resources of the machine, or of a scheduler allocation.  Canary starts a job when the resources it asks for are free.  See :ref:`basics-resource`.

Dependency graph
----------------

Jobs declare the jobs they depend on.  Canary runs a job after its dependencies, runs independent jobs in parallel, marks a job ``blocked`` when a dependency did not pass, and rejects cycles.  See :ref:`user-dependencies`.

Status
------

Every job has a **status**: a category (``PASS``, ``FAIL``, ``ABORTED``, ``NOTRUN``) and an outcome within it (``SUCCESS``, ``XFAIL``, ``FAILED``, ``TIMEOUT``, and so on).  See :ref:`basics-status`.

Persistence
-----------

Specifications, results, and statuses are stored in ``.canary/var/lib/``, so you can rerun only the jobs that did not pass, query earlier sessions, and write reports at any time.  Read the data with ``canary status`` and ``canary query`` rather than opening the database.

Reports
-------

``canary junit``, ``canary json``, ``canary html``, and ``canary markdown`` write the latest result of every job.  ``canary run --junit``, ``--json``, ``--html``, and ``--markdown`` write a report when the session finishes.  ``canary cdash`` and ``canary gitlab-mr`` send results to CDash and GitLab.  See :doc:`/reports/index`.
