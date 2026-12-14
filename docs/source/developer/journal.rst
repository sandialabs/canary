.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-journal:

The journal and its index
=========================

The journal is an append-only record of what happened to each job.  Its index is a set of
SQLite tables folded from it, which can always be rebuilt from the journal.  Canary reads job
state from the index (see `Readers`_); ``results`` is a view of it.  Runs still write
``testcase.lock`` beside the journal, and processes that wait on a running job read the
lock (``Job.refresh()``).

Files
-----

A journal is a directory, ``.canary/journal`` in a workspace, with a directory per state and
in each a directory per session, so ``ls inflight`` shows the sessions being written now:

.. code-block:: text

   .canary/journal/
     inflight/2026-12-13T06-08-32.659120/node12~4711~1765599999000000000.jsonl   being written
     completed/2026-12-13T06-08-32.659120/node12~4790~1765600002000000000.jsonl  finished
     completed/2026-12-12T21-40-03.112408/pack-3f9a….jsonl                       an ended session

:class:`~_canary.util.journal.JournalWriter` keeps one file per session it writes to,
created in ``inflight/<session>/`` with ``O_EXCL`` on the session's first record.  Each
record is one line written with one ``write()``.  No two processes write the same file, so a
file needs no lock and lines never interleave, on NFS too.  When the writer closes, it
moves its files to ``completed/<session>/`` and removes ``inflight/<session>/`` if that
left it empty; a restarted or forked process starts its own files.  A file that cannot be
closed or moved is logged and left where it is.

A reader keeps a byte offset per file, keyed by session and file name, which a file keeps
when it moves.  It reads only complete lines: a last line without its newline is still
being written, or was torn by a crash, and is not read.

When a session ends, its parent moves the files that writers on its host left in
``inflight/`` after they exited, then merges the session's completed files into one pack,
keeping one copy of each record id.  The pack is synced and renamed into place before the
files it replaces are removed.  A writer is known to have exited only from its pid on the
same host and in the same pid namespace, which the host part of the file name records
(``node12+4026531836``), since containers may share a host name: a file moved while its writer still has it open would lose what is written
after.  So a file from another host, or from a writer that outlived the session, stays in
``inflight/``, where catch-up still reads it.  If the parent is killed, nothing is packed.
The one exception is a session a batch launched (see below): once the scheduler reports the
batch's job finished, its processes are gone wherever they ran, and the process that
waited on the scheduler moves and packs the files of every other host too.

Any process may write into a session after it ended: ``canary annotate``, a Flux job run
by ``app.exec_job``, or a session that reruns an earlier session's jobs in place.  Its file is read
like any other; ``annotate`` and the rerunning session pack the session again.  ``canary rm --session`` removes the
session's journal and its rows in the index.

Who writes
----------

:mod:`_canary.core.jobjournal` writes a job's records.  ``Job.save()`` writes what
changed since the process last wrote the job: a ``job.state`` when its narrow state
changed, the measurements and records it has not written, a ``job.created`` when what the
lock holds beyond the spec changed (``variables``, ``rparameters``, ``mask``,
``script_args``; the run's latest is kept) and a ``job.allocation`` when its resources
did.  ``TestInstance.open()`` writes what the test added, and ``canary annotate`` inside a
job its annotations; neither touches the lock.

A job's runner, and every process the job starts (``CANARY_JOB_ID`` set), name their files
with the job's tag (``<host>~<pid>~<start_ns>~<tag>.jsonl``).  The job's processes leave
theirs in ``inflight/`` when they close.  When the job ends its runner folds those files
into the job (``jobjournal.merge_job``: a measurement keeps the fold's value, with a
warning when it was not the runner's), renders the lock, sends the final state to the
session's parent with ``job_finished``, and moves the files to ``completed/``
(``complete_job``): the job's processes are gone once its launcher returned.  Reading only
``inflight/`` keeps this cheap: ``completed/`` of a running session gains a file per job.
A writer on another node is taken as gone too, since no pid check reaches it.  NFS caches
directory listings (``acdirmax``, 60 s by default), so a file a rank on another node created
late in the run may not be listed yet: its records miss the rendered lock, and the file
stays in ``inflight/``, where catch-up still reads it into the index.
The parent reads files only when a runner died or timed out (``Job.refresh()``), and
otherwise takes the state it is sent, already journaled.  A session clears
``CANARY_JOB_ID`` for itself, so a canary run inside a job writes as its own.

``testcase.lock`` is rendered by ``Job.save()`` when the job has none (it is being set up)
and when it is done; in between it is not rewritten, so ``canary query job`` is the live
answer.  It is a view: ``jobjournal.job_from_journal`` rebuilds a run, with the runs of its
upstreams that it used (its ``dependency`` records), from the journal alone, and
``tests/journal_render.py`` checks that what it renders is the lock.  A done job's lock shows
its allocation freed, whenever the executor frees it.  An asset put at ``testcase.lock`` or
``.canary`` breaks the job at setup.

The session's parent writes each job at every change of state it sees and at the end of
the session.  At
the end of a session the parent closes the runs the index holds unfinished
(``reconcile_running_jobs``) with a ``RECONCILER`` state, and packs each session its jobs
wrote to.  Every session does this, a launched one too.

A batch runs its jobs in a session of its own, which it launches: its ``session.lock``
names its ``parent``, the session and id of the batch, and so does each job of that session
(``ExecutionSpace.parent``), whose ``job.created`` record carries it.  An HPC batch is a job
of the session that submitted it, a meta job (``JobSpec.meta``) whose ``hpc`` attributes
name its jobs; its ``job.created`` record carries ``meta``.  ``job_runs`` keeps both as
columns (``meta``, ``parent_session``, ``parent_job``), so the jobs a batch launched are
found by its id, not by time or session
name: a scheduler that requeues a batch starts a second session, and a job's later run there
wins.  ``job_latest_results`` and ``results`` leave a meta job (``JobSpec.meta``, journaled
in ``job.created`` and kept as the ``meta`` column of ``job_runs``) out.

The batch's job, in the worker that waits on the scheduler, loads the batch's jobs from the
workspace into the launched session and, when the batch ends, gives the jobs it left
unfinished the reason it knows.  It journals them in that session, writes an ended
``session.lock`` if the batch never started it or was killed with it, and, only once the
scheduler has reported the batch's job ended, closes its file of the session and packs it:
a batch interrupted while its allocation runs leaves the files of the compute node's writers
where they are.  The session that submitted the batch reads the jobs the batch launched from
the index (``engine.jobs.expand_meta``, by the ``parent`` link) and closes any still
running.  The jobs a batch never launched (``--fail-fast`` stopped it first) are journaled
by the HPC plugin in ``canary_runtests_finish``, in the submitting session, launched by the
batch, with its outcome (``canary_hpc.batchspec.record_unstarted``); core keeps no list of a
batch's jobs.  So a session's listing and counts (``get_results_for_session``, ``get_outcome_counts_for_session``)
are the same rule in SQL as in memory.

A distributed batch still runs under the plugin's own ``canary_runtests``: the session that
submits it moves the batch's jobs into the launched session's directory first, and when the
batch ends reads each job's lock and journals it, then ends any batch session left without
an ended ``session.lock``.  A session with no parent is a root: only a root runs
``canary_session_jobs``, ``canary_sessionstart`` and ``canary_sessionfinish``.

A process finds the journal in ``CANARY_JOURNAL``, which each ``canary run`` sets to its own
workspace's journal for the processes it starts (so a canary started inside a job of another
workspace writes to its own), or else beside the ``sessions`` directory that holds the job.
``canary runhook`` journals the stored run before the hook runs, so a measurement the hook
changes is written as a replacement.

``attempt`` is when the run was submitted, in microseconds
(``Timekeeper._submitted``), so a rerun into the same session outranks the earlier run.

Records
-------

Every line is a record envelope:

.. code-block:: json

   {"v": 1, "id": "9f2c…", "kind": "job.state", "t": 1765600000.123,
    "w": "node12~4711~1765599999000000000",
    "job": "<spec id>", "session": "<session>", "attempt": 1765599989000000, "authority": 1,
    "payload": {"phase": "DONE", "status": "SUCCESS", "exit_code": 0, "started": 1765599990.0}}

``v`` is the envelope version and ``w`` the segment that holds the record.  ``t`` is the
writer's clock; it orders records only as a tie-breaker.  :mod:`_canary.core.jobrecords`
defines the kinds and a function that builds each:

.. list-table::
   :widths: 22 78
   :header-rows: 1

   * - Kind
     - Payload
   * - ``definition``
     - ``spec``, the job's frozen spec as JSON.  The record's id is the sha256 of the spec,
       so the same definition written twice is one record.
   * - ``job.created``
     - ``def`` (the definition's sha256) and ``exec_path``, for one attempt of a job.
   * - ``job.state``
     - ``phase`` and the job's whole narrow state: ``category``, ``status``, ``reason``,
       ``exit_code``, the times, ``failure_sig``.  It replaces the previous state, so it repeats the
       fields that still hold.
   * - ``job.measurement``
     - ``name``, ``value`` and ``action``, one of ``set``, ``replace`` and ``overruled``.
   * - ``job.record``, ``job.annotation``
     - A record made by ``make_record``: ``kind``, ``author``, ``date``, ``record``, and
       ``action``, ``append``.  Its id is the record's id.  Annotations are records added
       after the run.
   * - ``job.allocation``
     - ``resources``, the resources the job was given.

A reader skips records of another ``v`` or of a kind it does not know, and reports them.

The fold
--------

Each record converts to candidate rows of the index tables
(:func:`~_canary.core.jobrecords.candidate_rows`).  When two candidates have the same
key, the table's rule decides which is kept, looking only at the two rows:

``max`` (``job_latest``, ``job_runs``, ``job_allocations``)
   The row with the greater version wins.  The version of ``job_latest`` is
   ``(attempt, phase rank, authority, t, id)``: a rerun beats every state of an earlier
   attempt, a later phase beats an earlier one, and at the same phase the session's parent
   (authority 2) beats the job's runner (1), which beats the reconciler that closes jobs
   left running when a session ends (0), which beats results migrated from a workspace that
   kept no journal (-1).  Records an unreleased canary wrote with authority 3 fold by their
   number.  The parent copies the runner's state when a job ends normally; when it stops a job (a timeout, ``--fail-fast``, a signal), it knows
   why, where the runner saw only an interrupt.
``measurement`` (``job_measurements``)
   The earliest ``set`` of a name in a run (by ``t``, then id) is kept, unless a value was
   recorded with ``replace``; then the latest of those is kept.  A job, a test or
   ``canary annotate`` that records a name already recorded keeps the first value, warns,
   and journals its own as ``overruled``, which is kept as an event only: it cannot win,
   however its writer's clock compares.  A measurement written before actions carries
   ``replace: true`` instead, read as ``replace``.  A record whose ``action`` this canary
   does not know is skipped and reported, as an unknown kind is.
``set`` (``job_definitions``, ``job_records``, ``job_events``)
   One row per id.  Ids are random or content hashes, so two records with one id are
   copies of one record.

The result depends only on which records exist, not on the order they are read or how
often, so segments can be read in any order and a record read twice changes nothing.

The rules are written twice: in Python, as :class:`~_canary.core.jobrecords.Fold`, and
in SQL, as the upserts of :mod:`_canary.persistence.journal_index`.  ``tests/journal_fold.py``
checks that both give the same rows for random streams delivered shuffled and with
duplicates, and that it fails when one comparison is changed.  A new kind or rule goes
into both and into that test.

The index
---------

:class:`~_canary.persistence.journal_index.JournalIndex` keeps the tables in an SQLite file,
in the workspace beside ``results``:

.. list-table::
   :widths: 25 75
   :header-rows: 1

   * - Table
     - Holds
   * - ``job_latest``
     - The state of each job in each session.
   * - ``job_runs``
     - The definition and execution path of each attempt, whether it is a meta job, and the
       job that launched its session.
   * - ``job_measurements``
     - Each measurement of each attempt.
   * - ``job_records``
     - Records and annotations.
   * - ``job_events``
     - One row per record, with its payload when it is at most 512 bytes.
   * - ``job_definitions``
     - The searchable fields of each definition (spec id, family, keywords, file).  The
       spec itself stays in the journal.
   * - ``job_allocations``
     - The resources of each job's latest attempt.
   * - ``journal_watermarks``
     - How many bytes of each file (``session/name``) have been applied, and whether the
       file was read in ``completed/``.

``catch_up()`` reads the bytes of each file past its watermark, folds them in Python, upserts
the folded rows and moves the watermarks, all in one transaction.  Upserting rows folded
first gives the same tables as upserting each record's rows, since the fold does not depend
on grouping.  A file in ``completed/`` never changes, so once read there its watermark is
marked done and later catch-ups pass it by name, without a ``stat``: an ended session costs
one directory listing.

``finish_session()`` packs a session, drops its watermarks and reads the pack from the
start, which changes nothing already applied.  ``reindex()`` drops the tables and applies the
whole journal.

``journal_meta`` stores the projection version, ``PROJECTION_VERSION``.  The index is a
cache, so when a table, a column or a rule changes, bump the version instead of writing a
migration: an index of another version is dropped and folded again on its next
catch-up.  ``PRAGMA user_version`` belongs to the ``results`` schema and is not used.

A file shorter than its watermark was replaced or truncated.  Catch-up reports it and
leaves it alone; ``reindex()`` rebuilds from what is there.

Readers
-------

:class:`~_canary.persistence.database.WorkspaceDatabase` reads job state from two views of
the index with the columns of ``results``: ``job_results``, one row per run in each session,
and ``job_latest_results``, each job's latest run (highest ``attempt``, then the latest
state written).  ``status``, ``find``, ``list``, ``log``, the API, the TUI, the HTML report
and :class:`~_canary.workspace.reconstruction.JobReconstructor` all read through it.

Each read catches up first.  When every file is already applied it learns so without the
index's write lock and returns; otherwise it waits at most two seconds for that lock, and a
reader that finds it held reads the index as it stands.

``results`` and ``records`` are views over ``job_results``, kept for ``canary query db``
and scripts that read them.  A workspace whose ``results`` is a table, written by an earlier
canary, is converted when it is first opened: the runs of sessions that have no journal are
journaled once with the authority ``MIGRATED``, which every other writer outranks, and the
table is replaced by the view.  The runs are written under ``journal/.migrating`` and moved
into ``completed/`` once all are written, so a migration that fails leaves no session half
journaled.  The runs of a session that has a journal are not migrated:
they are in its journal already.
