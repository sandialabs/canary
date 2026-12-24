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
:doc:`/developer/resource-pool` for the details.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary config show <canary-config>`
:Directives: :func:`~canary_pyt.directives.cpus`, :func:`~canary_pyt.directives.gpus`, :func:`~canary_pyt.directives.nodes`, :func:`~canary_pyt.directives.exclusive`
:Configuration: :ref:`resource_pool <config-resource-pool>`
:See also: :doc:`/running/gpus`, :doc:`/running/hpc/resources`, :doc:`/writing/parameterize`

When Canary submits jobs through a scheduler, each batch gets a pool built from
the scheduler's allocation instead of the local machine.  See
:doc:`/running/hpc/index`.

Defining the resource pool
--------------------------

By default, Canary probes the machine and builds a pool with one node holding
its CPUs\ [2]_ and no GPUs. Declare GPUs with ``-r``, or have Canary discover them (see
:doc:`/running/gpus`). No other resource types exist unless you define them. Show the pool with:

.. code-block:: console

  canary config show resource_pool

``-r TYPE=N`` (``--resource-pool TYPE=N``) requests a pool of one local node
with ``N`` instances of a resource type. CPUs that ``-r`` does not give are
detected. Use it to add GPUs or any other resource, or to give Canary fewer CPUs
than the machine has:

.. code-block:: console

  canary -r gpus=4 run .
  canary -r cpus=8 -r fpgas=2 run .

``-r nodes=N`` makes the pool ``N`` identical nodes, and ``-r slots_per_TYPE=N``
gives each instance of ``TYPE`` ``N`` slots. ``-r`` replaces a pool the
configuration defines.

For anything more detailed, such as instances with several slots or nodes that
differ, write the pool out in a YAML or JSON file and pass it with
``-r file=PATH`` (or ``--resource-pool-file PATH``):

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

The file is the whole pool, so it cannot be combined with other ``-r``
requests or ``--enable-hyperthreads``.

``--oversubscribe TYPE=N`` multiplies the slots of each instance of ``TYPE`` in
whichever pool was built, the file's, ``-r``'s, or the one discovery made:

.. code-block:: console

  canary run --oversubscribe cpus=2 .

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

A job that asks for whole nodes is given every CPU on them.  ``instance.node_ids``
lists the nodes, and ``instance.resources_by_node`` the IDs given on each (see
:ref:`resource-env-vars`).  This test asks for two nodes, checks the IDs and records how
many CPUs it got on each; it is off unless the run turns it on with ``-o nodes``:

.. literalinclude:: /examples/resources/nodes.pyt
   :language: python
   :pyobject: test

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary -r nodes=2 -r cpus=4 run -o nodes ./resources/nodes.pyt", "cwd": "examples"}]
   :script: [{"args": "canary query -j nodes measurements.cpus_per_node", "cwd": "examples"}]

A parameter that does not name a resource type in the pool is an ordinary
parameter. To make ``fpgas`` a resource, so that jobs asking for them do not
run on a machine without any, declare it, with a count of 0 if need be:

.. code-block:: console

  canary -r fpgas=0 run .

Resource pool specification
---------------------------

The pool\ [3]_ is a list of nodes:

``resource_pool``
  * ``nodes``: the list of nodes (required).
  * ``allow_multinode``: whether one job may use several nodes (default
    ``true``).
  * ``additional_properties``: free-form data stored with the pool (default ``{}``).

Each node
  * ``id``: a string naming the node, or a list of strings standing for one node per
    string, alike but for their ids (for example ``["n001", "n002", "n007"]``).
    Canary saves runs of identical nodes this way, so the pool of a large cluster stays
    small.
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

.. _resource-env-vars:

Environment variables
---------------------

Canary tells each job which instances it was given, through one environment
variable per resource type, and which nodes they are on:

* ``CANARY_<TYPE>_IDS``: the :ref:`IDs <id-map>` of the instances of resource
  type ``TYPE`` assigned to the job, comma-separated.  A job on several nodes gets
  them node by node, separated by colons.
* ``CANARY_NODE_IDS``: comma-separated IDs of the job's nodes, in the order the
  ``CANARY_<TYPE>_IDS`` list them.

For example, a job given CPUs 10 to 13 and GPUs 0 to 3 on one node sees
``CANARY_CPU_IDS=10,11,12,13`` and ``CANARY_GPU_IDS=0,1,2,3``.  A job given CPUs 0
and 1 on each of two nodes sees ``CANARY_NODE_IDS=n0,n1`` and
``CANARY_CPU_IDS=0,1:0,1``.  A node that gave none of a type keeps its place, as in
``CANARY_GPU_IDS=:0``.  Instances a resource pool recorded without a node come
last, in one segment after the nodes'.

The session environment can refer to the IDs with ``%(<type>_ids)s``
placeholders. If the session defines ``CUDA_VISIBLE_DEVICES="%(gpu_ids)s"``,
that job gets ``CUDA_VISIBLE_DEVICES=0,1,2,3``.  For GPUs Canary can also set the
vendor's visible-devices variables itself; see :doc:`/running/gpus`.

.. _id-map:

Resource IDs are the ``id`` strings of the pool. They are local to their node.
For a probed pool they are Canary's numbering ``0..N-1``, which need not match
the hardware's numbering.  Node IDs are the pool's too: ``-r nodes=N`` names the
first node after the host and the rest ``1`` to ``N-1``, and under a scheduler
(``canary hpc``, ``canary flux``) the nodes are numbered ``0..N-1`` and say nothing
of the hosts the scheduler chose.  To place MPI ranks on those hosts, launch with the
scheduler's own launcher.

Troubleshooting
---------------

**A job is left out of the session.** At startup Canary drops jobs that can
never fit in the pool, and prints the reason:

.. code-block:: console

   Cannot accommodate request: a node needs 4 cpus, and the largest in the resource pool has 2

The jobs that depend on it are left out too, as ``dependency NAME excluded: REASON``. Lower its
parameters, or enlarge the pool with ``-r`` (for example ``canary -r cpus=32
run .``).

**A resource parameter is ignored.** The resource type is not in the pool, so
the parameter is an ordinary one. Declare the type with ``-r TYPE=N``.

-----------------------

.. [1] By default, the number of CPUs, capped at 30 or at ``CANARY_MAX_WORKERS`` if set.
.. [2] With ``--enable-hyperthreads``, logical CPUs rather than physical cores.
.. [3] Canary's resource pool generalizes `CTest's
   <https://cmake.org/cmake/help/latest/manual/ctest.1.html#resource-allocation>`_.
