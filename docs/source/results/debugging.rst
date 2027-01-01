.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-debugging:

Debugging failures
==================

This page follows one failing job from the session summary to its cause, then covers the
failures that need a different approach: blocked jobs, resource shortages, timeouts,
and interrupted sessions.

:Commands: :ref:`canary status <canary-status>`, :ref:`canary log <canary-log>`, :ref:`canary location <canary-location>`, :ref:`canary query <canary-query>`, :ref:`canary run <canary-run>`
:See also: :doc:`/concepts/status`, :doc:`/running/rerun`, :doc:`/writing/dependencies`

Find the cause of a failure
---------------------------

List the jobs that failed:

.. code-block:: console

   canary status --outcome FAIL

Ask the job why it failed.  The status holds the reason Canary recorded, which is often
the exception message:

.. code-block:: console

   $ canary query JOB_ID status
   {
     "category": "FAIL",
     "outcome": "FAILED",
     "reason": "AssertionError: expected 42, got 24",
     "exit_code": 1
   }

Read the job's output, then go to its execution directory to look at the files it
produced:

.. code-block:: console

   canary log JOB_ID
   canary log JOB_ID -e
   cd $(canary location JOB_ID)

When many jobs fail, ``canary status --group`` groups them
by cause, so you read one log per cause (see :doc:`/results/status` and
:doc:`/results/query`).  To rerun after a fix, use ``canary run --only failed .``.  For a
single job, ``canary run JOB_ID`` reruns it even though it passed before.

Blocked jobs
------------

A job is ``blocked`` when a job it depends on did not pass.  ``canary info JOB`` names the
upstream jobs responsible, at any depth, with their outcomes and reasons:

.. code-block:: console

   canary info BLOCKED_JOB_ID

It also prints the job, its dependencies with their outcomes, and each of its runs.  Debug the upstream
job, then rerun; the blocked jobs run after it passes:

.. code-block:: console

   canary run --only not_pass .

Resource shortages
------------------

A job that asks for more CPUs or GPUs than the machine has cannot run.  Check what Canary
thinks the machine has, and what the job asked for:

.. code-block:: console

   canary config show resource_pool
   canary query JOB_ID allocation

Either reduce the job's ``cpus`` or ``gpus`` parameter, or tell Canary about more
resources with ``canary -r cpus=32 run .``.  See :doc:`/concepts/resources`.

Timeouts
--------

A job that exceeds its timeout is killed and given the status ``timeout``:

.. code-block:: console

   canary status --outcome timeout

Raise the timeout of one job with the ``timeout`` directive, or for one run:

.. code-block:: console

   canary run --timeout default=30m slow_test.pyt

Interrupted sessions
--------------------

After Ctrl-C, the jobs that were running or waiting are ``interrupted``.  Pressing it again
while canary stops does nothing.  After a ``--timeout session=T`` expiry, the running jobs are
``timeout`` and the ones that had not started are ``cancelled``.  Rerunning with the default
``--only not_pass`` runs them, and leaves the jobs that passed alone:

.. code-block:: console

   canary run .

Stale view
----------

If ``TestResults/`` does not match the workspace, for example after you deleted part of
it, rebuild it:

.. code-block:: console

   canary view refresh

``canary view refresh`` takes ``--mode``, ``--only``, and ``--name`` to change how
the view is built.

Debug output and reproducibility
--------------------------------

``canary -d run ...`` turns on debug logging and ``canary -v run ...`` makes it more
verbose.  Both options come before the subcommand.  To rule out concurrency as the
cause, run one job at a time:

.. code-block:: console

   canary run --workers=1 .
