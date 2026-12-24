.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _hpc-limitations:

Limitations
===========

A scheduler run is not a drop-in replacement for a local run.

:Commands: :ref:`canary hpc run <canary-hpc-run>`
:See also: :doc:`/running/hpc/run`, :doc:`/running/hpc/batching`

* The backend defines the resource pool.  ``canary hpc run`` refuses ``-r``,
  ``--resource-pool``, ``--resource-pool-file``, and a configured ``resource_pool``
  (:doc:`/running/hpc/resources`).
* Some batch specs are invalid: ``atomic`` needs ``nodes=any`` and cannot target a
  ``duration``, ``count`` and ``duration`` exclude each other, and ``count=auto`` no
  longer exists (:doc:`/running/hpc/batching`).
* A job cannot start until its batch does.  Many small batches wait in the queue
  separately and cost more scheduler overhead, and a few large batches isolate a failure
  less well.  With mixed node counts, ``nodes=same`` packs less tightly than ``nodes=any``.
* A batch can hit the queue timeout, the scheduler's wall limit, or the session timeout
  before any job reaches its own timeout (:doc:`/running/hpc/timeouts`).
* Each batch writes its own output in its workspace, apart from the job logs in the
  session (:doc:`/running/hpc/monitoring`).
* Canary does not know the vendor of a backend's GPUs and gives each the vendor
  ``UNKNOWN``.
* The scheduler decides whether to accept your submit arguments and batches that ask for
  oversubscribed slots.
