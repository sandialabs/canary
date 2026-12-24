.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-debugging:

Debugging a Flux run
====================

The results of a Flux run are read the usual way: :doc:`/results/status`, :doc:`/results/logs`
and :doc:`/results/debugging`.  This page covers what is specific to Flux.

:Commands: :ref:`canary flux run <canary-flux-run>`, :ref:`canary query <canary-query>`, :ref:`canary log <canary-log>`
:See also: :doc:`/results/debugging`

Rerunning one job by hand
-------------------------

The job's ``command_line`` measurement is the command Canary ran in the allocation:

.. code-block:: console

   canary query -j JOB measurements.command_line

Run it from the job's directory inside a Flux allocation, or run the job again with
``canary flux run`` and a selection that names it.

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
   Flux chooses the devices; Canary's ``CANARY_GPU_IDS`` are its own bookkeeping
   (:doc:`/running/flux/resources`).  Look at the environment Flux sets for the job.

Run ``canary -d flux run ...`` to log at debug level.  Debug mode turns off the live display.
