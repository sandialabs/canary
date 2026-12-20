.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _running-distributed:

Running jobs on a pool of machines
==================================

``canary dist run`` runs jobs on a pool of machines served by a pool server.  Canary
packs the selected jobs into batches, asks the server for a machine with enough free
CPUs and GPUs for each batch, runs the batch there, and gives the resources back when
the batch finishes.  Use it when you have a set of machines that no scheduler manages
and several people or sessions share.  If a scheduler such as Slurm or Flux manages
the machines, use :doc:`/running/hpc/index` or :doc:`/running/flux/index`.

:Commands: :ref:`canary dist status <canary-dist-status>`, :ref:`canary dist run <canary-dist-run>`
:Environment: ``CANARY_DIST_SERVER_URL``
:See also: :doc:`/running/hpc/index`, :doc:`/concepts/resources`

The pool server
---------------

The server is a separate service that keeps track of the machines, their resources, and
which of them are checked out.  Canary does not start or configure it; it is a client.
Your site tells you the server's URL.  Give it with ``--server-url`` or set it once:

.. code-block:: console

   export CANARY_DIST_SERVER_URL=http://pool.example.com:8080

A URL without a scheme is taken to be ``http://``.  Canary talks to the server with
``curl``, which must be installed, and sends your user and host names with each request.

Looking at the pool
-------------------

``canary dist status`` prints each machine's tags, groups, and how many slots of each
resource type are free:

.. code-block:: console

   $ canary dist status
   Distributed Resource Pool
   ------------------------------------------------------------------------
   Cluster totals: cpus: total=96, free=72 (75%) | gpus: total=8, free=5 (62%)
   ---------------------------------------------------------------------------
   Host: node01
     tags: linux, x86_64
     cpus: total=32, free=32 (100%) | gpus: total=0, free=0 (0%)

   Host: gpu01
     tags: linux, x86_64, a100
     groups: ml
     cpus: total=64, free=40 (62%) | gpus: total=8, free=5 (62%)

   ------------------------------------------------------------------------

Running jobs
------------

Run jobs as you would with ``canary run``; add ``--server-url`` if you did not set the
environment variable:

.. code-block:: console

   $ canary dist run ./tests
   INFO: Connected to distributed pool at http://pool.example.com:8080
   INFO: Generated 6 batches from 41 jobs
   ...

``canary dist run`` accepts the options of :ref:`canary run <canary-run>`.  Here
``--workers N`` limits how many batches run at once.  The remaining options are specific
to the pool:

``--tags TAGS``
   Use only machines that have every tag in the comma-separated list, such as
   ``--tags linux,a100``.
``--batch-width N``
   The CPUs available to a batch.  The default is 8.  Jobs are packed so that a batch
   fits in this width, and every batch asks the server for at least this many CPUs.
``--batch-count N``, ``--batch-duration T``
   Form ``N`` batches, or batches of about ``T`` each.  Give at most one.  The default
   is batches of about ten minutes.
``--batch-exact-estimate``
   Refine each batch's runtime estimate with a simulation of the batch.  This is slower
   for large suites.
``-E, --export VARS``
   Environment variables to send to the remote machine.  By default none are sent.
   ``--export=NAME`` sends your current value of ``NAME``, ``--export=NAME=value`` sets
   it, and ``--export=ALL`` sends everything except shell internals and variables whose
   names look like credentials.  Name a credential explicitly to send it.

Only machines that are online and match the tags are considered.  Canary selects the jobs
as usual and then masks those the pool cannot run: a job that needs more than one node,
and a job that needs more CPUs than ``--batch-width``.  Masked jobs are reported as
such and are not run.

The batch is the unit of checkout.  It asks for ``--batch-width`` CPUs and the largest
count of each other resource any of its jobs needs, the server picks one machine, and all
the batch's jobs run there.  The checkout is held for the batch's queue timeout plus twice
its time limit, times the timeout multiplier (``--timeout multiplier=X``), then released
by the server if Canary has not given it back.  A batch is a
job of the session: ``canary info -s SESSION`` lists the batches with the jobs each ran, and ``canary status``,
``canary log`` and ``canary query -j`` take a batch's id (``dist-3f2a91c``).

How a batch runs
----------------

On the machine the server chose, over ``ssh``, the batch runs
``python3 -m canary_dist.exec DIR``, which runs the batch's jobs in a new session with
the resources that were checked out.  ``DIR`` is the batch's directory under the session
directory, so that directory must be visible at the same path on the remote machines, for
example on a shared filesystem.  Run the same command to run a batch again by hand; it
takes everything from ``DIR``, the environment the batch runs with included.

Limitations
-----------

- Jobs run on one machine; multi-node jobs are not supported.
- The server decides which machine gets a batch.  Canary's own check that a job fits
  the pool is an estimate from the counts it read at the start.
- Machines have groups, shown by ``canary dist status``, but Canary does not yet filter
  machines by group; select with tags.
- Environment is not carried to the remote machine unless you ``--export`` it.
