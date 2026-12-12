.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_hpc:

.. _canary_hpc_extension:

Running jobs through a batch scheduler
======================================

Canary can pack the selected jobs into batches and submit each batch to a scheduler
such as Slurm, PBS, or Flux.  Use this when your site requires work to go through a
queue, or when the jobs need more nodes than the machine you are on.  Canary still
finds the jobs, orders their dependencies, and records their results in the same
workspace and session as a local run.

:Commands: :ref:`canary hpc run <canary-hpc-run>`, :ref:`canary hpc info <canary-hpc-info>`, :ref:`canary hpc log <canary-hpc-log>`, :ref:`canary query <canary-query>`
:Environment: ``CANARY_HPC_BACKEND``, ``CANARY_HPC_SUBMIT_ARGS``
:See also: :doc:`/start/tutorial/hpc`, :doc:`/concepts/resources`, :doc:`/running/flux/index`, :doc:`/running/distributed`

Choosing between HPC, Flux, and distributed runs
------------------------------------------------

``canary hpc run`` groups many jobs into few scheduler submissions and works with any
supported scheduler.  Use it by default on a cluster.

``canary flux run`` asks Flux for one allocation and submits every job inside it as its
own Flux job.  Use it when Flux is the resource manager and you want each job visible to
Flux individually; see :doc:`/running/flux/index`.

``canary dist run`` spreads jobs over a pool of machines you can reach directly, with no
scheduler; see :doc:`/running/distributed`.

.. toctree::
   :maxdepth: 1

   /running/hpc/run
   /running/hpc/batching
   /running/hpc/resources
   /running/hpc/timeouts
   /running/hpc/monitoring
   /running/hpc/batch-workspaces
   /running/hpc/limitations
