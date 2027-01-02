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

   canary                     ResourceQueueExecutor: queue, pool, listeners
     |  requests (job) -->    one pipe
     |  <-- events            one pipe, written by the broker and the job processes
     +-- broker               Broker: loads canary once, started with spawn
           +-- job process    one per running job, forked
                 +-- test     the job's command, in its own process group

* **Canary** owns the queue and the pool, so only it checks resources out and in. It also
  owns the listeners and ends the session (:doc:`/developer/flow`).
* **The broker** (:mod:`_canary.execution.broker`) loads the session's configuration and
  plugins once, and forks a process for each job. A job's process shares that memory, so each
  running job costs little. Canary cannot fork safely itself, because it has threads; the broker
  has none.
  It starts processes, watches them and stops them, and nothing else: it knows nothing of
  resources, dependencies or results.
* **A job process** runs ``JobExecutor``, the per-job hooks ``canary_runtest_start``,
  ``canary_runtest`` and ``canary_runtest_finish``, journals the job, and exits. The launcher
  runs the test's command in its own process group, so that Canary can kill the whole tree.

``--workers`` limits how many jobs run at once (``CANARY_MAX_WORKERS`` caps its default), and
so does the resource pool.

The main loop
-------------

``_run`` repeats these steps until the queue is empty and every job has finished:

#. Read the events waiting on the pipe (``_check_finished_processes``).
#. If ``max_workers`` jobs are running, wait for an event.
#. Call ``queue.get()`` and send the job to the broker.

``queue.get()`` can raise ``Busy``, meaning nothing can start yet. The loop then waits for an
event and tries again. If nothing is in flight either, the remaining jobs can never run, and
they are marked ``BLOCKED``. ``Empty`` switches the loop to draining: it waits for the jobs in
flight, then returns.

The session timeout (``timeout:session``) is checked on every pass. Exceeding it terminates all
jobs and raises ``TimeoutError``. A ``canary.kill`` file in the session directory stops the run
in the same way. SIGTERM and SIGHUP raise ``SessionTerminated``.

Events
------

An event says that something happened; the journal says what. Each is one write of at most
``PIPE_BUF`` bytes, so those of different processes do not mix; a larger one is
dropped, with a warning. Canary applies each event to the
job's ``ExecutionSlot`` and passes it to the listeners:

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
     - Record when the job ended. Its resources stay taken until the process exits.
   * - ``job_exited``
     - From the broker. Read the job's final state from its journal (``Job.refresh``),
       then ``queue.done(job)`` frees its resources. Without a ``job_finished`` before it, the
       process died, and the job ends as ``ERROR``; or as ``TIMEOUT``, if the broker's
       watchdog stopped it. Listeners then get ``job_finished``.

Listeners are ``record_job_event``, which calls ``ExecutionContext.record``
to journal the job and update the live view, and the event bus
(:mod:`_canary.events`). With ``--fail-fast``, the first job that does not
pass raises ``FailFast`` and stops the session.

Timeouts and failures
---------------------

* **Job timeout.** The launcher enforces the job's timeout, times
  ``config.timeout_multiplier()``, and the job ends as ``TIMEOUT``.
* **Watchdog.** As a backstop, the broker stops a job's process if it
  outlives that limit plus a grace period. The grace is
  ``CANARY_WORKER_WATCHDOG_GRACE``, by default 10% of the limit, clamped to
  5-30 minutes. A job may declare a longer lifetime with
  ``watchdog_timeout()``; HPC batches do, to cover time waiting in the
  scheduler queue.
* **Dead broker.** Its jobs are interrupted, and the next job starts another broker. Each job
  process reads a pipe whose write end only the broker holds: when it closes, the process stops
  its test, journals the job and exits. Canary finishes those jobs once the event pipe, which
  the job processes hold open, has closed too.
* **Dead canary.** The broker sees the request pipe close, interrupts its jobs, and exits.
* **Consistency check.** ``_check_for_leaks`` raises ``StuckQueueError`` if
  the queue's busy jobs and the executor's in-flight slots ever disagree.

When the session ends, every unfinished job gets a terminal status from
``reconcile_unfinished_jobs`` in :mod:`_canary.execution.runtest`: interrupted
on Ctrl-C, broken if it had started, cancelled otherwise.

See also
--------

* :doc:`/developer/resource-pool` for ``queue.get()`` and checkout.
* :doc:`/developer/flow` for how results reach the database.
* :doc:`/developer/plugin-system` for the per-job hooks.
