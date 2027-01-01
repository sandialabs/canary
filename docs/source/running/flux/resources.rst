.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-resources:

Resources under Flux
====================

Under ``canary flux run`` the resource pool is built from Flux, not from your
configuration.

:Commands: :ref:`canary flux run <canary-flux-run>`
:See also: :doc:`/concepts/resources`, :doc:`/running/flux/run`

Canary asks the Flux backend for the number of nodes and, for each
resource type, the count per node.  The pool has one node per allocated node, each with
that many ``cpus`` and ``gpus`` (plus any other type the backend reports).  A backend that
reports no CPUs gives one CPU per node, and one that reports no GPUs gives none.  Jobs may
span nodes.  ``--nodes N`` overrides the node count.

If the nodes differ, each is taken to have the fewest of each type on any node, and Canary
warns.  Flux chooses the nodes, so a job must fit on every one.  If some nodes have no GPU,
the pool has none, and jobs that need one are left out.

Because the pool describes the allocation, the options that change the local pool
(``-r``, ``--resource-pool-file``, ``--oversubscribe``) are not available.  A job that
needs more than the pool has is left out of the session, with the reason.

Each job's own request (its ``cpus``, ``gpus``, and ``nodes`` parameters) becomes the resource
request of its Flux job.

Resource ids
------------

Canary assigns each job resources from its pool of the allocation, as under
``canary run``, and so runs no more jobs at once than the allocation holds.  The ids it
gives a job (``CANARY_NODE_IDS``, ``CANARY_CPU_IDS`` and the like) are Canary's own: Flux
places the command, and the ids say nothing of the cores or devices it chose.  A job that
needs those reads them from Flux or the environment Flux sets.
