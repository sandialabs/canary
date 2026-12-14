.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-debugging:

Debugging a Flux run
====================

The results of a Flux run are read the usual way: :doc:`/results/status`, :doc:`/results/logs`
and :doc:`/results/debugging`.  This page covers what is specific to Flux.

Files Canary writes for each job
--------------------------------

Canary writes a submit directory for each job under the cache directory of the
workspace:

.. code-block:: text

   <cache dir>/canary-flux/<session>/jobs/<job id>/

It holds what the job process needs, ``job.json``, ``environment.json`` and ``config.json``,
and the Flux job's standard output and error in ``flux.out`` and ``flux.err``.  Read
these when a job fails before it runs (a submission error, a missing module on the
node) since the job's own log is empty in that case.

Rerunning one job by hand
-------------------------

Run the job's process again, with the same Python, inside a Flux allocation:

.. code-block:: console

   flux alloc -N1 --time-limit=10
   python3 -m canary_flux.exec .canary/var/cache/canary-flux/<session>/jobs/<job id>

The job uses the configuration, environment, and resource pool recorded in the directory,
as written; nothing from your shell is added.  The command takes only the directory and
is meant for debugging.

Common failures
---------------

The run fails while waiting for the allocation
   The queue timeout (20 minutes by default) expired.  Raise it with ``--timeout queue=T``
   or request fewer nodes.

Jobs stop at a fixed time
   The allocation time limit was reached.  Check the ``allocation`` value and raise it
   (:doc:`/running/flux/timeouts`).

A job fails with ``timeout``
   The job exceeded its own timeout, which is also the time limit of its Flux job.

A GPU job sees the wrong or no devices
   Canary records the device ids from the environment Flux sets for the job.  Look at
   the job's environment inside the allocation.

Run ``canary -d flux run ...`` to log at debug level.  Debug mode turns off the live display.
