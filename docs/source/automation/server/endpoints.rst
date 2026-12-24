.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Endpoints
=========

Each route takes a JSON body (the envelope's ``request``).  Unknown fields are rejected
with ``400``.  ``/canary/schema`` returns the JSON schema of every body, the envelope and
the result, so a caller can check a request before sending it.

There is one route for each command, and its fields are the command's long options:
``canary status --outcome all --full-ids`` is ``/canary/status`` with
``{"outcome": "all", "full_ids": true}``.  A route that names jobs or a session takes
``job`` (a list: ``-j``) and ``session`` (``-s``) in the same way as the command:

* each item of ``job`` is an ID prefix, a name, or a glob pattern (``"rod.*"``).  A name or
  prefix that names more than one job is ``400``; one that names none is ``404``.
* ``session`` is a name, a unique prefix, or ``"LATEST"``.  With ``job``, the request is
  about the jobs' runs in that session; without, about the session.
* a route that answers for each job (``/canary/info``, ``/canary/log``,
  ``/canary/location``, ``/canary/query``) answers with the one job's value, or, when
  ``job`` names more than one, with an object keyed by each job as named (a pattern is keyed
  by the IDs it matches).

.. list-table::
   :header-rows: 1

   * - Command
     - Route and body
   * - ``canary status [-j ID] [--outcome all] [--group]``
     - ``/canary/status`` ``{"job": ["ID"], "outcome": "all", "group": true}``
   * - ``canary info``, ``-t TAG``, ``-s S``, ``-j ID [-s S]``
     - ``/canary/info`` ``{}``, ``{"tag": "TAG"}``, ``{"session": "S"}``, ``{"job": ["ID"], "session": "S"}``
   * - ``canary log``
     - ``/canary/log`` ``{"tail": N}``
   * - ``canary log -j ID -e --tail N``
     - ``/canary/log`` ``{"job": ["ID"], "error": true, "tail": N}``
   * - ``canary log -s S``
     - ``/canary/log`` ``{"session": "S"}``
   * - ``canary location -j ID --log``
     - ``/canary/location`` ``{"job": ["ID"], "selector": "log"}``
   * - ``canary location -s S``
     - ``/canary/location`` ``{"session": "S"}``
   * - ``canary query -j ID PATH``
     - ``/canary/query`` ``{"job": ["ID"], "path": "PATH"}``
   * - ``canary query -s S PATH --list``
     - ``/canary/query`` ``{"session": "S", "path": "PATH", "list": true}``
   * - ``canary tag [-k EXPR] NAME [PATH]``, ``tag``, ``tag -d NAME``, ``tag --move OLD NEW``, ``tag -m TEXT NAME``
     - ``/canary/tag`` ``{"tag": "NAME", "keywords": ["EXPR"], "pathspec": ["PATH"]}``, ``{}``, ``{"tag": "NAME", "delete": true}``, ``{"tag": "NEW", "move": "OLD"}``, ``{"tag": "NAME", "message": "TEXT"}``
   * - ``canary annotate -j ID -m x=1``
     - ``/canary/annotate`` ``{"job": ["ID"], "measurements": {"x": 1}}``
   * - ``canary run``, ``canary add``, ``canary rebaseline``, ``canary hpc run``
     - ``/canary/run``, ``/canary/add``, ``/canary/rebaseline``, ``/canary/hpc/run``

Work
----

These run one at a time (see :doc:`/automation/server/requests`).  ``data.exit_code`` is the work's exit code
(``/canary/help`` lists them as ``exit_codes``).  If canary crashed while running a
session, ``/canary/run`` and ``/canary/hpc/run`` add ``data.session_error`` (the
exception, e.g. ``"RuntimeError: ..."``; also the session's ``error``): its jobs show as
cancelled or unfinished, through no fault of theirs.  If jobs passed but their
``canary_runtest_finish`` hook failed (``PASS_WITH_ERRORS``), they add
``data.pass_with_errors``, their number: they pass, so the exit code omits them.

``/canary/run``
   Run tests, as ``canary run`` does; the fields are its options.  ``pathspec`` (paths,
   spec ids or a selection tag; none: the workspace's tests), ``keywords``, ``owners``
   (lists), ``parameter``, ``regex``, ``only`` (``all``, ``not_pass``, ``failed``,
   ``not_run``, ``changed``, ``stale``), ``include_downstream``, ``on_options``,
   ``parsing_policy``, ``tag`` (deprecated), ``workers``, ``timeout`` (seconds by type, e.g.
   ``{"session": 600}``), ``fail_fast``, ``empty_ok``, ``copy_all_resources``, ``view``
   (e.g. ``{"mode": "copy"}``), ``dry_run``.  With
   ``dry_run: true`` nothing runs or is stored, and the data is what would run:
   ``{"exit_code": 0, "jobs": [{"id", "name", "last"}, ...], "excluded": {REASON: N}}``
   (``last``: the job's latest outcome, ``null`` if it never ran).  Runs always use the
   server's workspace; ``only: "failed"`` with no
   ``pathspec`` reruns its failures.  A path in ``pathspec`` defaults to ``only: not_pass``,
   so rerunning tests that passed runs nothing (exit code 7): pass ``only: "all"``.

``/canary/hpc/run``
   Run tests through a scheduler, as ``canary hpc run`` does; the fields are its options.
   The ``/canary/run`` fields, plus ``hpc_backend`` (required unless the server has
   ``CANARY_HPC_BACKEND``, e.g. ``"slurm"``), ``hpc_submit_args`` (a list),
   ``hpc_batchspec`` (e.g. ``{"count": 4}`` or ``{"duration": 1800}``; see ``canary hpc
   help --spec``), ``hpc_batch_workers``, ``hpc_allow_hyperthreading``,
   ``hpc_batch_exact_estimate``.  Requests cannot choose an execution prefix: the server's
   ``CANARY_EXEC_PREFIX``, if set when it started, applies to every run.

``/canary/add``
   Add the test cases under ``pathspec`` (filesystem paths, as for ``canary add``;
   required) to the workspace, with ``on_options`` and ``parsing_policy``, keeping those
   that match ``keywords``, ``owners`` (lists), ``parameter`` and ``regex``.
   ``data``: ``{"added": N}``, the number kept.  A path that does not exist: ``400``.

``/canary/tag``
   As ``canary tag``.  With ``tag``, create the tag from the workspace's tests that
   ``pathspec`` names (as for ``/canary/run``) and ``keywords``, ``owners`` (lists),
   ``parameter`` and ``regex`` keep; one of these is required.  ``force`` replaces a tag
   that exists: ``{"tag": T, "selected": N}``.  ``/canary/add`` tests before tagging
   them.  ``message`` is the tag's message; alone, it replaces that of a tag that
   exists.  With ``delete``, delete ``tag``: ``{"deleted": T}``.  With ``move`` (the old
   name), rename it to ``tag``: ``{"renamed": OLD, "to": T}``.  Without ``tag``, list
   the tags: ``{"tags": [{"tag", "tests", "created_on", "metadata"}, ...]}``.  An
   existing tag (also the new name of a ``move``) without ``force``: ``409``; a missing
   ``tag`` or ``move``: ``404``; nothing to tag, a pathspec item that names no test,
   ``delete`` or ``move`` without a tag, or both: ``400``.  It is a work route, so a
   list waits behind running work; ``/canary/info`` lists ``tags`` at once.  Run a tag
   with ``/canary/run`` and ``pathspec: ["tag"]``.

``/canary/rebaseline``
   Accept the latest results of ``targets`` (job ids or names, or results directories;
   default ``["."]``, the request's cwd), filtered by ``keywords`` (a list), as the new
   baselines, as ``canary rebaseline`` does: ``{"rebaselined": N}``.  If a baseline script fails, the
   others still run, and the request fails (``500``), its ``error`` naming the jobs not
   rebaselined.

``/canary/annotate``
   Add records and measurements to the finished run of each of ``job`` (a list), its
   latest or its run in ``session``, as ``canary annotate -j`` does: ``records`` (a list
   of ``{"kind": K, "record": {...}}``), ``measurements`` (name to value), ``replace``
   (replace measurements already recorded) and ``author`` (default: the server's user).
   The run's lock and its database row are updated in place, so the job's latest run does
   not change.  Each measurement also gets a ``measurement`` record.  The data is
   ``{"records": [...], "jobs": {...}}``, the records added, all together and by job as named.  No ``job`` or nothing to add: ``400``; an
   unknown job or session, or no result there: ``404``; a run that is not done, or a
   measurement already recorded without ``replace``: ``409``.

Reads
-----

These answer at once, beside running work.  Jobs come as *job records*, the same as
the rows of ``canary status --json --outcome all``: ``id``, ``name``, ``fullname``, ``file_root`` (the generator's
root), ``file_path`` (the generator's path relative to ``file_root``; the session directory
and the view are laid out by the same relative path), ``exec_path`` (the job's directory,
relative to the session directory), ``exec_dir`` (that directory), ``session``, ``phase``,
``exit_code``, ``status`` (``category``: ``PASS``, ``FAIL``, ``ABORTED``, ``NOTRUN``, ...;
``outcome``; ``reason``), ``timings``, ``duration``, ``started_at``, ``stopped_at``,
``last_activity`` and ``measurements`` (name to value, as ``add_measurement`` recorded
them).  The two absolute paths, ``file_root`` and ``exec_dir``, are shown
relative to the workspace, as ``name:path`` under an allowed root, or as ``…/name``
(see ``server:allowed_roots``).

``/canary/status``
   The job records as ``canary status --json`` prints them: by default the jobs that did
   not pass.  ``job`` names jobs (each is listed, whatever its outcome), ``session`` takes
   the jobs of a session (with ``job``, their runs there), ``outcome`` chooses jobs by
   outcome or category: a list or a comma-separated string of ``SUCCESS``, ``FAILED``,
   ``DIFFED``, ``TIMEOUT``, ``SKIPPED``, ``PASS``, ``FAIL``, ``ABORTED``, ``NOTRUN``,
   ``RUNNING``, ... (any case), or ``"all"``.  ``group`` returns the failure groups of the jobs
   that did not pass instead (the failure, its frame, the jobs and their outcomes).
   ``id`` is the 7-character prefix, unless ``full_ids``.  Each record has the ``options``
   its job was generated with.  A job that was added but never ran is not listed.
   A job or session that is unknown: ``404``; an ambiguous one, or an unknown ``outcome``:
   ``400``.

``/canary/info``
   As ``canary info --json``.  No fields: the workspace (``root``, ``version``,
   ``spec_count``, ``test_roots``, ``session_count``, ``latest_session``, ``tags``) and
   its ``sessions``, oldest first, each with its ``name``, ``parent`` (the job that
   launched it), ``started_on``, ``finished_on``, ``state``, ``returncode``, ``argv``,
   ``job_count`` and ``outcomes``.  ``tag``: the tag, ``created_on``, ``metadata``,
   ``spec_count`` and its ``specs``.  ``session``: the session, how it ran, its
   ``outcomes`` and the tree of its ``jobs`` (a batch has the jobs it ran under it), and
   the ``missing_inputs`` whose source is gone.  ``job``: each job's definition (``file``,
   ``keywords``, ``parameters``, ``timeout``, ``dependencies`` with their outcomes, and what
   ``blocked_by``) and its ``runs``, oldest first (with ``session``, its run there).
   ``tag`` with ``job`` or ``session`` is ``400``.  Paths are relative to the workspace.

``/canary/log``
   As ``canary log``.  No ``job`` or ``session``: the operation history, as the list
   ``canary log --json`` prints (``tail``: only the last operations).  ``session``: what
   canary logged for the session, a list of its log records (``time``, ``level``,
   ``message``, ...; ``tail``: only the last records).  ``job``: each job's output, ``{"id",
   "name", "file", "text", "omitted"}``: the file (relative to the workspace), its text
   (``tail``: only its last lines, read from the end of the file; ``omitted`` says whether
   earlier lines were left out), keyed by job as named when more than one is named.
   ``error`` gives the job's stderr (a job that keeps none apart, whose stderr is in its
   output: ``404``).  ``session`` with ``job`` is the output of the job's run in that
   session.  A job without output yet: ``404``; ``error`` without ``job``: ``400``.  A
   meta job has no output: ``{"id", "name", "runs"}`` lists every run of the jobs below it,
   oldest first (``tail``: only the last runs), as ``canary log -j META --json`` does;
   ``session`` or ``error`` with a meta job is ``400``.

``/canary/location``
   As ``canary location``: where the files of ``job`` are, each relative to the workspace
   (or ``name:path`` under an allowed root), so they open on any machine that mounts it.
   ``selector`` is ``workdir`` (the default: the job's directory, with ``session`` its
   directory in that run), ``log`` (its log file), ``input`` (the file that defines it) or
   ``source`` (the directory holding it); ``remap`` (``auto`` or ``none``) says whether
   ``input`` and ``source`` apply the ``paths:remap`` rules.  ``session`` alone: the
   session's directory.  A path string, or an object keyed by job as named when more than one
   is named.  Neither ``job`` nor ``session``, or a ``selector`` with a session alone:
   ``400``.

``/canary/query``
   As ``canary query``: the record of ``job`` (its latest run's ``testcase.lock``:
   ``status``, ``state``, ``measurements`` by name, ``timekeeper``, ``spec`` and
   ``dependencies``, ``variables``, ``allocation``, ...; with ``session``, its run there) or
   of ``session`` (its ``session.lock``).  ``path`` selects part of it
   (``status.outcome``, ``measurements.flux``, ``records``, ``spec.parameters``;
   ``env.KEY`` reads the run's environment, ``env.json``); default ``"."``, the whole.
   A key holding a dot is quoted as in jq (``measurements."a.b"``), and a list takes an index.
   ``list`` returns the names of the sections under ``path`` instead, ``clean`` strips the
   ``__type__`` wrappers.  An object keyed by job as named when more than one is named.
   The paths a record holds under ``file_root``, ``source``, ``root_at_creation`` and
   similar keys are shown relative to the workspace; other values (``variables``, a
   command line) are as recorded.  A missing key (the error lists the keys there), job
   or session: ``404``.  A meta job's record is ``id``, ``name``, ``meta``, ``state``,
   ``status`` (from the jobs below it), ``records``, ``measurements`` and
   ``dependencies``; ``session`` with a meta job is ``400``.

``/canary/learn/capabilities``, ``/canary/learn/skills``
   The installed capability and skill data, as ``canary learn capabilities TOPIC`` and
   ``canary learn skills TOPIC`` print it ``topic``
   (default ``"."``, everything) and ``list_keys`` (the keys below ``topic`` instead of
   its data, as ``--list``).  An unknown topic: ``404``.  Callers without canary installed
   read the reference the skills point to here.

``/canary/help``
   Every route the server has registered (core and plugins): ``{"usage": ...,
   "endpoints": {route: {"lane": ..., "summary": ..., "fields": {name: "TYPE, default
   VALUE -- description"}}}}``, generated from the registry, so it always matches the
   server.

``/canary/schema``
   ``{"envelope": ..., "result": ..., "endpoints": {route: {"lane": ..., "request": ...}}}``.
