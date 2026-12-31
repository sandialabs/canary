.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-journal:

The journal and its index
=========================

The journal is an append-only record of what happened to each job, and of the specs and
tags the workspace stores.  Its index is the whole database: SQLite tables folded from the
journal, and tables kept from those by triggers, so deleting ``workspace.sqlite3`` and
running ``canary reindex`` gives back the same workspace.  Canary reads job
state from the index (see `Readers`_); ``results`` is a view of it.  Runs still write
``testcase.lock`` beside the journal, and a process that waits on a running job folds the
job's files in ``inflight/``, or reads the lock once they are gone (``Job.refresh()``).

Files
-----

A journal is a directory, ``.canary/var/lib/journal`` in a workspace, with a directory per
state.  ``inflight/`` has a directory per session, so ``ls inflight`` shows the sessions
being written now.  ``completed/`` has a directory per month, flat within it, each file
named after its session:

.. code-block:: text

   .canary/var/lib/journal/
     inflight/2026-12-13T06-08-32.659120/node12~4711~1765599999000000000.jsonl  being written
     completed/2026-12/2026-12-13T06-08-32.659120~node12~4790~1765600002….jsonl  finished
     completed/2026-12/2026-12-12T21-40-03.112408~pack-3f9a….jsonl               an ended session

The layout serves the reader, not people.  Listing a directory on NFS costs about 0.2 ms
however few files it holds, so a directory per ended session made every catch-up list
thousands of directories once batches each had a session of their own.  The month is the
first seven characters of the session's name, which starts with when it began.

:class:`~_canary.util.journal.JournalWriter` keeps one file per session it writes to,
created in ``inflight/<session>/`` with ``O_EXCL`` on the session's first record.  Each
record is one line written with one ``write()``.  No two processes write the same file, so a
file needs no lock and lines never interleave, on NFS too.  When the writer closes, it
moves its files to ``completed/<month>/`` and removes ``inflight/<session>/`` if that
left it empty; a restarted or forked process starts its own files.  A file that cannot be
closed or moved is logged and left where it is.

A reader keeps a byte offset per file, keyed by session and writer name
(``journal.key``), which a file keeps when it moves.  It reads only complete lines: a last line without its newline is still
being written, or was torn by a crash, and is not read.

When a session ends, its parent moves the files that writers on its host left in
``inflight/`` after they exited, then merges the session's completed files into one pack,
keeping one copy of each record id.  The pack is synced and renamed into place before the
files it replaces are removed.  A writer is known to have exited only from its pid on the
same host and in the same pid namespace, which the host part of the file name records
(``node12+4026531836``), since containers may share a host name: a file moved while its writer still has it open would lose what is written
after.  So a file from another host, or from a writer that outlived the session, stays in
``inflight/``, where catch-up still reads it.  If the parent is killed, its session is
closed by the next ``canary run`` or ``canary reindex`` on its host
(:meth:`~_canary.workspace.workspace.Workspace.close_dead_sessions`): the candidates are the
sessions in ``inflight/``, and one is closed when ``session.lock`` still says ``running``,
this host wrote some of its files (a session's canary always writes one), and every writer
of those has exited.  A session a batch launched is left to the batch while the session
that ran the batch is running.  Its unfinished jobs are reconciled as ``INTERRUPTED``, it
is packed, and its ``session.lock`` says it crashed.  A writer on another host keeps its
file in ``inflight/``, and what it writes later outranks the interruption; a dead writer's
pid taken by another process keeps the session open until that one exits.
Two exceptions take a writer on another host to be gone.  A session a batch launched (see
below): once the scheduler reports the batch's job finished, its processes are gone
wherever they ran, and the process that waited on the scheduler moves and packs the files
of every other host too.  And ``canary reindex --close SESSION``
(:meth:`~_canary.workspace.workspace.Workspace.close_session`), when the user says the
canary that ran the session on another host is gone: it closes the session, the running
sessions its batches launched and its operation as the closer above would, packing the
files of every host, and refuses if a writer of them on this host is alive.  ``canary log``
and ``canary status`` name the host of a session running elsewhere (the ``host`` of its
``environment``) for that reason.

Any process may write into a session after it ended: ``canary measurement`` or a session
that reruns an earlier session's jobs in place.  Its file is read like any other;
``measurement`` and the rerunning session pack the session again.  A session is never removed
from the journal, except by the engine, of a session it prepared and discarded before it
ran.

Operations
----------

A command that changes the workspace (``run``, ``add``, ``rebaseline``, ``annotate``, ``measurement``,
``tag``, ``epic``, ``reindex``, ``runhook``; the deprecated ``select`` too, and ``collect``, which
journals as ``add``; a workspace written before ``canary add`` has ``collect`` operations) is an operation
(:meth:`~_canary.workspace.workspace.Workspace.operation`).  It writes ``op.begin`` when it
starts and ``op.end`` when it ends, in a shard of its own named for when it started and its
command (``2026-12-14T10-00-00.123456@run``; a session's name never holds ``@``).  Its file
stays in ``inflight/`` until it ends: a session ending inside it closes this process's
other files only, so a canary killed after its session is still found by the closer.  The
operation is opened in the application function the command calls, so a run made through
the API is one too.  Inside an operation of the same workspace, a block that would open
another is part of the first.

``op.begin`` holds the command line, the host environment (with the working directory) and,
for ``run``, ``add`` and ``tag`` (or ``select``), the ``request``: the options the
command was given, with the paths it scans resolved (``scanpaths``, ``from_root``), and for
``tag`` the ``action`` (``create``, ``message`` or ``delete``).  Options a plugin adds are in
the command line only.  The request says why the workspace changed, not what changed:
doing it again would not give the same specs, which depend on the files on disk, the
plugins and what was stored before.  What changed is in the ``spec`` and ``tag`` records
the operation writes (below).  A tag names the operation that made it (``op`` in its
record), and a bare ``canary tag`` shows that operation's command line.  ``run`` adds
its pathspec inside its operation, so the specs and the tag it stores belong to it.
``op.end`` repeats the begin and adds the outcome, and for ``add`` the number of
``specs`` it stored.

Specs and tags
--------------

``WorkspaceDatabase.put_specs`` journals a ``spec`` record for each spec whose blob's digest
differs from the stored one, so adding an unchanged suite writes nothing.  A test's spec is
never deleted: one whose file is gone is masked, which is a new record.  ``put_selection``,
``set_tag_message`` and ``delete_selection`` journal ``tag`` records.  A tag may have no specs;
``canary tag`` stores none when nothing matches.  The records go in the file of the current operation, or outside one (the
database used directly) in a shard of their own, ``<time>@store``, closed at once.

An add of a large suite writes tens of thousands of records, so they are written with
one ``write()`` (``JournalWriter.extend``): one per record took seconds on a network
filesystem.  They are then written through to the index
(:meth:`~_canary.persistence.journal_index.JournalIndex.write_through`): folded from the
records in memory and upserted, and the watermark of the file moved past them, in one
transaction, without reading them back.  That is done only when the watermark stands where
the records start, so that moving it skips nothing; otherwise the index catches up.  A store
the journal refuses raises, and the operation fails: a change only the index held would be
lost by the next reindex.

A write transaction raises SQLite's page cache to 512 MiB, given back when it ends: the
default 2 MiB spills dirty pages to the file before the commit, a small write each, and a
database is created with 16 KiB pages for the same reason.  On a slow filesystem storing
27k specs took 12.6 s with the defaults and 1.3 s with both.

A session prepared in an operation names it as ``op`` in its ``session.created``.  A session
a batch launched names its parent job instead, so every session leads back to an
operation.  Removing a session keeps the operation that prepared it and adds the operation
of its removal.  An operation whose canary exited before it ended is closed with the dead
sessions, by an ``op.end`` with no return code, which reads as interrupted.  A session
whose operation the index does not hold (its ``op.begin`` failed to write) is listed by
``canary log`` on its own.

Seals and verification
----------------------

A process that wrote into a session seals it when it has done: the session's canary at its
end, after the finish hooks, for its own session and each earlier one it reran jobs in (an
interrupted run too: the seal holds what it left); a closer that ended a dead session, or
a batch's; and ``canary runhook`` after its hooks, which then packs the session again.
The ``session.seal`` record holds a sha256 over a line per job with a state
(:func:`~_canary.core.jobrecords.seal`): its id, the definition of its latest attempt, the
id and status of its winning state, and how many records it has other than annotations.
At the end of a run it is read from the index job by job, so its cost follows the
session's jobs, not the workspace's.  An annotation (``job.annotation``, or a ``job.measurement`` that ``canary
measurement`` marks ``annotation``) changes no seal, and neither does a ``note``, so commentary
added later leaves the run sealed.  The seal is written before the session is packed, so it is in the pack.

``canary verify`` (:meth:`~_canary.persistence.journal_index.JournalIndex.verify`) folds
the whole journal in memory and reports as problems a completed file whose last line is
torn, a pack whose content does not match the hash in its name, a line that is not a
record, an index table that differs from the fold, and a sealed session whose jobs no
longer give its seal.  It notes records of kinds it does not know, annotations made after a
seal, finished sessions with no seal (their canary died between its end and its seal) and
interrupted operations.  It reads each file once, and holds the fold of the whole journal
in memory.  It exits 1 when it finds a problem, and is refused while a canary
uses the workspace, whose writes would read as differences.  The seal catches records lost
or added and a state replaced; it is not a signature, since anyone who can write the
journal can seal it again.

Who writes
----------

:mod:`_canary.core.jobjournal` writes a job's records.  ``Job.save()`` writes what
changed since the process last wrote the job: a ``job.state`` when its narrow state
changed, the measurements and records it has not written, a ``job.created`` when what the
lock holds beyond the spec changed (``variables``, ``rparameters``, ``mask``,
``script_args``; the run's latest is kept) and a ``job.allocation`` when its resources
did.  ``TestInstance.open()`` writes what the test added, ``canary measurement`` inside a
job its measurements and ``canary annotate`` its notes; none touches the lock.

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

``session.lock`` is rendered from a session's two records by
:func:`~_canary.workspace.session.render_lock`, with the summary of its jobs once it has
ended.  The session's canary renders it from the records it has just written and its jobs in
memory, when the session is prepared, starts and ends: the index may be held by another
process past the time a reader waits.  Its last record (after ``canary_session_finish``) is written before the
journal is packed, so it goes into the pack.  A closer (a dead session closed by
``canary run`` or ``canary reindex``, or a batch's session closed by its batch) reads the
index, journals a ``crashed`` state with the reconciler's authority and renders the lock from
the index (``workspace.session.crash``), as it does a lock left ``running`` by a session
the index shows ended.  ``lock_from_index`` renders any session's lock from the index
alone, its jobs and summary from the jobs' rows.  A session that ran nothing is removed
with its journal.

``testcase.lock`` is rendered by ``Job.save()`` when the job has none (it is being set up)
and when it is done; in between it is not rewritten, so ``canary query JOB`` is the live
answer.  It is a view: ``jobjournal.job_from_journal`` rebuilds a run, with the runs of its
upstreams that it used (its ``upstreams``), from the journal alone, and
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
of the session that submitted it, a launching job (``JobSpec.launches``) whose ``hpc`` attributes
name its jobs; its ``job.created`` record carries ``launches``.  ``job_runs`` keeps both as
columns (``launches``, ``parent_session``, ``parent_job``), so the jobs a batch launched are
found by its id, not by time or session
name: a scheduler that requeues a batch starts a second session, and a job's later run there
wins.  ``job_latest_results`` and ``results`` leave a launching job (``JobSpec.launches``, journaled
in ``job.created`` and kept as the ``launches`` column of ``job_runs``) out.

The batch's job, in the worker that waits on the scheduler, loads the batch's jobs from the
workspace into the launched session and, when the batch ends, refreshes them and gives the
jobs it left unfinished the reason it knows.  It does not know when the session submitted
them, so ``Job.refresh()`` folds the latest run each has in the session's files in
``inflight/``: a dead node leaves its writers' files there, holding what its lock, rendered
at setup or lost with the node, may not.  It journals them in that session, writes an ended
``session.lock`` if the batch never started it or was killed with it, and, only once the
scheduler has reported the batch's job ended, closes its file of the session and packs it:
a batch interrupted while its allocation runs leaves the files of the compute node's writers
where they are.  The session that submitted the batch reads the jobs the batch launched from
the index (``engine.jobs.expand_launching``, by the ``parent`` link) and closes any still
running.  The jobs a batch never launched (``--fail-fast`` stopped it first) are journaled
by the HPC plugin in ``canary_runtests_finish``, in the submitting session, launched by the
batch, with its outcome (``canary_hpc.batchspec.record_unstarted``); core keeps no list of a
batch's jobs.  So a session's listing and counts (``get_results_for_session``, ``get_outcome_counts_for_session``)
are the same rule in SQL as in memory.

A distributed batch (``canary_dist``) is the same launching job, run on the host its job checks
out of the pool server: the job's ``job.allocation`` record names the host and the
server's transaction.  A session with no parent is a root: only a root runs
``canary_session_jobs``, ``canary_session_start`` and ``canary_session_finish``.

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
     - ``def`` (the definition's sha256) and ``exec_path``, for one attempt of a job, and
       ``upstreams``: the ``id``, ``session`` and ``when`` of each upstream run it used.
   * - ``job.state``
     - ``phase`` and the job's whole narrow state: ``category``, ``status``, ``reason``,
       ``exit_code``, the times, ``failure_sig``.  It replaces the previous state, so it repeats the
       fields that still hold.
   * - ``job.measurement``
     - ``name``, ``value`` and ``action``, one of ``set``, ``replace`` and ``overruled``.
   * - ``job.record``, ``job.annotation``
     - No longer written: notes replaced them.  One in an older journal is kept as an event
       only.  A measurement added after the run is a ``job.annotation`` too, and is folded as
       one.
   * - ``job.allocation``
     - ``resources``, the resources the job was given.
   * - ``session.created``
     - What does not change of a session: ``parent``, ``root`` (the workspace's directory
       when it was made), ``op`` (the operation that prepared it), ``request``,
       ``excluded``, ``environment``, ``argv`` and ``config``.  Written once, when the
       session is first saved.  It has no ``job``.
   * - ``session.state``
     - ``phase`` (``running``, ``finished`` or ``crashed``), ``started_on`` and
       ``finished_on`` (ISO text), ``returncode``, ``error`` and ``measurements``.  It
       replaces the previous state.  The session's jobs are its jobs' own records.
   * - ``session.seal``
     - ``seal`` (see `Seals and verification`_).
   * - ``session.remove``
     - ``removed`` (``true`` from ``canary rm SESSION``, ``false`` from ``--undo``) and the
       ``op`` that wrote it.  Written into the session's own shard, which is then packed
       again.
   * - ``op.begin``, ``op.end``
     - ``command``, ``argv``, ``environment``, ``started_on``; an end adds
       ``finished_on``, ``returncode`` and ``error``.  The envelope has ``op`` in place of
       ``session``, and the writer files the record under it.
   * - ``spec``
     - A stored spec: ``id``, ``data`` (its blob as text), ``deps`` (the ids it depends
       on) and the fields read without the blob (``digest``, ``file_root``,
       ``file_path``, ``exec_dir``, ``options``, ``stdout``, ``assets``, ``source``,
       ``view``).  Filed under the operation that stored it (``op``).
   * - ``spec.alias``
     - ``old`` and ``new``: an ID a job had before ``canary reindex --ids`` gave it ``new``.  The old ID (a prefix too) resolves to ``new`` when no job has an ID
       starting with it.  Filed under ``op``.
   * - ``tag``
     - ``tag``, ``members`` (its spec ids, sorted, or ``null`` once deleted) and ``meta``
       (how they were chosen, with the ``op`` that chose them).  Filed under ``op``.
   * - ``epic``
     - An :doc:`epic </concepts/epics>` as it is now: ``id``, ``title``, ``description``,
       ``members`` (a list of ``[kind, id]``, or ``null`` once deleted) and ``created``.
       Filed under ``op``.
   * - ``note``
     - A :doc:`note </results/notes>`: ``on`` (``job``, ``session`` or ``epic``), ``on_id``, ``author``,
       ``date`` and ``text``.  A note from inside a job is on its run: the envelope has the
       ``job``, ``session`` and ``attempt``, and the record is filed under the session.  Any other
       is filed under ``op``.  Notes whose author is ``canary`` are canary's own.
   * - ``epic.comment``
     - Not written any more.  One whose ``record`` has a ``text`` folds into a note on the ``epic``;
       any other is dropped.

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
   left running when a session ends (0).  The parent copies the runner's state when a job ends normally; when it stops a job (a timeout, ``--fail-fast``, a signal), it knows
   why, where the runner saw only an interrupt.
``max`` (``sessions``, ``session_latest``)
   ``sessions`` keeps the latest ``session.created`` (by ``t``, then id); it is written once.
   The version of ``session_latest`` is ``(phase rank, authority, t, id)``: an ended
   session (``finished`` or ``crashed``) outranks a running one, and between two ends the
   session's own canary (authority 2) outranks a closer that found it dead (0), so a session
   wrongly taken for dead still ends as itself.
``max`` (``session_seals``)
   The latest seal (by ``t``, then id) is the session's.
``max`` (``session_removals``)
   The latest removal record (by ``t``, then id) says whether the session is removed.  A run
   in a removed session is never its job's latest result, and does not hide the job's run
   before it.
``max`` (``spec_aliases``)
   The latest alias of an old ID (by ``t``, then id) names its new one.
``max`` (``specs``, ``specs_meta``, ``tags``, ``epics``)
   The latest record of a spec, a tag or an epic (by ``t``, then id) is the one kept.  ``spec_deps``
   is kept from ``specs_meta.deps`` and ``selections`` from ``tags.members`` by triggers,
   so a spec's old edges and a tag's old members leave no rows behind.  Two hosts with
   skewed clocks storing one tag at once could resolve the wrong way; tagging one name from
   two machines at the same moment is not a workflow canary supports.
``max`` (``operations``)
   The version is ``(rank, t, id)``, where ``op.end`` has rank 1 and ``op.begin`` 0: an end
   outranks the begin whatever the clocks.  An end repeats the begin's payload, so the
   winner is the whole operation.
``measurement`` (``job_measurements``)
   The earliest ``set`` of a name in a run (by ``t``, then id) is kept, unless a value was
   recorded with ``replace``; then the latest of those is kept.  A job, a test or
   ``canary measurement`` that records a name already recorded keeps the first value, warns,
   and journals its own as ``overruled``, which is kept as an event only: it cannot win,
   however its writer's clock compares.  A record whose ``action`` this canary
   does not know is skipped and reported, as an unknown kind is.
``set`` (``job_definitions``, ``job_events``, ``notes``)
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
     - The definition and execution path of each attempt, whether it is a launching job, and the
       job that launched its session.
   * - ``job_measurements``
     - Each measurement of each attempt.
   * - ``job_events``
     - One row per record, whether it is an annotation, and its payload when it is at most
       512 bytes.
   * - ``job_definitions``
     - The searchable fields of each definition (spec id, family, keywords, file).  The
       spec itself stays in the journal.
   * - ``job_allocations``
     - The resources of each job's latest attempt.
   * - ``sessions``, ``session_latest``
     - Each session's ``session.created`` and latest ``session.state``: their key fields
       as columns (parent, operation, root; phase, times, return code, error) and the
       payload.
   * - ``session_seals``
     - Each session's latest seal.
   * - ``session_removals``
     - Whether each session that ``canary rm`` touched is removed.
   * - ``spec_aliases``
     - Each old ID's new one (``canary reindex --ids``).
   * - ``epics``
     - Each epic.
   * - ``notes``
     - A row for each note.  The column ``object`` holds its ``on``, a word SQL reserves.
   * - ``operations``
     - Each operation's latest record: command, times, return code, error, payload.
   * - ``journal_watermarks``
     - How many bytes of each file (``session/name``) have been applied, and whether the
       file was read in ``completed/``.
   * - ``journal_meta``
     - The projection version, and the mtime of each month of ``completed/`` read in full.

``catch_up()`` reads the bytes of each file past its watermark, folds them in Python, upserts
the folded rows and moves the watermarks, all in one transaction.  Upserting rows folded
first gives the same tables as upserting each record's rows, since the fold does not depend
on grouping.  A file in ``completed/`` never changes, so once read there its watermark is
marked done.

The index is clean while the journal's directories have not changed since it read them.
Every write creates a file in ``inflight/`` or moves one into a month of ``completed/``,
and either changes that directory's mtime, so the mtimes are a dirty flag that no writer
can forget to set, and that needs no SQLite on the compute nodes.  The index records in
``journal_meta`` (``months``) the mtime of each month it has read in full, and catch-up
lists only the months whose mtime differs.  A clean catch-up is then a ``stat`` per month,
the listing of ``inflight/`` (empty when nothing runs) and the size of each live file,
since an append changes a file's size but not its directory's mtime: 17 ms on NFS with
1,000 or 5,000 ended sessions, where a listing per session cost 204 ms for 1,000.

Three rules keep a month from being passed over while it holds something unread:

- A month's mtime is read through an open directory, which makes NFS revalidate what it
  has cached (close-to-open, as a listing does); a plain ``stat`` may return attributes
  cached for up to ``acdirmax`` after another host changed the directory.  It is read
  before the month is listed, so a change during the listing shows at the next catch-up.
- Two changes within one tick of the server's clock leave one mtime.  A month is recorded
  only if its mtime is more than ``RACY_NS`` (1 s) older than the server's clock, read as
  the mtime the server gives ``.clock`` in the journal when it is touched before the scan;
  a later change then falls in a later tick.  This host's clock is never compared, since
  it may be skewed from the server's.  A journal that cannot be written records no month,
  and its readers list every month.
- A month is recorded only if every file listed in it was read to its end.  A file that
  moved from ``inflight/`` while a catch-up listed it is listed in both states; the
  completed entry reads on from where the inflight one stopped.

``finish_session()`` packs a session and replaces the watermarks of the merged files with
the pack's, and drops its month's recorded mtime.  If every merged file had been applied
to its end, the pack holds nothing new and its watermark is set at its end; otherwise the
pack is read from the start, which changes nothing already applied.  A batch's session is
packed twice, by its own canary and by the batch once the scheduler reports it ended, so
the second pack costs a listing.  ``reindex()`` drops the
tables and applies the whole journal.  ``canary reindex`` runs it, and refuses while a
canary command uses the workspace (its in-use lock): the rebuild holds the write lock
throughout, 42 s for 100,000 jobs on NFS, and a session ending meanwhile waits on it for
at most 60 s.

Any process may write the index.  Each catch-up, pack and reindex is one transaction that
holds SQLite's write lock (``BEGIN IMMEDIATE``) from start to commit, and that lock is the
only lease: there is no lease file to go stale.  A process killed while it holds the lock
leaves a rollback journal (or WAL frames) that SQLite discards, so the index is as it was
and the next catch-up goes on from the same watermarks.  On NFS the lock is the server's
(NLM): a host that dies or loses the network while holding it keeps it until the server's
lock recovery frees it, and until then other hosts' catch-ups give up after their wait and
read the index as it stands.  Writing the index keeps a
512 MiB page cache, filled only as pages are touched: with the default 2 MiB a large
transaction writes its pages to the database and its rollback journal before committing,
which on NFS made a reindex of 100,000 jobs take 68 s instead of 42 s.

Deleting ``workspace.sqlite3`` rebuilds it from the journal on the next command.  If SQLite
reports the file corrupt, ``canary reindex`` deletes it and makes a new one.  Another command that
meets the damage says to run ``canary reindex``; one that does not read that part works as usual.

``journal_meta`` stores the projection version, ``PROJECTION_VERSION``.  The index is a
cache, so when a table, a column or a rule changes, bump the version instead of writing a
migration: an index of another version is dropped and folded again on its next
catch-up.  ``PRAGMA user_version`` is the version of the whole database (see
:ref:`journal-versions`).

A file shorter than its watermark was replaced or truncated.  Catch-up reports it and
leaves it alone; ``reindex()`` rebuilds from what is there.

Readers
-------

:class:`~_canary.persistence.database.WorkspaceDatabase` reads job state from two views of
the index with the columns of ``results``: ``job_results``, one row per run in each session,
and ``job_latest_results``, each job's latest run (highest ``attempt``, then the latest
state written).  ``status``, ``find``, ``list``, ``log``, the API, the TUI, the HTML report
and :class:`~_canary.workspace.reconstruction.JobReconstructor` all read through it.

Sessions are read from ``sessions`` and ``session_latest``, never from ``session.lock``:
the latest finished session (``latest_session``), a session's parent and root (read for
every session at once and kept, since they never change), ``canary log``, ``canary query SESSION``, the API, ``canary runhook canary_session_finish`` and the closers.  A
session's directory is still what names it on the command line.  ``canary log`` lists
``operations``, each with the sessions that name it, and sessions no operation or job
prepared as operations of their own.

Each read catches up first.  When every file is already applied it learns so without the
index's write lock and returns; otherwise it waits at most two seconds for that lock, and a
reader that finds it held reads the index as it stands and warns, once, that it may be
behind.

A process that cannot write the database (a read-only workspace) copies it into memory
when it first opens it, and catches up that copy: it reads what the journal holds, at the
cost of the copy (1.5 s for 100,000 jobs × 4 sessions) and of listing every month of
``completed/`` on each catch-up, since it records no mtime.  A database in WAL mode
cannot be opened read-only where its ``-shm`` file cannot be written; then the main file
is read as it stands: catch-up folds what the index lacks, but the specs and selections
are those the main file holds, without what the WAL file has not yet checkpointed.  The copy is never written back:
commands that change the workspace take its in-use lock first, which a read-only
workspace refuses.

``results`` is a view over ``job_results``, kept for scripts that read it.

.. _journal-versions:

Changing a stored format
------------------------

From the first release of 2027 on, a canary opens the workspace of any earlier 2027
release.  Workspaces from before then need no upgrade.  How to change what is stored:

The database
   Bump ``SCHEMA_VERSION`` (:mod:`~_canary.persistence.database`), or only
   ``PROJECTION_VERSION`` for the index's own tables.  A database at an earlier version is
   dropped and folded from the journal, in one transaction, when it is next opened.
The journal's records
   Bump ``RECORD_VERSION`` (:mod:`~_canary.util.journal`) and give ``RECORD_UPGRADES`` the
   function that turns a record of the old version into one of the new.  Records are
   upgraded as they are read; the journal's files are never rewritten.  A new kind of
   record needs no new version: a canary that does not know it skips it.
Where files are
   Bump the major version in :mod:`~_canary.util.layout` and add a step to ``STEPS`` in
   ``workspace/migration.py``.  Steps run when a command opens the workspace, holding its
   in-use lock exclusively, so the command refuses if another canary is using it.

``tests/migration.py`` upgrades a workspace made by the canary under test, and each one saved
by an earlier release in ``tests/data``.  Save one from the first release of 2027, and one
from the last release before any of these versions changes.
