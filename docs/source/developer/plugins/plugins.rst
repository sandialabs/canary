.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extensions-plugins:

Plugin loading
==============

Canary is a pipeline of hooks, and core behavior is itself a set of hook
implementations.  A plugin is a Python module whose ``@canary.hookimpl`` functions the
plugin manager (:class:`~_canary.plugins.pluginmanager.CanaryPluginManager`, built on
`pluggy <https://pluggy.readthedocs.io>`_) registers.  This page is about how plugins
are found and loaded, and how they reach worker processes.  :doc:`/developer/plugin-system`
describes the plugin manager and the order of hooks in a run, and
:doc:`/automation/extending/plugins` is the user-level description of the same
mechanisms.

Sources
-------

Canary loads plugins from these sources:

#. The built-in hook modules (``builtin.collect``, ``builtin.generate``,
   ``builtin.select``, ``builtin.launcher``, ``builtin.runtest``,
   ``builtin.resource_pool``, ``builtin.hooks``, and others) and one module per command.
#. Installed packages that declare a ``canary`` entry point.
#. ``CANARY_PLUGINS``, a comma-separated list of names.
#. ``-p NAME`` on the command line, which may be repeated.  ``-p no:NAME`` blocks a
   plugin.
#. ``canaryhooks.py`` in the invocation directory, or an importable ``canaryhooks``
   module.
#. The ``plugins`` list in the configuration, which Canary reads when it loads the
   configuration.

The names in the third through fifth sources are the *bootstrap* plugins.  Canary loads
them before it parses the command line so that they can add commands and options.
Plugins listed in the configuration load afterwards, so they cannot.

A name is an importable module, a ``.py`` file, or a package directory.  A name is
treated as a path if it ends in ``.py`` or contains a path separator, and as a dotted
module name otherwise.  ``-p`` is a global option and goes before the subcommand;
``canary run -p`` is a parameter filter.

``canary config show plugins`` lists the registered plugins and their files.

Registering hooks
-----------------

.. code-block:: python

   import canary

   @canary.hookimpl
   def canary_addoption(parser: canary.Parser) -> None:
       parser.add_argument("--my-option", help="Custom option")

A plugin module can supply only one function per hook name.  To register several
implementations of one hook, register extra plugin objects from ``canary_addconfig``;
see :ref:`registering-extra-plugin-objects`.

Plugins in worker processes and batches
---------------------------------------

Plugins loaded by any source reach every execution context: the parent process, the
worker processes of ``canary run``, and the batches of ``canary hpc run`` and ``canary
flux run``.  Canary serializes its configuration, including the list of loaded plugins,
to a JSON snapshot: once per session in the session's ``config.json``, and in memory
for each worker.  Jobs receive the file's path in ``CANARYCFGFILE``.  A batch
(``python3 -m canary_hpc.exec BATCH_DIR``) or a Flux job (``python3 -m canary_flux.exec
JOB_DIR``) loads the snapshot in its directory, which is a layer over the session's.
Each restores the configuration, including the options of the command that started the
session, so ``canary.config.getoption`` answers there as it does in the parent, and loads
every plugin in it.

Relative paths in the snapshot resolve against the workspace anchor, the directory that
holds ``.canary``, so they mean the same wherever the workspace is mounted.  ``PYTHONPATH``
is forwarded with relative entries made absolute against the invocation directory, so a
module importable in the parent is importable in the child.  A plugin that fails to load
in a child is logged as a warning, and the child continues without it.

Debugging hooks that do not run in a batch
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

If a hook such as ``canary_runtest_finish`` does not seem to run in a batch job:

#. Read the batch log.  Errors loading or calling the plugin are logged at ``ERROR``
   level in the per-batch JSON log: ``canary hpc log BATCH_ID``.
#. Check that the plugin is importable with the batch's ``PYTHONPATH``:
   ``PYTHONPATH=src/hooks python -c "import my_plugin"``.
#. Do not call ``canary.config.pluginmanager.register(...)`` when a module is imported.
   The child rebuilds the plugin manager from the snapshot, and registrations made
   before that finishes are discarded.  Register from ``canary_addconfig``
   instead (:doc:`/developer/plugins/configuration`).
#. Run with ``-d`` and read the JSON log, ``.canary/logs/canary.<batch>.log``, which
   has debug records such as ``canary_runteststart: begin``.

``logger.debug`` calls in hooks run in worker processes during ``canary run``.  They go
to the JSON log, not the terminal, so they do not corrupt the live progress table.  To see
them on the terminal, run the job in one process with ``canary exec JOB_ID``.

See also
--------

* :doc:`/developer/plugins/hooks` for the hook reference.
* :doc:`/developer/plugin-system` for the plugin manager and the hook order of a run.
* :doc:`/concepts/configuration/index` for configuration scopes.
