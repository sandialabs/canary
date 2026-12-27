.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _hpc-batching:

Grouping jobs into batches
==========================

The batch spec decides how many batches a run makes and which jobs share one.  Pass it
with ``--batch-spec`` to ``canary hpc run``.  ``canary batch help --spec`` prints the
syntax Canary accepts; this page follows it.

:Commands: :ref:`canary hpc run <canary-hpc-run>`

Syntax
------

A spec is a comma-separated list of ``key=value`` pairs.  Order does not matter, and a
key you leave out takes its default:

.. code-block:: console

   canary hpc run --backend slurm --batch-spec duration=2h,nodes=any ./tests

Canary also accepts ``key:value`` (``count:4``) and ``layout=atomic`` or ``layout=flat``
in place of ``atomic`` and ``atomic=false``.  Scripts that use those forms keep working.  Anything else, such as an unknown key, is an
error before any job runs.

Batch size
----------

``duration=T``
  Pack jobs into batches that run for about ``T`` each.  ``T`` is a number of seconds
  or a duration such as ``40s``, ``45m``, or ``4h30m30s``.  Canary estimates each job's
  run time from its history, or its timeout when it has none, and simulates how a batch
  would run on the backend's nodes.  This is the default, with ``30m``.

``count=N``
  Make at most ``N`` batches.  Unless the spec is ``atomic``, ``N`` must be at least the number of steps
  in the longest chain of dependencies, since each step needs a batch of its own.  A mesh, solve,
  compare pipeline needs ``count=3`` or more, and with fewer the run stops with ``count=2 is
  insufficient for 3 DAG/resource partitions``.

``count=max``
  Make as many batches as the other settings allow: one job per batch, or, with
  ``atomic``, one group of connected jobs per batch.

``duration`` and ``count`` are mutually exclusive.  ``count=auto`` is no longer
supported; use ``duration``.

Node counts
-----------

``nodes=same``
  Every job in a batch needs the same number of nodes, so each allocation fits its
  jobs exactly.  This is the default with ``duration``.

``nodes=any``
  A batch may hold jobs that need different numbers of nodes.  This is the default with
  ``count`` and with ``atomic``, so that a count limits the batches for the whole suite.

Dependencies
------------

By default, no job depends on another job in the same batch, and a batch may depend on
other batches.  Canary splits a chain of dependent jobs across batches, which run in
order.

``atomic`` changes that.  Canary keeps each group of dependent jobs together in one batch,
so jobs in a batch may depend on each other and no batch depends on another.  Use it when
the scheduler cannot order batches, or when dependent jobs must share an allocation.
``atomic`` needs ``nodes=any``, defaults to ``count=max``, and does not work with
``duration``.  ``atomic=false`` is the default.

.. code-block:: console

   canary hpc run --backend slurm --batch-spec atomic,count=8 ./tests

Examples
--------

.. code-block:: console

   canary hpc run --backend slurm --batch-spec count=4 ./tests           # at most four batches
   canary hpc run --backend slurm --batch-spec count=max ./tests         # one job per batch
   canary hpc run --backend slurm --batch-spec duration=1h ./tests       # batches of about an hour
   canary hpc run --backend slurm --batch-spec atomic,nodes=any ./tests  # dependent jobs together

Invalid combinations
--------------------

Canary rejects these when it parses the spec:

* ``count`` with ``duration``: ``duration not allowed with count``.
* ``atomic`` with ``nodes=same``: ``layout=atomic requires nodes=any``.
* ``atomic`` with ``duration``: ``duration-targeted atomic layout is not supported``.
* ``count=N`` with an explicit ``nodes=same``, when the selected jobs need more than one
  distinct node count.  Use ``nodes=any``, use ``duration``, or select one node count
  first with ``-p 'nodes==N'``.
