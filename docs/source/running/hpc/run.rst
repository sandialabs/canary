.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_hpc-run:

Running jobs in a scheduler
===========================

``canary hpc run`` runs jobs under a workload manager (scheduler) such as Slurm, Flux
or PBS.  It groups the selected jobs into *batches* and submits each batch to the
scheduler:

.. code-block:: console

  canary hpc run --backend SCHEDULER [--batch-spec SPEC] [--submit-arg ARGS] [--batch-workers N] [run options] PATHSPEC

:Commands: :ref:`canary hpc run <canary-hpc-run>`
:Environment: ``CANARY_HPC_BACKEND``
:See also: :doc:`/running/hpc/batching`, :doc:`/running/hpc/resources`, :doc:`/running/hpc/monitoring`

``canary hpc run`` takes every :ref:`canary run <canary-run>` option except the
resource-pool options (see :doc:`/running/hpc/resources`).

``canary run -b backend=SCHEDULER`` does the same, and ``-b`` takes the other batching options too
(:ref:`hpc-run-b`):

.. code-block:: console

  canary run -b backend=SCHEDULER [-b spec=SPEC] [-b options=ARGS] [-b workers=N] [run options] PATHSPEC

How a run proceeds
------------------

Canary finds and selects jobs as it does for ``canary run``, then forms batches and
writes a directory for each under the session (see :doc:`/running/hpc/batch-workspaces`).
It submits each batch to the scheduler.  When the scheduler starts a batch, Canary runs
inside the allocation and executes only the jobs in that batch, on the resources of that
allocation.  Results go to the session, so ``canary status``, ``canary log`` and reruns
work as they do after a local run.

A job that depends on a job in another batch waits until that batch finishes.

Batching options
----------------

Batch spec
..........

``--batch-spec SPEC`` controls how jobs are grouped.  ``SPEC`` is a comma-separated
list of ``key=value`` pairs.  For example, ``count=4`` makes at most four batches and
``duration=2h,nodes=any`` targets batches of about two hours.  The default is
``duration=30m,nodes=same``.  :doc:`/running/hpc/batching` describes the keys, and
``canary hpc help --spec`` prints the same help.

Scheduler
.........

``--backend S``
  Submit batches to scheduler ``S``.  The default is ``$CANARY_HPC_BACKEND``.

``--submit-arg ARGS``
  Pass ``ARGS`` to the scheduler's submit command.  Commas split ``ARGS`` into several
  options, so ``--submit-arg="-q debug,-A ABC123"`` passes ``-q debug`` and ``-A
  ABC123``.  Repeat the option to add more.  ``$CANARY_HPC_SUBMIT_ARGS`` supplies
  arguments when the option is not given; split it as a shell would, not on commas.

The supported schedulers are:

* ``shell``, which runs each batch in a subprocess of the current shell
* `slurm <https://slurm.schedmd.com/overview.html>`_
* `flux <https://flux-framework.readthedocs.io>`_, as ``flux`` (or ``flux:py``), which
  submits through Flux's Python bindings, or ``flux:sh``, which runs the ``flux`` command
  and checks on each batch every 15 seconds.  The bindings are built for the Python Flux
  was built with: ``flux:py`` needs Canary to run on that Python version, with Flux's
  Python directory (``flux env printenv PYTHONPATH``) on ``PYTHONPATH`` and the ``cffi``
  and ``ply`` packages installed.  ``flux:sh`` works from any Python.
* ``pbs``

Canary sends the submit arguments to the scheduler unchanged, so use that scheduler's
own spelling:

.. code-block:: console

   canary hpc run --backend slurm --submit-arg="-A ABC123,-q debug" ./tests
   canary hpc run --backend pbs --submit-arg="-q workq,-A ABC123" ./tests
   canary hpc run --backend flux --submit-arg="--queue=debug" ./tests

The one exception is the wall-time flag, which Canary reads to size the batch (see
:doc:`/running/hpc/timeouts`).

.. note::

  The ``shell`` scheduler is slow.  Use it to run examples on machines without a batch
  scheduler.

Before you submit, ``canary hpc info [BACKEND]`` prints the backend's description and the
resource pool Canary builds from it.  The backend defaults to ``$CANARY_HPC_BACKEND``.

Batch concurrency
.................

``--workers N``
  Keep at most ``N`` batches submitted to the scheduler at once.  The default is 10.

``--batch-workers N``
  Run the jobs inside each batch with at most ``N`` workers.  The default is the same
  as for ``canary run --workers``.

Other options
.............

``--batch-name TEMPLATE``
  Name the batches in the scheduler.  ``TEMPLATE`` may hold ``{batch_id}``, ``{batch_short_id}``,
  ``{session}``, ``{backend}``, ``{job_count}`` and ``{node_count}``.  The default is
  ``canary.{batch_short_id}``.

``--allow-hyperthreading``
  Count hardware threads as schedulable CPUs on the backend.

``--batch-exact-estimate``
  Refine each batch's runtime estimate by simulating its schedule, which is slow for very large suites.

.. _hpc-run-b:

Batching with ``canary run``
----------------------------

``canary run`` takes each batching option as ``-b KEY=VALUE``.  Repeat ``-b`` to give several.
It submits batches only if ``-b backend=S`` or ``$CANARY_HPC_BACKEND`` names a scheduler:

.. list-table::
   :header-rows: 1
   :widths: 50 50

   * - ``canary run``
     - ``canary hpc run``
   * - ``-b backend=S`` (or ``scheduler=S``)
     - ``--backend S``
   * - ``-b spec=SPEC``
     - ``--batch-spec SPEC``
   * - ``-b options=ARGS`` (or ``option=ARGS``)
     - ``--submit-arg ARGS``
   * - ``-b workers=N``
     - ``--batch-workers N``
   * - ``-b name=TEMPLATE``
     - ``--batch-name TEMPLATE``
   * - ``-b allow_hyperthreading``
     - ``--allow-hyperthreading``
   * - ``-b exact_estimate``
     - ``--batch-exact-estimate``

These two are the same run:

.. code-block:: console

   canary run -b backend=slurm -b spec=count=4 -b options="-A ABC123,-q debug" ./tests
   canary hpc run --backend slurm --batch-spec count=4 --submit-arg="-A ABC123,-q debug" ./tests

Examples
--------

* Run the ``basic`` examples in 2 batches:

  .. doc-run::
    :before_script: [{"args": "cp -R $examples ."}]
    :script: [{"args": "canary hpc run --workers=1 --backend shell --batch-spec count=2 ./basic", "cwd": "examples"}]

* The same, with the jobs in each batch run one at a time:

  .. doc-run::
    :before_script: [{"args": "cp -R $examples ."}]
    :script: [{"args": "canary hpc run --workers=1 --backend shell --batch-spec count=2 --batch-workers 1 ./basic", "cwd": "examples"}]

