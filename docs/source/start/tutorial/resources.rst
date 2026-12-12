.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-resources:

6. Resources
============

Canary runs jobs concurrently. It starts a job only when the CPUs, GPUs and
other resources the job asks for are free in the *resource pool*, so
concurrent jobs never oversubscribe the machine.

The resource pool
-----------------

By default Canary probes the machine and builds a pool with one node holding
its CPUs. It has no GPUs unless you declare them, or load a GPU plugin such as
``-p canary_nvidia`` to discover them. Show the pool with:

.. doc-run::
   :script: [{"args": "canary config show resource_pool"}]

``-r TYPE=N`` sets the count of a resource type. Use it to declare GPUs or
any other resource, or to give Canary fewer CPUs than the machine has:

.. doc-run::
   :script: [{"args": "canary -r cpus=2 -r gpus=1 config show resource_pool"}]

For a pool that is not one slot per instance, write it out in a file and pass
it with ``--resource-pool-file``. Here each GPU can hold two jobs at once:

.. code-block:: yaml

   resource_pool:
     nodes:
     - id: node0
       resources:
         cpus:
         - {id: "0"}
         - {id: "1"}
         gpus:
         - {id: "0", slots: 2}
         - {id: "1", slots: 2}

What a job asks for
-------------------

A job asks for one CPU unless its parameters say otherwise. A parameter named
after a resource type in the pool is a request for that many instances, as
``cpus`` was in :doc:`/start/tutorial/parameterize`:

.. code-block:: python

   canary_pyt.directives.parameterize("cpus,gpus", [(4, 4)])

A job that asks for more than the pool holds is left out of the session, and
Canary prints why. A resource type the pool does not define is an ordinary parameter. To
make ``fpgas`` a resource on a machine without any, declare it with
``-r fpgas=0``.

Which resources a job got
-------------------------

Canary tells each job which instances it was given, through
``CANARY_<TYPE>_IDS`` environment variables such as ``CANARY_CPU_IDS=0,1,2,3``
and ``CANARY_GPU_IDS=0``. A session environment variable can refer to them as
``%(gpu_ids)s``. For example, ``CUDA_VISIBLE_DEVICES="%(gpu_ids)s"`` becomes
``CUDA_VISIBLE_DEVICES=0`` in that job's environment.

``--workers N`` caps how many jobs run at once, independently of the pool.

See also
--------

* :doc:`/concepts/resources` for the resource pool.
* :doc:`/running/hpc/resources` for resources across scheduler nodes.
