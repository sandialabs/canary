.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-journal:

The journal and its index
=========================

The journal is an append-only record of what happened to each job.  Its index is a set of
SQLite tables folded from it, which can always be rebuilt from the journal.  Canary reads job
state from the index (see `Readers`_).  Runs still write ``testcase.lock`` and the
``results`` table beside the journal (:doc:`/developer/flow`); the test suite checks after
every test that the index and ``results`` agree.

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

Any process may write into a session after it ended: ``canary annotate``, ``canary exec
--session``, or a session that reruns an earlier session's jobs in place.  Its file is read
like any other; ``annotate`` and the rerunning session pack the session again.  ``canary rm --session`` removes the
session's journal and its rows in the index.

Who writes
----------

:mod:`_canary.core.jobjournal` writes a job's records.  ``Job.save()`` writes what
changed since the process last wrote the job: a ``job.state`` when its narrow state
changed, and the measurements and records it has not written.  ``TestInstance.open()``
writes what the test added, and ``canary annotate --job`` its annotations.  The session's
parent writes each job when it spools it and at the end of the session, and ``put_results``
writes each job it stores.  At the end of a session the parent closes the runs the index
holds unfinished (``reconcile_running_jobs``) with a ``RECONCILER`` state, and packs each
session its jobs wrote to.

A process finds the journal in ``CANARY_JOURNAL``, which the session sets for the
processes it starts, or else beside the ``sessions`` directory that holds the job.

``attempt`` is when the run was submitted, in microseconds
(``Timekeeper._submitted``).  The ``results`` table orders a job's runs by the same time,
so a rerun into the same session outranks the earlier run in both.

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
     - ``name``, ``value`` and ``replace``.
   * - ``job.record``, ``job.annotation``
     - A record made by ``make_record``: ``kind``, ``author``, ``date``, ``record``.  Its
       id is the record's id.  Annotations are records added after the run.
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
   attempt, a later phase beats an earlier one, and at the same phase the session's
   parent (authority 2) beats the job's runner (1), which beats the reconciler that closes
   jobs left running when a session ends (0).  The parent copies the runner's state when a
   job ends normally; when it stops a job (a timeout, ``--fail-fast``, a signal), it knows
   why, where the runner saw only an interrupt.
``measurement`` (``job_measurements``)
   The first value recorded in a run is kept, unless a value was recorded with
   ``replace``; then the last of those is kept.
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
     - The definition and execution path of each attempt.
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
reader that finds it held reads the index as it stands.  The first catch-up on a workspace
whose ``results`` holds runs of sessions that have no journal (sessions run by a canary that
kept none) journals those runs once, with the authority ``MIGRATED``, which every other
writer outranks.  A session that has a journal is never migrated: it may be running, its
writes not yet caught up.

The ``results`` table is still written, by ``put_results``, which also journals each job
it stores, and by ``reconcile_running_jobs``, which also journals the runs it closes.
