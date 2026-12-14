.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-run:

Running with canary flux run
============================

Run it from a Flux environment (a login node with Flux available, or inside an existing
Flux instance) with the paths you would give ``canary run``:

.. code-block:: console

   canary flux run ./tests

Canary collects and selects jobs as ``canary run`` does, requests an allocation, waits for
it, and then submits each runnable job inside it.  When the last job finishes, Canary
closes the allocation.  Dependencies are honored: a job is submitted when the jobs it
depends on have finished, and a job whose dependency did not pass is marked blocked
without being submitted.  Among the jobs that are ready, those needing more CPUs are
submitted first.

Each job is submitted as ``python3 -m canary_flux.exec JOB_DIR``, which runs that one job
in the session that submitted it.  The job is the same job as under ``canary run``, so file formats,
parameters, and results are unchanged.  ``canary flux run`` does not batch.

Options
-------

``canary flux run`` accepts the options of :ref:`canary run <canary-run>` (selection,
``--fail-fast``, ``--view``, and so on) and these:

``--nodes N``
   Minimum number of nodes to request.  The default is the number of nodes the Flux
   backend reports.

``--alloc-arg ARG``
   Pass ``ARG`` to the allocation request.  May be repeated.

``--submit-arg ARG``
   Pass ``ARG`` to the submission of each job.  May be repeated.

``--workers N``
   Submit at most ``N`` jobs at a time.  Without it, every ready job is submitted at once
   and Flux decides when each runs.

``--timeout TYPE=T``
   Sets the Flux timeouts described in :doc:`/running/flux/timeouts`.

``--exec-prefix PATH``
   Run each job below ``PATH`` on the node that runs it and copy its results back to the
   session directory.  The default is ``$CANARY_EXEC_PREFIX``.

.. code-block:: console

   canary flux run --nodes 4 --workers 16 ./tests
   canary flux run --alloc-arg="--queue=batch" --submit-arg="--setattr=system.bank=abc" ./tests
   canary flux run --timeout queue=30m --timeout allocation=2h -k fast ./tests

Limitations
-----------

- Flux must be the resource manager.  Canary reaches it through the same backend layer
  that ``canary hpc run --backend=flux`` uses, and ``canary flux run`` fails if that
  backend is unavailable.
- The resource pool comes from Flux.  ``-r``, ``--resource-pool-file`` and
  ``--oversubscribe`` are not accepted (see :doc:`/running/flux/resources`).
- There is no batching, so a suite of many short jobs makes many Flux submissions.
- One allocation serves the whole session.  When it ends, running jobs end with it.
