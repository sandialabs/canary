.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending:

Extending Canary for a project
==============================

Canary is built from hooks: functions it calls at fixed points in a run, such as when
a job finishes or when the command line is built.  You extend Canary by writing
functions for those hooks in a Python module and telling Canary to load it.  The same
mechanism lets a project record measurements from its output files, add a command or a
report format, and teach Canary to read a new kind of test file.

This chapter covers what a project needs.  The :doc:`developer guide
</developer/plugins/index>` has the complete hook reference and the details of writing a
plugin that other projects install.

:Commands: :ref:`canary runhook <canary-runhook>`, :ref:`canary config <canary-config>`
:Environment: ``CANARY_PLUGINS``
:Configuration: ``plugins`` in :doc:`/reference/configuration`
:See also: :doc:`/writing/canaryconf`, :doc:`/developer/plugins/hooks`

Where the code goes
-------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - You want to
     - Put the hooks in
   * - Record measurements for the jobs in one directory
     - A ``canaryconf.py`` in that directory
   * - Change behavior for every job in the project, or add a session summary
     - ``canaryhooks.py`` in the directory you run ``canary`` from, or a module loaded with ``-p``
   * - Add a command, a ``canary run`` option, or a test-file format
     - A module loaded with ``-p``, ``canaryhooks.py``, or an installed package
   * - Share any of the above between projects
     - An installed package; see :doc:`/automation/extending/plugins`

.. toctree::
   :maxdepth: 1

   /automation/extending/customization
   /automation/extending/plugins
   /automation/extending/commands
   /automation/extending/reports
   /automation/extending/generators
