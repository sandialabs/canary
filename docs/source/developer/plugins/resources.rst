.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-resources:

Resource pool hooks
===================

The resource pool is the set of CPUs, GPUs, and other resources Canary schedules jobs
onto; see :doc:`/concepts/resources` for what a user sees and
:doc:`/developer/resource-pool` for how jobs are placed.  A plugin supplies or changes
the pool through these hooks, which is how the GPU and scheduler backends work.

The pool specification
----------------------

The hooks exchange the pool as a dictionary.  ``nodes`` is a list; each node has an
``id`` and ``resources``, a mapping from a resource type to a list of instances, and each
instance has an ``id`` and optionally ``slots`` (default 1).  A resource type is any
name: ``cpus`` and ``gpus`` are the common ones, and ``fpgas`` works the same way.
``allow_multinode`` (default ``true``) says whether one job may span nodes.

.. code-block:: python

   {
       "allow_multinode": True,
       "nodes": [
           {
               "id": "node-0",
               "resources": {
                   "cpus": [{"id": "0"}, {"id": "1"}, {"id": "2"}, {"id": "3"}],
                   "gpus": [{"id": "0", "slots": 4}],
               },
           },
       ],
   }

Building the pool
-----------------

``canary_resource_pool_fill(config)``
   Return the initial pool, or ``None`` to defer.  The first implementation that returns
   a pool wins.  Canary's own implementations handle ``-r``, ``--resource-pool-file``,
   the configured pool, and, last, a default pool of the machine's CPUs.  A plugin that
   knows better, such as a scheduler backend that builds the pool from its allocation,
   returns its own:

   .. code-block:: python

      @canary.hookimpl
      def canary_resource_pool_fill(config):
          devices = query_gpu_manager()
          return {
              "nodes": [{
                  "id": "gpu-host",
                  "resources": {
                      "cpus": [{"id": str(i)} for i in range(32)],
                      "gpus": [{"id": str(d.id)} for d in devices],
                  },
              }]
          }

``canary_resource_pool_update(config, pool)``
   Called with the pool after it is built.  Every implementation runs, and each may
   change ``pool`` in place.  Use it for modifications that compose, such as adding the
   GPUs a plugin discovers to the pool another source produced.

Asking the pool
---------------

These hooks answer questions about the pool.  Each is first-result, and Canary's own
implementation is ``trylast``, so a plugin that manages resources itself can answer
instead.

``canary_resource_pool_accommodates(case)``
   Whether the pool can run ``case``.  Returns an ``Outcome``.

``canary_resource_pool_count(type)``, ``canary_resource_pool_count_per_node(type)``
   The number of resources of ``type``, in total and per node.

``canary_resource_pool_types()``
   The names of the available resource types.

``canary_resource_pool_describe()``
   A string describing the pool.

Using a job's resources
-----------------------

A job's allocated resources are available to hooks that run for it.  This hook exposes
the FPGAs a job was given in its environment variables:

.. code-block:: python

   @canary.hookimpl
   def canary_runteststart(case):
       if "fpgas" in case.resources:
           case.variables["FPGA_DEVICES"] = ",".join(r["id"] for r in case.resources["fpgas"])
