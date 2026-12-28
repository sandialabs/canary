.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reporting-json:

JSON report
===========

``canary json`` writes the latest result of every job in the workspace to one JSON file, for scripts and dashboards.  To query results interactively, use :doc:`/results/query`.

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
       "status": {"category": "PASS", "outcome": "SUCCESS", "reason": null, "exit_code": 0},
       "state": {"phase": "DONE"},
       "measurements": {"duration": 0.64},
       "notes": [{"author": "ann", "date": "2026-12-26T09:20:11-07:00", "text": "accepted",
                  "session": "2026-12-12T14-47-37.854909"}],
       "timekeeper": {"submitted": "2026-12-12T14:47:37.861204-07:00",
                      "staged": "2026-12-12T14:47:37.870112-07:00",
                      "started": "2026-12-12T14:47:37.902377-07:00",
                      "stopped": "2026-12-12T14:47:38.541920-07:00",
                      "finished": "2026-12-12T14:47:38.553018-07:00"},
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

``status.category`` and ``status.outcome`` are the names described in :doc:`/concepts/status`; ``status.reason`` is ``null`` if there is none.  A time of ``timekeeper`` is ``null`` if the job did not reach that phase.  ``measurements`` also holds the resource samples Canary takes while a job runs (``cpu_percent``, ``memory_rss_mb``, and so on) and any measurements the job recorded.  ``notes`` are the :doc:`notes </results/notes>` on the job and its runs, oldest first; each also has an ``id``, and says what it is ``on``, with the ``on_id`` and ``attempt``.  ``mentions`` are the notes elsewhere whose text refers to the job (:ref:`note-references`), each ``{"note": {...}, "refs": [...], "ambiguous": false}``.  If the notes cannot be read, Canary warns and leaves both keys out.  Besides the keys above, a record has ``mask``, ``script_args`` and ``upstream``.  Run ``canary json`` on your own workspace to see them.
