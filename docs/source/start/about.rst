.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _introduction-about:

About Canary
============

Canary finds jobs on the filesystem, runs them in parallel on the resources you have, saves every result, and reports them.  It started as a test runner for scientific applications, inspired by `vvtest <https://github.com/sandialabs/vvtest>`_, and it runs the same way on a laptop, in a CI pipeline, and on a supercomputer.

A job is a script.  A ``.pyt`` file is a Python script that declares how it runs (its parameters, dependencies, timeout, and the CPUs and GPUs it needs) and then does the work.  If the script exits with ``0`` the job passes; any other exit code gives it a non-passing :ref:`status <basics-status>`.  Given a path, ``canary run`` searches it for test files, sets up each job in its own directory, runs the jobs, and prints the results.

What Canary does
----------------

Parameterized jobs
   One file expands into many jobs, one per combination of parameter values.  See :doc:`/writing/index`.

Dependencies
   A job can wait for other jobs and read their output.  A job whose dependency failed is marked ``blocked`` rather than run.

Resource-aware scheduling
   Jobs run concurrently without oversubscribing the machine.  Each job states the CPUs, GPUs, and nodes it needs, and Canary starts it when they are free.  See :ref:`basics-resource` and :doc:`/running/gpus`.

Persisted results
   Each run is a :ref:`session <basics-session>` stored in a :ref:`workspace <basics-workspace>`.  Status, logs, measurements, and timings stay there after the run, and you read them back with ``canary status``, ``canary log`` and ``canary query``.

Rerun and triage
   ``canary run`` runs only the jobs that did not pass last time.  ``canary status --group`` groups the failures by cause.  See :doc:`/running/rerun` and :doc:`/results/query`.

Other job formats
   Canary runs the tests of a CMake/CTest project and ``vvtest`` ``.vvt`` suites without rewriting them.  See :doc:`/integrations/index`.

Schedulers
   Canary can pack jobs into batches and submit them through Slurm, PBS, or Flux, or spread them over a pool of machines.  See :doc:`/running/hpc/index`.

Reports
   Write results as JUnit, JSON, HTML, or Markdown (see :doc:`/reports/index`), or send them to CDash or a GitLab merge request.

Scripting and agents
   A workspace can run a request server that other programs and AI agents use to run jobs and read results.  See :doc:`/automation/index`.

Canary also works as a workflow manager.  Any set of scripts with dependencies between them, such as a simulation followed by its post-processing and a comparison against a baseline, is a set of jobs.

Where to go next
----------------

:doc:`/start/installing` installs Canary, and the :doc:`tutorial </start/tutorial/index>` takes you from a first test to a scheduler.
