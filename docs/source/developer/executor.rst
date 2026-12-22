.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-executor:

The executor
============

:class:`~_canary.execution.queue_executor.ResourceQueueExecutor` runs a
session's jobs. It takes jobs from the
:class:`~_canary.execution.queue.ResourceQueue` (see :doc:`/developer/resource-pool`),
runs each in its own process, follows its events, and frees its resources
when it ends. ``default_runtests`` in :mod:`_canary.execution.runtest` sets
it up:

.. code-block:: python

   queue = ResourceQueue(lock=global_lock, resource_pool=rpool, store=store)
   queue.put(*runner.jobs)
   with ResourceQueueExecutor(queue, JobExecutor(), max_workers=..., event_bus=...) as ex:
       ex.add_listener(functools.partial(record_job_event, runner.context))
       ex.run()

Processes
---------

.. code-block:: text

   parent (canary)            ResourceQueueExecutor: queue, pool, listeners
     |  task_q (job) -->      one per worker
     |  <-- event pipe        job_* events
     +-- worker 0..N-1        _MainWorker, long-lived, started with spawn
           +-- job process    JobFunctor: one per job, forked (CANARY_INNER_START_METHOD)
                 +-- test     the job's command, launched in its own process group

* **The parent** owns the queue and the pool, so only the parent checks
  resources out and in. It also owns the listeners and ends the session
  (:doc:`/developer/flow`).
* **Workers** are long-lived ``spawn`` processes, ``max_workers`` of them.
  ``--workers`` sets the count, and ``CANARY_MAX_WORKERS`` caps the default.
  Each worker loads the parent's configuration snapshot once, then takes one
  job at a time from its ``task_q``.
* **A job process** is forked from the worker for each job, which is cheap
  for many small tests. It runs ``JobExecutor``, the per-job hooks
  ``canary_runtest_start``, ``canary_runtest`` and ``canary_runtest_finish``.
  The launcher runs the test's command in its own process group, so that
  Canary can kill the whole tree.

The number of workers limits concurrency, and so does the resource pool. A
job starts only when a worker is idle *and* its resources are free.

The main loop
-------------

``_run`` repeats these steps until the queue is empty and every job has
finished:

#. Read the events waiting on the worker pipes
   (``_check_finished_processes``).
#. Wait for an idle worker.
#. Call ``queue.get()`` and send the job to the worker's ``task_q``.

``queue.get()`` can raise ``Busy``, meaning nothing can start yet. The loop
then sleeps ``busy_wait_time`` and tries again. If nothing is in flight
either, the remaining jobs can never run, and they are marked ``BLOCKED``.
``Empty`` switches the loop to draining: it waits for the jobs in flight, then
returns.

The session timeout (``timeout:session``) is checked on every pass.
Exceeding it terminates all jobs and raises ``TimeoutError``. A
``canary.kill`` file in the session directory stops the run in the same way.
SIGTERM and SIGHUP raise ``SessionTerminated``.

Events
------

The job process reports its progress as dicts on a local queue. The worker
forwards them on its pipe, adding the job and worker IDs. The parent applies
each event to the job's ``ExecutionSlot`` and passes it to the listeners:

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Event
     - Parent's action
   * - ``job_submitted``, ``job_staged``, ``job_started``, ``job_stopped``
     - Record the timestamp on the job and move the slot between
       ``submitted`` and ``running``.
   * - ``job_updated``
     - Copy the attributes the job process changed onto the parent's job.
   * - ``job_finished``
     - The event carries the job's final state, with what its processes journaled
       (``Job.setstate``).  Then ``queue.done(job)`` frees its resources and the
       worker becomes idle.
   * - ``job_timeout``
     - The worker's watchdog killed the job. It finishes as ``TIMEOUT``, with what
       its processes had journaled (``job.refresh()``).
   * - ``job_died``
     - The job process exited without finishing. It finishes as ``ERROR``, as for a
       timeout.

Listeners are ``record_job_event``, which calls ``ExecutionContext.record``
to journal the job and update the live view, and the event bus
(:mod:`_canary.events`). With ``--fail-fast``, the first job that does not
pass raises ``FailFast`` and stops the session.

Timeouts and failures
---------------------

* **Job timeout.** The launcher enforces the job's timeout, times
  ``config.timeout_multiplier()``, and the job ends as ``TIMEOUT``.
* **Watchdog.** As a backstop, the worker kills the job's process tree if it
  outlives that limit plus a grace period. The grace is
  ``CANARY_WORKER_WATCHDOG_GRACE``, by default 10% of the limit, clamped to
  5-30 minutes. A job may declare a longer lifetime with
  ``watchdog_timeout()``; HPC batches do, to cover time waiting in the
  scheduler queue.
* **Crashed worker.** A closed pipe means the worker died. Its job finishes
  as ``job_died``, and ``_retire_and_restart_worker`` replaces the worker.
* **Lost parent.** Workers and job processes ask the kernel to send them
  SIGTERM if their parent dies (``set_parent_death_signal``), and they also
  poll for it. An orphaned test therefore does not keep running.
* **Consistency check.** ``_check_for_leaks`` raises ``StuckQueueError`` if
  the queue's busy jobs and the executor's in-flight slots ever disagree.

When the session ends, every unfinished job gets a terminal status from
``reconcile_unfinished_jobs`` in :mod:`_canary.execution.runtest`: interrupted
on Ctrl-C, broken if it had started, cancelled otherwise.

Experimental: one process per job
---------------------------------

``CANARY_EXECUTOR=forkserver`` selects
:class:`~_canary.execution.forkserver_executor.ForkServerExecutor` where Python's
``forkserver`` start method exists (Linux and macOS); elsewhere the executor above runs.
Each job runs in a fresh process forked from one fork server with canary imported, and
reports to the parent directly: there are no long-lived workers, and the parent runs the
watchdog and notices a job process that died.  A job process watches a pipe only the
parent can write to, so it stops its test when canary exits, even by SIGKILL, on macOS as
on Linux.

With 48 concurrent jobs on Linux it used about 58% less memory (990 MiB against
2,382 MiB) and about a third of the start-up CPU.  It is not the default because:

* it has not been run on macOS;
* each job reloads the configuration snapshot, about 0.12 s, which a job forked from a
  worker skips, so it is likely slower for many short jobs; preloading the plugins and
  configuration in the fork server would remove that;
* the fork server outlives a session in a long-lived process such as ``canary server``,
  keeping the modules it imported first (the environment, cwd and ``sys.path`` are taken
  from each session);
* a job killed while sending an event could leave a partial message in its pipe;
* the executor's unit tests exercise the worker it replaces, and CI does not run it.

See also
--------

* :doc:`/developer/resource-pool` for ``queue.get()`` and checkout.
* :doc:`/developer/flow` for how results reach the database.
* :doc:`/developer/plugin-system` for the per-job hooks.
