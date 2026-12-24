.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reference-python-api:

The ``canary`` module
=====================

The names ``import canary`` provides.  For a module, such as ``canary.app`` or
``canary.string``, the entry covers the module's name, not the names inside it.

Test scripts
------------

.. list-table::
   :widths: 30 70

   * - ``canary.get_instance``
     - The running job's instance: its parameters, resources and directories.
   * - ``canary.TestInstance``
     - What ``get_instance`` returns in a job.
   * - ``canary.TestMultiInstance``
     - What ``get_instance`` returns in a job that analyzes a parameterized family.
   * - ``canary.MissingTestInstance``
     - What ``get_instance`` returns outside a job.
   * - ``canary.get_job``
     - The job whose directory is given (by default the current one), or ``None``.
   * - ``canary.TestDiffed``
     - Raise to end the job as diffed.
   * - ``canary.TestFailed``
     - Raise to end the job as failed.
   * - ``canary.TestSkipped``
     - Raise to end the job as skipped.
   * - ``canary.TestTimedOut``
     - Raised when a job runs past its timeout.
   * - ``canary.directives``
     - The ``.pyt`` directives; use ``canary_pyt.directives``.
   * - ``canary.enums``
     - The ``parameterize(type=...)`` values as names.
   * - ``canary.centered_parameter_space``
     - ``"centered"``, a ``parameterize`` type.
   * - ``canary.list_parameter_space``
     - ``"list"``, a ``parameterize`` type.
   * - ``canary.random_parameter_space``
     - ``"random"``, a ``parameterize`` type.
   * - ``canary.patterns``
     - Reusable job bodies, such as ``ExecuteAndAnalyze``.
   * - ``canary.Executable``
     - Run a program as a callable; see :doc:`/reference/util/executable`.
   * - ``canary.difflib``
     - Text and image diffs that raise a diff when files differ.

Plugins and hooks
-----------------

.. list-table::
   :widths: 30 70

   * - ``canary.hookimpl``
     - Mark a function as a hook implementation.
   * - ``canary.hookspec``
     - Mark a function as a hook specification.
   * - ``canary.CanaryPluginManager``
     - The plugin manager, ``canary.config.pluginmanager``.
   * - ``canary.CanarySubcommand``
     - Base class of a command added with ``canary_addcommand``.
   * - ``canary.Parser``
     - Canary's command-line parser, passed to ``canary_addoption``.
   * - ``canary.config``
     - The configuration of the running canary.
   * - ``canary.Config``
     - The class of ``canary.config``.
   * - ``canary.load_query_data``
     - Load a plugin's packaged query data.
   * - ``canary.console_main``
     - The ``canary`` command's entry point.
   * - ``canary.CanaryCommand``
     - Run a canary command from a plugin's tests.

Generators and specs
--------------------

.. list-table::
   :widths: 30 70

   * - ``canary.AbstractTestGenerator``
     - Base class of a job generator, which reads a file and emits specs.
   * - ``canary.AbstractSpecGenerator``
     - Another name for ``AbstractTestGenerator``.
   * - ``canary.Collector``
     - Finds test files and the generators for them.
   * - ``canary.Generator``
     - Turns collected generators into resolved specs.
   * - ``canary.JobSpecIR``
     - The draft of a spec that a generator emits.
   * - ``canary.JobSpec``
     - A resolved job specification.
   * - ``canary.ResolvedSpec``
     - Another name for ``JobSpec``.
   * - ``canary.DependencySelector``
     - A spec's dependency, as the generator wrote it.
   * - ``canary.Asset``
     - A file a job copies or links into its directory.
   * - ``canary.Artifact``
     - A file kept from a job's directory after it runs.
   * - ``canary.Mask``
     - Whether a spec is excluded from a run, and why.
   * - ``canary.print_spec_graph``
     - Print the dependency tree of specs.

Selection
---------

.. list-table::
   :widths: 30 70

   * - ``canary.Selector``
     - Masks specs by rules before a run.
   * - ``canary.Rule``
     - Base class of a ``Selector`` rule.
   * - ``canary.RuntimeSelector``
     - Masks jobs by rules when the run starts.
   * - ``canary.RuntimeRule``
     - Base class of a ``RuntimeSelector`` rule.
   * - ``canary.RuleOutcome``
     - The result of a rule: whether the spec passes, and why not.

Jobs and runs
-------------

.. list-table::
   :widths: 30 70

   * - ``canary.Job``
     - A job: a spec run in a session, with its status and results.
   * - ``canary.TestCase``
     - Another name for ``Job``.
   * - ``canary.BaseJob``
     - Base class of ``Job``.
   * - ``canary.Status``
     - A job's status: category, outcome and reason.
   * - ``canary.status``
     - The status model: ``Status`` and the categories and outcomes.
   * - ``canary.Runner``
     - Runs a session's jobs; what ``canary_runtests`` receives.
   * - ``canary.Launcher``
     - Base class of what ``canary_runtest_launcher`` returns to start a job.
   * - ``canary.SubprocessLauncher``
     - The default launcher, which runs a job as a subprocess.
   * - ``canary.ResourcePool``
     - The resources jobs are scheduled on.

Workspaces and sessions
-----------------------

.. list-table::
   :widths: 30 70

   * - ``canary.Workspace``
     - A canary workspace: its specs, sessions and results.
   * - ``canary.NotAWorkspaceError``
     - Raised when a directory is not a canary workspace.
   * - ``canary.Session``
     - One run of jobs in a workspace.
   * - ``canary.ViewSettings``
     - Settings of a workspace's view of its results.
   * - ``canary.ScanPathsRequest``
     - A request to scan paths for test files.
   * - ``canary.app``
     - The operations behind canary's commands.

Utilities
---------

.. list-table::
   :widths: 30 70

   * - ``canary.get_logger``
     - Canary's logger for a module.
   * - ``canary.logging``
     - Canary's logging helpers.
   * - ``canary.color``
     - Terminal color helpers.
   * - ``canary.filesystem``
     - Filesystem helpers; see :doc:`/reference/util/filesystem`.
   * - ``canary.module``
     - Load and unload environment modules.
   * - ``canary.shell``
     - Source a shell file and apply its environment.
   * - ``canary.string``
     - String helpers.
   * - ``canary.time``
     - Time and duration helpers.
   * - ``canary.serialize``
     - Turn an object into JSON-ready values.
   * - ``canary.xmlsafe``
     - Make text safe to write in XML.
   * - ``canary.version``
     - Canary's version, as a string.
   * - ``canary.version_info``
     - Canary's version, as a tuple.
