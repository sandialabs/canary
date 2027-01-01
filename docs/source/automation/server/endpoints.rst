.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Endpoints
=========

:See also: :doc:`/automation/server/requests`, :doc:`/reference/commands/index`

There is one route for each command, and its fields are the command's long options.
``canary status --outcome all LATEST`` is ``/canary/status`` with
``{"outcome": "all", "session": "LATEST"}``.

The body of a request is the ``request`` of its envelope.  A field the route does not have is
refused with ``400``.  ``/canary/schema`` returns the JSON schema of every body, so a caller can
check a request before sending it.

.. list-table::
   :header-rows: 1

   * - Command
     - Route and body
   * - ``canary status [ID] [--outcome all] [--group]``
     - ``/canary/status`` ``{"job": ["ID"], "outcome": "all", "group": true}``
   * - ``canary info``, ``info -t TAG``, ``info S``, ``info ID@S``
     - ``/canary/info`` ``{}``, ``{"tag": "TAG"}``, ``{"session": "S"}``, ``{"job": ["ID"], "session": "S"}``
   * - ``canary log``
     - ``/canary/log`` ``{"tail": N}``
   * - ``canary log ID -e --tail N``
     - ``/canary/log`` ``{"job": ["ID"], "error": true, "tail": N}``
   * - ``canary log S``
     - ``/canary/log`` ``{"session": "S"}``
   * - ``canary location ID --log``
     - ``/canary/location`` ``{"job": ["ID"], "selector": "log"}``
   * - ``canary location S``
     - ``/canary/location`` ``{"session": "S"}``
   * - ``canary query ID PATH``
     - ``/canary/query`` ``{"job": ["ID"], "path": "PATH"}``
   * - ``canary query S PATH --list``
     - ``/canary/query`` ``{"session": "S", "path": "PATH", "list": true}``
   * - ``canary tag [-k EXPR] NAME [PATH]``, ``tag``, ``tag -d NAME``, ``tag -m TEXT NAME``
     - ``/canary/tag`` ``{"tag": "NAME", "keywords": ["EXPR"], "pathspec": ["PATH"]}``, ``{}``, ``{"tag": "NAME", "delete": true}``, ``{"tag": "NAME", "message": "TEXT"}``
   * - ``canary annotate OBJECT TEXT``, ``annotate OBJECT``
     - ``/canary/annotate`` ``{"object": "OBJECT", "text": "TEXT"}``, ``/canary/annotate/list`` ``{"object": "OBJECT"}``, ``/canary/annotate/mentions`` ``{"object": "OBJECT"}``
   * - ``canary measurement JOB '{"x": 1}'``
     - ``/canary/measurement`` ``{"object": "JOB", "measurements": {"x": 1}}``
   * - ``canary epic``, ``epic show EPIC``, ``epic jobs EPIC``
     - ``/canary/epic`` ``{}``, ``/canary/epic/show`` ``{"epic": "EPIC"}``, ``/canary/epic/jobs`` ``{"epic": "EPIC"}``
   * - ``canary epic create TITLE -m TEXT``, ``epic add EPIC ITEM``
     - ``/canary/epic/create`` ``{"title": "TITLE", "message": "TEXT"}``, ``/canary/epic/add`` ``{"epic": "EPIC", "items": ["ITEM"]}``
   * - ``canary run``, ``canary add``, ``canary rebaseline``, ``canary hpc run``
     - ``/canary/run``, ``/canary/add``, ``/canary/rebaseline``, ``/canary/hpc/run``

Naming jobs and sessions
------------------------

Many routes take ``job`` and ``session``, which name what ``JOB`` and
``SESSION`` name on the command line; with both, the jobs' runs in the session (``JOB@SESSION``).

``job``
   A list.  Each item is an ID prefix, a name, or a glob pattern such as ``"rod.*"``.
``session``
   A name, a unique prefix, or ``"LATEST"``.  With ``job``, the request is about those jobs' runs
   in that session.  Without it, the request is about the session.

``/canary/info``, ``/canary/log``, ``/canary/location`` and ``/canary/query`` answer for each job.
For one job, the answer is that job's value.  For more than one, it is an object with a key for
each job as you named it, or for each ID that a pattern matched.

These errors are common to every route that names jobs or sessions:

.. list-table::
   :header-rows: 1
   :widths: 15 85

   * - Status
     - Cause
   * - ``400``
     - A name or prefix fits more than one job or session
   * - ``404``
     - It fits none

Work
----

Work requests run one at a time (see :doc:`/automation/server/requests`).  ``data.exit_code`` is
the exit code of the work; :ref:`run-exit-codes` lists the codes.

``/canary/run``
~~~~~~~~~~~~~~~

Runs jobs, as ``canary run`` does, always in the server's workspace.

``pathspec``
   A list of paths, tags, or job names or IDs.  A name wins over a path: write ``./name`` for the
   path.  Without it, the request runs the workspace's jobs.
``only``
   ``all``, ``not_pass``, ``failed``, ``not_run``, ``changed`` or ``stale``.  The default is
   ``all`` for jobs named by name or ID, results directories or a result such as ``FAILED``,
   and ``not_pass`` otherwise.  With ``not_pass``, a request for only jobs that passed runs
   nothing and ends with exit code 0.
``keywords``, ``owners``
   Lists.
``parameter``, ``regex``
   Strings.
``timeout``
   Seconds by type, for example ``{"session": 600}``.
``view``
   The options of the results view, for example ``{"mode": "copy"}``.
``workers``, ``fail_fast``, ``empty_ok``, ``include_downstream``, ``copy_all_resources``, ``on_options``, ``parsing_policy``
   As the options of ``canary run``.
``tag``
   Deprecated.  Name the tag in ``pathspec``.
``dry_run``
   With ``true``, nothing runs or is stored, and the answer is what would run.  ``last`` is the
   job's latest outcome, or ``null`` if it never ran:

   .. code-block:: json

      {"exit_code": 0, "jobs": [{"id": "...", "name": "...", "last": null}],
       "excluded": {"previous result = SUCCESS": 3}}

Two more fields can be in the answer:

``data.session_error``
   Canary itself crashed while running the session.  The value is the exception, such as
   ``"RuntimeError: ..."``.  The jobs show as cancelled or unfinished, but the fault is not theirs.
``data.pass_with_errors``
   The number of jobs that passed but whose ``canary_runtest_finish`` hook failed.  They count as
   passes, so the exit code does not show them.

``/canary/hpc/run``
~~~~~~~~~~~~~~~~~~~

Runs jobs through a scheduler, as ``canary hpc run`` does.  It takes the fields of
``/canary/run`` and these:

``hpc_backend``
   The scheduler, for example ``"slurm"``.  Required unless the server has
   ``CANARY_HPC_BACKEND`` in its environment.
``hpc_batchspec``
   How to group jobs, for example ``{"count": 4}`` or ``{"duration": 1800}``.  See ``canary hpc
   help --spec``.
``hpc_submit_args``
   A list of options for the scheduler.
``hpc_batch_workers``, ``hpc_allow_hyperthreading``, ``hpc_batch_exact_estimate``
   As the options of ``canary hpc run``.

A request cannot choose an execution prefix.  If ``CANARY_EXEC_PREFIX`` was set when the server
started, it applies to every run.

``/canary/add``
~~~~~~~~~~~~~~~

Adds jobs to the workspace, as ``canary add`` does.  ``pathspec``, a list of filesystem paths, is
required.  ``on_options`` and ``parsing_policy`` apply to the scan, and ``keywords``, ``owners``,
``parameter`` and ``regex`` filter what is kept.

The answer is ``{"added": N}``, the number kept.  A path that does not exist is ``400``.

``/canary/tag``
~~~~~~~~~~~~~~~

Makes, lists and deletes tags, as ``canary tag`` does.  The fields say which:

.. list-table::
   :header-rows: 1
   :widths: 30 30 40

   * - To
     - Send
     - Answer
   * - Make a tag
     - ``tag``, and at least one of ``pathspec``, ``keywords``, ``owners``, ``parameter`` and
       ``regex``
     - ``{"tag": T, "selected": N}``
   * - Give a tag a message
     - ``tag`` and ``message``
     - ``{"tag": T, "selected": N}``
   * - Delete a tag
     - ``tag`` and ``"delete": true``
     - ``{"deleted": T}``
   * - List the tags
     - Nothing
     - ``{"tags": [{"tag", "tests", "created_on", "metadata"}, ...]}``

A tag can name only jobs already in the workspace, so send ``/canary/add`` first.  You can send
``message`` with the fields that make the tag.  ``"force": true`` replaces a tag that exists.  To
run a tag, name it in the ``pathspec`` of ``/canary/run``.

Listing tags here waits behind running work.  ``/canary/info`` lists them at once.

.. list-table::
   :header-rows: 1
   :widths: 15 85

   * - Status
     - Cause
   * - ``400``
     - There is nothing to tag, or an item of ``pathspec`` names no job.  Or ``delete`` is
       sent without ``tag``, or with ``pathspec`` or ``message``
   * - ``404``
     - The tag to delete does not exist
   * - ``409``
     - A tag of that name exists, and ``force`` is not set

``/canary/rebaseline``
~~~~~~~~~~~~~~~~~~~~~~

Makes the latest results of jobs their new baselines, as ``canary rebaseline`` does.
``targets`` is a list of job IDs, names or results directories, by default ``["."]``, the
request's ``cwd``.  ``keywords``, a list, filters them.

The answer is ``{"rebaselined": N}``.  If a baseline script fails, the others still run.  The
request then fails with ``500``, and its ``error`` names the jobs that were not rebaselined.
If a job file differs from its source, or a ``canaryconf.py`` of the jobs does not load, none
is rebaselined, and the request fails with ``500``.

``/canary/annotate``
~~~~~~~~~~~~~~~~~~~~

Adds a :doc:`note </results/notes>`, as ``canary annotate`` does.

``object``
   What the note is on, as ``canary annotate`` reads it: a job (its name, a prefix of its ID or its
   file), a session's name or an epic's ID, with ``job:``, ``session:`` or ``epic:`` before it if
   you like.  A unique prefix is enough.
``text``
   The note.
``author``
   By default, the server's user.
``session``
   Only with a job: the session of the run the note is on, a name, a unique prefix or
   ``LATEST``.  By default the job's latest finished run, or the job if it has none.

The answer is ``{"note": {...}}``, with the note's ``id``, ``on`` (``job``, ``session`` or ``epic``),
``on_id``, ``session``, ``attempt``, ``author``, ``date`` and ``text``.  To list notes, see
:ref:`/canary/annotate/list <server-annotate-list>`.

.. list-table::
   :header-rows: 1
   :widths: 15 85

   * - Status
     - Cause
   * - ``400``
     - ``object`` is ambiguous, ``text`` is blank, ``author`` is
       ``canary``, ``session`` is given with an object that is not a job, or names no session
   * - ``404``
     - The job, session or epic does not exist, or the job has no finished run in ``session``

``/canary/measurement``
~~~~~~~~~~~~~~~~~~~~~~~

Adds measurements to a job's run, as ``canary measurement`` does.

``object``
   The job, as ``canary measurement`` reads it: its name, a prefix of its ID or its file, with
   ``job:`` before it if you like.
``measurements``
   An object of names and values.
``replace``
   Replace measurements that the run already has.  Without it they are kept, and are not in the
   answer.
``session``
   The session of the run, a name, a unique prefix or ``LATEST``.  By default the job's latest run.
``author``
   Who adds the measurements, in the note that says so.  By default, the server's user.

The answer is ``{"added": {...}}``, the measurements added, by name.  A note by ``author`` says
which were added after the run, and the values they replaced.  A value under a :ref:`name that Canary
records itself <canary-measurements>` is ignored, and is not in the answer.

.. list-table::
   :header-rows: 1
   :widths: 15 85

   * - Status
     - Cause
   * - ``400``
     - ``object`` names a session or an epic, or is ambiguous, ``session`` names no session, or there
       are no measurements
   * - ``404``
     - The job does not exist or has no run in ``session``
   * - ``409``
     - The run is not done

``/canary/epic/{create,edit,delete,add,rm}``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Create, change and delete :doc:`epics </concepts/epics>`, as ``canary epic`` does.  The answer of each is
``{"epic": ID}``.

.. list-table::
   :header-rows: 1

   * - Route
     - Fields
   * - ``/canary/epic/create``
     - ``title``, and ``message``, the description
   * - ``/canary/epic/edit``
     - ``epic``, and ``title``, ``message`` or both
   * - ``/canary/epic/delete``
     - ``epic``
   * - ``/canary/epic/add``, ``/canary/epic/rm``
     - ``epic``, and ``items``, a list of jobs and epics

``epic`` is an epic's ID or a prefix of it.  One that does not exist is ``404``, and anything else
that ``canary epic`` refuses is ``400``.

Reads
-----

Reads answer at once, while work runs.

.. _server-job-records:

Job records
~~~~~~~~~~~

A job comes as a *job record*, the same as a row of ``canary status --json --outcome all``:

``id``, ``name``, ``fullname``
   What the job is called.
``file_root``, ``file_path``
   The root the test file was found from, and the file's path relative to it.
``session``, ``exec_path``, ``exec_dir``
   The session of the run, the job's directory relative to the session's, and that directory in
   full.
``phase``, ``exit_code``, ``status``
   How far the job is, and how it ended.  ``status`` has a ``category`` (``PASS``, ``FAIL``,
   ``ABORTED``, ``NOTRUN``), an ``outcome`` and a ``reason``.
``timings``, ``duration``, ``started_at``, ``stopped_at``, ``last_activity``
   Times.
``measurements``
   Names and values.

``file_root`` and ``exec_dir`` are shown relative to the workspace.  A path under one of the
``server:allowed_roots`` is shown as ``name:path``, and any other as ``…/name``.

``/canary/status``
~~~~~~~~~~~~~~~~~~

Returns job records, as ``canary status --json`` prints them: by default, those of the jobs that
did not pass.

``job``
   Returns the records of these jobs, whatever their outcome.
``session``
   Returns the jobs of a session.  With ``job``, returns their runs in it.
``outcome``
   Chooses jobs by outcome or category: ``"all"``, or a list or comma-separated string of
   ``SUCCESS``, ``FAILED``, ``DIFFED``, ``TIMEOUT``, ``SKIPPED``, ``PASS``, ``FAIL``,
   ``ABORTED``, ``NOTRUN``, ``RUNNING`` and so on, in any case.  An unknown one is ``400``.
``group``
   Returns the failures grouped by cause instead: each failure, its frame, and its jobs with
   their outcomes.

Each record also has the ``options`` the job was made with.  A job that was added but never ran
is not listed.

``/canary/info``
~~~~~~~~~~~~~~~~

Describes the workspace, a tag, a session or jobs, as ``canary info --json`` does.  Paths are
relative to the workspace.

No fields
   The workspace: ``root``, ``version``, ``spec_count``, ``test_roots``, ``session_count``,
   ``latest_session``, ``tags``, and its ``sessions``, oldest first.  Each session has its
   ``name``, ``parent`` (the job that launched it), ``started_on``, ``finished_on``, ``state``,
   ``returncode``, ``argv``, ``job_count`` and ``outcomes``.
``tag``
   The tag's ``created_on``, ``metadata``, ``spec_count`` and ``specs``.  With ``job`` or
   ``session`` it is ``400``.
``session``
   How the session ran, its ``outcomes``, the tree of its ``jobs`` (a batch has the jobs it ran
   under it), and ``missing_inputs``, the inputs whose source is gone.
``job``
   Each job's ``file``, ``keywords``, ``parameters``, ``timeout``, ``dependencies`` with their
   outcomes, and what it is ``blocked_by``.  Its ``runs`` are listed oldest first, or only the
   run in ``session``.

``/canary/log``
~~~~~~~~~~~~~~~

Returns logs, as ``canary log`` does.  ``tail`` limits each to its last entries or lines.

No fields
   The operations on the workspace, as the list ``canary log --json`` prints.
``session``
   What Canary logged for the session, a list of records with ``time``, ``level``, ``message``
   and more.
``job``
   Each job's output, ``{"id", "name", "file", "text", "omitted"}``.  ``file`` is relative to the
   workspace, and ``omitted`` says whether ``tail`` left out earlier lines.  With ``session``, it
   is the output of the job's run there.  With ``error``, it is the job's stderr.

.. list-table::
   :header-rows: 1
   :widths: 15 85

   * - Status
     - Cause
   * - ``400``
     - ``error`` is sent without ``job``
   * - ``404``
     - The job has no output yet, or ``error`` asks for the stderr of a job that does not keep it
       apart from its output

``/canary/location``
~~~~~~~~~~~~~~~~~~~~

Returns where files are, as ``canary location`` does.  Paths are relative to the workspace, or
``name:path`` under an allowed root, so they mean the same on any machine that mounts it.

``job``
   The jobs whose files to locate.
``selector``
   ``workdir``, the job's directory (the default); ``log``, its output; ``input``, its test file;
   or ``source``, the directory that holds the test file.
``session``
   With ``job``, the directory is that of the job's run there.  Alone, the answer is the session's
   directory.
``remap``
   ``auto`` or ``none``: whether ``input`` and ``source`` apply the ``paths:remap`` rules.

Without ``job`` or ``session``, or with a ``selector`` for a session alone, it is ``400``.

``/canary/query``
~~~~~~~~~~~~~~~~~

Returns the record of jobs or of a session, or part of it, as ``canary query`` does.

``job``
   Returns the ``testcase.lock`` of the job's latest run, or of its run in ``session``:
   ``status``, ``state``, ``measurements``, ``timekeeper``, ``spec``, ``dependencies``,
   ``variables``, ``allocation`` and more.
``session``
   Alone, returns the session's ``session.lock``.
``path``
   Selects part of the record, such as ``status.outcome``, ``measurements.flux`` or
   ``spec.parameters``.  A key may have a dot, as in ``measurements.solver.iterations``.  A list
   takes an index.  ``env.KEY`` reads the environment the job ran in.  The default, ``"."``, is
   the whole record.  A key that is not there is ``404``, and the error lists those that are.
``list``
   Returns the names below ``path``, not their values.

Paths under ``file_root``, ``source``, ``root_at_creation`` and similar keys are shown relative to
the workspace.  Other values, such as ``variables`` and command lines, are as recorded.

.. _server-annotate-list:

``/canary/annotate/list``
~~~~~~~~~~~~~~~~~~~~~~~~~

Returns a list of the notes on ``object`` (as in ``/canary/annotate``), oldest first.  The notes on a job
include those on its runs, which have a ``session`` and an ``attempt``.

``/canary/annotate/mentions``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Returns the notes on other objects whose text refers to ``object`` (see :ref:`note references
<note-references>`), oldest first, as ``canary annotate OBJECT`` lists them under "Mentioned in".
Each is ``{"note": {...}, "refs": [...], "ambiguous": false}``: the note, the IDs or name by
which it refers to the object, as written, and whether one of them also begins another job's ID.

``/canary/measurement/list``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Returns the measurements of a job's run, by name, as ``canary measurement JOB`` prints them.  It
takes ``object`` and ``session`` as ``/canary/measurement`` does.  ``404`` for a job that does not exist
or has no run in ``session``.

``/canary/epic``, ``/canary/epic/show``, ``/canary/epic/jobs``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Return what ``canary epic``, ``canary epic show`` and ``canary epic jobs`` print with ``--json``:
the list of epics, one epic with its members and notes, and the jobs of one epic.  The
last two take ``epic``.  To run some of the jobs, send each ``id`` in the ``pathspec`` of
``/canary/run``, with ``"only": "not_pass"`` to leave out those that passed.

``/canary/learn/capabilities``, ``/canary/learn/skills``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Return what ``canary learn capabilities TOPIC`` and ``canary learn skills TOPIC`` print, for
callers that do not have Canary installed.  ``topic`` is ``"."``, everything, by default.
``list_keys`` returns the keys below the topic, not its data.  An unknown topic is ``404``.

``/canary/help``, ``/canary/schema``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``/canary/help`` lists every route the server has, those of plugins included, with its lane, a
summary, and each field's type, default and description.  ``/canary/schema`` returns the JSON
schemas of the envelope, the result, and each route's body.  Both are made from the routes
themselves, so they always match the server.
