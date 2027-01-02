.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-plugins:

Plugin orchestration
====================

Canary is a pipeline of `pluggy <https://pluggy.readthedocs.io>`_ hooks. Core
behavior is itself a set of hook implementations: collection, generation,
launching, the default ``canary_runtests``, the resource pool and the
reporters. A plugin changes Canary by implementing the same hooks. The hook
specs are in :mod:`_canary.plugins.hookspec`, and the manager is
:class:`~_canary.plugins.pluginmanager.CanaryPluginManager`.

Loading order
-------------

``CanaryPluginManager.factory`` builds the manager when ``config`` is first
used:

#. **Built-ins** (``register_builtins``). Every CLI command module is
   registered as ``command.<name>``. The core hook modules
   are registered as ``builtin.<name>``: ``collect``, ``generate``, ``launcher``,
   ``runtest``, ``resource_pool``, ``select``, ``hooks``,
   ``user_execspace`` and ``api``.
#. **Installed plugins.** These are the ``canary`` entry points
   (``load_setuptools_entrypoints``). Canary's own ``canary_*`` packages are
   loaded this way.
#. **The developer plugin.** In an editable git checkout, ``dev/`` (the
   ``canary pre-commit`` command) is loaded.

Then :func:`_canary.app.lifecycle.load`, the first step of ``app.bootstrap``, adds
the *bootstrap* plugins.  The command line calls it before it parses the command line,
so that they can add subcommands (``config.get_bootstrap_plugin_specs``):

#. ``CANARY_PLUGINS``, a list of modules from the environment;
#. ``-p NAME`` from the command line (``-p no:NAME`` blocks a plugin); and
#. ``canaryhooks.py``, loaded automatically if it is in the invocation
   directory or importable.

Plugins listed under ``plugins`` in persisted configuration are loaded when
that configuration loads (``Config._load_plugins_from_data``). Such
configuration includes the workspace ``config.json`` and the configuration
snapshot a child process receives. The broker, HPC batches and server workers
therefore run with the same plugins as the process that started them.

A ``canaryconf.py`` (:ref:`user-canaryconf`) is registered as
``canaryconf:<path>`` by :func:`_canary.plugins.canaryconf.load_for_spec` when a job
under it is built (``Job.__init__``) or starts in its process (``JobExecutor``).  It is not
in the snapshot: each process finds it from the job's path.  Its hookimpls that take
``case`` are wrapped to do nothing for jobs outside its directory.

``user_hook_modules()`` in :mod:`_canary.execution.runtest` lists the
user-supplied modules a run loaded, and what canary logged for the session (``canary log SESSION``) lists them.

Plugins in job processes and batches
------------------------------------

Plugins loaded by any source reach every execution context: the parent process, the
job processes of ``canary run``, and the batches of ``canary hpc run``.  Canary
serializes its configuration, including the list of loaded plugins, to a JSON snapshot:
once per session in the session's ``config.json``, and in memory for the broker, from
which each job's process is forked.  Jobs
receive the file's path in ``CANARYCFGFILE``.  A batch (``python3 -m canary_hpc.exec
BATCH_DIR``) loads the snapshot in its directory, which is a layer over the session's.
It restores the configuration, including the options of the command that started the
session, so ``canary.config.getoption`` answers there as it does in the parent, and loads
every plugin in it.

Relative paths in the snapshot resolve against the workspace anchor, the directory that
holds ``.canary``, so they mean the same wherever the workspace is mounted.  ``PYTHONPATH``
is forwarded with relative entries made absolute against the invocation directory, so a
module importable in the parent is importable in the child.  A plugin that fails to load
in a child is logged as a warning, and the child continues without it.

.. _plugins-in-batches:

Debugging hooks that do not run in a batch
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

If a hook such as ``canary_runtest_finish`` does not seem to run in a batch job:

#. Read the batch log.  Errors loading or calling the plugin are logged at ``ERROR``
   level in the batch's JSON log, ``canary-events.log``: ``canary log SESSION`` prints it
   for the session the batch launched.
#. Check that the plugin is importable with the batch's ``PYTHONPATH``:
   ``PYTHONPATH=src/hooks python -c "import my_plugin"``.
#. Do not call ``canary.config.pluginmanager.register(...)`` when a module is imported.
   The child rebuilds the plugin manager from the snapshot, and registrations made
   before that finishes are discarded.  Register from ``canary_addconfig``
   instead (:doc:`/developer/plugins/configuration`).
#. Run with ``-d`` and print the batch's JSON log with ``canary log SESSION`` (the session
   the batch launched);
   it has debug records such as ``canary_runtest_start: begin``.

``logger.debug`` calls in hooks run in job processes during ``canary run``.  They go
to the JSON log, not the terminal, so they do not corrupt the live progress table.
``canary log SESSION`` prints them.

Hook order in a run
-------------------

``canary run`` calls the hooks in this order. Indented hooks run once per
item: per generator, per spec or per job.

.. code-block:: text

   canary_addhooks                        add plugin-defined hookspecs
   canary_addcommand, canary_addoption    build the parser (main.main)
   canary_cmdline_parse, canary_cmdline_modifyargs
   canary_addconfig, canary_configure     configuration is ready
   --- app.run -----------------------------------------------------------
   canary_resolve_pathspec                each pathspec item; the rest are tags or spec IDs
   --- Engine.collect ----------------------------------------------------
   canary_collect_start                   register generators (collector.add_generator)
     canary_generator / canary_testcase_generator
     canary_generate_start, canary_generate_modifyitems, canary_generate_report
   canary_collect_modifyitems, canary_collect_report
   --- selection ---------------------------------------------------------
   canary_select_start, canary_select_modifyitems, canary_select_report
   --- Engine.prepare ----------------------------------------------------
   canary_rtselect_start, canary_rtselect_modifyitems, canary_rtselect_report
   canary_resource_pool_fill, canary_resource_pool_update   (first use of the pool)
   canary_session_jobs                    the jobs a root session runs (a backend's batches)
   canary_session_start
   --- Engine.execute -> execution.runtest.canary_runtests ---------------
   canary_runtests_start
   canary_runtests                        a backend; default_runtests is trylast
     canary_runtest_launcher              choose how the job's command is launched
     canary_runtest_start                 stage the working directory, job.setup()
     canary_runtest                       job.run()
     canary_runtest_finish                job.finish(), plugin post-processing
   canary_runtests_finish
   canary_session_finish                  console summary, report plugins' files
   canary_finish                          lifecycle.shutdown; not in a batch or job helper

Per-job hooks run in the job's own process (see :doc:`/developer/executor`). Results
reach the parent only through the job's events and its saved lock file.
Session hooks run in the parent, and only for a root session: one no batch launched
(``Session.parent`` is ``None``).

Hook conventions
----------------

* ``firstresult`` hooks stop at the first implementation that returns a value
  other than ``None``. Examples are ``canary_runtests``,
  ``canary_resource_pool_fill`` and ``canary_runtest_launcher``. To replace
  the default, a plugin returns a value. Canary registers its own defaults
  ``trylast`` so that a plugin's implementation runs first.
* *Wrapper* hookimpls (``wrapper=True``) surround the other implementations.
  ``plugins/hooks.py`` uses wrappers to route ``canary_addoption`` arguments
  into the plugin argument group and to add legacy ``canary_subcommand``
  commands.
* Options a plugin adds with ``canary_addoption`` are read with
  ``config.getoption(dest)``. The options of core commands reach the same
  store through ``app.options.install`` (see :doc:`/developer/architecture`).
* ``canary_addendpoint`` and ``canary_addcommand`` register API endpoints and
  CLI commands. Import heavy modules inside the hookimpl, so that ordinary
  commands stay fast.

Replacing the backend
---------------------

The HPC plugin implements ``canary_session_jobs``. It groups the jobs of a root
session into batches and returns a launching job for each (``JobSpec.launches``), whose id is the
backend's name and the sha256 of its jobs' sorted ids (``slurm-3f2a91c…``), which keeps
its jobs in its ``hpc`` attributes and waits after the batches it depends on. Core runs those jobs
with its own executor, and the plugin's ``canary_runtest_launcher`` gives each a
launcher that writes the batch's directory, submits it and waits for the
scheduler. Each batch runs ``python3 -m canary_hpc.exec``, which runs
``app.run_batch`` in a new session whose parent is the batch's job. That session
runs the same per-job hooks with its own executor and a batch-local resource pool.
Per-job hooks run for the batch's job too; a hook can tell it by ``spec.launches``.

Core knows nothing of batches: a launching job runs like any job but is reported as the latest
runs of the jobs of the sessions it launched (``engine.jobs.expand_launching``) in the summary,
reporters and the view, and the index's ``job_latest_results`` and ``results`` leave it
out.  ``canary status <id>``, ``canary log <id>`` and ``canary query <id>`` find it like
any job; ``canary status 'slurm-*'`` lists every Slurm batch, and
``canary info SESSION`` a session's batches with their jobs.  The plugin journals
the jobs a batch never started.

The distributed plugin batches the same way, with ids ``dist-…``, and runs each batch on
the machine its job checks out of the pool server: its ``canary_runtests`` calls
``default_runtests`` with the server as the pool, so core's queue does the checkout and the
checkin, and the batch runs ``python3 -m canary_dist.exec``.  The Flux plugin's
``canary_runtests`` opens a Flux allocation and calls ``default_runtests`` inside it, and
its ``canary_runtest_launcher`` gives each job a ``SubprocessLauncher`` whose ``command``
wraps the job's in ``flux run`` and whose ``stop`` sends SIGTERM to that client alone, so
it can cancel the Flux job before its group is killed: the job is set up, journaled and
finished in the job's process as under ``canary run``.

See also
--------

* :doc:`/developer/architecture` for where ``plugins`` sits among the layers.
* :doc:`/developer/resource-pool` and :doc:`/developer/executor`.
* :doc:`/developer/plugins/index` for the hook reference, and
  :doc:`/automation/extending/plugins` for the ways to load a plugin.
