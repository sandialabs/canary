.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _configuration-sections:

Configuration settings
======================

General configuration settings
------------------------------

.. code-block:: yaml

  debug: false  # (bool)
  log_level: "INFO"  # (str)
  no_pager: false  # (bool)

The ``no_pager`` key disables paging of console output (``status``, ``info``,
``find``, ``log``, and the HPC batch log).  It can also be set with the global
``--no-pager`` command-line flag or the ``CANARY_NO_PAGER`` environment
variable.  Paging is always skipped automatically when standard output is not a
terminal, so piped and redirected output is never paged.

.. _config-plugins:

plugins
-------

Plugins to load

.. code-block:: yaml

   plugins: []  # (list of str)

.. _config-timeout:

timeout
-------

Set test timeouts based on :ref:`keywords<directive-keywords>`.  The ``fast`` and ``long`` timeouts are applied to tests having ``fast`` or ``long`` :ref:`keywords<directive-keywords>`, otherwise the ``default`` timeout is applied.

.. code-block:: yaml

  timeout:
    fast: T  # (number or str) default: 2m
    long: T  # (number or str) default: 15m
    default: T  # (number or str) default: 5m
    multiplier: X  # (number) default: 1, scales every test timeout
    session: T  # (number or str) default: -1 (no limit), for the whole session

Every value must be greater than 0, except ``session: -1``.  ``inf`` is no limit, which for a
test is a week: a batch must ask the scheduler for a finite time.  ``multiplier`` cannot be
``inf``.

A test's timeout is ``timeout:all`` if it is set, else the timeout of the test's first
keyword that has one, else ``timeout:default``.  A ``CANARY_TIMEOUT_<KEY>`` environment
variable sets ``timeout:<key>``, for example ``CANARY_TIMEOUT_DEFAULT=10m``, and
``--timeout KEY=T`` sets it for one run (``--timeout all=T``, or ``*=T``, sets
``timeout:all``).

.. note::

  Users can specify custom timeouts associated with keywords by adding them to the ``timeout`` configuration. For instance, to set a timeout of 1 second for tests labeled with the ``unit_test`` keyword, simply define the ``timeout:unit_test`` setting as follows:

  .. code-block:: yaml

     timeout:
       unit_test: 1s

  The same can be accomplished on the command line: ``canary -c timeout:unit_test:1s ...``.

.. _config-environment:

environment
-----------

Modify environment variables.

.. code-block:: yaml

   environment:
     set:
       var: value # (str) environment variables to set for the test session
     unset:
     - var # (str) environment variables to unset for the test session
     prepend-path:
       PATHNAME: value # (str) prepend value to path variable PATHNAME
     append-path:
       PATHNAME: value # (str) append value to path variable PATHNAME

.. _config-workspace:

workspace
---------

.. code-block:: yaml

   workspace:
     view: TestResults

.. _configuration-workspace-view:

Workspace view options
~~~~~~~~~~~~~~~~~~~~~~

The view controls how ``TestResults/`` is populated after each run:

.. code-block:: yaml

   workspace:
     view:
       name: TestResults    # Directory name for the results view
       mode: symlink        # How result files are placed: symlink, hardlink, or copy
       when: auto           # When to update the view: auto, live, never, on_success, or on_failure
       only: all            # Which results to include: all, failed, not_pass, or passed

.. list-table::
   :header-rows: 1
   :widths: 12 30 14 44

   * - Option
     - Values
     - Default
     - Meaning
   * - ``name``
     - a directory name
     - ``TestResults``
     - Where the view is
   * - ``mode``
     - ``symlink``, ``hardlink``, ``copy``
     - ``symlink``
     - How files are placed.  ``symlink`` is the fastest, ``hardlink`` keeps files when
       their session is deleted, and ``copy`` is safe to archive
   * - ``when``
     - ``auto``, ``live``, ``never``, ``on_success``, ``on_failure``
     - ``auto``
     - When the view is updated (below)
   * - ``only``
     - ``all``, ``failed``, ``not_pass``, ``passed``
     - ``all``
     - Which jobs' results it holds

``when`` takes:

``auto``
   During the run, applying the updates of up to 5 seconds at a time.  A job appears a few
   seconds after it starts, and its result a few seconds after it ends.  A run of many short
   jobs takes the view's lock once per batch instead of a few times per job.
``live``
   At every change of a job.  ``always`` is another name for it.
``never``
   No view.
``on_success``, ``on_failure``
   When the session ends, if all of its jobs passed, or if one failed.

.. _config-console-style:

console_style
-------------

.. code-block:: yaml

   console_style:
     name: short  # (short or long) how jobs are named on the console
     live: true  # (bool) update the console live while jobs run

``--style key=value`` sets it for one run.

.. _config-copy-all-resources:

copy_all_resources
------------------

.. code-block:: yaml

   copy_all_resources: false  # (bool) copy a test's resources into its job directory

When true, resources a test would link are copied instead.  ``--copy-all-resources``
sets it for one run.

.. _config-parsing-policy:

parsing_policy
--------------

.. code-block:: yaml

   parsing_policy: pedantic  # (pedantic | permissive) what a file that fails to parse does

``pedantic`` stops collection at a file that fails to parse; ``permissive`` keeps the file as
a masked job whose reason is the error, shown in the collection report.  Unset means
``pedantic``.  A plugin may set it when it is unset, so a value in a configuration file
wins over the plugin's, and ``-P/--parsing-policy`` wins over both for one command.

.. _config-cache:

cache
-----

.. code-block:: yaml

   cache:
     dir: null  # (str or null) explicit path to the job result cache directory

The ``cache:dir`` setting specifies an explicit directory for the per-job result cache (used for
runtime history and staleness detection).  When set, it takes precedence over automatic workspace
discovery.  The full resolution order is:

1. ``CANARY_CACHE_DIR`` environment variable
2. ``cache:dir`` configuration key
3. Walk up the directory tree from the workspace for a ``WORKSPACE.TAG`` sentinel, then use
   ``<dir>/var/cache``
4. Fall back to ``.canary/var/cache`` relative to the current directory

Set it to share one cache between workspaces, or between the batches of a scheduler run, on a
network filesystem.  Each job's file is locked while it is written, and replaced whole, so
several runs can use the cache at once.

The cache holds the run times of earlier runs, which Canary uses to plan the next.  It can be
left out of version control and deleted: Canary then plans with the jobs' timeouts until
it has new run times.

.. deprecated:: 26.12.8

   The ``run`` section.  ``run:timeout`` and ``run:cache`` are read as ``timeout`` and
   ``cache``, with a warning; ``run:default_tag`` is ignored, and a run that names no
   tests runs every test.  The section will be removed in January 2028.

.. _config-exec-prefix:

exec_prefix
-----------

.. code-block:: yaml

   exec_prefix: /dev/shm/$USER  # (str or null) execute jobs below this path

``exec_prefix`` executes each job below the given path (for example a node-local RAM disk
or a burst buffer) and copies its results back to the session directory when the session
finishes.  ``--exec-prefix`` sets it for one run and ``CANARY_EXEC_PREFIX`` overrides the
configuration files.  Environment variables in it are expanded where the jobs run, so
``'$SLURM_JOB_ID'`` resolves in the batch.  Under ``canary hpc run`` the jobs run in the
batches: the parent keeps the setting under ``hpc:exec_prefix``, and each batch's
configuration puts it back.  ``canary flux run`` applies it as ``canary run`` does; only
the jobs' commands run in the allocation.

.. _config-history:

history
-------

Whether runs read and write the job history (the per-job runtimes used to estimate
job durations):

.. code-block:: yaml

   history:
     mode: rw  # none (no access), r (read only), w (write only), or rw (default)

``--history-mode`` sets it for one run, and the ``CANARY_HISTORY_MODE`` environment
variable (or ``CANARY_DISABLE_HISTORY=1``, for ``none``) overrides the configuration
files.

.. _config-resource-pool:

resource_pool
-------------

The resource pool, in the shape a ``--resource-pool-file`` holds.  When the section
defines ``nodes``, that is the pool; otherwise canary detects it (or a plugin, such as an
HPC backend, supplies it):

.. code-block:: yaml

   resource_pool:
     allow_multinode: false
     nodes:
     - id: [node-0, node-1]  # one identical node per id
       resources:
         cpus: [{id: "0", slots: 1}, {id: "1", slots: 1}]

A source that defines ``nodes`` replaces the pool of the sources below it.  ``-r
TYPE=N``, ``-r file=PATH`` (``--resource-pool-file``) and ``--enable-hyperthreads``
are not settings: they request the pool of one invocation, in place of the configured
one, and ``--oversubscribe TYPE=N`` multiplies the slots of whichever pool is built.  An
HPC backend defines the pool itself, so ``canary hpc run`` refuses a configured pool and
an ``-r`` pool.

.. _config-aliases:

aliases
-------

Names for command lines.  When the first word after the global options is an alias, canary
replaces it, and the words after it, with the alias's expansion.  In the expansion, ``$@``
(or ``${args}``) is the words after the alias, quoted for the shell, and ``${canary}`` is
the prefix canary is installed in:

.. code-block:: yaml

   aliases:
     failed: "status --outcome FAIL $@"
     quick: "run -k fast $@"

With these, ``canary quick tests`` runs ``canary run -k fast tests``.

Define aliases in a configuration file: the workspace's, ``~/.config/canary.yaml``, or the
site file.  ``-c`` and ``-f`` take effect after canary reads the command line, so they
cannot define one.

Other sections
--------------

``paths:remap`` maps the paths of a moved workspace; see :ref:`moving-a-workspace`.
``server`` configures the request server; see :ref:`canary_server_security`.
