.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-resources:

Resources under Flux
====================

Under ``canary flux run`` the resource pool is built from Flux, not from your
configuration.  Canary asks the Flux backend for the number of nodes and, for each
resource type, the count per node.  The pool has one node per allocated node, each with
that many ``cpus`` and ``gpus`` (plus any other type the backend reports).  A backend that
reports no CPUs gives one CPU per node, and one that reports no GPUs gives none.  Jobs may
span nodes.  ``--nodes N`` overrides the node count.

Because the pool describes the allocation, the options that change the local pool
(``-r``, ``--resource-pool-file``, ``--oversubscribe``) are not available.  A job that asks
for more nodes than the pool has is an error before the allocation is requested.

Each job's own request (its ``cpus``, ``gpus``, and ``nodes`` parameters) becomes the resource
request of its Flux job.

GPU assignment
--------------

Flux decides which devices a job gets.  Inside the job, Canary reads the first of
``CUDA_VISIBLE_DEVICES``, ``ROCR_VISIBLE_DEVICES``, ``HIP_VISIBLE_DEVICES`` and
``GPU_DEVICE_ORDINAL`` that is set and records its comma-separated ids as the job's GPUs,
so the job's ``gpus`` resources match what Flux gave it.  If none is set, the job gets no
recorded GPU ids.

CPU ids are a placeholder: the job is assigned as many CPUs as it requests, numbered from
zero, and Canary does not read the cpuset Flux granted.  A job that needs the real CPU ids
should read them from Flux.

See also :doc:`/concepts/resources`.
