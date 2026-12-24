.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extensions:

Writing plugins
===============

Canary's features beyond the core (``.pyt`` and ``.vvt`` support, CTest, the scheduler
backends, the report formats) are plugins: each is a ``canary_*`` package that registers
hook implementations with Canary's plugin manager.  A third-party plugin uses the same
hooks.

These pages are the reference: every hook, and the interfaces of generators, commands and
reporters.  :doc:`/automation/extending/index` is the guide, with a worked example of each and
the ways to load a plugin.  Start there.

.. toctree::
   :maxdepth: 1

   /developer/plugins/authoring
   /developer/plugins/hooks
   /developer/plugins/configuration
   /developer/plugins/resources
   /developer/plugins/generators
   /developer/plugins/commands
   /developer/plugins/reporters
   /developer/plugins/measurements
   /developer/plugins/docs
