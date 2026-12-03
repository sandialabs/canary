# Changelog

## 26.12.3: canaryconf.py load errors mark jobs, analysis-study guidance in the skills, faster runs and status

- **The workspace configuration is `.canary/config.json`.**  It was
  `.canary/config.yaml`, which every process in a workspace (each test included)
  parsed with PyYAML.  An existing `config.yaml` is converted to `config.json` the first
  time canary opens the workspace, and removed; commit the new file if you version it.
  Canary versions before 26.12.3 do not read `config.json`, so after the conversion
  they no longer see the workspace's settings (persisted plugins, `paths.remap`).  The
  site and user configuration files stay YAML.
- **Loading the hpc plugin no longer imports `hpc_connect`.**  Only `canary hpc run` and
  `canary hpc info` use the scheduler backend; every other process (each worker, and
  `canary hpc exec` on the compute nodes) now loads the plugins ~35 ms faster.
  `canary hpc exec` no longer constructs the backend: it runs on the batch's static
  resource pool and only logged the backend's name.
- **Less fixed overhead per run and per job.**  The executor waits on its workers'
  exit sentinels instead of polling, which cut about 50 ms from the end of every
  session.  `import canary` (paid by every test) no longer loads PyYAML or psutil, and
  the junit and gitlab plugins load their XML and HTTP modules only when used: a
  one-job `canary run` is about 0.1 s faster.  YAML is now read and written through
  `_canary.util.yaml_helper`, which imports PyYAML on first use.
- **`canary --version` is a plain `YY.M.D` again, and no longer runs `git`.**  The version
  is a literal in `src/_canary/version.py`, stamped by `canary pre-commit`;
  `pyproject.toml` reads it from there.  A source checkout's version no longer carries a
  `+g<sha>[.dirty]` suffix, and an editable install no longer reports the version it was
  installed at.
- **Large sessions run faster.** The live results view no longer rewrites its whole
  `.canary-view.json` for every job event: a job's link still appears in the view as soon
  as it is submitted and is refreshed when it finishes, but the manifest is written at most
  once a second and at session end.  A 1000-job session of short jobs ran 4x faster
  (93 s to 22 s), and the slowdown as a session grew is gone.
- **`canary status` is faster on large workspaces** (about 2x at 20k jobs).  It no longer
  loads each job's measurements and records, and opening an up-to-date workspace database
  no longer takes the write lock, so `status` and other read-only commands do not wait on
  a running session.
- **Faster latest-result queries.** `canary status`, stats, and result loading find each
  job's latest result with one grouped scan instead of a per-row subquery (2-5x faster on
  100k+ result rows), and a tagged rerun selection only scans the tagged jobs' results.
  The redundant `ix_results_id` index is dropped on open; the schema version is unchanged,
  so older canary versions still open the workspace.
- **A `canaryconf.py` that fails to import marks its jobs.** It was logged and skipped,
  and its jobs passed without the records and measurements its hooks would have added.
  A passing job under it is now `PASS_WITH_ERRORS` with the import error as its reason;
  other outcomes keep theirs and gain the error in their reason. `canary run` still exits
  0 for it, and jobs elsewhere are unaffected.
- **Job IDs anchor at any distributed VCS checkout.** A job's ID uses the test file's
  path relative to the nearest checkout root. Besides `.git` and `.repo`, that is now a
  directory holding `.hg`, `.jj`, `.sl`, `.bzr`, `_darcs`, `.pijul`, `.fslckout` or
  `_FOSSIL_`. Jobs inside such a checkout that were anchored further up (at an outer
  `.git`, or at `/`) get new IDs, and their earlier history no longer matches.
- **A job keeps the root it was first collected from.** After `canary run A`, running
  `canary run A/B/C` or `canary run A/B/C/spam.pyt` used to overwrite `spam`'s stored
  `file_root` and `file_path` with the narrower root. It now keeps them, and its execution
  directory (`B/C/spam`) with them. In the other direction, after `canary run A/B/C` a
  later `canary run A` adds the other tests under `A` and leaves `spam` as it was. So
  `canary run JOBID`, `canary runhook`, reports and the history store no longer depend on
  the last command that named the file. A new test whose default execution directory is
  already taken by a previously collected test now fails collection with the duplicate
  exec path error. Before, the two tests silently shared the directory.
- **New `canary-development` skill for working on Canary itself.** `canary agent
  bootstrap` installs it with the other core skills, and `canary learn skills
  core.canary-development` prints it. It covers the dev environment, package layering,
  test and `canary pre-commit` cadence, compatibility, changelog, and commit
  conventions. It asks agents to keep plans, notes, virtual environments, and scratch
  tests in the repository's git-ignored `local/` directory.
- **The skills separate tests from analysis studies.** A test only needs to pass or
  fail: exit 0, or raise with a clear message. For an analysis study the skills now
  teach thin job files plus a `canaryconf.py` beside them that adds records
  (`description`, `requirement`, `configuration`, `software`) in `canary_runteststart`,
  and measurements and the conclusion (`note`) in `canary_runtest_finish`.
  `canary-workflows-results` has a worked example, shows how to replay the
  post-processing on saved results with `canary runhook canary_runtest_finish` (which
  needs `replace=True` on the hook's own measurements), when to turn scratch analysis
  scripts into hooks, and how to nest `canaryconf.py` files per study and per case.
  The CLAUDE.md and BOOTSTRAP.md that `canary agent bootstrap` writes say the same.

## 26.12.2: directory-scoped plugins, server acknowledgment, batches ask for whole nodes

Breaking changes:

- **`canaryconf.py` is a directory-scoped plugin, like pytest's `conftest.py`.** Its
  `@canary.hookimpl` functions load without `-p` and apply only to jobs in its directory
  and below: hooks taking `case` do nothing for jobs elsewhere, so each analysis
  directory can carry its own `canary_runtest_finish` without unique module names or
  checks on job names. Every `canaryconf.py` from the workspace down to a job's file
  applies, so `canary run study/baseline` still applies `study/canaryconf.py`; nothing
  above the workspace is loaded. `canary_setup` and `canary_teardown` no longer run (canary warns
  when it finds them); make the setup a job the others depend on. Old workspaces still
  load, but their synthetic `canaryconf.py::setup`/`::teardown` jobs no longer have an
  in-process launcher.
- **`canary server start` requires `--accept-single-user`.** The request server is a beta
  for single-user use; without the flag it prints a warning and exits 1 before touching the
  workspace. The server docs gain a security model (`canary learn capabilities
  server.security`).

Other changes:

- **The test file is always copied into the job directory**, not linked, so a job keeps the
  version it ran even if the source changes later. The test file's directory is added to
  `PYTHONPATH` after the job directory, so a test still imports modules beside it, as it
  did through the link. The `inputs` measurement records it as `copy`.
  `--copy-all-resources` now affects only assets.
- **No more `testcase.lock.lock` files.** The file `flock` holds while a job's lock (or the
  history cache) is updated is now a hidden `.<name>.flock`, removed when the lock is
  released (a waiter whose file was removed under it takes the lock again). Nothing is
  left in job directories or `.canary/cache`. `testcase.lock.lock` files left by older
  canary are unused and safe to delete. Don't run an older canary on the same workspace at
  the same time: the two lock different files.
- **Measurements and records accept NumPy values.** A `numpy.bool` (what `stress > limit`
  gives on NumPy values) or `numpy.int64` failed when the job was saved with `Object of type
  bool is not JSON serializable`; NumPy scalars are now stored as Python `bool`, `int` and
  `float`, and arrays as lists.
- **`canary find -f FILE` no longer also searches the current directory.** A testpaths
  entry naming only a root reported every job twice, as duplicate IDs.
- **Batches request exclusive nodes explicitly.** `canary_hpc` and `canary_dist` pass
  `exclusive=True` when they submit a batch. hpc-connect 26.12.2 changed its default to
  `exclusive=False`, so without this a batch would get only the CPUs it asked for, and on
  Flux no GPUs. With 26.12.2 the flux shell backend (`-b scheduler=flux:sh`) also gets
  whole nodes for the first time. Older hpc-connect ignores the flag, so nothing changes
  there.

## 26.12.1: failure triage, session and batch records, reruns, grouped help

Breaking changes:

- **`.canary/refs` is gone; "latest" is derived.** The latest session is the one whose
  `session.lock` has the newest `finished_on`; running sessions are skipped, so concurrent
  runs no longer race on a pointer. An old `refs` directory is ignored.
  `Engine.register_latest_session` and `Workspace.refs_dir` are removed.
- **`session.lock` says how the session went.** New `state` (`running`, `finished`,
  `crashed`); `returncode`, `started_on`, `finished_on` and `duration` are null until
  known. Once finished, `summary` has outcome counts and every job that did not pass (its
  outcome, reason and directory). `excluded` counts selected jobs that did not run, by
  reason; `request` is the command and its options; `environment` is the canary version,
  host, user, pid and cwd. `jobs` is a list of `{id, name}` (replaces `job_ids`).
- **`batch.lock` says how the batch did:** `state`, `scheduler` (backend, scheduler job
  ID, why the allocation ended), `times`, a `summary` like the session's, `files`, and
  `jobs` as `{id, name}` (was bare IDs).
- **The `-P` alias for `--no-pager` is removed.** It shadowed `collect -P`.
- **Lock files name no path inside the workspace,** so a workspace can move.
  `testcase.lock`'s `workspace` is `{path, session}` (no `root`); the session directory
  is found from its name. `session.lock` drops `prefix`, and its `summary.not_passed`
  entries give `exec_path` (relative to the session) instead of `dir`. `batch.lock` drops
  `workspace`; its `files` and `not_passed` entries are relative too. Locks written by
  older canary, with absolute paths, still read: their paths are rebased to where the
  lock is now.
- **`measurements.inputs` items no longer store `exists_now`**, which was always true;
  `--missing-inputs` checks each source when asked. `dest` is the path relative to the
  job directory (it was the last component only), and each item has `snapshot`.
- **Log prefixes are `[info]`, `[warning]`, ...** instead of `INFO: `.
- **`canary query failures` and `canary status --group` list every job that did not
  pass**, each in exactly one group: FAILED, DIFFED, ERROR, BROKEN, TIMEOUT, INVALID,
  BLOCKED and PASS_WITH_ERRORS. A job with no signature is in `unattributed`; a BLOCKED
  job takes the most common signature of its failed upstreams, else `blocked: no failing
  upstream`. The summary header counts the jobs it lists. BLOCKED jobs follow
  `--group-by`, and `--group-by reason` groups by the status reason.
- **`--include-pass-with-errors` adds only passing jobs whose logs hold a traceback or
  error line**; it used to add every clean pass as one `SUCCESS` group.
- **`canary query job --recursive` and `--signatures` require `--blockers`** (exit 2).
- **A job's status reason comes from its log.** A test that raises `canary.TestFailed`,
  `TestDiffed`, `TestSkipped` or `TestTimedOut` with a message gets the message as its
  reason; any other nonzero exit gets the first traceback, known error (`command not
  found`, a segfault, an MPI abort) or `ERROR:`/`error:` line, capped at one line. Without
  one the reason is still `Test exited with exit code = N`.

Other changes:

- **Source paths that moved can be remapped.** `paths:remap: [{from, to}]` in the workspace
  config says where; paths under the old workspace root move with a workspace that was
  inside its source tree. `canary location -i/-s` and `--missing-inputs` apply them on
  path boundaries; `canary location --remap none` shows paths as recorded.
- **`--missing-inputs` reports what is gone now**, with each input's job and session, the
  source where it is now and as recorded, and its snapshot. `query session S
  --missing-inputs` reads that session's runs, not each job's latest.
- **`--snapshot-inputs` keys snapshots by destination** (`.canary/inputs/DEST`; two inputs
  with one name no longer collide), copies directories under the size limit, and
  inventories baseline files.
- **A job rerun without its upstreams reaches them as siblings.** Each upstream whose
  result is from an earlier session gets a relative symlink at its own path in the new
  session directory, so `../NAME.p=1/...` (vvtest analyze jobs, `.vcomp` files) resolves
  on a rerun as on the first run.
- **The skills and the agent bootstrap advise recording each job's purpose and result:**
  a `description` and a `note` record, from the job or a project plugin. The server skill
  says how to read records (`/canary/query/job/ID/records`, SQL on the `records` view).
- **A job name finds the job of that name first.** `canary log rod` showed `rod.N=1`, a
  job of family `rod`, before the analyze job named `rod`.
- **A job's `PWD` is its own directory**, not the directory canary was started in.
- **`canary rm --session` works when a later session reran some of its jobs' dependents**
  (it failed with a `KeyError`), and removes the links later sessions held to it.
  `canary rebaseline .canary/sessions` rebaselines every job's latest run (it failed).
- **`canary log --grep REGEX`** prints the matching lines of job logs as
  `JOB:FILE:LINE:TEXT`: of the jobs named, or of every job's latest run. `--context N`,
  `-f PATH`, `-e` and `--json` work with it; it exits 1 when nothing matched.
- **`canary log JOB --list` prints the job's log paths**; it printed nothing without
  `--json`.
- **A job run below `--exec-prefix` gets `CANARY_SESSIONS_DIR`**, the workspace's sessions
  directory, so it finds upstreams that ran in earlier sessions.
- **`canary.TestTimedOut` is public**, and a test that exits with its code (68) is
  TIMEOUT; it was FAILED.
- **A passing job whose log holds a traceback gets a `warning` record**, and
  `canary query compare` lists PASS→PASS jobs whose warning appeared or went away under
  `warnings_changed`.
- **`canary query job ID --blockers` counts `blocked` and `skipped` upstreams.**
- **Rerunning a job reruns its dependents.** `--only changed` (and the other strategies)
  no longer keeps a dependent's result computed from stale inputs.
- **`canary run FILE.pyt` resolves dependencies on jobs in other files** from the
  workspace's stored specs.
- **`canary rm --session NAME`** deletes one session's results and directory; jobs fall
  back to their previous results.
- **`canary -h` groups subcommands by topic.** Plugin commands without a group are listed
  last. `canary report` is hidden from the listing.
- **`-q` quiets the console** (it never did) and drops the default banner; `-v`/`-q`
  step from the configured level, and `-vv` adds trace logging of the path taken through
  run, collect, find and select. Piped progress output is one line per step.

## 26.11.30: report dispatcher, dependency lookup, Python 3.11, faster setup

- **`canary report FORMAT ...` works again** as a deprecated dispatcher: it runs
  `canary FORMAT ...` (cdash, gitlab-mr, html, json, junit, markdown) with a warning, and
  accepts the old `create`/`serve` words. The list is frozen; new formats are their own
  commands.
- **`get_dependency` matches on the parameters given.** Other parameters (`cpus`, ...) are
  ignored, numbers compare by value (`ns=1` matches `ns="1"`), a positional name matches
  the dependency's name or family, and more than one match raises `ValueError`.
  `canary.Job.get_dependency` does the same.
- **Python 3.11 or newer is required.** CI tests 3.11 through 3.14.
- **`canary run` sets up faster** (100 files 0.97 → 0.39 s, 30000 files ~59 → ~49 s), and
  `canary find` lists 100k specs in 0.2 s instead of 22 s, as plain text.
- `JobSpec.display_name(resolve=True)` keeps the directory of specs without parameters.

## 26.11.29: reports are plugins

Breaking changes:

- **`canary report` is removed.** Each format has its own command, which reports the
  latest result of every job in the workspace: `canary junit [-o FILE]`,
  `canary json [-o FILE]`, `canary html [-o DIR] [--serve]`, `canary markdown [-o DIR]`,
  `canary cdash create|post|summary|make-gitlab-issues ...` and
  `canary gitlab-mr [--cdash-url URL] [-a TOKEN]`. The `create` and `serve` positionals are
  gone (`canary html --serve` replaces `serve`). `canary report ...` now exits nonzero and
  prints the replacement command.
- **`canary run --report FORMAT` is replaced by `--junit`, `--json`, `--html` and
  `--markdown`.** Each writes a report of the session just run into the directory canary was
  run from, under the command's default name (`junit.xml`, `canary.json`, `HTML/`,
  `MARKDOWN/`). Use the command for another path. `--report FORMAT` still works as a hidden
  alias.
- **The `.canary/reports` directory and the `Canary.html`/`Canary.md` links are gone**, as
  are `Workspace.reports_dir` and `ExecutionContext.reports_dir`.
- **`CanaryReporter`, the `canary_reporter` hook and the `canary_runtests_report` hook are
  removed.** A plugin adds a command with `canary_addcommand` and writes automatic reports
  from `canary_sessionfinish`, as `canary_junit` does.
- **The JUnit, JSON, HTML and Markdown writers moved out of `_canary`** into the bundled
  packages `canary_junit`, `canary_json`, `canary_html` and `canary_markdown`. They are
  loaded by default through entry points and use only the public `canary` API.

Other changes:

- **The console summary and the reports run from `canary_sessionfinish`**, after the
  database and the view are final, in the parent process only. An interrupted run, a reused
  session and a nested (`canary hpc`) run print no summary and write no reports. Jobs are
  still marked INTERRUPTED and their results saved.
- **A failing `canary_sessionfinish` hook no longer changes the run.** It is logged; the
  job results, the exit code, the saved session and `refs/latest` are unaffected. Canary's
  own implementations (summary, archive, mail, captured output) log their own errors, and
  a `--mail-to` without `--mail-from` is logged instead of raised.
- **New public names for report writers:** `canary.xmlsafe` and `canary.serialize`.

## 26.11.28: job measurements and records

- **A job can add measurements and records from inside its own process.**
  `canary.get_instance().open()` returns a handle with `add_measurement` and `add_record`.
  The values are written to the job's lock file when the block exits. `Job.save` merges
  them back in, so they survive the parent's save on pass, failure and timeout.
- **Records are new.** `case.add_record(kind, record, author=...)` appends an
  `{id, author, date, kind, record}` entry to the job's lock. Records are append-only.
  `canary query job JOBID records` shows them.
- **`TestInstance.set_attribute` is removed.** The parent overwrote what it wrote, so it
  never worked. The `set_attribute` directive is unchanged.
- **`canary_git` adds a `file` record instead of a `git` measurement.** The record also
  carries the file's `sha256`.
- **Each job records the run of each upstream job it used**: a `dependency` record by
  `canary` with the upstream's id, name, session, exec path and outcome. Rerunning only
  the downstream job records the earlier session the upstream ran in.
- **`canary annotate`** adds records (`-r KIND KEY=VALUE...`) and measurements
  (`-m NAME=VALUE`) from inside a job that is not Python, or with `--job ID [--session S]`
  to a finished run. Canary sets `CANARY_LOCKFILE`, `CANARY_JOB_ID` and `CANARY_SESSION`
  in every job's environment; `canary.get_instance()` falls back to `CANARY_LOCKFILE`
  outside the job's directory. A measurement added after the fact also gets a
  `measurement` record. Records added without an author are signed by the user. The
  request server's `/canary/annotate` annotates a finished run the same way.
- **Records are stored in the workspace database** (schema version 2), in a `records`
  column of `results`. A `records` view has one row per record for SQL across jobs and
  sessions. Version-1 databases are migrated when opened; older canary refuses version 2.

## 26.11.28: one app layer under the CLI, the API and the TUI

Every operation that does real work now has one implementation in `_canary.app`, driven
by an options dataclass. Its fields declare the CLI arguments and the request-server
request together (`_canary.app.options`). Old spellings were replaced rather than kept
as aliases. This section lists what breaks.

Plugins that add options with `canary_addoption` and read them with
`config.getoption(...)` keep working unchanged.

### Command line

- **`canary selection` is removed.** `canary select TAG [PATHSPEC...]` does what
  `canary selection create TAG PATHSPEC...` did. `canary select -d TAG` and
  `canary select -m OLD NEW` delete and rename.
- **`canary select`:**
  - `--from TAG` loses its `-f` short form. `-f FILE` now reads a testpaths file, as in
    `canary run`, `canary collect` and `canary find`.
  - Refuses to create a tag that already exists, with `--from` too.
- **`canary collect`** drops `-r PATH`; give the paths as positional arguments.
- **`canary find`** drops `-r PATH` (give the paths as positional arguments) and
  `--workers` / `--timeout` (`find` runs nothing).
- **`canary run` drops:**
  - `-d/--work-tree`;
  - `--no-incremental` (it had no effect);
  - the deprecated `--session-timeout`, `--test-timeout` and `--timeout-multiplier` (use
    `--timeout session=T`, `--timeout all=T`, `--timeout multiplier=X`);
  - the deprecated `-e`, `--capture` and `--format`.
- **`canary run --view mode=none` is no longer accepted.** It never worked. Use
  `--view when=never` for no view.
- **`canary hpc run` drops `--batch-timeout-strategy`** (deprecated, ignored).
  `canary run --hpc-*` / `-b` still work.
- **`canary query jobs` and `canary query session ... --expand-jobs`** no longer add each
  job's logs by default; pass `--with logs` (or `--with logs:N`).
- **`canary status --json`** emits the shared job record, the same shape as
  `canary query jobs`:
  - it adds `exec_dir`, `duration`, `measurements`, `started_at`, `stopped_at` and
    `last_activity`;
  - `phase` is the phase name;
  - `running` is gone (use `phase`);
  - ids stay 7 characters unless `--full-ids`.
- **`canary tui PATH...`** collects the tests under filesystem paths only. It no longer
  takes tags or spec ids.

### Request server (`/canary/...` endpoints)

Work endpoints take their command's options as the request body: the same names as the
options dataclass, with structured values instead of CLI strings.

- **`/canary/run`:**
  - `keyword`/`owner` become `keywords`/`owners`, which are lists.
  - `timeout` is an object of seconds by type, e.g. `{"session": 600}`.
  - `view` is an object, e.g. `{"mode": "copy", "when": "never"}`.
  - New fields: `parsing_policy`, `tag`, `empty_ok`, `copy_all_resources`.
- **`/canary/hpc/run`:**
  - Takes the `/canary/run` fields plus the `hpc_*` names: `hpc_backend` (was
    `backend`), `hpc_submit_args` (a list), `hpc_batchspec` (an object, e.g.
    `{"count": 4}`), `hpc_batch_workers`, `hpc_allow_hyperthreading`,
    `hpc_batch_exact_estimate`.
  - `hpc_backend` defaults to the server's `CANARY_HPC_BACKEND`.
- **`/canary/collect`** takes `pathspec` (was `roots`) and `parsing_policy`.
- **`/canary/select`:**
  - Creates a selection only. It takes `tag`, `pathspec` (collect first), `from_tag`,
    `from_root`, `keywords`, `owners` (lists), `parameter`, `regex`, `on_options` and
    `parsing_policy`.
  - `delete` and `rename_from` are gone: use `/canary/selection/delete` (`tag`) and
    `/canary/selection/rename` (`old`, `new`).
- **`/canary/rebaseline`** takes `keywords` (a list). `targets` defaults to `["."]` (the
  request's cwd) instead of being required.
- **Session ids** in query requests (`session_id`, `/canary/query/session/{id}`) also
  accept a unique prefix of a session's name, besides `latest` and the full name.
- **Option checks run before a request is queued.** For example, `pathspec` together with
  `from_tag` in `/canary/select` is rejected with 400 before it reaches the worker.

### Python API

- **Modules moved into the packages that own them** (no aliases):
  - `_canary.rerun` is `_canary.engine.rerun`, and `RerunRule` moved there from
    `_canary.core.rules`;
  - `_canary.select` is split: `Selector`, `RuntimeSelector` and `SelectorSnapshot` are in
    `_canary.engine.selector`, its hook implementations in `_canary.plugins.selection`
    (still registered as `builtin.select`);
  - `_canary.scanpaths` is `_canary.generation.scanpaths`, `_canary.view` is
    `_canary.workspace.view`, and `_canary.testinst` is `_canary.core.testinst`;
  - `_canary.error` is `_canary.stop`. `ResourceUnsatisfiableError` (unused) is gone, and
    `notests_exit_status` moved to `_canary.engine.engine`.

  `canary.*` names are unchanged, and workspaces that stored `_canary.view` types still
  load.
- **`_canary.app.query` and `_canary.app.status` are removed.** Read through
  `_canary.app.queries`:
  - `list_jobs`, `session_jobs`, `session_document`, `job_document`, `job_history`;
  - `session_summaries`, `failure_groups`, `workspace_summary`.

  Sessions there accept `latest`, a name, or a unique prefix.
- **`_canary.app.run_request` and `run_from_options` are removed.** `_canary.app.run`
  takes one `RunOptions` (with `pathspec`), not a request plus options.
  `run_in_subprocess` takes a `RunOptions` too.
- **These app functions now take an options dataclass:**
  - `app.collect(CollectOptions)` and `app.find(FindOptions)`;
  - `app.select(SelectOptions)`, which raises `SelectionExists` for an existing tag.
    `app.delete_selection` and `app.rename_selection` are new; `app.create_selection` is
    gone.
  - `app.rebaseline(RebaselineOptions)`;
  - `app.run_finish_hook(RunHookOptions)` and `app.run_sessionfinish_hook(session)`, which
    replace `app.run_hook(name, request, options)`. `RunHookOptions` loses `work_tree`.
- **`canary_hpc.app.run`** takes `HPCRunOptions`; `CanaryHPCConductor.run` is gone.
  `canary_dist.app.run(DistRunOptions)` and `canary_flux.app.run(FluxRunOptions)` are new.
  `DistributedPoolConductor.run`, `setup_parser` and `validate_and_set_defaults` are gone
  (`DistOptions` checks itself).
- **`Workspace.info()`** returns `spec_count` and `test_roots` instead of `specs`.
- **Removed parser helpers:**
  - `Collector`/`Generator`/`Selector.setup_parser`, `rerun.setup_parser`;
  - `_canary.cli.common`, `_canary.api.argv` (`Dest`);
  - `_canary.cli.run`'s `PathSpec`, `ScanPathSpec`, `ReadPathsFromFile`, `ViewAction`,
    `StyleAction`, `WipeAction`.

  Plugin commands that run tests add `canary run`'s arguments with
  `Run().setup_parser(parser)` and run with `app.run(from_namespace(RunOptions, args))`.

### Fixed along the way

- `--fail-fast` stops the session at the first job that does not pass. The flag had no
  effect since the queue executor was rewritten.
- `canary runhook canary_runtest_finish` saves what the hook changes (its measurements,
  say) to the workspace database, not only to the job's lock file.
- Runs started from the TUI get their run options (workers, timeouts, ...).
- `canary status`, `canary query ...`, `/canary/status` and the TUI no longer rebuild every
  job or spec to answer.
