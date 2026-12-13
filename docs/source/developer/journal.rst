.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-journal:

The journal and its index
=========================

The journal is an append-only record of what happened to each job.  Its index is a set of
SQLite tables folded from it, which can always be rebuilt from the journal.  Runs write the
journal beside ``testcase.lock`` and the ``results`` table, which are still what canary
reads (:doc:`/developer/flow`).  The test suite checks after every test that the index
and ``results`` agree.

Segments
--------

A journal is a directory, ``.canary/journal`` in a workspace.  Its ``live/``
subdirectory holds one segment per writing process, named
``<host>~<pid>~<start_ns>.jsonl``:

.. code-block:: text

   .canary/journal/live/
     node12~4711~1765599999000000000.jsonl
     node12~4790~1765600002000000000.jsonl

:class:`~_canary.util.journal.JournalWriter` creates its segment with ``O_EXCL`` on the
first append and writes each record as one line with one ``write()``.  No two processes
write the same file, so a segment needs no lock and lines never interleave, on NFS too.
A writer never reopens a segment: a restarted or forked process starts its own.

A reader keeps a byte offset per segment and reads only complete lines.  A last line
without its newline is still being written, or was torn by a crash, and is not read.

Who writes
----------

:mod:`_canary.core.jobjournal` writes a job's records.  ``Job.save()`` writes what
changed since the process last wrote the job: a ``job.state`` when its narrow state
changed, and the measurements and records it has not written.  ``TestInstance.open()``
writes what the test added, and ``canary annotate --job`` its annotations.  The session's
parent writes each job when it spools it and at the end of the session, closes the jobs
left unfinished, and then catches up the index.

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
     - How many bytes of each segment have been applied.

``catch_up()`` reads the bytes of each segment past its watermark, applies them as
upserts and moves the watermarks, all in one transaction.  ``reindex()`` drops the
tables and folds the whole journal again in Python.

``journal_meta`` stores the projection version, ``PROJECTION_VERSION``.  The index is a
cache, so when a table, a column or a rule changes, bump the version instead of writing a
migration: an index of another version is dropped and folded again on its next
catch-up.  ``PRAGMA user_version`` belongs to the ``results`` schema and is not used.

A segment shorter than its watermark was replaced or truncated.  Catch-up reports it and
leaves it alone; ``reindex()`` rebuilds from what is there.
