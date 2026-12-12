.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-command:

Adding a command
================

A plugin adds a ``canary`` subcommand by subclassing ``canary.CanarySubcommand`` and
registering an instance from the ``canary_addcommand`` hook.  This command lists the
slowest jobs of the latest results:

.. literalinclude:: /automation/extending/examples/slowest.py
   :language: python
   :caption: slowest.py
   :lines: 5-

A command's code runs in the process that started it, with the workspace found from the
current directory, so ``canary.Workspace.load()`` opens it.  ``load_jobs()`` returns the
latest result of each job.  The command appears in ``canary --help`` once the plugin is
loaded, and has its own ``--help``:

.. doc-run::
   :before_script: [{"args": "cp -R ${doc_source_dir}/examples ."}, {"args": "canary run examples/study"}]
   :script: [{"args": "canary -p examples/slowest.py slowest -h"}, {"args": "canary -p examples/slowest.py slowest -n 3"}]

Because a command has to exist before Canary parses the command line, load its plugin
with ``-p``, ``canaryhooks.py``, ``CANARY_PLUGINS``, or an entry point; see
:doc:`/automation/extending/plugins`.

The class attributes and methods are:

``name``
   The subcommand name.  Choose one that no built-in command uses.

``description``
   The one-line help shown in ``canary --help``.

``group``
   The heading to list the command under in ``canary --help``.  The built-in headings
   are ``discovery``, ``execution``, ``schedulers``, ``results``, ``reporting``,
   ``workspace`` and ``help & configuration``.  A command without a group is listed under
   ``other commands``.

``setup_parser(parser)``
   Adds the command's arguments to ``parser`` (``parser.add_argument``, as in
   ``argparse``).

``execute(args)``
   Runs the command and returns its exit code.

Options a plugin adds to an existing command, such as ``canary run --csv`` in
:doc:`/automation/extending/reports`, come from the ``canary_addoption`` hook instead.

See also
--------

* :doc:`/developer/plugins/commands` for the command interface in full.
* :doc:`/automation/extending/reports` for a command that writes a report file.
