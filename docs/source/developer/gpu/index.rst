.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developer-gpu:

GPU backends
============

Two packages in the source tree find GPUs: ``canary_nvidia`` and ``canary_amd``.
Each is a plugin of about a hundred lines, with the same shape.  This page
describes that shape and where the two differ.  For what a user sees, read
:doc:`/running/gpus`.

The plugins are not loaded by default.  A user turns one on with ``-p``, for
example ``canary -p canary_nvidia run .``.  The other pieces of the resource
model are in :doc:`/developer/resource-pool`.

Hooks
-----

A backend implements three hooks.

``canary_configure``
   Raises ``ValueError`` if the vendor's tool is not on ``PATH``
   (``nvidia-smi``; ``amd-smi`` or ``rocm-smi``).  Loading a backend on a
   machine without the tool is therefore an error, not a silent no-op.

``canary_resource_pool_update(config, pool)``
   Fills in the GPUs.  It acts only on a pool of exactly one node whose
   ``gpus`` list is empty, so it never replaces GPUs declared with ``-r`` or a
   pool file, and never touches a multi-node pool such as an HPC allocation.
   The backend runs the vendor tool and sets ``gpus`` on the node to a list of
   instances of the form ``{"id": ID, "slots": 1, "properties": {"vendor":
   VENDOR, "uuid": UUID}}``.  If the tool fails or its output does not parse,
   the exception is logged at debug level and the pool is left without GPUs.

   The oversubscribe multiplier (``--oversubscribe gpus=N``) runs after this
   hook, so it applies to discovered GPUs.

``canary_runtest_environment(case)``
   Sets the visible-devices variables in ``case.variables`` from the GPUs
   assigned to the job in ``case.resources["gpus"]``.  The value is the
   instances' ``id`` values, joined by commas, with duplicates removed in order
   (on a multi-node allocation every node can contribute its local id ``0``).
   Nothing is set if the job has no GPUs, or if the variable is already in
   ``case.variables``.

Discovery
---------

.. list-table::
   :widths: 14 43 43
   :header-rows: 1

   * -
     - ``canary_nvidia``
     - ``canary_amd``
   * - Command
     - ``nvidia-smi --query-gpu=index,uuid,name --format=csv,noheader,nounits``
     - ``amd-smi list --json``
   * - Instance ``id``
     - The ``index`` column
     - The ``gpu`` field
   * - ``properties``
     - ``vendor: nvidia``, ``uuid`` as reported
     - ``vendor: amd``, ``uuid`` with ``GPU-`` prefixed if missing

Instance ids are the hardware's own indices, as strings for NVIDIA and as the
integers ``amd-smi`` reports for AMD.  Elsewhere in the pool, ids are only
Canary's numbering (see :doc:`/concepts/resources`); for discovered GPUs the two
coincide, and that is what makes ``CUDA_VISIBLE_DEVICES=1`` select the second
physical device.

When ``amd-smi`` is missing or finds no GPUs, the AMD module falls back to
parsing ``rocm-smi`` output for ``GPU[N]`` lines.  ``rocm-smi`` reports no
stable UUID there, so the index stands in for both ``id`` and ``uuid``.

Environment
-----------

.. list-table::
   :widths: 14 43 43
   :header-rows: 1

   * -
     - ``canary_nvidia``
     - ``canary_amd``
   * - Variables set
     - ``CUDA_VISIBLE_DEVICES``
     - ``HIP_VISIBLE_DEVICES``, ``ROCR_VISIBLE_DEVICES``, ``CUDA_VISIBLE_DEVICES``
   * - Left alone when
     - ``CUDA_VISIBLE_DEVICES`` is already in ``case.variables``
     - any of the three is already in ``case.variables``
   * - Vendors handled
     - ``nvidia``, ``unknown``, or no vendor
     - ``amd`` and ``rocm``

``case.variables`` holds the environment the job's spec defines (a CTest
``ENVIRONMENT`` property, for example), not the environment ``canary`` was started
in.  A variable exported in the shell is replaced, because the backend sets the
job's variable after the shell's environment has been copied.

The NVIDIA backend claims GPUs with an unknown or empty vendor, which is what
``-r gpus=N`` produces, so with it loaded those jobs get ``CUDA_VISIBLE_DEVICES``
too.  The AMD backend does not claim them.  If a job's GPUs are of mixed vendors,
neither backend sets anything.

The ``CANARY_GPU_IDS`` variable and the ``%(gpu_ids)s`` placeholder are not part
of a backend; the job sets them whenever resources are assigned.

Testing
-------

The tests are in ``src/canary_nvidia/tests`` and ``src/canary_amd/tests``.  To try a
backend on a machine without GPUs, put an executable script that prints the
tool's expected output first on ``PATH``.  ``CANARY_TESTING_GPUS=N`` declares
``N`` GPUs of unknown vendor without any tool.

Limitations
-----------

- Discovery runs the vendor tool on every ``canary`` invocation that loads the
  backend.
- Discovery is local to one node.  On a cluster, the GPUs come from the pool the
  scheduler integration builds, and the backend adds nothing.
- Output parsing follows the tool's current format.  A format change shows up as
  no GPUs found, with the reason only in the debug log (``canary -d``).
- GPU utilization and health are not monitored.
