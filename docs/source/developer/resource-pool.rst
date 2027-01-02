.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-resource-pool:

The resource pool and the queue
===============================

Canary starts a job only when the resources it asks for are free, and it
starts the largest jobs first. Two objects do this, both owned by the parent
process:

* :class:`~_canary.resource_pool.rpool.ResourcePool` records which resource
  instances exist on each node and which are checked out.
* :class:`~_canary.execution.queue.ResourceQueue` orders the pending jobs and
  hands the executor the next job that can start now.

The pool
--------

The pool is a list of nodes. Each node maps a resource type to instances, and
each instance has an ``id`` and a number of ``slots``:

.. code-block:: yaml

   resource_pool:
     allow_multinode: true
     nodes:
     - id: node-0
       resources:
         cpus: [{id: "0", slots: 1}, {id: "1", slots: 1}]
         gpus: [{id: "0", slots: 2}]

Resource IDs are local to their node. A checked-out instance carries its
node's ID, as in ``{"node": "node-0", "id": "0", "slots": 1}``.

Building the pool
~~~~~~~~~~~~~~~~~

``config.resource_manager``
(:class:`~_canary.resource_pool.manager.ResourceManager`) builds the pool
lazily, on first use, with ``make_resource_pool``:

#. ``canary_resource_pool_fill`` is a ``firstresult`` hook that returns the
   pool data. The built-in ``fill_requested_pool`` (``tryfirst``) returns the
   pool ``-r``/``--resource-pool`` and ``--enable-hyperthreads`` request (one
   local node, ``-r nodes=N`` of them, or ``-r file=PATH``), else the pool the
   ``resource_pool`` configuration section defines. Plugins that know the
   machine, such as an HPC backend, come next; a plugin whose pool must be its
   own (``canary hpc run``) is not ``tryfirst``, and refuses a pool without its
   mark in ``additional_properties``. The local probe
   (``fill_default_node_local_pool``, ``trylast``) runs last and gives one node
   with the machine's physical cores.
#. The data is validated against ``resource_pool_schema``. A node whose ``id``
   is a list of ids stands for one identical node per id.
#. ``canary_resource_pool_update`` lets plugins add to or change the pool.
   ``canary_amd`` and ``canary_nvidia`` add the GPUs they discover to a
   single-node pool without GPUs. ``--oversubscribe``
   (``_canary.resource_pool.hooks``, ``trylast``) multiplies slots,
   those of instances other plugins added included.

``-r``, ``--enable-hyperthreads`` and ``--oversubscribe`` are options that only
their plugins read; they are not configuration. ``ResourcePool.getstate`` saves
each run of identical consecutive nodes as one entry listing their ids.

Child processes do not probe again. The broker gets the manager's state in their
configuration snapshot (``snapshot`` and ``load_snapshot``). The session's
``config.json`` holds the built pool as its ``resource_pool``, so a process that
loads it (a job's nested ``canary``, a batch) builds the same pool from the
configuration; a batch's layer narrows it to the batch's nodes.

Requests and placement
~~~~~~~~~~~~~~~~~~~~~~

``Job.required_resources()`` turns a job's resource parameters into a list of
:class:`~_canary.resource_pool.rpool.NodeRequest` objects, one per node. A job
asks for one CPU unless its ``cpus`` parameter says otherwise. A job with
``nodes > 1`` asks for that many whole nodes, and its other resource counts
are per node.

``ResourcePool.checkout`` places the requests with ``_place_node_requests``.
It places the largest node request first, each on a different node. For each
request it picks the node with the most capacity left over afterwards
(``Node.score``: the root of the sum of the squared free slots that would
remain). This spreads jobs across nodes and leaves room for large requests
later. The checkout is transactional: if one node fails, the nodes already
taken are checked back in. ``checkin`` returns the slots when the job ends.

``accommodates`` answers whether a request could *ever* fit in the pool. The
runtime selector's ``ResourceCapacityRule`` uses it to drop jobs that never
fit before the session starts. ``checkout`` answers whether the request fits
*now*, and raises ``ResourceUnavailable`` when it does not.

The queue
---------

``default_runtests`` puts every runnable job of the session into a
``ResourceQueue``. The queue is a heap of ``HeapSlot`` entries ordered by
``cost``. The executor calls ``get()`` whenever fewer than
``max_workers`` jobs run:

* Each entry is popped in cost order. An entry is *deferred* (pushed back
  after the call) in these cases:

  * an exclusive job is running and this is a different job;
  * this job is exclusive and other jobs are running;
  * its dependencies have not finished (``is_ready``); or
  * ``rpool.checkout`` raises ``ResourceUnavailable``.

* A job whose dependencies can never be satisfied (``is_runnable`` is false)
  leaves the queue with the status its readiness check set, such as blocked.
* The first entry that passes every check gets its resources assigned
  (``job.assign_resources``), is marked busy and is returned.
* If every entry was deferred, ``get`` raises ``Busy``. The executor waits
  and asks again. ``Busy`` with no job in flight means nothing can ever run,
  so the executor marks the remaining jobs blocked. If the heap is empty,
  ``get`` raises ``Empty`` and the executor drains the running jobs.

``done(job)`` checks the job's resources back in, which can unblock deferred
jobs on the next ``get``.

Because ``get`` walks the heap in cost order and takes the first job that
fits, a job that does not fit yet never holds up smaller jobs behind it. They
backfill the free resources until the large job can start.

Largest job first
-----------------

The cost of a job is minus its *size*, so the heap pops the largest job
first. ``ResourceQueue._cost_cohort`` measures size along two axes, the
fraction of the machine's CPUs the job needs and its expected runtime:

.. math::

   \mathrm{size}_j = \sqrt{\left(\frac{c_j}{W}\right)^2 + \left(\frac{t_j}{S}\right)^2},
   \qquad
   S = \max\left(\frac{\sum_k c_k t_k}{W},\ \max_k t_k\right)

where :math:`c_j` is the job's CPU count, :math:`t_j` its estimated runtime,
and :math:`W` the number of CPUs in the pool. :math:`S` is the session's
shortest possible length: the total CPU time divided over all CPUs, or the
longest job if that is longer. Dividing by :math:`S` puts runtime on the same
0-to-1 scale as CPU width.

Starting large jobs first shortens the session. A long or wide job started
last leaves the machine mostly idle while it finishes, but started first it
runs alongside many small jobs. Small jobs then fill the gaps around it.

Runtime estimates
~~~~~~~~~~~~~~~~~

:func:`~_canary.history.estimate.estimate_runtime` estimates from the job's
history in the workspace's
:class:`~_canary.history.store.HistoryStore`. The estimate is
``mean + 0.5 * max(std, 0.1 * mean)``, which is deliberately pessimistic. A
job with no history is estimated at 75% of its timeout. A suite's ordering
therefore improves after its first run.

Cohorts
~~~~~~~

Costs are computed per *cohort*, which is the set of jobs ``put`` between two
calls to ``get``. The cost is the tuple ``(cohort, -size)``. Jobs added to a
running queue, such as jobs created at run time, are scheduled after every job
already queued, and by size among themselves. Costs inside a cohort are
relative, so adding jobs never reorders the ones already there.

Batches
~~~~~~~

A batch is a launching job in the core queue, costed like any job.  An HPC batch
takes one CPU of the session's pool; a distributed batch checks out of the pool
server (``canary_dist.adapter``, passed to ``default_runtests`` as the pool) one
host with the batch's width in CPUs and as many of each other resource as its
largest job needs.  The queue asks such a pool for a lease of the job's hard
limit (``Job.resource_checkout_timeout``) and checks the whole allocation,
metadata included, back in.  Inside each batch, the session the batch launches
orders its jobs with the core queue.

See also
--------

* :doc:`/developer/executor` for how jobs from ``get()`` run.
* :doc:`/concepts/resources` for configuring the pool.
