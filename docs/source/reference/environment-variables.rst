.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _environment-variables:

Environment variables
=====================

Every ``CANARY_*`` variable Canary reads or sets.  A variable that is on or off is off when
it is ``0``, ``off``, ``false`` or ``no``, in any case, unless its entry says otherwise.

:See also: :doc:`/reference/configuration`, :doc:`/concepts/configuration/index`

Configuration
-------------

``CANARY_SITE_CONFIG``, ``CANARY_GLOBAL_CONFIG``
   The site and the global configuration file, in place of the default ones
   (:doc:`/concepts/configuration/index`).

``CANARY_DEBUG``
   On, sets ``debug``, as ``-d`` does.

``CANARY_LOG_LEVEL``
   Sets ``log_level``: ``TRACE``, ``DEBUG``, ``INFO``, ``WARNING``, ``ERROR`` or ``CRITICAL``.

``CANARY_PLUGINS``
   Plugins to load on every command, separated by commas
   (:doc:`/automation/extending/plugins`).

``CANARY_TIMEOUT_<KEY>``
   Sets ``timeout:<key>``: ``CANARY_TIMEOUT_DEFAULT=10m`` (:ref:`config-timeout`).

``CANARY_CACHE_DIR``
   Where the history of job run times is kept; sets ``cache:dir``.

``CANARY_HISTORY_MODE``, ``CANARY_DISABLE_HISTORY``
   How runs use that history: ``none``, ``r``, ``w`` or ``rw``, as ``--history-mode``.
   ``CANARY_DISABLE_HISTORY=1`` is ``none``.

``CANARY_EXEC_PREFIX``
   A directory to run jobs under instead of the workspace, as ``--exec-prefix``.

Command line and workspace
--------------------------

``CANARY_ADDOPTS``
   Options put before those on the command line of every ``canary`` command, split as a
   shell would: ``CANARY_ADDOPTS="--no-pager -c timeout:default:10m"``.

``CANARY_<COMMAND>_ADDOPTS``
   Options for one command, put right after its name: ``CANARY_RUN_ADDOPTS="--workers=8"``.

``CANARY_DIR``
   The workspace to use, as ``--canary-dir``, instead of the one found from the current
   directory.  Canary sets it for the processes it starts when it was given either.

``CANARY_PLATFORMS``
   Platform names, separated by commas, that ``platforms=`` conditions match besides the
   machine's own.  ``any`` matches every condition.  ``CANARY_PLATFORM`` is the same.

``CANARY_NO_PAGER``
   ``1``, ``true``, ``yes`` or ``on`` does not page output; any other value pages it even
   with ``--no-pager``.

``CANARY_LIVE``
   Off, prints a line per event instead of the live table while jobs run.  Setting it on
   does not force the table, which needs a terminal.

``CANARY_DISABLE_KB``
   ``1``, ``true``, ``yes`` or ``on`` does not read keys from the terminal during a run.

``CANARY_AUTHOR``
   The author of a note, or of the measurements ``canary measurement JOB`` adds, when none is
   given, instead of the login name: for a container or a service account that runs canary for
   a person (:doc:`/results/notes`).  Notes canary writes itself keep the author ``canary``.

``CANARY_EDITOR``
   The editor ``canary tui`` opens files in.  The default is ``vim``.

``CANARY_SMTP_HOSTS``
   The SMTP servers that ``canary run --mail-to`` and ``canary cdash summary --mailto`` send
   through: ``host`` or ``host:port``, separated by commas, tried in order.  The default is
   ``localhost``.

Running jobs
------------

``CANARY_MAX_WORKERS``
   Caps the default number of workers, in place of 30.  ``--workers`` is not limited by it.

``CANARY_KILL_GRACE``
   Seconds between asking a job's processes to end (``SIGTERM``) and killing them
   (``SIGKILL``), at a timeout or an interrupt.  The default is 2.

``CANARY_MODULE_TIMEOUT``, ``CANARY_RCFILE_TIMEOUT``
   Seconds a ``module`` command and an rc file may take.  The default is 300
   (:doc:`/writing/environment`).

``CANARY_ENV_JSON``
   Off, does not write ``env.json``, a job's environment, to its directory.

``CANARY_SECRET_VARS``, ``CANARY_NOT_SECRET_VARS``
   Variables, by name or pattern (``MYSITE_*``) and separated by commas, whose values are
   replaced by ``<redacted>`` where Canary records an environment, and variables whose
   values never are.  Names that look like credentials (``*_TOKEN``, ``*PASSWORD``) are
   redacted without being listed.

Schedulers and services
-----------------------

``CANARY_HPC_BACKEND``
   The scheduler batches are submitted to, as ``-b backend=S`` (:doc:`/running/hpc/run`).

``CANARY_HPC_SUBMIT_ARGS``, ``CANARY_HPC_SCHEDULER_ARGS``
   Arguments for the scheduler's submit command, split as a shell would.  If both are set,
   those of ``CANARY_HPC_SUBMIT_ARGS`` come first; those of ``-b option=...`` follow.

``CANARY_HPC_ALLOW_HYPERTHREADING``
   ``1``, ``true``, ``yes`` or ``on`` counts hardware threads as CPUs, as
   ``-b allow_hyperthreading`` does.

``CANARY_DIST_SERVER_URL``
   The resource pool server ``canary dist`` uses (:doc:`/running/distributed`).

``CANARY_JUNIT_MAX_OUTPUT``
   Characters of a job's output put in a JUnit report (:doc:`/reports/junit`).

Set for each job
----------------

A job, and what it starts, can read these.  They are for reading: Canary sets them for each
job.

``CANARY_JOB_ID``, ``CANARY_SESSION``
   The job's ID and the name of its session.

``CANARY_LOCKFILE``
   The job's ``testcase.lock``, which ``canary.get_instance()`` reads.

``CANARY_CPU_IDS``, ``CANARY_GPU_IDS``, ``CANARY_<TYPE>_IDS``, ``CANARY_NODE_IDS``
   The resources the job was given (:doc:`/concepts/resources`).

``CANARY_HPC_BATCH``, ``CANARY_BATCH_ID``, ``CANARY_HPC_NODE_COUNT``
   In a job a batch runs: the ID of the batch, under both names, and the number of nodes it
   asked the scheduler for.

Developing and debugging Canary
-------------------------------

These tune or expose how Canary works.  They can change in any release.

``CANARY_RERAISE_ERRORS``
   Set to anything, ends a failing command with the traceback rather than a message, as
   ``-d`` and ``GITLAB_CI`` do.

``CANARY_SLOW_FILE_SECONDS``
   A test file that takes longer than this to collect is named in the debug log.  The
   default is 0.5.

``CANARY_PYT_STUB_IMPORTS``
   ``0``, ``no`` or ``false`` imports the packages a ``.pyt`` file uses when it is collected,
   rather than stand-ins for them.

``CANARY_DB_JOURNAL_MODE``
   SQLite's journal mode for the workspace's index, such as ``WAL`` or ``DELETE``.  By default
   ``WAL``, or ``DELETE`` on a network filesystem.

``CANARY_START_METHOD``
   How Canary starts processes: ``fork``, ``forkserver`` or ``spawn``.

``CANARY_INNER_START_METHOD``
   The same for the process that runs one job, ``fork`` by default; also ``inherit``, for
   ``CANARY_START_METHOD``'s.

``CANARY_EXECUTOR``
   ``forkserver`` selects the executor of that name (:doc:`/developer/executor`).

``CANARY_FORKSERVER_SNAPSHOT``
   Set by Canary for that executor's fork server: the file that holds its configuration.

``CANARY_WORKER_WATCHDOG_GRACE``
   Seconds past its limit at which a job is stopped by its worker, if its own timeout did not
   stop it (:doc:`/developer/executor`).

``CANARY_TESTING_CPUS``, ``CANARY_TESTING_GPUS``
   The number of CPUs and GPUs the machine is taken to have.

``CANARY_MAKE_DOCS``
   Set to anything, prints no banner, live table or rewritten line, for the examples in the
   manual.

``CANARY_DOCS_REGENERATE_COMMANDS``, ``CANARY_DOCS_REGENERATE_DIRECTIVES``, ``CANARY_DOCS_REGENERATE_API_DOCS``
   Regenerate those pages when the manual is built (:doc:`/developer/plugins/docs`).

Internal
--------

Canary sets these for its own processes.  Do not set or rely on them.

``CANARYCFGFILE``, ``CANARYCFG64``
   The configuration a process loads: a file, or the configuration itself, encoded.

``CANARY_ATTEMPT``
   Which run of the job this is.

``CANARY_JOURNAL``
   The workspace's journal (:doc:`/developer/journal`).

``CANARY_SESSIONS_DIR``
   Where the workspace's sessions are, for a job that runs under ``--exec-prefix``.

``CANARY_ENV_B64``
   Variables of a batch whose values are not safe to write in a shell script, encoded.

``CANARY_SERVER_CONFIG``, ``CANARY_SERVER_REQUEST``
   For a process of the request server: its configuration file, and the request it runs.
