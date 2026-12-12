.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-commands:

Commands
========

A plugin adds a subcommand by registering a ``canary.CanarySubcommand`` from the
``canary_addcommand`` hook.  :doc:`/automation/extending/commands` walks through a
complete command; this page is the reference for the class.

.. code-block:: python

   import argparse

   import canary

   @canary.hookimpl
   def canary_addcommand(parser: canary.Parser) -> None:
       parser.add_command(MyCommand())

   class MyCommand(canary.CanarySubcommand):
       name = "my-command"
       description = "My custom command"
       group = "reporting"

       def setup_parser(self, parser: canary.Parser) -> None:
           parser.add_argument("input", help="Input file")
           parser.add_argument("-o", "--output", help="Output file")

       def execute(self, args: argparse.Namespace) -> int:
           ...
           return 0

Attributes
----------

``name``
   The subcommand name.  It must not match a built-in command.

``description``
   The one-line help in ``canary --help``.

``epilog``
   Text printed after the options in ``canary NAME --help``.

``group``
   The heading ``canary --help`` lists the command under.  The built-in headings are
   ``discovery``, ``execution``, ``schedulers``, ``results``, ``reporting``,
   ``workspace`` and ``help & configuration``; another name creates a heading after them.
   Commands without a group are listed last, under ``other commands``.

``add_help``
   Whether the command appears in ``canary --help`` (default ``True``).

Methods
-------

``setup_parser(parser)``
   Add arguments with ``parser.add_argument``, which takes the arguments of
   ``argparse``.

``execute(args)``
   Run the command and return its exit code.  The value of each argument is in ``args``,
   named by its destination.

Working with the workspace
--------------------------

.. code-block:: python

   workspace = canary.Workspace.load()      # the workspace found from the cwd
   jobs = workspace.load_jobs()             # the latest result of each job

For a session as a dictionary, with outcome counts, how it ran, and its jobs, use
the query layer:

.. code-block:: python

   from _canary.app import queries

   session = queries.session_document("latest")

Read configuration with ``canary.config.getoption(name)``, and the resource pool with
``canary.config.resource_manager.get_pool()``.

Hooks that extend existing commands
-----------------------------------

``canary_addoption(parser)``
   Add options to ``canary run`` and other commands with ``command="run"``; see
   :doc:`/developer/plugins/configuration`.

``canary_query_subcommand`` and ``canary_query_execute``
   Add a ``canary query`` subcommand.

``canary_fetch_subcommand`` and ``canary_fetch_execute``
   Add an asset ``canary fetch`` can download.

``canary_addendpoint(registry)``
   Add a route to the request server.

``canary_subcommand`` is the older form of ``canary_addcommand``, kept for compatibility.

See also
--------

* :doc:`/automation/extending/commands` for a worked command.
* :doc:`/developer/plugins/hooks` for the hooks.
