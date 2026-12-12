.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extensions:

Writing plugins
===============

Canary's features beyond the core (``.pyt`` and ``.vvt`` support, CTest, the scheduler
backends, the report formats) are plugins: each is a ``canary_*`` package that registers
hook implementations with Canary's plugin manager.  A third-party plugin uses the same
hooks.  These pages are the reference for writing one.

To add a hook or two to a single project, :doc:`/automation/extending/index` is the
shorter path.

.. toctree::
   :maxdepth: 1

   /developer/plugins/authoring
   /developer/plugins/plugins
   /developer/plugins/hooks
   /developer/plugins/configuration
   /developer/plugins/resources
   /developer/plugins/generators
   /developer/plugins/commands
   /developer/plugins/reporters
   /developer/plugins/measurements
   /developer/plugins/docs
