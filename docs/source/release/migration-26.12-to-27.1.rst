.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _migration-27.1:

Moving from 26.x to 27.1
========================

This page lists what to change when you move from release 26.12.2 or earlier to 27.1, the
first release covered by the :doc:`stability promise </release/stability>`.  If you skipped
26.12.2, read the breaking changes in :doc:`its release notes </release/2026.12.02>` as well.
``CHANGELOG.md`` in the repository describes every change.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary annotate <canary-annotate>`, :ref:`canary measurement <canary-measurement>`, :ref:`canary reindex <canary-reindex>`
:See also: :doc:`/release/stability`, :doc:`/concepts/workspaces`, :doc:`/reference/exit-codes`

Most of the work is in scripts that call ``canary`` and in hooks that added records.  Few test
files need a change; `Test files`_ says which.

.. _migration-workspaces:

Workspaces
----------

**27.1 cannot open a workspace made by any 26.x release.**  Canary refuses it, whatever the
command:

.. code-block:: text

   [error] the workspace at /project has layout 1.0.0, which this canary (layout 5.0.0) cannot
   read; use an earlier canary to continue using it, or start a new workspace ('canary run -w')

There is no conversion, and ``canary reindex`` does not help, because it has to open the
workspace first.  ``canary run -w`` *deletes* the old workspace.  To keep the old results, move
them aside, and keep a canary that can read them:

.. code-block:: console

   $ python3 -m venv ~/canary-26
   $ ~/canary-26/bin/python -m pip install canary-wm==26.12.2
   $ mkdir results-26
   $ mv .canary TestResults results-26/
   $ canary run .
   $ cd results-26 && ~/canary-26/bin/canary status -rA

For results that scripts will read, run ``canary json`` with the old canary before you upgrade.

Settings do not carry over either.  A 26.x workspace kept them in ``.canary/config.yaml``; they are
now in ``.canary/etc/config.json``.  Set them again with ``canary config set --local``.

Some jobs get new IDs, so scripts should not keep IDs from 26.x.  IDs from 27.1 are kept through 2027.

Workspaces made by a development version
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A workspace that a development version made on or after 2026-12-17 has layout 5.0.0, and 27.1
opens it.  The first command to do so says ``Updating the workspace's database from an earlier
canary`` and rebuilds the database from the journal.  ``canary reindex`` does the same by hand, and
``canary verify`` checks the result.

Records in such a workspace stay in its journal, but no command shows them.  They do not become
notes.  If its jobs were run from hosts that mount it at different paths, see
:ref:`canary-reindex-ids`.

The locks of the runs already in it keep the former keys and times (`Files that scripts read`_).

Workspaces from earlier development versions are refused, as those of the releases are.

.. _migration-notes:

Notes replace records
---------------------

A job had records: a kind, fields and an author.  It now has :doc:`notes </results/notes>`, which are
plain text, and :doc:`measurements </results/measurements>`, which are values.  Put what a reader
needs to know in a note, and what a script will filter, compare or plot in a measurement.

In a hook:

.. code-block:: python

   # 26.x
   case.add_record("software", {"name": "my_solver", "version": "2026.2"}, author="study")

   # 27.1
   case.add_note("solved with my_solver 2026.2", author="study")
   case.add_measurement("my_solver.version", "2026.2")  # only if you will filter on it

In a job's own Python, ``f.add_record(...)`` in ``with canary.get_instance().open() as f:`` changes
the same way.  In a shell script:

.. list-table::
   :header-rows: 1
   :widths: 50 50

   * - 26.x
     - 27.1
   * - ``canary annotate -m x=1`` (in a job)
     - ``canary measurement '{"x": 1}'``
   * - ``canary annotate -r note text=TEXT`` (in a job)
     - ``canary annotate TEXT``
   * - ``canary annotate --job JOB -m x=1``
     - ``canary measurement JOB '{"x": 1}'``
   * - ``canary annotate --job JOB -r note text=TEXT``
     - ``canary annotate JOB TEXT``
   * - ``canary query job JOB records``
     - ``canary annotate JOB``, or ``canary query JOB notes``

``add_record`` still works, with a warning, until it is removed in January 2028:

- ``add_record(KIND, RECORD)`` adds the note ``KIND: {JSON}``, such as
  ``software: {"name": "my_solver", "version": "2026.2"}``.
- Tuples, NumPy scalars and NumPy arrays in ``RECORD`` are written as JSON numbers and lists, as
  they are in a measurement.
- In a hook, ``case.add_record`` still requires ``author=``.  ``case.add_note`` does not: the author
  is you unless you name another.
- ``author="canary"`` raises ``ValueError``, here and in ``add_note``.  That name marks the notes
  that Canary writes.

``Job.records`` is gone, and so are the ``records`` of ``testcase.lock`` and of ``canary query``, and
the ``records`` table for SQL.  Canary's own records went elsewhere: the run of each upstream job is
``upstream`` in the job's lock, and an error in the log of a passing job is the ``warning``
measurement.

The version of the code under study
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``canary_git`` plugin is removed.  It recorded the commit of the test file, which Canary already
copies into the job's directory.  What a result depends on is the code that produced it, which a hook
in a ``canaryconf.py`` can note.  :doc:`/results/provenance` has one that notes the version and git
commit.  Take ``canary_git`` out of ``-p`` options, ``CANARY_PLUGINS`` and ``plugins`` settings.

Command line
------------

Deprecated forms warn, name their replacement, and work until January 2028:

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - Deprecated
     - Use
   * - ``canary collect PATH``
     - ``canary add PATH``
   * - ``canary select TAG PATH``
     - ``canary add PATH``, then ``canary tag TAG PATH``
   * - ``canary report FORMAT``
     - ``canary junit``, ``json``, ``html``, ``markdown``, ``cdash`` or ``gitlab-mr``
   * - ``canary run --report FORMAT``
     - ``canary run --FORMAT``, as in ``--junit``
   * - ``canary query -j JOB PATH``, ``canary query -s SESSION PATH``
     - ``canary query JOB PATH``, ``canary query SESSION PATH``
   * - ``canary rm --session SESSION``, ``canary runhook canary_sessionfinish --session SESSION``
     - The same command with ``SESSION`` alone
   * - ``canary status -rCHARS``
     - ``canary status --outcome NAME[,NAME...]``; ``-rA`` is ``--outcome all``
   * - ``canary query --clean``
     - ``canary query``, which leaves out the ``__type__`` keys
   * - ``canary run -s KEY=VALUE``
     - ``canary run --style KEY=VALUE``
   * - ``canary run --snapshot-inputs MODE``
     - Nothing.  It has no effect.
   * - ``canary run --hpc-backend S``, ``--hpc-batch-spec SPEC`` and the other ``--hpc-*`` options
     - ``canary run -b backend=S``, ``-b spec=SPEC`` and so on (:ref:`hpc-run-b`), or ``canary hpc
       run --backend S --batch-spec SPEC``
   * - ``-b timeout=...`` and ``-b queue_timeout=T`` of ``canary run``
     - Nothing for the first, which has no effect; ``--timeout queue=T`` for the second
   * - ``canary --cache-dir DIR``
     - ``canary -c cache:dir:DIR``.  The old option has no effect.

These are removed, and are errors:

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - Removed
     - Use
   * - ``canary run --tag TAG PATH``
     - ``canary add PATH``, ``canary tag TAG PATH``, then ``canary run TAG``
   * - ``canary select --move OLD NEW``
     - ``canary tag NEW OLD``, then ``canary tag -d OLD``
   * - ``canary status --all``, ``--failed``
     - ``--outcome all``; ``--failed`` is what ``canary status`` does
   * - ``canary log --grep REGEX``
     - ``canary log JOB | grep REGEX``
   * - ``canary log --list``, ``--lock``, ``--file``, ``--raw``
     - The error names the replacement of each
   * - ``canary location -i``, ``-l``, ``-s``, ``-x``
     - ``--input``, ``--log``, ``--source``, ``--workdir``
   * - ``canary query job JOB PATH``, with ``--session SESSION``
     - ``canary query JOB PATH``, ``canary query JOB@SESSION PATH``
   * - ``canary query session SESSION PATH``
     - ``canary query SESSION PATH``
   * - ``canary query jobs``
     - ``canary status --json --outcome all``
   * - ``canary query sessions``
     - ``canary info --json``
   * - ``canary query failures``
     - ``canary status --group``
   * - ``canary query compare``, ``canary query db``
     - A script over ``canary status --json``
   * - ``canary query batch``, ``canary query batches``
     - ``canary query BATCH_ID measurements.batch``, ``canary info SESSION``
   * - ``canary hpc log BATCH_ID``
     - ``canary log BATCH_ID``
   * - ``canary hpc exec``, ``canary dist exec``, ``canary flux exec``
     - ``submit.sh`` in the batch's directory (see :ref:`hpc-rerun-batch`)
   * - ``canary --hpc-backend B COMMAND``
     - ``canary hpc run --backend B``, ``canary hpc info B``
   * - ``canary agent bootstrap``, ``canary server start --skills``
     - ``canary install-skills``
   * - ``canary exec``, ``canary tree``
     - Nothing for the first; ``tree`` or ``find`` for the second

These still exist but behave differently:

- ``canary rm`` needs the workspace named, as in ``canary rm .``.
- A job wins over a file or directory of the same name.  Once ``base`` is a job, ``canary run base``
  runs the job, and ``canary run ./base`` scans the directory.
- ``canary run JOB`` and ``canary run TAG`` run only those jobs.  They also ran the jobs that depend on
  them, which ``--include-downstream`` now adds.
- An ID prefix or a name must name one job.  To name several, use a pattern, as in ``'rod.*'``.
- ``canary log``, ``location``, ``status``, ``info`` and ``query`` take a session, such as ``LATEST``, where
  they take a job, and ``JOB@SESSION`` for the job's run in it.
- ``canary status`` lists the jobs that did not pass and the first 10 that did.
- ``canary status --json`` lists only the jobs that did not pass, unless you add
  ``--outcome all``.

Before Python 3.13, an option between a command's arguments was an error (``unrecognized
arguments``).  ``canary annotate JOB --author NAME TEXT`` and ``canary tag NAME -k EXPR PATH`` now work
on every Python that Canary supports.  ``canary run`` and the commands like it are different: their
options still go before the paths.

Exit codes
~~~~~~~~~~

An odd exit code below 128 is about Canary, and an even one about the jobs:

.. list-table::
   :header-rows: 1
   :widths: 60 20 20

   * -
     - 26.x
     - 27.1
   * - Usage or configuration error
     - 2
     - 5
   * - A job, session, tag or file that does not exist
     - 1 or 3
     - 3
   * - Ctrl-C
     - 2
     - 130
   * - An operation of Canary's own timed out
     - 4
     - 9
   * - ``canary runhook canary_runtest_finish``, when the hook failed
     - number of jobs
     - 1
   * - ``canary run`` of jobs that all passed in an earlier run
     - 7
     - 0

The codes for jobs that did not pass are the same.  See :doc:`/reference/exit-codes`.

.. _migration-hpc:

Batches
-------

Each batch now runs its jobs in a session of its own, launched by the session you started.  This
changes what a session names:

- ``LATEST`` is the session you started.  ``canary status LATEST`` and ``canary info LATEST``
  show the jobs its batches ran, but ``JOB@LATEST`` finds no run of such a job, in any command.
  Name the job alone to get its latest run, which is the right one after a batched run:
  ``canary annotate JOB TEXT``, ``canary query JOB``.  See :ref:`hpc-latest`.
- A batch is a job.  Its directory is ``.canary/sessions/SESSION/BACKEND-ID/``, not
  ``hpc.batches/``, and it has a ``testcase.lock`` in place of ``batch.lock``.
- ``--submit-arg``, ``--batch-spec`` and the ``-b`` options are unchanged.

Test files
----------

- ``canary.directives`` warns and will be removed in January 2028.  Import ``canary_pyt`` and use
  ``canary_pyt.directives``.  The same goes for ``depends_on(result=...)`` and
  ``depends_on(expect=...)``: use ``{"job": ..., "when": ..., "expects": ...}``
  (:doc:`/writing/dependencies`).
- ``directives.stages`` is removed.  A file that called it did not load before either.
- ``copy`` and ``link`` put a file at the ``dst`` given.  ``dst="sub/x.txt"`` used to make ``./x.txt``.
- In a job on several nodes, ``CANARY_CPU_IDS`` and the like are grouped by node, as in ``0,1:0,1``, and
  ``CANARY_NODE_IDS`` names the nodes.  Jobs on one node see no difference.
- In a ``.vvt`` file, ``vvtest_util.DEPDIRMAP`` maps each ``depends on`` pattern to a list of
  directories, as vvtest's does.  It mapped each dependency's name to one directory.

Files that scripts read
-----------------------

- Times are in ISO 8601 with a UTC offset (:ref:`json-times`).  ``started_at`` and ``stopped_at`` of
  ``canary status --json``, and the times of ``timekeeper``, were Unix times.  In Python, read one
  with ``datetime.fromisoformat``.
- A job's ``status`` has ``exit_code``, not ``code``, and its ``reason`` is ``null``, never ``""``, if there is
  none.
- A measurement of yours named as one that Canary records (:ref:`the list <canary-measurements>`), such as
  ``duration`` or ``warning``, is ignored, with a warning.  It used to replace Canary's.  Rename it.
- ``canary status --json`` has whole job IDs without ``--full-ids``.
- ``session.lock`` has a new key, ``parent``: for a batch's session, the session and ID of the batch.
- The keys of a job's ``timekeeper`` have no underscore: ``started``, not ``_started``.  This holds in
  ``testcase.lock``, ``canary query`` and ``canary json``.
- ``testcase.lock`` is written when the job is set up and when it ends, not while it runs.  Read a
  running job with ``canary query JOB``.  It has no ``records``.  Its ``upstream`` is new.
- ``workspace.sqlite3`` moved to ``.canary/var/lib/``, and is rebuilt from the journal beside it.  Read
  it through ``canary status --json`` and ``canary query``, since its tables may change.
- A NaN or infinite measurement is ``null`` in JSON output.

Plugins and configuration
-------------------------

- Hooks are named ``canary_PHASE_start`` and ``canary_PHASE_finish``: ``canary_runteststart`` is
  ``canary_runtest_start``, and ``canary_sessionfinish`` is ``canary_session_finish``.  The former
  names still work.  :doc:`/developer/plugins/hooks` lists them.
- ``canary_resource_pool_count``, ``canary_resource_pool_count_per_node``,
  ``canary_resource_pool_types``, ``canary_resource_pool_describe``, ``canary_query_subcommand`` and
  ``canary_query_execute`` are removed.
- ``canary.app`` and ``canary.schema`` are removed.  Read results with
  ``canary.Workspace.load().load_jobs()``, and run jobs with the ``canary run`` command.
  ``config.add_section`` takes a JSON Schema (:doc:`/developer/plugins/configuration`).
- In a plugin, ``canary_runtest_start``, ``canary_runtest_finish`` and the other hooks that take a
  ``case`` also run for each batch of an HPC run, which has no parameters or keywords.  Return early
  when ``case.spec.launches`` is true.  The hooks of a ``canaryconf.py`` run only for jobs.
- What a ``canaryconf.py`` changes in ``os.environ``, the working directory or ``sys.path`` when it is
  imported is undone, with a warning.  Make such changes in ``canary_runtest_start``.
- ``--mail-to`` and ``canary cdash summary --mailto`` send through ``localhost``.  Sandia's mail servers
  were built in; name them in ``CANARY_SMTP_HOSTS``.
- The settings ``run:timeout`` and ``run:cache`` are ``timeout`` and ``cache``.  The old ones, and the
  hooks ``canary_subcommand`` (use ``canary_addcommand``) and ``canary_generator`` (use
  ``canary_collect_start``), warn until they are removed in January 2028.
- The ``resource_pool`` section is a whole pool, as in a ``--resource-pool-file``.  Counts such as
  ``resource_pool: {cpus: 4}`` are an error: use ``-r cpus=4``.
- A plugin loaded with ``-p FILE``, and a ``canaryconf.py``, cannot import a module beside it.  Put
  shared helpers in a package or on ``PYTHONPATH``.

.. _migration-ctest-vvtest:

Moving from CTest or vvtest
---------------------------

Canary runs both kinds of suite as they are:

.. code-block:: console

   $ canary run path/to/build        # a CMake build directory
   $ canary run path/to/vvt/tests    # a tree of .vvt files

:ref:`coming-from-ctest` gives the equivalent of each ``ctest`` option, and
:ref:`coming-from-vvtest` of each ``vvtest`` option.
