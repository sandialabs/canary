.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-measurements:

Measurements
============

Measurements are structured values attached to jobs or sessions.  They are
persisted with the run state, exposed through ``canary query``, and available to
reporters and later automation.

Use the user guide page :doc:`/user/usage.plugins` for examples such as
recording git SHAs or parsing a metrics file.  This page describes the
measurement API and where it fits in the run lifecycle.

Data model
----------

Two public APIs are used to attach measurements:

``case.add_measurement(name, value)``
  Adds or updates a job-level measurement.

``session.add_measurement(name, value)``
  Adds or updates a session-level measurement.

Values should be JSON-serializable.  Scalars are common, but lists and mapping
values are also fine when a measurement naturally has structure.

Canary's default plugins record some measurements of every job (``command_line``,
``duration``, ``inputs``, ``cpu_percent``, ...), and other plugins and hooks add their
own, all through ``add_measurement`` into one flat namespace.  The first value recorded under a name in a run is kept: recording the name again raises
``MeasurementExists`` (a ``ValueError``), unless ``replace=True`` (to update a value you
recorded yourself).  Give yours your own names (``solve_time``, not ``duration``); plugins
should prefix theirs (``myplugin.name``).  The default plugins
record ``duration``, ``samples``, ``inputs``, ``command_line``, ``cpu_percent``,
``memory_rss_mb``, ``memory_vms_mb`` and ``num_threads``, unprefixed.
``canary query job JOB_ID measurements`` shows what a job has.

Add measurements from hooks, which run in the process that owns the job, or from inside
the job through its lock file (see :ref:`measurements-from-the-job`).

.. _measurements-from-the-job:

From inside the job
-------------------

The job's ``testcase.lock`` holds its measurements and records.  A job adds to it with
``open()``; when the block exits, the values are written to the lock, and Canary keeps
them when it saves the job after the run, whether the job passed, failed or timed out:

.. literalinclude:: /examples/measurements/measurements.pyt
   :language: python
   :lines: 15-30

``f.add_measurement(name, value, replace=False)`` follows the same rules as
``case.add_measurement``: a name already recorded this run raises ``MeasurementExists`` when
the block exits, after the block's other values are written.  What was added is written
even if the block raises; a job killed inside the block loses it.

.. _measurements-annotate:

From a shell job, or after the run: ``canary annotate``
-------------------------------------------------------

A job that is not Python (a shell script, a solver's wrapper) adds records and
measurements with ``canary annotate``.  Run without ``--job``, it must run inside a canary
job: canary sets these in every job's environment, and ``canary annotate`` writes to the
lock they name, from any directory the job has moved to:

``CANARY_LOCKFILE``
  The absolute path of the job's ``testcase.lock``.
``CANARY_JOB_ID``
  The job's ID.  ``canary annotate`` refuses a lock that is not this job's.
``CANARY_SESSION``
  The session the job runs in.

.. code-block:: console

   canary annotate -r software name=my_fe_solver version=2026.2
   canary annotate -r note text="refined mesh at fillet" --author Claude
   canary annotate -r file '{"path": "out.exo", "bytes": 1024}'
   canary annotate -m max_stress=412.5 -m solver.iterations=17

``-r KIND`` takes ``KEY=VALUE`` fields, which are strings (``version=2026.10`` stays
``"2026.10"``), or a JSON object for numbers and nested values (``-`` reads it from
stdin).  ``-m`` values are parsed as JSON, falling back to a string.  ``-r`` and ``-m`` may
be repeated; each call is one locked write, so several processes of a job may call it at
once.  ``--author`` defaults to the user, and ``--replace`` replaces measurements already
recorded.  ``canary.get_instance()`` also finds the job through ``CANARY_LOCKFILE`` when
there is no ``testcase.lock`` in the current directory.

After the run
~~~~~~~~~~~~~

With ``--job``, ``canary annotate`` adds to a finished run: the job's latest, or its run in
``--session``.  This is for a person's or an agent's judgment of a result:

.. code-block:: console

   canary annotate --job JOB_ID -r note text="accepted for review" -m verdict=accepted
   canary annotate --job JOB_ID --session SESSION -m verdict=rejected --replace

The run's lock file and its database row are both updated; the row is updated in place,
so annotating an older run does not change which run is the job's latest.  If the lock
file is gone, only the database is updated, with a warning.  The request server's
``/canary/annotate`` does the same (:doc:`/user/usage.server.endpoints`).  Each measurement added after
the fact also gets a ``measurement`` record (``name``, ``value`` and, when it replaced one,
``previous``) by its author, so it is told apart from a value the job produced.  Runs that
are not done are refused.

Records
-------

Measurements are what a job produced.  Records are how the run came to be: who ran it,
which code versions it used, notes about it.  A job's records are a list in its lock file;
they are only ever appended to, and a new run starts with none, as it does with
measurements.

``case.add_record(kind, record, *, author)``
  Appends a record from a hook or plugin.

``f.add_record(kind, record, *, author=None)``
  Appends a record from inside the job (``with canary.get_instance().open() as f``).
  ``author`` defaults to the user running canary.

``canary annotate -r KIND KEY=VALUE ...``
  Appends a record from a shell script or any other program the job runs, or to a
  finished run (see :ref:`measurements-annotate`).

Canary stamps each record with an ``id``, the ``date`` and its ``author``:

.. code-block:: json

   {
     "id": "5d0c0c3e9f8b4a51a0f6c1d2e3b4a5f6",
     "author": "canary_git",
     "date": "2026-11-28T12:37:00-07:00",
     "kind": "file",
     "record": {"path": "model.pyt", "sha256": "...", "commit": "...", "dirty": true}
   }

``author`` names who added the record: a plugin (``canary_git``), a person
(``Tim Fuller``), an agent (``Claude``), or the job itself.  ``kind`` groups records:
``run``, ``description``, ``note``, ``software``, ``file``, ``dependency``, ``measurement``,
or a plugin's own (``myplugin.kind``).  ``record`` is a JSON-serializable dict.

Give every job a ``description`` record saying what it checks and why, and a ``note``
with its overall result in words (and a verdict, or headline numbers), so the results
explain themselves to whoever reads them later.  Write them from the job or, for every
job at once, from a project plugin:

.. code-block:: python

   # in the job
   with canary.get_instance().open() as f:
       f.add_record("description", {"text": "convergence of the rod problem under refinement"})
       f.add_record("note", {"text": f"observed order {order:.2f}", "verdict": verdict})

   # in canaryhooks.py
   @canary.hookimpl(trylast=True)
   def canary_runtest_finish(case):
       outcome = case.status.outcome.name
       case.add_record("note", {"text": f"{outcome}: {case.status.reason or 'ok'}"}, author="myproject")

Canary itself adds a ``dependency`` record, by ``canary``, for each upstream job when a job
starts: which run of it the job used.  Its ``session`` is the session that produced the
upstream result, which is an earlier one when only the downstream job is rerun:

.. code-block:: json

   {"id": "<upstream job id>", "name": "a", "session": "2026-11-28T19-36-58.360913",
    "exec_path": "a", "outcome": "SUCCESS", "when": "on_success"}

``canary query job JOB_ID records`` shows a job's records, and ``canary query job JOB_ID
--all-runs`` each run's, oldest first.  They are also stored with the
job's result in the workspace database, so they outlive the session's lock files, and the
``records`` view (one row per record: ``spec_id``, ``spec_name``, ``session``, ``id``,
``author``, ``date``, ``kind``, ``record``) answers questions across jobs and sessions:

.. code-block:: console

   $ canary query db "SELECT spec_name, session FROM records
       WHERE kind = 'software' AND json_extract(record, '$.version') = '2026.2'"

Through the request server, ``/canary/query/job/ID/records`` gives one run's records and
``/canary/query/db`` runs the same SQL (:doc:`/user/usage.server.endpoints`).

.. warning::

   Rerunning jobs in place, inside a view or session, replaces that run's measurements
   and records (see :doc:`/user/usage.rerun`).  Run a new session to keep both runs.

Hook arguments are matched by name: the job hooks take ``case``, the session hooks
``session``.

Canary also records some measurements for every job: ``command_line``, ``duration``,
``cpu_percent``, ``memory_rss_mb``, ``memory_vms_mb``, ``num_threads``, ``samples``
(resource-usage samples taken while the job ran) and ``inputs`` (the files staged into
the job's directory).

Adding Measurements
-------------------

**Session.add_measurement**: Add session-level measurements

.. code-block:: python

   @canary.hookimpl
   def canary_sessionstart(session):
       session.add_measurement("campaign", "optimization-run-1")
       session.add_measurement("objective", "minimize_loss")

**Job.add_measurement**: Add job-level measurements

.. code-block:: python

   @canary.hookimpl
   def canary_runtest_finish(case):
       case.add_measurement("max_memory", get_max_memory())
       case.add_measurement("peak_cpu", get_peak_cpu())

Measurement Hooks
-----------------

Measurements can be added at several points in the lifecycle:

.. code-block:: python

   @canary.hookimpl
   def canary_sessionstart(session):
       # Session startup measurements
       session.add_measurement("start_time", time.time())

   @canary.hookimpl
   def canary_sessionfinish(session):
       # Session completion measurements
       session.add_measurement("duration", calculate_duration())

   @canary.hookimpl
   def canary_runteststart(case):
       # Pre-execution measurements (before the job command runs)
       case.add_measurement("initial_resources", get_resources())

   @canary.hookimpl(trylast=True)
   def canary_runtest_finish(case):
       # Post-execution measurements
       case.add_measurement("final_resources", get_resources())

In practice:

``canary_runteststart``
  Use for provenance or environment facts that are already known before the job
  command runs.

``canary_runtest_finish``
  Use for post-processing files created by the job and turning them into
  structured measurements.

``canary_sessionfinish``
  Use for values aggregated across many jobs.

Both ``canary_runteststart`` and ``canary_runtest_finish`` run with the current
working directory set to the job workspace.

Example: per-job post-processing
--------------------------------

The most common measurement hook is ``canary_runtest_finish``.  The example
below reads a ``metrics.json`` file produced by the job and stores selected
values as measurements.

.. code-block:: python

   import json
   from pathlib import Path

   import canary


   @canary.hookimpl(trylast=True)
   def canary_runtest_finish(case: canary.Job) -> None:
       metrics_file = Path("metrics.json")
       if not metrics_file.exists():
           return

       data = json.loads(metrics_file.read_text())
       if "throughput" in data:
           case.add_measurement("throughput", data["throughput"])
       if "accuracy" in data:
           case.add_measurement("accuracy", data["accuracy"])

``trylast=True`` is often appropriate when a finish hook depends on files or
state produced by other finish hooks.

Example: session aggregation
----------------------------

Session-level measurements are useful for rollups that do not belong to a
single job:

.. code-block:: python

   import canary


   @canary.hookimpl
   def canary_sessionfinish(session: canary.Session) -> None:
       n = 0
       for job in session.jobs:
           if "accuracy" in job.measurements.data:
               n += 1
       session.add_measurement("jobs_with_accuracy", n)

Querying Measurements
---------------------

A job's and a session's measurements are under ``measurements``, by name:

.. code-block:: console

   $ canary query -s latest measurements.campaign
   "optimization-run-1"

   $ canary query -j JOB_ID measurements.max_memory
   1024

   $ canary query -j JOB_ID measurements        # every measurement of the job

   $ canary query session latest measurements.jobs_with_accuracy
   12

Quote a name that holds dots, as in jq:

.. code-block:: console

   $ canary query -j JOB_ID 'measurements."myplugin.solve_time"'
   $ canary query jobs --session latest --where 'measurements."myplugin.solve_time">60'

Across jobs, with SQL against the results table:

.. code-block:: console

   $ canary query db "SELECT spec_name, json_extract(measurements, '$.accuracy') AS accuracy
                      FROM results WHERE accuracy IS NOT NULL"

SQLite's JSON paths quote a dotted name the same way: ``'$."myplugin.solve_time"'``.

Using Measurements for Agents
-----------------------------

Agents read measurements through the Python read API (plain dicts and lists, for
the workspace in the current directory):

.. code-block:: python

   from _canary.app import queries

   for job in queries.session_jobs("latest"):  # every job's record, with its measurements
       if job["measurements"].get("accuracy", 0) > 0.95:
           mark_as_success(job["id"])
       else:
           schedule_for_review(job["id"])

   queries.job_document("JOB_ID")["measurements"]["loss"]           # one job's value
   queries.session_document("latest")["measurements"]["campaign"]   # the session's own

Measurement Best Practices
--------------------------

**Structured Data**:

- Use meaningful measurement names
- Store structured data instead of encoding many values into one string
- Prefer reading machine-written result files over scraping human-oriented logs

**Performance**:

- Minimize measurement overhead
- Cache expensive measurements
- Sample where appropriate

**Consistency**:

- Use consistent naming conventions
- Document measurement semantics
- Provide units where applicable

Measurement Examples
--------------------

**Performance Monitoring**:

.. code-block:: python

   @canary.hookimpl
   def canary_runtest_finish(case):
       # Performance metrics
       case.add_measurement("wall_seconds", case.timekeeper.total())
       case.add_measurement("cpu_utilization", get_cpu_utilization())
       case.add_measurement("memory_usage", get_memory_usage())

**Custom Metrics**:

.. code-block:: python

   @canary.hookimpl
   def canary_runtest_finish(case):
       # Domain-specific metrics
       if case.spec.family.startswith("ml_"):
           accuracy = parse_accuracy_from_output(case)
           loss = parse_loss_from_output(case)
           case.add_measurement("accuracy", accuracy)
           case.add_measurement("loss", loss)

**Resource Tracking**:

.. code-block:: python

   @canary.hookimpl
   def canary_sessionfinish(session):
       # Aggregate resource usage
       total_cpu_hours = calculate_total_cpu_hours(session)
       total_memory_gb = calculate_total_memory_gb(session)
       session.add_measurement("total_cpu_hours", total_cpu_hours)
       session.add_measurement("total_memory_gb", total_memory_gb)

Measurement Integration
-----------------------

**Configuration Integration**:

.. code-block:: python

   @canary.hookimpl
   def canary_addoption(parser):
       # command="run": canary run --track-metrics (omit for a global option,
       # given before the subcommand: canary --track-metrics run ...)
       parser.add_argument("--track-metrics", action="store_true", command="run")

   @canary.hookimpl
   def canary_runtest_finish(case):
       if canary.config.getoption("track_metrics"):
           case.add_measurement("custom_metric", calculate_metric())

**Environment Integration**:

.. code-block:: python

   @canary.hookimpl
   def canary_sessionstart(session):
       # Record environment information
       session.add_measurement("hostname", socket.gethostname())
       session.add_measurement("python_version", sys.version)

Avoiding Log Scraping
---------------------

When a test already writes a structured result file, read that file directly and
store the values as measurements.  Avoid parsing ad hoc text output when a more
stable source exists.

**Prefer structured measurements**:

.. code-block:: python

   # Good: Structured measurement
   @canary.hookimpl
   def canary_runtest_finish(case):
       case.add_measurement("test_result", parse_result_file("result.json"))

   # Bad: Log scraping
   @canary.hookimpl
   def canary_runtest_finish(case):
       with open(case.workspace.joinpath(case.stdout)) as f:
           for line in f:
               if "RESULT:" in line:
                   # Parse from log
                   pass

Measurement Troubleshooting
---------------------------

**Measurements Not Found**:

.. code-block:: console

   $ canary query -j JOB_ID measurements.loss
   ERROR: "No such key: 'loss'. Available keys: command_line, cpu_percent, ..."

- Is the hook module loaded (``canaryhooks.py`` in the directory ``canary`` runs from,
  or ``canary -p MODULE run ...``)?  The session log says ``Using hooks from FILE`` for
  each one.
- Does the hook take an argument named ``case`` (or ``session``)?
- Was a measurement added inside the test process written through
  ``canary.get_instance().open()``?  ``Job.add_measurement`` called there is lost.
- Was the run started with the ``canary run`` command?  The in-process
  ``_canary.app.run_request.run`` does not load ``canaryhooks.py``.
- Inspect one job directly with ``canary query job JOB_ID measurements``.

**Query Failures**:

- Validate measurement paths
- Check measurement existence
- Test query syntax

**Performance Issues**:

- Profile measurement collection
- Optimize expensive calculations
- Consider sampling strategies

See Also
--------

- :doc:`plugins`: Measurement plugin registration
- :doc:`hooks`: Measurement-related hooks
- :doc:`/user/commands/query`: Querying measurements
