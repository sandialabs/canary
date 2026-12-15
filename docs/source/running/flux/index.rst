.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_flux:

Running jobs inside a Flux allocation
=====================================

``canary flux run`` requests one allocation from Flux and submits every selected job
inside it as its own Flux job.  Use it on a system where Flux is the resource manager and
you want each job to be visible to Flux individually.  It runs the ``flux`` command and
does not need Flux's Python bindings.
To pack many jobs into fewer scheduler submissions, use :doc:`/running/hpc/index` with
``--backend=flux`` instead.

:Commands: :ref:`canary flux run <canary-flux-run>`
:See also: :doc:`/running/hpc/index`, :doc:`/concepts/resources`, :doc:`/results/measurements`

.. toctree::
   :maxdepth: 1

   /running/flux/run
   /running/flux/resources
   /running/flux/timeouts
   /running/flux/debugging
