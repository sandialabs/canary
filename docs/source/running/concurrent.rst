.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _running-concurrent:

Running several sessions at once
================================

Several ``canary run`` or ``canary hpc run`` sessions can use one workspace at the same time,
from one machine or from several that share the filesystem.  Use this to start more jobs while a
long session is running.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary status <canary-status>`
:See also: :doc:`/concepts/sessions`, :doc:`/concepts/resources`

.. code-block:: console

   # terminal 1
   canary run analysis/

   # terminal 2, possibly on another machine
   canary -C /path/to/workspace run more_analysis/

Each session reports its own jobs, and ``canary status`` shows the results of all of them.

Sessions on one machine do not know about each other's jobs, so together they can use more CPUs
and GPUs than it has.  Limit each one, for example with ``--workers``.
