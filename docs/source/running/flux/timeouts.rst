.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _flux-timeouts:

Timeouts and timing
===================

A Flux run can run out of time while it waits for the allocation, and while it runs in it.

:Commands: :ref:`canary flux run <canary-flux-run>`
:Configuration: :ref:`timeout <config-timeout>`
:See also: :doc:`/running/timeouts`

Timeouts
--------

These timeouts apply to a Flux run.

Queue timeout
   ``--timeout queue=T`` is the longest Canary waits for the allocation to be granted.
   The default is 4 hours.  If it expires the run fails.

Allocation time limit
   The walltime requested for the allocation.  Canary rounds it up to whole minutes and
   passes it to Flux as ``--time-limit``.  It is the first of these that is set:

   1. ``--timeout allocation=T``
   2. a ``--time-limit`` (or ``-t``) given with ``--alloc-arg``, in Flux's own format: a number
      of minutes, or a number with one unit (``90s``, ``30m``, ``1.5h``, ``2d``; not ``1h30m``)
   3. ``--timeout session=T``, unless it is ``-1``, the default
   4. one hour

   ``--timeout allocation=inf``, or ``--alloc-arg`` with ``--time-limit=0`` or
   ``--time-limit=inf``, asks Flux for no limit, though a site's default limit, if it has one,
   then applies.  A site can also set a maximum; Flux rejects a request above it.

Job timeout
   Each job's timeout, as under ``canary run`` (the ``timeout`` directive and
   ``--timeout TYPE=T`` for keywords, ``multiplier`` and ``all``).  Canary times the job
   out and reports it ``TIMEOUT``; its Flux job is given 60 seconds more, so that Flux ends
   it only if Canary could not.

``T`` is a duration such as ``90`` (seconds), ``30m``, ``2h`` or ``1h30m``.

.. code-block:: console

   canary flux run --timeout queue=30m --timeout allocation=4h ./tests

Set the allocation time limit longer than the work you expect.  A job is given no more
time than the allocation has left, and a job not started before it ends is ``cancelled``
with the reason "Flux allocation expired", which adds 16 to the exit code.
