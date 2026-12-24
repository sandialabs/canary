.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-flow:

canary run program flow
=======================

This page follows ``canary run`` from the command line to the database. The API
(``/canary/run``) and the TUI join at ``app.run``. :doc:`/developer/architecture`
describes the packages named here.

.. code-block:: text

   main.main                             lifecycle.load (-C, --canary-dir, -p), build the parser
     |                                   (canary_addcommand, canary_addoption), parse argv,
     |                                   lifecycle.configure (-f, -c, -v, ...), app.start
     |                                   (canary_configure)
   cli/run.py  Run.execute               from_namespace(RunOptions, args)
     |
   app.run(RunOptions)                   app/run.py
     |  apply_settings(options)          --timeout, --style, --copy-all-resources -> config
     |  resolve_request                  pathspec -> scan paths | spec ids | view paths
     |  open_workspace / wipe_workspace
     |  _resolve_specs                   Engine.collect (generation: generators -> JobSpecs,
     |                                   cached in the database), then select / filters
     v
   Engine(workspace).run(specs, only=..., view_t=..., request=RunRequest(...))
     |
     |-- prepare -> Session
     |     construct_jobs                specs + latest results -> Jobs
     |     _select                       RuntimeSelector: resource capacity, rerun strategy
     |                                   (--only), session timeout
     |     _retarget                     move unmasked jobs into the new session directory
     |     canary_session_jobs           a root session: a backend may return jobs that run
     |                                   these (canary_hpc, canary_dist: a launching job per batch)
     |     canary_session_start          (a root session: one no batch launched)
     |
     '-- execute(session)
           ViewManager.start             live view of the session
           _run_session
             execution.runtest.canary_runtests(Runner)
               canary_runtests_start
               canary_runtests           first backend to answer wins; each ends in
                 default_runtests        ResourceQueue + ResourceQueueExecutor (worker pool):
                                         canary_dist with the pool server as the pool,
                                         canary_flux inside a Flux allocation
                   JobExecutor per job:  canary_runtest_start -> canary_runtest -> canary_runtest_finish
                   job events            -> ExecutionContext.record -> journal, live view
               canary_runtests_finish    (canary_hpc: journal the jobs a batch never started)
           end of session                expand_launching: a launching job becomes the jobs it launched;
                                         journal final jobs, reconcile_running_jobs,
                                         pack the sessions they ran in
           canary_session_finish
           Session.save                  session.lock with finished_on: now the latest session
     |
   session.returncode                    becomes canary's exit code

Points to know
--------------

* **Every process journals; readers fold.** Workers and the sessions batches
  launch append what changed in their jobs to the journal, and every
  read of job state catches the index up from it first
  (:doc:`/developer/journal`). The parent journals the final in-memory state of
  every job when the run ends, and ``reconcile_running_jobs`` marks any job still
  left running as a failure.
* **Backends see the context, not the workspace.** A ``canary_runtests``
  implementation gets a ``Runner`` that holds the jobs and an
  :class:`~_canary.execution.context.ExecutionContext`, whose fields are the
  root, the session, cache and reports directories, and ``record``.
  ``default_runtests`` is registered ``trylast``, so a plugin backend runs
  first.
* **A batch launches a session.** ``python3 -m canary_hpc.exec BATCH_DIR`` (or
  ``canary_dist.exec``),
  set up with ``lifecycle.resume`` from the batch's ``config.json`` alone, calls
  ``app.run_batch(spec_ids, workspace, parent=...)``, which runs the batch's
  specs with ``only="all"`` in a new session whose ``parent`` is the batch, its
  upstreams masked and read from the index and their locks.  The batch's job, in
  the worker of the session that submitted it, loads the jobs from the workspace
  into that session, gives a status to those the batch left unfinished, and packs
  the session once the scheduler reports the batch ended.
* **The API and TUI run the same way.** ``/canary/run`` is a ``work``
  endpoint, and its worker process calls ``app.run`` with the validated
  ``RunOptions``. The TUI calls ``app.run_in_subprocess(RunOptions)`` and
  follows progress through the event spool.

See also
--------

* :doc:`/developer/architecture`
* ``src/_canary/engine/__init__.py`` and ``src/_canary/execution/runtest.py``,
  whose module docstrings describe these layers in more detail.
