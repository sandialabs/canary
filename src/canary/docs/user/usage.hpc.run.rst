.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_hpc-run:

Running tests in a scheduler
============================

``canary hpc run`` runs tests under a workload manager (scheduler) such as
Slurm, Flux or PBS. It groups the selected jobs into *batches* and submits each
batch to the scheduler:

.. code-block:: console

  canary hpc run --backend SCHEDULER [--batch-spec SPEC] [--submit-arg ARGS] [--batch-workers N] [run options] PATHSPEC

``canary hpc run`` takes every :ref:`canary run <canary-run>` option. ``canary
run`` accepts the same batching options as ``--hpc-backend``,
``--hpc-batch-spec``, ``--hpc-submit-arg`` and ``--hpc-batch-workers``.

Batching options
----------------

Batch spec
..........

``--batch-spec SPEC`` controls how jobs are grouped. ``SPEC`` is a
comma-separated list of ``key:value`` pairs:

* ``duration:T``: create batches that run for about ``T`` each (seconds, or
  durations such as ``30m`` and ``2h``).
* ``count:max``: one job per batch.
* ``count:N``: create exactly ``N`` batches.

* ``layout:flat``: no job depends on another job in the same batch, but
  batches may depend on other batches.
* ``layout:atomic``: jobs may depend on jobs in the same batch, and no batch
  depends on another.

* ``nodes:any``: batch jobs without regard to their node count.
* ``nodes:same``: batch only jobs with the same node count together.

The default batch spec is ``duration:30m,nodes:any,layout:flat``. ``canary
batch help --spec`` describes every key.

.. note::

   ``count:N`` and ``duration:T`` are mutually exclusive.

.. note::

   ``count:auto`` is no longer supported. Use ``duration:T`` to target a batch
   runtime.

.. warning::

   ``count:N`` combined with ``nodes:same`` is rejected when the selected jobs
   span more than one distinct node count. Use ``duration:T`` instead, or
   select a single node count first with ``-p 'nodes==N'``.

Scheduler
.........

* ``--backend S``: submit batches to scheduler ``S``. The default is
  ``$CANARY_HPC_BACKEND``.
* ``--submit-arg ARGS``: pass ``ARGS`` to the scheduler's submit command. Commas
  split ``ARGS`` into several options. For example,
  ``--submit-arg="-q debug,-A ABC123"`` passes ``-q debug`` and ``-A ABC123``.
  Repeat the option to add more.

The supported schedulers are:

* ``shell``, which runs each batch in a subprocess of the current shell
* `slurm <https://slurm.schedmd.com/overview.html>`_
* `flux <https://flux-framework.readthedocs.io>`_
* ``pbs``

.. note::

  The ``shell`` scheduler is slow. Use it to run examples on machines without
  a batch scheduler.

Batch concurrency
.................

* ``--workers N``: keep at most ``N`` batches submitted to the scheduler at
  once. The default is 10.
* ``--batch-workers N``: run the jobs inside each batch with at most ``N``
  workers. The default is the same as for ``canary run --workers``.

The ``-b`` shorthand
....................

``-b KEY=VALUE`` is an older shorthand for these options, kept for existing
scripts:

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Shorthand
     - Option
   * - ``-b backend=S`` (or ``scheduler=S``)
     - ``--backend S``
   * - ``-b spec=SPEC``
     - ``--batch-spec SPEC``
   * - ``-b options=ARGS`` (or ``option=ARGS``)
     - ``--submit-arg ARGS``
   * - ``-b workers=N``
     - ``--batch-workers N``

Examples
--------

* Run the canary example suite in 4 batches:

  .. doc-run::
    :before_script: [{"args": "cp -R $examples ."}]
    :script: [{"args": "canary hpc run --workers=1 --backend shell --batch-spec count:4 .", "cwd": "examples", "returns": 14}]

* Run the canary example suite in 4 batches, with the jobs in each batch run
  one at a time:

  .. doc-run::
    :before_script: [{"args": "cp -R $examples ."}]
    :script: [{"args": "canary hpc run --workers=1 --backend shell --batch-spec count:4 --batch-workers 1 .", "cwd": "examples", "returns": 14}]
