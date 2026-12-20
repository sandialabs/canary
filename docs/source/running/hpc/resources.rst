.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_hpc-resources:

Resources in a scheduler run
============================

``canary hpc run`` builds the resource pool from the scheduler backend: the number of
nodes it reports and the CPUs and GPUs on each node.  It does not probe the machine you
submit from, which is usually a login node.  Jobs request CPUs, GPUs, and nodes in the
usual way (see :doc:`/concepts/resources`).

:Commands: :ref:`canary hpc info <canary-hpc-info>`, :ref:`canary hpc run <canary-hpc-run>`

Inspecting the pool
-------------------

Run ``canary hpc info`` to see the pool a backend gives you before you submit anything:

.. code-block:: console

   canary hpc info slurm

It prints the backend's description, its node count and per-node resources, and the pool
built from them.

Options that are refused
------------------------

The backend defines the pool, so ``canary hpc run`` does not take ``-r``,
``--resource-pool`` or ``--resource-pool-file``, and it refuses a ``resource_pool`` that
your configuration defines.  A pool of your own would describe resources the scheduler
never granted.  To change the pool, change what the backend reports.

``--oversubscribe TYPE=N`` is allowed.  It multiplies the slots of each resource of type
``TYPE`` in the backend's pool.  Canary does not check the result against the machine:
the scheduler decides whether to accept batches that ask for more slots per node than
it has.

Jobs that do not fit
--------------------

A job that needs more nodes, CPUs, or GPUs than the pool holds is excluded before any
batch is formed.  The run reports the reason and the number of jobs excluded, for
example ``Cannot accommodate request requiring 2 node(s) from resource pool with 1
node(s)``.  The jobs that depend on it, at any depth, are excluded with it, for
``dependency NAME excluded: REASON``, NAME being the job that did not fit.

Resources inside a batch
------------------------

Each batch gets its own pool: the first nodes of the backend's pool, as many as the
batch needs.  Canary writes it to the batch's ``resource_pool.json`` and ``config.json``
(see :doc:`/running/hpc/batch-workspaces`), and the jobs in the batch are placed on it
the way a local run places them.  The pool is fixed when the batch is written, so it
does not change with the machine the scheduler picks.

Canary does not know the vendor of the GPUs a backend reports.  It gives each GPU the
property ``vendor`` with the value ``UNKNOWN``.
