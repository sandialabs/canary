.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _running-gpus:

Running jobs on GPUs
====================

A job that asks for GPUs runs only on a machine whose resource pool has them, and
Canary tells it which devices it was given through the visible-devices environment
variables.  Canary can read the GPUs of an NVIDIA or AMD machine from the vendor's
tools, or you can declare them yourself.

:Commands: :ref:`canary config show <canary-config>`, :ref:`canary run <canary-run>`
:Directives: :func:`canary_pyt.directives.gpus`, :func:`canary_pyt.directives.parameterize`
:Environment: ``CANARY_GPU_IDS``, ``CUDA_VISIBLE_DEVICES``, ``HIP_VISIBLE_DEVICES``, ``ROCR_VISIBLE_DEVICES``
:See also: :doc:`/concepts/resources`, :doc:`/running/hpc/index`

Requesting GPUs in a job
------------------------

Ask for GPUs with the ``gpus`` directive:

.. code-block:: python

   import canary_pyt

   canary_pyt.directives.gpus(2)

or with a parameter named ``gpus``, which also lets one file cover several sizes:

.. code-block:: python

   canary_pyt.directives.parameterize("cpus,gpus", [(4, 1), (4, 2)])

A job that asks for more GPUs than any node in the pool has is dropped at the start
of the session, with a message saying so.  A job that asks for none gets none, and
Canary leaves the GPU variables in its environment as it found them.

Declaring GPUs
--------------

By default the pool has no GPUs.  Declare them with ``-r``:

.. code-block:: console

   canary -r gpus=4 run .

This is enough to schedule GPU jobs.  The jobs see ``CANARY_GPU_IDS``, the IDs of the
GPUs they were given, but Canary does not set the vendor variables, because it does
not know which vendor's GPUs they are.

This test asks for one GPU and then two, checks that ``CANARY_GPU_IDS`` names the GPUs
it was given, and records them.  It is off unless the run turns it on with ``-o gpus``:

.. literalinclude:: /examples/resources/gpus.pyt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary -r gpus=4 run -o gpus ./resources/gpus.pyt", "cwd": "examples"}]
   :script: [{"args": "canary query job gpus.gpus=1 measurements.gpu_ids", "cwd": "examples"}, {"args": "canary query job gpus.gpus=2 measurements.gpu_ids", "cwd": "examples"}]

Discovering GPUs
----------------

Canary can instead ask the machine.  Name the vendor's backend with ``-p``:

.. code-block:: console

   canary -p canary_nvidia run .
   canary -p canary_amd run .

.. list-table::
   :widths: 15 45 40
   :header-rows: 1

   * - Vendor
     - Canary runs
     - Must be on ``PATH``
   * - NVIDIA
     - ``nvidia-smi --query-gpu=index,uuid,name``
     - ``nvidia-smi``
   * - AMD
     - ``amd-smi list --json``, else ``rocm-smi``
     - ``amd-smi`` or ``rocm-smi``

Canary stops with an error if the tool is not on ``PATH``.  It adds the GPUs it finds
to a pool of one node that has none, so GPUs given with ``-r`` or a pool file win,
and a multi-node pool, such as a scheduler allocation, is left alone.  If the tool
runs but its output is not what Canary expects, it finds no GPUs; run with ``-d`` to
see why.

Each GPU's ID in the pool is the index the vendor tool reports, so it is the number
the device libraries use.

Checking what Canary found
--------------------------

Show the pool before you run anything:

.. code-block:: console

   $ canary -p canary_nvidia config show resource_pool
   resource_pool:
     additional_properties: {}
     allow_multinode: true
     nodes:
     - id: node01
       resources:
         cpus:
         - id: '0'
           slots: 1
         ...
         gpus:
         - id: '0'
           properties:
             uuid: GPU-3f1a...
             vendor: nvidia
           slots: 1
         - id: '1'
           ...

Without a ``gpus`` list, no GPUs were found.  Jobs that ask for GPUs are then dropped.

Which devices a job sees
------------------------

For each job that is given GPUs, Canary sets the variables below to the IDs of the
job's GPUs, comma-separated.  A job given the second and third GPU sees ``1,2``.

.. list-table::
   :widths: 15 85
   :header-rows: 1

   * - Vendor
     - Variables
   * - NVIDIA
     - ``CUDA_VISIBLE_DEVICES``
   * - AMD
     - ``HIP_VISIBLE_DEVICES``, ``ROCR_VISIBLE_DEVICES``, ``CUDA_VISIBLE_DEVICES``

``CANARY_GPU_IDS`` is always set, with or without discovery.

Canary sets these variables only when you enabled discovery for the vendor.  With
NVIDIA enabled, GPUs declared with ``-r`` count as NVIDIA too, so those jobs get
``CUDA_VISIBLE_DEVICES``; with AMD enabled they do not.

A variable the job's own environment already defines is left alone.  For AMD, any one
of the three variables keeps Canary from setting the other two.  A variable you
export in the shell that runs ``canary`` does not count: Canary replaces it in jobs
that are given GPUs.

Limitations
-----------

- Discovery looks at the machine ``canary`` runs on.  It does not find the GPUs of other
  nodes; a multi-node pool has to come from the scheduler integration or a pool file
  (see :doc:`/running/hpc/index`).
- Canary does not check that a device is healthy or idle, and does not monitor its
  utilization.
- Each discovered GPU has one slot, so one job uses it at a time.  Add
  ``--oversubscribe gpus=N`` to ``canary run`` to let ``N`` jobs share each GPU.
- On a node with GPUs of more than one vendor, Canary sets no visible-devices
  variables.
