.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-hooks:

Hooks
=====

A hook is a function that Canary calls at a defined point in a run.  The hook
specifications are in :mod:`_canary.plugins.hookspec`, and a plugin implements one by
decorating a function of the same name with ``@canary.hookimpl``.  This page is the
catalog of hooks, grouped by the phase of a run they belong to.  For the order of the
phases, see :doc:`/developer/plugin-system`.

Projects that only want to record measurements or summarize a session need three of
them, described in :doc:`/automation/extending/customization`:
``canary_runtest_start``, ``canary_runtest_finish``, and ``canary_session_finish``.

A hook called when a phase starts or finishes is named ``canary_PHASE_start`` or
``canary_PHASE_finish``.  Seven were once spelled without the last underscore
(``canary_sessionstart``, ``canary_sessionfinish``, ``canary_collectstart``,
``canary_generatestart``, ``canary_selectstart``, ``canary_rtselectstart`` and
``canary_runteststart``).  A plugin that uses those names still works.  One that has to work
with releases that know only the former names can keep them, or define both: Canary then
calls the new one only.

All hooks
---------

*First result* means Canary uses the first implementation that returns something other
than ``None`` and does not call the rest.  Every other hook calls all its implementations.
*Default* is the ordering of Canary's own implementation, so yours runs after a
``tryfirst`` default and before a ``trylast`` one.

.. list-table::
   :header-rows: 1
   :widths: 35 12 18 35

   * - Hook
     - First result
     - Default
     - Purpose
   * - ``canary_addhooks``
     - no
     -
     - Register additional hookspecs
   * - ``canary_addoption``
     - no
     -
     - Add command-line options
   * - ``canary_addcommand``
     - no
     -
     - Add CLI subcommands
   * - ``canary_addconfig``
     - no
     -
     - Register config sections/schemas; register extra plugin objects
   * - ``canary_configure``
     - no
     -
     - Validate/apply config after option parsing
   * - ``canary_finish``
     - no
     -
     - Clean up after a session
   * - ``canary_cmdline_parse``
     - yes
     -
     - Override command-line parsing
   * - ``canary_cmdline_modifyargs``
     - no
     -
     - Modify parsed args
   * - ``canary_resolve_pathspec``
     - yes
     - per kind
     - Name the request of one pathspec item (a test-list file, say)
   * - ``canary_fetch_subcommand``
     - no
     -
     - Register a fetchable asset
   * - ``canary_fetch_execute``
     - yes
     -
     - Execute a ``canary fetch`` request
   * - ``canary_capabilities``
     - no
     -
     - Contribute to ``canary learn capabilities``
   * - ``canary_skills``
     - no
     -
     - Contribute to ``canary learn skills``
   * - ``canary_session_start``
     - no
     -
     - Session started
   * - ``canary_session_finish``
     - no
     -
     - Session finished; console summary and report files are written here
   * - ``canary_collect_start``
     - no
     -
     - Collection phase started
   * - ``canary_collect_modifyitems``
     - no
     -
     - Filter/reorder collected files
   * - ``canary_collect_report``
     - no
     -
     - Report collection results
   * - ``canary_testcase_generator``
     - yes
     -
     - Return a generator for a file
   * - ``canary_generate_start``
     - no
     -
     - Generation phase started
   * - ``canary_generate_modifyitems``
     - no
     -
     - Filter/modify generated specs
   * - ``canary_generate_report``
     - no
     -
     - Report generation results
   * - ``canary_select_start``
     - no
     -
     - Selection phase started
   * - ``canary_select_modifyitems``
     - no
     -
     - Filter/mask specs at selection time
   * - ``canary_rtselect_start``
     - no
     -
     - Runtime selection started
   * - ``canary_rtselect_modifyitems``
     - no
     -
     - Filter/mask specs at runtime
   * - ``canary_session_jobs``
     - yes
     -
     - Return the jobs a root session runs in place of its own (a backend's batches)
   * - ``canary_runtests_start``
     - no
     -
     - Test session execution started
   * - ``canary_runtests``
     - yes
     - trylast (default runner)
     - Provide a test-session execution backend
   * - ``canary_runtests_finish``
     - no
     -
     - Run executor-level teardown before ``canary_session_finish``
   * - ``canary_runtest_launcher``
     - yes
     -
     - Return a launcher for a specific job
   * - ``canary_runtest_start``
     - no
     - tryfirst (built-in setup)
     - Per-job setup; runs before the job command, except in place
   * - ``canary_runtest_environment``
     - no
     -
     - Set the job's environment variables; runs each time the job does
   * - ``canary_runtest``
     - yes
     - trylast (default runner)
     - Execute the job command
   * - ``canary_runtest_finish``
     - no
     - tryfirst (built-in finish)
     - Per-job post-processing; runs after the job command
   * - ``canary_runtest_rebaseline``
     - no
     - trylast (built-in rebaseline)
     - Rebaseline a job from its results
   * - ``canary_resource_pool_fill``
     - yes
     -
     - Provide the initial resource pool
   * - ``canary_resource_pool_update``
     - no
     -
     - Augment/mutate the resource pool
   * - ``canary_resource_pool_accommodates``
     - yes
     -
     - Decide whether the pool can run a job
   * - ``canary_addendpoint``
     - no
     -
     - Register API endpoints for the request server
   * - ``canary_hpc_batch_runner``
     - yes
     - ``trylast``
     - Return the runner that submits a batch
   * - ``canary_hpc_batch_setup``
     - no
     -
     - Add scheduler submit options to a batch before it is submitted

Initialization
--------------

``canary_addhooks(pluginmanager)``
   Register hookspecs of your own with ``pluginmanager.add_hookspecs(module)``.

``canary_addoption(parser)``
   Add command-line options; see :doc:`/developer/plugins/configuration`.

``canary_addcommand(parser)``
   Add subcommands; see :doc:`/developer/plugins/commands`.

``canary_addendpoint(registry)``
   Register request-server endpoints with ``registry.register(path, func, lane)``.

``canary_addconfig(config)``
   Add configuration sections.  It runs early in every startup path, including in worker
   processes and batches that restore a configuration snapshot, before command-line
   options are parsed.

``canary_configure(config)``
   Apply the configuration after the command line is parsed.  It is incompatible with wrappers.

``canary_finish(config)``
   Release resources after a session completes.

``canary_resolve_pathspec(item, workspace)``
   Return the run request one pathspec item names, or ``None`` to leave it to the other
   implementations.  ``canary run``, ``find``, and every command taking a pathspec ask it
   about each positional item; ``workspace`` is the workspace in or above the working
   directory, or ``None``.  Each kind of item Canary knows is an implementation of its
   own: view paths and session directories (``tryfirst``),
   ``git@`` paths, and filesystem paths (``trylast``), so yours is asked
   before Canary scans the item.  The items nothing recognizes are then looked up in the
   workspace as spec IDs, in one go.  Tags and tag expressions (``nightly or aria``) are
   claimed before the hook is asked: a tag wins over a path of the same name.  Raise ``ValueError`` for an item you recognize but cannot
   resolve: the message is reported with every other problem in the pathspec.  To read a
   list of tests in a format of your own, return a ``canary.ScanPathsRequest`` whose
   paths name the cases with ``file::case`` selectors; selection then runs those cases
   and their dependencies, and stops on one that matches nothing:

   .. code-block:: python

      @canary.hookimpl
      def canary_resolve_pathspec(item, workspace):
          if not item.endswith(".cases"):
              return None
          root = os.path.dirname(os.path.abspath(item))
          with open(item) as fh:
              return canary.ScanPathsRequest(value={root: fh.read().split()})

Session
-------

``canary_session_start(session)``
   Called when a session begins.

``canary_session_finish(session)``
   Called when a session ends.  It runs only in the parent process, for a new session
   that was not interrupted.  The console summary and the ``--junit``, ``--json``,
   ``--html`` and ``--markdown`` report files are written here.  An exception from one
   implementation is logged and does not change results or the exit code, but pluggy
   skips the implementations after it, so catch and log your own errors.

``canary_runtests_finish(runner)``
   Called after the jobs have run and before ``canary_session_finish``, in the process
   that ran them (a batch, too), from a ``finally`` block, so it also runs after an
   exception, a session timeout, or an interrupt.  Use it for teardown that must
   happen before results are reported, such as moving outputs back to the session
   directory.

Collection, generation, and selection
-------------------------------------

``canary_collect_start(collector)``
   Add generators (``collector.add_generator(cls)``) and directories to skip
   (``collector.add_skip_dirs([...])``).

``canary_collect_modifyitems(collector)``, ``canary_collect_report(collector)``
   Filter or reorder the collected files, and report on them.

``canary_testcase_generator(root, path)``
   Return a generator for a file.  See :doc:`/developer/plugins/generators`.

``canary_generate_start(generator)``, ``canary_generate_modifyitems(generator)``, ``canary_generate_report(generator)``
   Start of generation, modifying the generated specs, and reporting on them.

``canary_select_start(selector)``, ``canary_select_modifyitems(selector)``, ``canary_select_report(selector)``
   Selection.  Mask a spec by setting ``spec.mask = canary.Mask.masked("reason")``.

``canary_rtselect_start``, ``canary_rtselect_modifyitems``, ``canary_rtselect_report``
   The same, at runtime, once resources are known.

Running jobs
------------

``canary_session_jobs(jobs, session_dir)``
   Return the jobs a root session runs in place of *jobs*, or ``None``.  Each job returned
   is a meta job (``spec.meta``) that runs them in a session it launches, whose ``parent``
   is that job; ``canary_hpc`` returns one per batch.  Status, the summary and reporters
   show a meta job as the jobs of the sessions it launched; the plugin journals any it never
   started.

``canary_runtests_start(runner)``
   Called at the beginning of ``canary run``.

``canary_runtests(runner)``
   Run the session's jobs.  The default implementation is ``trylast``, so a plugin can
   replace it, as the scheduler backends do.

``canary_runtest_launcher(case)``
   Return the launcher for one job.

``canary_runtest_start(case)``
   Per-job setup, in the job's execution directory, before its command runs.  The
   default (``tryfirst``) creates the directory and calls ``case.setup()``; plugin
   implementations run after it and may write files.  It is not called for a job run with
   ``canary run --in-place``, whose directory is used as it is.

``canary_runtest_environment(case)``
   Set ``case.variables``, after ``canary_runtest_start`` and before the command runs.  It
   is called each time the job runs, in place or not, so use it for variables that depend
   on ``case.resources``.  It must not change the job's directory.

``canary_runtest(case)``
   Run the job.  The first implementation that returns a value other than ``None``
   claims it; the default is ``trylast``.

``canary_runtest_finish(case)``
   Per-job post-processing, in the job's execution directory, after its command ends.
   It is called for every job whose setup was attempted, including a job whose
   ``canary_runtest_start`` raised (``BROKEN``) or whose ``canary_runtest`` raised
   (``ERROR``), so an implementation must tolerate missing outputs.  If one raises,
   the job keeps its outcome (a passing job becomes ``PASS_WITH_ERRORS``) and the
   failure is added to its reason.  The default (``tryfirst``) calls ``case.finish()``
   and saves the job.  Use ``@canary.hookimpl(trylast=True)`` to run after every other
   implementation.

``canary_runtest_rebaseline(case)``
   Rebaseline a job from its results.

Resource pool
-------------

See :doc:`/developer/plugins/resources`.

Batches
-------

These hooks are called only by ``canary hpc run``.

``canary_hpc_batch_runner(batch, backend)``
   Return the object that submits *batch* to the scheduler *backend* and waits for it.
   The default (``trylast``) submits through the ``hpc_connect`` backend.

``canary_hpc_batch_setup(batch)``
   Called once for each batch, after the jobs are batched and before the batch is
   submitted.  Look at ``batch.jobs`` (each job's ``spec`` holds its keywords,
   parameters, and attributes) or ``batch.spec.node_count``, and add scheduler options
   with ``batch.add_submit_option(*options)``.  Canary passes the options to the
   scheduler as they are, before the ``--submit-arg`` options of the command line, so a
   flag given on the command line wins.  See
   :doc:`/automation/extending/customization` for an example.

Ordering and wrappers
---------------------

Implementations run in reverse registration order unless you say otherwise.  Pass
``tryfirst=True`` or ``trylast=True`` to ``hookimpl`` to move yours to the front or back
of the others:

.. code-block:: python

   @canary.hookimpl(tryfirst=True)
   def canary_session_start(session): ...

A wrapper (``@canary.hookimpl(wrapper=True)``) is a generator function that yields
once; the code before ``yield`` runs before the other implementations and the code after
runs when they are done.  ``canary_addendpoint`` cannot be a wrapper.  Canary's own
``canary_addoption`` wrapper changes ``parser.add_argument`` into
``parser.add_plugin_argument`` so options a plugin adds are listed under "plugin
options".

See also
--------

* :doc:`/developer/plugin-system` for the order of hooks in a run.
* :doc:`/automation/extending/customization` for using the common hooks in a project.
* :mod:`_canary.plugins.hookspec` for the hook signatures and docstrings.
