.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-hpc:

7. Running under a batch scheduler
==================================

On a cluster, ``canary hpc run`` groups jobs into *batches* and submits each
batch to a scheduler such as Slurm, Flux or PBS. The scheduler handles queueing
and node allocation. Canary still handles discovery, dependencies and results,
and every batch's results land in the same workspace and session.

Try it with the shell backend
-----------------------------

The ``shell`` backend runs each batch in a subprocess on the current machine.
Use it only to try batching out. Here the parameterize examples run in two
batches:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary hpc run --backend shell --batch-spec count:2 ./parameterize", "cwd": "examples"}]

``canary hpc run`` takes all of ``canary run``'s options as well. ``canary
status``, ``canary log`` and reruns work as in :doc:`/start/tutorial/results`.

On a real scheduler
-------------------

.. code-block:: console

   canary hpc run --backend slurm --submit-arg=--account=ABC123 --batch-spec duration:30m PATH

``--backend``
  The scheduler: ``slurm``, ``flux``, ``pbs`` or ``shell``. It defaults to
  ``$CANARY_HPC_BACKEND``.

``--batch-spec``
  How to group jobs. ``count:N`` makes ``N`` batches, ``count:max`` one batch
  per job, and ``duration:T`` (the default, ``30m``) batches of about ``T``
  each. ``layout:atomic`` keeps dependent jobs in the same batch.
  ``canary batch help --spec`` explains every key.

``--submit-arg``
  Options passed straight to the scheduler's submit command. Separate several
  with commas.

``canary run --hpc-backend ... --hpc-batch-spec ...`` does the same as
``canary hpc run`` from the ordinary run command.

See also
--------

* :doc:`/running/hpc/run` and :doc:`/running/hpc/batching` for batching options.
* :doc:`/running/hpc/resources` for the resources a scheduler provides.
