.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-resource:

Resource allocation
===================

Canary runs jobs concurrently and never oversubscribes the machine. It keeps a
*resource pool* of the CPUs, GPUs and other resources available, and starts a
job only when the resources it asks for are free. Two limits apply:

* **Workers.** At most ``--workers N`` jobs run at once\ [1]_.
* **The resource pool.** The resources held by running jobs never exceed the
  pool.

Among the jobs that fit, Canary starts the largest first, by CPU count and
expected runtime. Smaller jobs fill the resources that are left. See
:doc:`/dev/resource-pool` for the details.

.. note::

  Extensions such as :ref:`HPC execution <canary_hpc_extension>` build the
  pool from the scheduler's allocation instead of the local machine. See the
  extension's documentation.

Defining the resource pool
--------------------------

By default, Canary probes the machine and builds a pool with one node holding
its CPUs\ [2]_ and no GPUs. Declare GPUs with ``-r``, or load a GPU plugin to
discover them\ [3]_. No other resource types exist unless you define them. Show the pool with:

.. code-block:: console

  canary config show resource_pool

``-r TYPE=N`` sets the number of instances of a resource type. Use it to add
GPUs or any other resource, or to give Canary fewer CPUs than the machine has:

.. code-block:: console

  canary -r gpus=4 run .
  canary -r cpus=8 -r fpgas=2 run .

``-r nodes=N`` makes the pool ``N`` identical nodes.

For anything more detailed, such as instances with several slots or nodes that
differ, write the pool out in a YAML or JSON file and pass it with
``--resource-pool-file``:

.. code-block:: yaml

  resource_pool:
    nodes:
    - id: node-0
      resources:
        cpus:
        - {id: "0"}
        - {id: "1"}
        - {id: "2"}
        - {id: "3"}
        gpus:
        - {id: "0", slots: 2}
        - {id: "1", slots: 2}

.. code-block:: console

  canary --resource-pool-file pool.yaml run .

``-r`` options apply after the file is read, so they can adjust it.

.. _test_resource_definition:

Defining resources required by a test case
------------------------------------------

A job's resource needs come from its :ref:`parameters <usage-parameterize>`. A
parameter named after a resource type in the pool asks for that many instances
of it. This job asks for 4 CPUs and 4 GPUs:

.. code-block:: python

  canary_pyt.directives.parameterize("cpus,gpus", [(4, 4)])

A job asks for one CPU unless its ``cpus`` parameter says otherwise. A
``nodes`` parameter asks for that many whole nodes, and the job's other
resource counts are then per node.

A parameter that does not name a resource type in the pool is an ordinary
parameter. To make ``fpgas`` a resource, so that jobs asking for them do not
run on a machine without any, declare it, with a count of 0 if need be:

.. code-block:: console

  canary -r fpgas=0 run .

Resource pool specification
---------------------------

The pool\ [4]_ is a list of nodes:

``resource_pool``
  * ``nodes``: the list of nodes (required).
  * ``allow_multinode``: whether one job may use several nodes (default
    ``true``).
  * ``additional_properties``: free-form data for plugins (default ``{}``).

Each node
  * ``id``: a string naming the node.
  * ``resources``: a mapping from resource type (``cpus``, ``gpus``, ...) to its
    list of instances.

Each instance
  * ``id``: a string naming the instance, unique on its node.
  * ``slots``: how many jobs may share the instance at once (default 1).

A machine with 4 CPUs and 2 GPUs that can each hold two jobs:

.. code-block:: json

  {
    "resource_pool": {
      "nodes": [
        {
          "id": "node-0",
          "resources": {
            "cpus": [{"id": "0"}, {"id": "1"}, {"id": "2"}, {"id": "3"}],
            "gpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}]
          }
        }
      ]
    }
  }

Environment variables
---------------------

Canary tells each job which instances it was given, through one environment
variable per resource type:

* ``CANARY_<TYPE>_IDS``: comma-separated :ref:`IDs <id-map>` of the instances
  of resource type ``TYPE`` assigned to the job.

For example, a job given CPUs 10 to 13 and GPUs 0 to 3 sees
``CANARY_CPU_IDS=10,11,12,13`` and ``CANARY_GPU_IDS=0,1,2,3``.

The session environment can refer to the IDs with ``%(<type>_ids)s``
placeholders. If the session defines ``CUDA_VISIBLE_DEVICES="%(gpu_ids)s"``,
that job gets ``CUDA_VISIBLE_DEVICES=0,1,2,3``.

.. _id-map:

Resource IDs are the ``id`` strings of the pool. They are local to their node.
For a probed pool they are Canary's numbering ``0..N-1``, which need not match
the hardware's numbering.

Troubleshooting
---------------

**A job is left out of the session.** At startup Canary drops jobs that can
never fit in the pool, and prints the reason:

.. code-block:: console

   Cannot accommodate request requiring 1 node(s) from resource pool with 1 node(s)

The job asks for more of some resource than any node has. Lower its
parameters, or enlarge the pool with ``-r`` (for example ``canary -r cpus=32
run .``).

**A resource parameter is ignored.** The resource type is not in the pool, so
the parameter is an ordinary one. Declare the type with ``-r TYPE=N``.

-----------------------

.. [1] By default, the number of CPUs, capped at 30 or at ``CANARY_MAX_WORKERS`` if set.
.. [2] With ``--enable-hyperthreads``, logical CPUs rather than physical cores.
.. [3] ``canary -p canary_nvidia`` or ``canary -p canary_amd``.
.. [4] Canary's resource pool generalizes `CTest's
   <https://cmake.org/cmake/help/latest/manual/ctest.1.html#resource-allocation>`_.
