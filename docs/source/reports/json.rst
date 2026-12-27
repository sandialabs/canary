.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reporting-json:

JSON report
===========

``canary json`` writes the latest result of every job in the workspace to one JSON file, for scripts and dashboards.  It has everything about the job but its :doc:`notes </results/notes>`, which ``canary query -j JOB notes`` prints.  To query results interactively, use :doc:`/results/query`.

:Commands: :ref:`canary json <canary-json>`, :ref:`canary run <canary-run>`
:See also: :doc:`/reports/junit`, :doc:`/results/query`

The default output is ``canary.json``; ``-o FILE`` names another path.  ``canary run --json`` writes ``./canary.json`` when the session finishes:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "ellipsis": 0, "cwd": "examples"}, {"args": "canary json", "cwd": "examples"}, {"args": "cat canary.json", "cwd": "examples"}]

Format
------

The file is one object keyed by job ID.  Each value is the job's serialized record.  The keys most scripts need are:

.. code-block:: json

   {
     "<job_id>": {
       "status": {"category": "PASS", "outcome": "SUCCESS", "reason": "", "code": 0},
       "state": {"phase": "DONE"},
       "measurements": {"duration": 0.64},
       "timekeeper": {"submitted": 0.0, "staged": 0.0, "started": 0.0,
                      "stopped": 0.0, "finished": 0.0},
       "spec": {
         "id": "<job_id>",
         "family": "first",
         "file_root": "/path/to/basic",
         "file_path": "first/first.pyt",
         "keywords": ["basic"],
         "parameters": {},
         "attributes": {},
         "timeout": 300.0,
         "command": ["python", "first.pyt"]
       },
       "workspace": {"path": "first/first", "session": "2026-12-12T14-47-37.854909"},
       "variables": {},
       "dependencies": [],
       "allocation": {"metadata": {}, "resources": {}, "state": "inactive"},
       "rparameters": {"nodes": 1, "cpus": 1, "gpus": 0}
     }
   }

``status.category`` and ``status.outcome`` are the names described in :doc:`/concepts/status`.  ``timekeeper`` holds Unix timestamps; ``-1.0`` means the job did not reach that phase.  ``measurements`` also holds the resource samples Canary takes while a job runs (``cpu_percent``, ``memory_rss_mb``, and so on) and any measurements the job recorded.  Besides the keys above, a record has ``mask``, ``records``, ``script_args`` and ``upstream``.  Run ``canary json`` on your own workspace to see them.
