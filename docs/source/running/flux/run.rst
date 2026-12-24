.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-run:

Running with canary flux run
============================

``canary flux run`` runs jobs inside one Flux allocation, each as a Flux job of its own.

:Commands: :ref:`canary flux run <canary-flux-run>`
:See also: :doc:`/running/flux/resources`, :doc:`/running/flux/timeouts`, :doc:`/running/run`

Run it from a Flux environment (a login node with Flux available, or inside an existing
Flux instance) with the paths you would give ``canary run``:

.. code-block:: console

   canary flux run ./tests

Canary finds and selects jobs as ``canary run`` does, requests an allocation, waits for
it, and then runs the session as ``canary run`` does, inside it.  When the last job
finishes, Canary closes the allocation.  Each job is set up and finished by Canary as
under ``canary run``; only its command runs in the allocation, as
``flux run --nodes=1 --ntasks=1 --cores-per-task=C [--gpus-per-task=G] -- COMMAND``, or,
for a job that needs several nodes, ``flux alloc --nodes=N`` so that the command runs once
on all of them.  The command line is the job's ``command_line`` measurement.  The
command's processes are Flux's, not Canary's, so a job's resource measurements (its
memory and CPU use) are those of the ``flux run`` client.
File formats, parameters, dependencies and results are unchanged.  ``canary flux run``
does not batch.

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
   Pass ``ARG`` to each job's ``flux run`` (or ``flux alloc``).  May be repeated.

``--workers N``
   Run at most ``N`` jobs at a time, as under ``canary run``.  Canary also runs no more at
   once than its pool of the allocation holds.

``--timeout TYPE=T``
   Sets the Flux timeouts described in :doc:`/running/flux/timeouts`.

``--exec-prefix PATH``
   Run each job below ``PATH`` and copy its results back to the session directory, as
   under ``canary run``.  The job is set up where Canary runs, so ``PATH`` must be visible
   at the same path on the allocation's nodes.  The default is ``$CANARY_EXEC_PREFIX``.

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
