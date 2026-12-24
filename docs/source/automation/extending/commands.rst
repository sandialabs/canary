.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-command:

Adding a command
================

A plugin adds a ``canary`` subcommand by subclassing ``canary.CanarySubcommand`` and
registering an instance from the ``canary_addcommand`` hook.

:See also: :doc:`/developer/plugins/commands`, :doc:`/automation/extending/plugins`, :doc:`/automation/extending/reports`

This command lists the slowest jobs of the latest results:

.. literalinclude:: /examples/plugins/slowest.py
   :language: python
   :caption: slowest.py
   :lines: 5-

A command's code runs in the process that started it, with the workspace found from the
current directory, so ``canary.Workspace.load()`` opens it.  ``load_jobs()`` returns the
latest result of each job.  The command appears in ``canary --help`` once the plugin is
loaded, and has its own ``--help``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run examples/canaryconf/study"}]
   :script: [{"args": "canary -p examples/plugins/slowest.py slowest -h"}, {"args": "canary -p examples/plugins/slowest.py slowest -n 3"}]

Because a command has to exist before Canary parses the command line, load its plugin
with ``-p``, ``canaryhooks.py``, ``CANARY_PLUGINS``, or an entry point; see
:doc:`/automation/extending/plugins`.

``name`` and ``description`` are what ``canary --help`` shows, ``setup_parser`` adds the
command's arguments, and ``execute`` runs it and returns its exit code.
:doc:`/developer/plugins/commands` lists the other attributes, such as the heading the command
is listed under.

Options a plugin adds to an existing command, such as ``canary run --csv`` in
:doc:`/automation/extending/reports`, come from the ``canary_addoption`` hook instead.
