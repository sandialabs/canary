# Changelog

## Unreleased: reports are plugins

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

## Unreleased: job measurements and records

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

## Unreleased: one app layer under the CLI, the API and the TUI

Every operation that does real work now has one implementation in `_canary.app`, driven
by an options dataclass. Its fields declare the CLI arguments and the request-server
request together (`_canary.app.options`). Canary is not yet public, so old spellings were
replaced rather than kept as aliases. This section lists what breaks.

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
