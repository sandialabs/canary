.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Multi-Instance GPU (MIG)
========================

NVIDIA Multi-Instance GPU (MIG) splits a supported GPU into isolated *GPU instances* (GIs),
each of which can be further split into *compute instances* (CIs).  CUDA treats a compute
instance together with its parent GPU instance as one CUDA device, called a *MIG device*, with
its own ``MIG-<UUID>``.

``canary_nvidia`` schedules MIG devices as ordinary ``gpus`` resources, so that independent
single-GPU tests can share one physical GPU safely.

.. contents::
   :local:
   :depth: 1

Supported Drivers
-----------------

=====================  ============================================================
Driver branch          Behavior
=====================  ============================================================
< R450                 ``nvidia-smi`` cannot report MIG mode. After confirming the
                       driver branch with ``--query-gpu=driver_version``, Canary
                       uses the historical query; every GPU is a full GPU.
R450 -- R565           GPUs with MIG **disabled** (or without MIG support) are
                       scheduled as full GPUs. GPUs with MIG **enabled** are not
                       scheduled at all, and a warning is logged.
R570 and newer         GPUs with MIG disabled are full GPUs. Every MIG device of a
                       MIG-enabled GPU is a schedulable ``gpus`` resource.
=====================  ============================================================

R570 is the minimum because it is the first branch where one CUDA process can enumerate MIG
devices from more than one GPU instance.  The driver branch is read from
``nvidia-smi --query-gpu=driver_version``.

An ``is not a valid field`` error for ``mig.mode.current`` is not taken as proof that MIG is
unsupported.  Canary uses the historical query only if every GPU's driver is confirmed to be
older than R450; otherwise no GPUs are scheduled.

MIG Discovery
-------------

Discovery runs once, in the parent ``canary`` process, when the resource pool is built.
Child processes receive the resulting pool through the configuration snapshot and never run
``nvidia-smi``.

1. ``nvidia-smi --query-gpu=index,uuid,name,driver_version,mig.mode.current --format=csv,noheader,nounits``
   gives the physical GPUs and the *current* MIG mode of each (``Enabled``, ``Disabled`` or
   ``[N/A]``).  The pending mode is ignored: only the current mode affects what CUDA sees.
2. If no GPU has MIG enabled, discovery stops here.  Ordinary systems run exactly one
   ``nvidia-smi`` command and produce exactly the resource entries earlier Canary versions
   produced.
3. Otherwise ``nvidia-smi -L`` is run to validate the physical inventory on its own: every
   GPU must appear with the same index, MIG UUIDs must be unique, and a GPU reported as
   MIG-disabled must not list MIG devices.  GPUs that fail these checks are not scheduled,
   whatever happens in the next step.  If ``-L`` itself fails, MIG-enabled GPUs are not
   scheduled and MIG-disabled GPUs are kept, because ``--query-gpu`` is the authority for
   their MIG mode.
4. ``nvidia-smi -q -x`` is then run only if some MIG-enabled GPU is still eligible.  It gives
   each MIG device's GPU instance ID and compute instance ID.  The two outputs are joined on
   (parent GPU UUID, MIG device index) and checked for consistency (see
   `Index correspondence`_).  If ``-q -x`` fails, only MIG devices are lost.

``canary_nvidia`` never changes the host's MIG configuration.  It does not enable or disable
MIG mode or create or destroy instances.

Resource Allocation Behavior
----------------------------

A MIG device is registered as:

.. code-block:: yaml

   - id: MIG-c6d4f1ef-42e4-5de3-91c7-45d71c87eb3f
     slots: 1
     properties:
       vendor: nvidia
       uuid: MIG-c6d4f1ef-42e4-5de3-91c7-45d71c87eb3f
       mig: true
       mig_profile: 1g.5gb
       parent_uuid: GPU-5d5ba0d6-d33d-2b2c-524d-9e3d8d2b8a77
       parent_index: "0"
       mig_device_index: 0
       gpu_instance_id: 7
       compute_instance_id: 0
       allocation_group: GPU-5d5ba0d6-d33d-2b2c-524d-9e3d8d2b8a77/gi7

* **Stable, unique IDs.**  The resource ``id`` is the MIG UUID.  MIG device indices restart
  at ``0`` on every physical GPU, so they cannot identify a device; UUIDs can.
* **The physical parent is never scheduled.**  A GPU with MIG enabled contributes only its
  MIG devices.  A GPU with MIG enabled but no instances configured contributes nothing, and
  a warning says so.
* **Normal checkout and checkin.**  MIG devices go through the same ``ResourcePool``
  checkout, transactional rollback and checkin as any other resource, so a device is never
  given to two jobs at once (unless you oversubscribe it) and is returned when the job ends,
  whether the job passed, failed or crashed.
* **Allocation groups.**  All compute instances of one GPU instance share an
  ``allocation_group``.  The core resource pool gives a single job at most one distinct
  device from each allocation group (see below).

Mixed Configurations
--------------------

A workstation can mix MIG-enabled GPUs, MIG-disabled GPUs and GPUs that do not support MIG.
For example, an A100 with two ``3g.20gb`` instances, an L40S and an H100 with MIG disabled
produce four ``gpus`` resources: two MIG devices (IDs ``MIG-...``) and two full GPUs (IDs
``"1"`` and ``"2"``).  Full GPUs keep their ``nvidia-smi`` index as their ID, as before.

CUDA Enumeration Restrictions
-----------------------------

NVIDIA's MIG User Guide describes these CUDA rules (R570 and newer):

* A process can use MIG devices from several GPU instances, but **only one compute instance
  per GPU instance**.  If several compute instances of one GPU instance are visible, CUDA
  uses one of them.
* MIG devices and ordinary GPUs can be visible to the same process.
* CUDA supports at most 64 MIG devices across all GPUs in one process.

Canary enforces the first rule when it schedules work, so it never gives a job devices
that CUDA cannot enumerate together:

* ``accommodates`` and ``checkout`` both honor allocation groups.  ``accommodates`` runs the
  real allocator on a copy of the inventory, so the two give the same answer for the same
  pool state, and a job whose request no GPU-instance layout on the node can satisfy is
  reported as not runnable rather than waiting in the queue.
* Example: an A100 with one ``7g.40gb`` GPU instance split into two ``1c.7g.40gb`` compute
  instances has two MIG devices.  Two single-GPU jobs can run at the same time, one per
  device.  A job that requests ``gpus=2`` is reported as not runnable:
  ``allocation-group/class constraints on node ... cannot be met for gpus``.
* The 64-device limit is enforced per job, not per pool.  MIG devices carry
  ``allocation_class: nvidia-mig`` and ``allocation_class_limit: 64``; one checkout from a
  node takes at most 64 distinct devices of that class.  Every MIG device stays available
  to other jobs, so total capacity is not reduced.  A job may still combine 64 MIG devices
  with full GPUs.
* ``CUDA_VISIBLE_DEVICES`` never lists two compute instances of one GPU instance or more
  than 64 MIG devices.  Only an exclusive job (which receives every device on the node) can
  be allocated more; extra entries are left out with a warning.  The scheduler has already
  checked that the job's *requested* count fits within these rules, so it always sees at
  least as many distinct devices as it asked for.  The only other case of fewer visible
  devices than allocated resources is a documented oversubscription, where one device is
  allocated more than once.

Index correspondence
~~~~~~~~~~~~~~~~~~~~

NVIDIA does not document that the ``Device N`` index of ``nvidia-smi -L`` is the
``<mig_device><index>`` of ``nvidia-smi -q -x``.  NVIDIA's own examples are consistent with it,
but they only show identical profiles, which cannot distinguish a mismatch.  Canary
therefore checks what it can and is conservative where a mismatch would matter:

* A device in a GPU instance with several compute instances must have a compute-instance
  profile such as ``1c.3g.20gb``.  Otherwise the GPU is not scheduled.
* Grouping does not rely on the join.  Compute instances that share a GPU instance always
  have an ``<n>c.`` profile in ``nvidia-smi -L``; a full-instance profile such as ``3g.20gb``
  means the device is alone in its GPU instance.  So when a GPU has two or more ``<n>c.``
  devices, all GPU instances holding them share one allocation group.  Two compute
  instances of one GPU instance can never be given to one job, whatever the index mapping.
  Single-GPU jobs can still use every device; only multi-device jobs get fewer
  combinations.  GPUs without split GPU instances (the common layout) are not affected.

Remaining uncertainty for maintainer review:

* The guard depends on NVIDIA's profile naming convention (an ``<n>c.`` prefix exactly
  when a compute instance is smaller than its GPU instance).  If a future driver names
  profiles differently, the consistency check rejects the GPU rather than mis-grouping it.
* The join still supplies the informational ``gpu_instance_id``, ``compute_instance_id`` and
  group *names*.  These can be wrong if the indices do not correspond; the partition into
  groups stays safe.
* Whether the indices correspond has not been confirmed on hardware (step 6 of the
  validation procedure).  If it is confirmed, the merge of split GPU instances could be
  relaxed.

Runtime Environment
-------------------

``CUDA_VISIBLE_DEVICES`` is set as follows:

* No MIG device in the allocation: unchanged behavior, a list of local GPU indices
  (for example ``0,1``).
* At least one MIG device in the allocation: a list of UUIDs, for every device.  MIG devices
  use their ``MIG-<UUID>`` and full GPUs use their ``GPU-<UUID>``.  Mixing integer indices
  with UUIDs is avoided, because the index of a MIG-enabled parent is not a usable CUDA
  device.

If the test's variables already define ``CUDA_VISIBLE_DEVICES``, Canary leaves it alone, as
before.  Canary does not check that a value you set yourself names usable devices.

Configuration Options
---------------------

``--nvidia-mig=MODE`` (global option; environment variable ``CANARY_NVIDIA_MIG``):

``auto`` (default)
   Schedule MIG devices of MIG-enabled GPUs (driver R570+) and all MIG-disabled GPUs.

``ignore``
   Schedule only GPUs with MIG disabled or unsupported.  MIG-enabled GPUs are skipped
   entirely; they are still never scheduled as full GPUs.

.. code-block:: console

   canary -p canary_nvidia run ./tests                       # MIG-aware (default)
   canary -p canary_nvidia --nvidia-mig=ignore run ./tests   # full GPUs only
   CANARY_NVIDIA_MIG=ignore canary -p canary_nvidia run ./tests

Interaction With Other Resource Options
---------------------------------------

``--resource-pool-file``, ``CANARY_TESTING_GPUS``, HPC batch pools, or any pool that already defines ``gpus``
   Discovery is skipped, as before, and the pool is trusted: Canary does not run
   ``nvidia-smi`` to check it.  A hand-written MIG device (``mig: true`` with ``uuid``,
   ``parent_uuid`` and ``gpu_instance_id``) is given the ``allocation_group`` and
   ``allocation_class`` discovery would set, if missing.  MIG entries with malformed
   GPU-instance metadata or invalid allocation constraints are rejected while loading
   the pool, with an error identifying the entry.  HPC batch pools that describe GPUs
   as plain scheduler counts do not carry MIG metadata, so MIG rules do not apply to them.

``-r gpus=N``
   Replaces the discovered devices with plain indices ``0..N-1``, as before.  Discovery
   records the MIG parents on the node (GPUs with MIG enabled, and GPUs that ``-L`` lists
   with MIG devices even though ``--query-gpu`` reports MIG disabled) (``nvidia_mig_parents`` in the node's
   ``additional_properties``).  If a plain index or UUID in the pool names one of them, GPU
   jobs are reported as not runnable (``GPU 0 on node ... has MIG enabled``), so an
   override cannot hand out a MIG-enabled parent.  CPU-only jobs are unaffected.  Use
   ``--resource-pool-file`` to restrict a MIG system instead.

``--oversubscribe gpus=N`` / ``-r slots_per_gpus=N``
   Multiplies the slots of every MIG device, as for full GPUs.  One job may receive the same
   oversubscribed MIG device more than once; it is listed once in ``CUDA_VISIBLE_DEVICES``.

Multi-node jobs (``-r nodes=N``, HPC pools)
   A job has one ``CUDA_VISIBLE_DEVICES`` value for all of its nodes, but MIG UUIDs are
   different on every node.  When the pool contains MIG devices, multi-node jobs that request
   GPUs are therefore reported as not runnable (``multi-node jobs cannot use NVIDIA MIG
   devices``).  Single-node jobs and multi-node jobs without GPUs are unaffected.
   ``-r nodes=N`` copies the first node, including its MIG devices; discovery is local-node
   only.

AMD GPUs
   ``canary_amd`` is unaffected.  ``canary_nvidia`` still ignores devices whose vendor is
   ``AMD`` or ``ROCM``.

Known Limitations
-----------------

* MIG devices are scheduled only with driver R570 or newer.  Earlier drivers can run one MIG
  device per process, but this is not supported here (see the pull request discussion).
* The parser was checked against two public, genuine ``nvidia-smi -q -x`` captures from
  MIG-enabled A100s (drivers 510.47.03 and 535.54.03, published as test data by the Netdata
  and Telegraf projects).  No public R570+ MIG capture was found, and no capture of ``-L``
  with distinct profiles was found, so the index join is guarded as described in
  `Index correspondence`_ and needs real-hardware confirmation.
* A trusted manual pool (``--resource-pool-file``, ``CANARY_TESTING_GPUS``) is not checked
  against ``nvidia-smi``, so it can name a MIG-enabled parent.
* Changes to the MIG layout during a run are not detected; the pool is built once per run.
* MIG devices are matched to ``nvidia-smi`` GPU indices, not to CUDA ordinals.  Full GPUs in
  allocations without MIG devices still use the ``nvidia-smi`` index, as before; set
  ``CUDA_DEVICE_ORDER=PCI_BUS_ID`` if your CUDA ordering differs.
* Multi-node jobs cannot use MIG devices (see above).
* A GPU whose MIG mode ``nvidia-smi`` reports as something other than ``Enabled``,
  ``Disabled`` or ``N/A`` is not scheduled, and a warning is logged.  Earlier versions
  scheduled it as a full GPU.
* In a hand-written pool, a full GPU without a ``uuid`` property is listed by its ID even
  when the same allocation contains MIG UUIDs.
* The allocator claims each GPU instance with the compute instance that has the most free
  slots.  This is optimal for requests of single-slot items, which is what Canary creates
  for ``gpus=N``.

Troubleshooting
---------------

Show what Canary discovered:

.. code-block:: console

   canary -d -p canary_nvidia config show resource-pool

Compare with the driver's view:

.. code-block:: console

   nvidia-smi --query-gpu=index,uuid,name,driver_version,mig.mode.current --format=csv
   nvidia-smi -L
   nvidia-smi -q -x | grep -E "<uuid>|<index>|gpu_instance_id|compute_instance_id"

Common warnings:

``has MIG enabled but no MIG devices are configured``
   Create GPU and compute instances (``nvidia-smi mig -cgi ... -C``) or disable MIG on that
   GPU.  Canary does not do either for you.

``has MIG enabled but driver ... is older than R570``
   Upgrade the driver, or disable MIG on that GPU to use it as a full GPU.

``MIG discovery failed`` / ``... differ between nvidia-smi -L and nvidia-smi -q -x``
   ``nvidia-smi`` failed or its outputs disagree (for example the layout changed while
   Canary was reading it).  The affected GPUs are left out rather than scheduled unsafely.
   Rerun, and check that the commands above work for the user running Canary.

A ``gpus=N`` test is reported as not runnable with ``allocation-group/class constraints``
   The node has fewer than ``N`` GPU instances (plus full GPUs).  Reduce ``N`` or repartition
   the GPU so each GPU instance has a single compute instance.

Real-Hardware Validation
------------------------

These steps need a Linux host with at least one MIG-capable GPU (A100, A30, H100, H200,
B200 or RTX PRO 6000 Blackwell), driver R570 or newer, CUDA 12.8 or newer, and root access to
configure MIG.  They change the host's MIG layout, so use a host with no other GPU work.

1. Record the starting state:

   .. code-block:: console

      nvidia-smi --query-gpu=index,uuid,name,driver_version,mig.mode.current --format=csv
      nvidia-smi -L

2. Create a layout with two single-CI GPU instances and one GPU instance with two CIs
   (A100-40GB profile IDs shown; use ``nvidia-smi mig -lgip`` and ``-lcip`` on other GPUs):

   .. code-block:: console

      sudo nvidia-smi -i 0 -mig 1
      sudo nvidia-smi mig -i 0 -cgi 19,19 -C           # two 1g.5gb, one CI each
      sudo nvidia-smi mig -i 0 -cgi 9                  # one 3g.20gb, no CI yet
      sudo nvidia-smi mig -i 0 -gi <new-gi-id> -cci 0,0   # two 1c.3g.20gb CIs
      nvidia-smi -L

3. Check discovery.  Expect one ``gpus`` entry per MIG device listed by ``nvidia-smi -L``,
   no entry with ``id: "0"`` or the GPU 0 UUID, and the two ``1c.3g.20gb`` devices sharing an
   ``allocation_group``:

   .. code-block:: console

      canary -d -p canary_nvidia config show resource-pool

4. Create a test that proves which devices CUDA can use (needs ``nvcc``):

   .. code-block:: console

      mkdir mig-check && cd mig-check
      cat > count.cu <<'EOF'
      #include <cstdio>
      #include <cuda_runtime.h>
      int main() {
        int n = 0; cudaError_t e = cudaGetDeviceCount(&n);
        if (e != cudaSuccess) { printf("error %s\n", cudaGetErrorString(e)); return 2; }
        for (int i = 0; i < n; ++i) {
          cudaDeviceProp p; cudaGetDeviceProperties(&p, i);
          printf("device %d: %s SMs=%d\n", i, p.name, p.multiProcessorCount);
        }
        return 0;
      }
      EOF
      nvcc -o count count.cu
      for n in 1 2 3; do cat > gpus$n.pyt <<EOF
      import os, subprocess, sys
      import canary_pyt
      canary_pyt.directives.gpus($n)
      canary_pyt.directives.parameterize("rep", list(range(4)))
      def test():
          print("CUDA_VISIBLE_DEVICES=" + os.environ.get("CUDA_VISIBLE_DEVICES", ""))
          out = subprocess.run([os.path.join("$PWD", "count")], capture_output=True, text=True)
          print(out.stdout)
          n = sum(1 for l in out.stdout.splitlines() if l.startswith("device "))
          return 0 if n == $n else 1
      if __name__ == "__main__":
          sys.exit(test())
      EOF
      done

5. Run it and collect results:

   .. code-block:: console

      canary -p canary_nvidia run --workers 8 .
      canary status
      grep -h "CUDA_VISIBLE_DEVICES\|device " .canary/sessions/*/*/canary-out.txt

   Expected: every job passes, so each job sees exactly the number of devices it requested,
   with ``gpus=3`` jobs using three different GPU instances.  While jobs run,
   ``nvidia-smi`` shows each process on a different MIG device.  The ``gpus=3`` job runs
   only when no other job is using GPU instances it needs.

6. Confirm the ``-L`` / ``-q -x`` index join on a layout with distinct profiles.  For each
   ``Device N`` line of ``nvidia-smi -L``, the profile must match the GPU and compute
   instance reported for ``<index>N</index>`` (compare with ``nvidia-smi mig -lgi`` and
   ``nvidia-smi mig -lci``):

   .. code-block:: console

      nvidia-smi -L
      nvidia-smi -q -x | grep -E "<index>|gpu_instance_id|compute_instance_id"
      nvidia-smi mig -lgi && nvidia-smi mig -lci

7. Check the ignore mode and the parent exclusion:

   .. code-block:: console

      canary -p canary_nvidia --nvidia-mig=ignore config show resource-pool

   GPU 0 must not appear.  Other MIG-disabled GPUs must appear with their indices.

8. Restore the host:

   .. code-block:: console

      sudo nvidia-smi mig -i 0 -dci && sudo nvidia-smi mig -i 0 -dgi
      sudo nvidia-smi -i 0 -mig 0

Send the outputs of steps 1, 3, 5 and 6 with any failure report.
