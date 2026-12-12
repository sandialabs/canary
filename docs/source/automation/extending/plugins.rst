.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-plugins:

Loading plugins
===============

A plugin is a Python module that defines hook functions.  Canary loads the plugins you
name, in the main process and in every worker process and scheduler batch that runs your
jobs.  This page lists the ways to name one and when to use each.

:Environment: ``CANARY_PLUGINS``
:Configuration: ``plugins`` in :doc:`/reference/configuration`
:See also: :doc:`/automation/extending/customization`, :doc:`/developer/plugins/plugins`

Ways to load a plugin
---------------------

``canaryhooks.py``
   A file with this name in the directory you run ``canary`` from, or an importable
   module of this name, is loaded on every run.  Use it for hooks that belong to one
   project.

``-p NAME``
   ``canary -p NAME run .`` loads ``NAME`` for one command.  ``NAME`` is an importable
   module, a ``.py`` file, or a package directory.  ``-p`` is global, so it comes
   before the subcommand; ``canary run -p`` is the parameter filter.  Repeat it to load
   several plugins.

``CANARY_PLUGINS``
   A comma-separated list of the same names, for a shell or job script that should load
   plugins on every ``canary`` command: ``CANARY_PLUGINS=mysite.hooks,./extra.py``.

Entry points
   A package that declares a ``canary`` entry point is loaded whenever it is installed
   in the environment Canary runs from:

   .. code-block:: toml

      [project.entry-points.canary]
      mysite = "mysite.canary_hooks"

``plugins`` in a configuration file
   The ``plugins`` setting is a list of the same names.  It lives in a configuration
   file (see :doc:`/concepts/configuration/index`), so it follows the workspace or the
   user rather than one command:

   .. code-block:: yaml

      canary:
        plugins:
        - mysite.hooks

All of these can add hooks for jobs and sessions.  Only ``canaryhooks.py``, ``-p``,
``CANARY_PLUGINS``, and entry points can add commands and ``canary run`` options, because
Canary builds the command line before it reads the configuration.

Check what is loaded
--------------------

.. code-block:: console

   canary config show plugins

lists every loaded plugin and the file it came from.  If a hook does not run, check
here first, then check that the function name matches the hook exactly.

Block a plugin
--------------

Prefix a name with ``no:`` to keep a plugin from loading:

.. code-block:: console

   canary -p no:mysite.hooks run .
   CANARY_PLUGINS=no:mysite.hooks canary run .

Plugins in worker processes
---------------------------

Canary saves the configuration, including the list of loaded plugins, with each
session, and every worker process and scheduler batch restores it and loads the same
plugins.  A plugin loaded from a file must be found the same way there: relative paths
resolve against the directory you ran from, and a module must be importable, so keep its
directory on ``PYTHONPATH``.  If a plugin fails to load in a batch, Canary logs a warning
and runs the batch without it; look in the batch log (``canary hpc log BATCH_ID``) if a
hook seems not to run under a scheduler.

Examples
--------

Skip jobs named in an exclusion list:

.. code-block:: python

   import canary

   EXCLUDED = {"flaky_mesh_test"}

   @canary.hookimpl
   def canary_select_modifyitems(selector: canary.Selector) -> None:
       for spec in selector.specs:
           if spec.name in EXCLUDED:
               spec.mask = canary.Mask.masked("excluded: see issue 123")

Add an option to ``canary run`` that sets an environment variable for every job:

.. code-block:: python

   import canary

   @canary.hookimpl
   def canary_addoption(parser: canary.Parser) -> None:
       parser.add_argument(
           "--coverage", action="store_true", default=False, command="run",
           help="Write LLVM coverage data for each job",
       )

   @canary.hookimpl
   def canary_select_modifyitems(selector: canary.Selector) -> None:
       if not canary.config.getoption("coverage"):
           return
       for spec in selector.specs:
           if not spec.mask:
               spec.environment["LLVM_PROFILE_FILE"] = f"{spec.name}.profraw"

See also
--------

* :doc:`/developer/plugins/plugins` for how plugins are discovered and registered.
* :doc:`/developer/plugins/hooks` for the hook reference.
