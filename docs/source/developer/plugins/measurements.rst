.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developer-measurements-hooks:

Recording measurements and notes from hooks
===========================================

Hooks record measurements and notes in the process that owns the job, with the
job and session objects Canary passes in.  This page is for hook writers.  For the
user view (``canary measurement``, ``canary query``), see :doc:`/results/measurements`.

The API
-------

``case.add_measurement(name, value, replace=False)``
   Adds a job-level measurement.
``session.add_measurement(name, value)``
   Adds a session-level measurement.
``case.add_note(text, *, author=None)``
   Adds a :doc:`note </results/notes>` to the job's run, by *author* or else the user.
   A replayed hook adds it again.

Values must be JSON-serializable.  The first value recorded under a name in a run is
kept: recording the name again logs a warning and leaves the value as it was (the second
value is kept only in the journal), unless ``replace=True``.  Canary's own features record ``duration``, ``samples``,
``inputs``, ``command_line``, ``cpu_percent``, ``memory_rss_mb``, ``memory_vms_mb``
and ``num_threads``, unprefixed.  A plugin should prefix its names (``myplugin.name``).

Hook arguments are matched by name: the job hooks take ``case``, the session hooks
``session``.

Where to record
---------------

``canary_session_start(session)``
   Session facts known up front.
``canary_runtest_start(case)``
   Provenance or environment facts known before the job's command runs.
``canary_runtest_finish(case)``
   Post-processing of files the job created.
``canary_session_finish(session)``
   Values aggregated across jobs.

``canary_runtest_start`` and ``canary_runtest_finish`` run with the current directory set
to the job's directory.  Use ``trylast=True`` on a finish hook that depends on files
or values from other finish hooks.

Per-job post-processing
-----------------------

This finish hook reads a ``metrics.json`` the job wrote and records selected values:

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
       for name in ("throughput", "accuracy"):
           if name in data:
               case.add_measurement(name, data[name])

Prefer reading a file the job wrote for the purpose to parsing its log.

Every job's note
----------------

.. code-block:: python

   @canary.hookimpl(trylast=True)
   def canary_runtest_finish(case):
       outcome = case.status.outcome.name
       case.add_note(f"{outcome}: {case.status.reason or 'ok'}", author="myproject")

Session aggregation
-------------------

.. code-block:: python

   @canary.hookimpl
   def canary_session_finish(session: canary.Session) -> None:
       n = sum("accuracy" in job.measurements.data for job in session.jobs)
       session.add_measurement("jobs_with_accuracy", n)

Reading measurements
--------------------

In Python, ``load_jobs`` returns the latest result of each job in the workspace:

.. code-block:: python

   import canary

   for job in canary.Workspace.load().load_jobs():
       if job.measurements.data.get("accuracy", 0) > 0.95:
           mark_as_success(job.id)

The commands print JSON, for one session's jobs or for one job:

.. code-block:: console

   canary status -s LATEST --json --outcome all
   canary query -j JOB_ID measurements.loss
   canary query -s LATEST measurements.campaign

The request server serves the same data from ``/canary/query`` and
``/canary/measurement/list``, and the notes from ``/canary/annotate/list``
(:doc:`/automation/server/endpoints`).

If a hook's measurement is missing
----------------------------------

- Is the hook module loaded?  Canary loads ``canaryhooks.py`` from the directory it runs
  in, a ``canaryconf.py`` for jobs in its directory and below, or a module given with
  ``canary -p MODULE run ...``.  What canary logged (``canary log -s SESSION``) says ``Using hooks
  from FILE`` for each one.
- Does the hook take an argument named ``case`` (or ``session``)?
- Was the run started with the ``canary run`` command?  A bare in-process run
  does not load ``canaryhooks.py``.
- Was the value added from inside the test process?  ``Job.add_measurement`` called there
  is lost; use ``canary.get_instance().open()``.

See also
--------

- :doc:`/automation/extending/plugins`
- :doc:`/developer/plugins/hooks`
- :doc:`/reference/commands/query`
