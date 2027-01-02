# Changelog

## Unreleased

Breaking changes.  [What's new in 2027](docs/source/release/whats-new-2027.rst) lists those on the
command line since 26.12.2:

- **A job is named `JOB`, a session `SESSION`, and a job's run in a session `JOB@SESSION`, without `-j` or
  `-s`**, in `canary log`, `location`, `status`, `info`, `query`, `annotate`, `measurement`, `runhook` and
  `rm`: `canary log LATEST`, `canary info 3f1c9a2@2026-12-26T08`.  A session's name has a form of its own;
  `job:` or `session:` before a name says which it is.
  - `-j` and `-s` are gone from the commands that got them in 26.12.19.  `canary query -j JOB PATH`,
    `canary query -s SESSION PATH`, `canary rm --session` and `canary runhook canary_session_finish
    --session` were in 26.12.2, and still work, with a warning, until January 2028.
  - `canary query` takes one object, then PATH.  For several jobs, use a pattern (`'rod.*'`) or `-`, which
    reads them from stdin.  The runs that one command names are all in one session.
  - `canary rm SESSION` is refused if a file or directory has that name too; `./NAME` is the path.
  - `canary annotate JOB@SESSION` lists the notes on that run, and `LATEST` is now a session in `annotate`.
- **A job wins over a file or directory of the same name in a pathspec**, as a tag
  does: once `base` is a job, `canary run base` runs the job, and `canary run ./base` scans the
  directory.  Canary says so when a name hides a path.  `canary add`, `canary find` and `canary
  run -w` take only paths, so there the path wins, over a tag too.  In `TestResults`, `canary run
  ./base` runs the job in place, and `canary run base` in a new session.
- **`canary.app` is removed.**  It was the layer behind canary's own commands.  Read results
  with `canary.Workspace.load().load_jobs()`, or the JSON of `canary status`, `canary info` and
  `canary query`.  To run jobs from a script, call `canary run`.
- **The jobs of a `canaryconf.py` that does not load are `broken` and do not run (#412).**  They ran
  without its hooks, and one that passed was `PASS_WITH_ERRORS`, so `canary run` exited 0.
- **`canary runhook` and `canary rebaseline` do nothing and fail if a `canaryconf.py` of their jobs does
  not load (#438).**  They went on without its hooks and exited 0.
- **`canary flux run` asks for one hour unless told otherwise (#424).**  The documentation said so, but
  the allocation was requested with no time limit.  For a suite that needs longer, give `--timeout
  allocation=T`; for no limit, give `--alloc-arg=--time-limit=0`.
- **Jobs that had not started when a Flux allocation ended are `cancelled` (#424).**  They were
  `skipped`, so a run that had not run them all could exit 0.
- **`cancelled` and `interrupted` jobs are failures in JUnit reports (#424).**  They were written as
  a bare `<testcase>`, which is a pass.
- **`canary hpc run` reads a `--submit-arg=--time-limit=90` as 90 minutes, as Flux does (#430).**  It
  sized and timed the batch for 90 seconds.
- **`canary flux run --alloc-arg=--time-limit=inf` asks for no limit (#429).**  It crashed.
- **A timeout can be `inf`, for no limit**, in a `.pyt` file, the `timeout` settings and `--timeout`.
  It was an invalid duration.  For a job, `inf` is a week, because a batch must ask the scheduler for
  a finite time.  `multiplier` cannot be `inf`.
- **`canary flux run` on nodes that differ takes each to have the fewest CPUs and GPUs of any, and
  warns (#431).**  It took each to have 1 CPU and no GPU, and did not say so.
- **`canary -d` no longer shows a traceback for a batch backend without GPUs.**
- **A timeout of `nan` is an error.**  `canary.directives.timeout(float("nan"))` was accepted, and the
  job had no timeout.
- **`canary junit` writes `time="0.0"` for a job that did not start (#432).**  If it was cancelled or
  interrupted, that was `-1.0`.
- **`--timeout allocation=T` wins over a `--time-limit` in `--alloc-arg`**, as documented (#424).  Flux
  was given the other one last.
- **Resource counts and timeouts that are too small are errors (#408).**
  - `canary.directives.timeout(T)` in a `.pyt` file must be greater than 0.  Otherwise `T` was
    ignored, and the job got the timeout of its keywords or the default.  For that, leave the
    directive out.
  - `--timeout`, the `timeout` settings and `CANARY_TIMEOUT_<KEY>` must be greater than 0.  A
    negative job timeout or multiplier timed jobs out at once, and zero was ignored.  For the
    session, `-1` is still no limit, but other negative values no longer are.
  - `cpus` and `nodes` must be at least 1, and `gpus` at least 0, in a `.pyt` file's
    `parameterize`, as in the directives of those names.
  - `-r cpus=0` gave the pool every CPU.
- **`canary.directives.stages` is removed.**  It did nothing: a job file that called it stopped
  with an error when it was loaded.
- **The `scratch` configuration section is removed.**  Canary never read it.  A
  configuration file that has one still loads; the section is ignored, as any unknown
  section is.
- **A job's `timekeeper` has the keys `submitted`, `staged`, `started`, `stopped` and `finished`**, in
  `testcase.lock`, `canary query` and `canary json`.  They had a leading underscore (`_submitted`,
  ...).  Read the new names, as in `canary query JOB timekeeper.started`.  Locks with the old ones
  still load.
- **`canary select --move` is removed.**  To rename a tag, use `canary tag NEW OLD`, then `canary
  tag -d OLD`.
- **`canary annotate` adds and lists notes, and `canary measurement` stores measurements.**  `canary
  annotate` no longer takes `-r`, `-m` or `-j`.
  - `canary annotate -j ID -m x=1` is now `canary measurement JOB '{"x": 1}'`, and `canary annotate
    -m x=1` inside a job is `canary measurement '{"x": 1}'`.
  - `canary annotate -j ID -r note text=TEXT` is now `canary annotate JOB TEXT`, and inside a job
    `canary annotate TEXT`.
  - `-r software`, `-r file` and the other records are gone.  Write the same facts as a note.
  - Both take one job, named as `canary run` names one: its name, a prefix of its ID or its file,
    with `job:` before it if you like.  A measurement goes on the job's latest run, and a note
    on its latest finished run, or on the job if it has none.  For `JOB@SESSION` either goes on
    the job's run in that session.  Both take `--author`.
  - `JOB@LATEST` finds no run for a job that ran in a batch, as in `canary query`: a batch's jobs run
    in a session of its own.  Name the job alone for its latest run, or take the session from
    `canary info JOB`.
  - Without the text, `canary annotate OBJECT` lists the notes, and without the JSON, `canary
    measurement JOB` lists the run's measurements.
  - Adding a note prints how another note cites it, `OWNER#NOTEID` (`e-91c04aa#4b7d2e0`), and
    the server's `/canary/annotate` returns it as `reference`.  A script that writes a note and then
    one that answers it keeps that line, instead of listing the notes to find the new one.
  - The server's `/canary/annotate` takes `object`, `text`, `author` and `session`;
    `/canary/annotate/list`, `/canary/measurement` and `/canary/measurement/list` are new.

- **Notes replace records.**  Canary and its plugins no longer add records, and a job's text
  about itself is a note.
  - A hook adds one with `case.add_note(TEXT)`, and a job's Python with
    `canary.get_instance().open()` and `f.add_note(TEXT)`.
  - `add_record(KIND, RECORD)` is deprecated.  It adds the note `KIND: {JSON}` and warns.  It
    will be removed in January 2028.
  - Records are no longer stored.  `Job.records`, the `records` of `testcase.lock`, of
    `canary query ID` and of the server's job documents, and the `records` SQL view are gone;
    `canary query ID notes` gives the notes on the run instead.  A record already in a
    workspace's journal is ignored.  The database is rebuilt from the journal when first opened.
  - The run of each upstream job a run used is kept with the run (`upstreams`), not as a
    `dependency` record.
  - A passing job whose log holds a traceback or error line gets the `warning` measurement, as
    a failed one gets `failure`, not a `warning` record.
  - A measurement added after the run (`canary measurement JOB`) gets a note by its author,
    `added measurements: verdict = "rejected" (was "accepted")`, not a `measurement` record.
    `/canary/measurement` answers `{"added": {...}}`.
- **`canary_git` is removed.**  The commit of a job's file says little: the file is copied into
  the job's directory.  Note the version of the code under study from a hook instead
  (`case.add_note("results generated using baz 1.0.0, git sha 1a2b3c4")`).
- **`canary run` exits 0, not 7, when every job selected passed in an earlier run.**  A second `canary run .`
  of a suite that passed is a success.  7 still means that no job was selected.
- **A command exits 3 when what you name does not exist, and 5 when it is misused.**  `canary log`, `status`,
  `info`, `location`, `query`, `annotate`, `measurement`, `describe`, `edit`, `tag` and `rm SESSION` exited
  1 for a job or session that does not exist, where others exited 3.  A missing subcommand, as in `canary
  hpc`, exited 0, 1 or 3.
- **`canary status --json` has whole job IDs**, as every other JSON output does.  They were cut to 7
  characters without `--full-ids`, which now affects only the table.  The server's `/canary/status` no longer
  takes `full_ids`.
- **Times in the lock files and in the JSON that commands print are ISO 8601 with a UTC offset**, such as
  `2026-12-12T14:47:37.861204-07:00`, and `null` when it is not known.  `started_at`, `stopped_at` and `last_activity` of `canary status --json`, and
  the times of `timekeeper`, were Unix times, with -1 for one not known.  Those of a session, a tag and an
  operation had no offset.  `canary log --json` had a comma before the milliseconds.
- **A job's `status` has `exit_code`, not `code`**, in `testcase.lock`, `canary query` and `canary json`, as in
  `canary status --json`.  Locks with `code` still load.
- **A status without a reason has `"reason": null` in every JSON output.**  Some had `""`.
- **`canary query` leaves out the `__type__` keys**, which only Canary reads.  `--clean`, which did so, is
  deprecated.  The server's `/canary/query` no longer takes `clean`.
- **A value given under the name of a measurement that Canary records itself is ignored, with a warning**:
  `command_line`, `cpu_percent`, `duration`, `failure`, `inputs`, `memory_rss_mb`, `memory_vms_mb`,
  `num_threads`, `samples` and `warning`.  A job's own `duration` used to replace Canary's.  The warning
  is on the console even when a job's script added the value; it was in the job's log alone.  A note by
  `canary` on the run says what was ignored.
- **`PYTSpecGenerator` is in `canary_pyt.generator`, not `canary_pyt`.**  Import it from
  `canary_pyt.generator`.
- **`canary.get_instance()` no longer loads `canaryconf.py` files in the test's process.**  Their
  hooks still run in canary's process.  A test that relied on something a `canaryconf.py` did when it
  was imported, such as a monkeypatch, should import a module that does it.

Other changes:

- **Canary adds less overhead to each job**: a run of no-op jobs takes about 15% less time.  A test's
  exit is noticed at once, not up to 50 ms later, and a job's files are written less often.
- **A `.pyt` test's process spends about 115 ms in canary, not 370 ms, to import it and read its
  instance.**  `import canary` loads `canary.directives` and `canary.get_instance` and nothing else;
  every other name in `canary` is imported the first time it is used, and editors and type checkers
  still see all of them.  `canary.get_instance()` reads the job's lock without starting canary's
  configuration or its plugins.
- **A note refers to what it names, and an object lists the notes that mention it.**  A job is
  referred to by a prefix of its ID (`3f1c9a2`, 7 hex digits at least), an epic by its ID
  (`e-91c04aa`), a session by its whole name (`2026-12-26T08-54-31.250525`), and a note on any of
  them by `#` and a prefix of its ID (`3f1c9a2#9f3e2a1`).  Text in backticks refers to nothing.
  `canary annotate OBJECT` begins each note with a prefix of its ID, by which another note cites
  it, and ends with "Mentioned in", the notes elsewhere that refer to it, except Canary's own;
  the HTML and Markdown reports show them on each job's page, and the server's new
  `/canary/annotate/mentions` returns them.  The references are read from the notes' text, so
  those already written are found once the database is rebuilt, which it is when first opened.
- **`canary log SESSION` prints tracebacks.**  An error that stops `canary run`, or one in a job's
  setup or runner hook, still prints only its message, but its traceback is now logged.
- **`canary gc` removes the files of all but each job's latest run.**  An earlier run keeps its inputs,
  lock, logs and artifacts, and a note says what was removed.  `--dry-run` lists what would be removed.
- **A CDash build type is read from any build name with `/` before a CMake build type**
  (`Debug`, `Release`, `RelWithDebInfo`, `MinSizeRel`), as in `myapp/Release`, not from one
  project's name only.  Another word after the `/` no longer becomes the build type.
- **`CANARY_AUTHOR` names the default author of notes and of measurements added to a job**, instead of
  the login name: for canary run in a container or by an agent for a person.  `--author` and `author=`
  still name another.
- **The skills and the epics page show how to lay out a study**: one workspace, job files in one flat
  directory named for what they compute, the code revision as a build dependency, and an epic for
  each question, made before its jobs and run through.  A side finding gets its epic when found.
- **Each job runs in a process forked from one broker process**, not from a pool of long-lived workers.
  The broker loads canary and its plugins once, and the jobs share that memory: 32 running tests take
  0.4 GB, not 1.4 GB.  `CANARY_INNER_START_METHOD` is gone, and the event lines of `canary run` no
  longer show `worker=N`.  The experimental `CANARY_EXECUTOR=forkserver` is removed and has no effect.
- **`canary query` finds a key with dots in it**, as in `measurements.solver.iterations`.  It needed quotes,
  which still work.
- **The `--hpc-*` options of `canary run` are deprecated: use `-b KEY=VALUE`**, as in `canary run -b backend=slurm
  -b spec=count=4`.  `canary run -h` lists the keys.  `canary hpc run` keeps `--backend`, `--batch-spec` and
  the others, and has a new `--batch-name`, for which `canary --hpc-batch-name` is deprecated.
- **`canary run -s` is deprecated: use `--style`.**
- **`canary find FILE::JOB` lists the job named**, and what it depends on, as `canary run` runs it.  It listed
  every job in the file, even if none had that name.
- **The hooks of a `canaryconf.py` in the workspace's own directory no longer run for the batches of an
  HPC or distributed run.**  One that read a parameter (`case.spec.parameters["n"]`) raised `KeyError`,
  and every batch, with all its jobs, was `BROKEN`.
- **`canary run PATH --only all` says that options go before the paths.**  It said `Spec IDs require an
  active workspace`, or that `--only` is not a test.
- **The manual says what will not change in 2027, how to move from 26.x, and what replaces each `ctest`
  and `vvtest` option.**  The new example `refinement` is a pipeline of meshes, solves and a convergence
  check, with a tutorial chapter.
- **`canary json` has each job's notes, and the Markdown report its measurements**, as a JSON block.
- **`canary run --report FORMAT` warns that it goes in January 2028.**  Use `--FORMAT`, as in `--junit`.
- **The help of `--repeat-until-pass N` and `--repeat-after-timeout N` says that N counts the reruns**, not
  the first run too.
- **`canary run -` runs the jobs whose IDs are on stdin**, one per line, as `-` does in other
  commands.  With none it is an error and nothing runs.
- **`canary epic` collects the jobs that bear on a question.**  An epic has an ID that never
  changes, a title, a description, notes, and jobs and other epics as members.  It does
  not run.  `canary epic` lists the epics with how many of their jobs ran and with which outcomes,
  and `canary epic jobs EPIC` prints the job IDs for `canary run -`;
  `canary epic add EPIC -` reads them from stdin.  Each command has a server
  route under `/canary/epic`.  Experimental.
- **A note is text on a job, a session or an epic**, such as `canary annotate e-5ec2e08 'It diverges at
  any step'`.  `canary annotate OBJECT` lists them.  `canary epic add`, `rm` and `edit` note what they
  changed.
- **A hook adds a note with `case.add_note(TEXT)`**, as `canary annotate TEXT` does inside the job:
  on the run, by the user unless `author=` names another.  A replayed hook adds it again.
- **An option may come between a command's arguments before Python 3.13 too**, as in `canary tag
  NAME -k EXPR PATH`.  It was an error: `unrecognized arguments`.
- **A batch that canary stops at twice its wall limit keeps the results of the jobs that
  finished.**  They were recorded as `BROKEN`, with the reason that the batch was not
  submitted.
- **`canary run` with a job's name or ID, or a tag, first runs the jobs it depends on
  that have no result**, as `canary run FILE` does.  It ran nothing, and ended with
  `no jobs to run`.
- **A batch that ends normally near its wall limit is not reported as killed by the scheduler.**
- **`canary run` with a name no job has is an error even if a job's name holds a wildcard.**
  `canary run t.x=1` ran the job `t.x=*`.
- **A run does not claim a `TestResults` directory that is not a results view.**  It refused to
  write its view there but marked the directory as one, and `canary view refresh` then deleted
  it.
- **An error in writing the results view no longer fails the run.**  Canary warns and goes on; a
  job that cannot be added is left out of the view.  The run exited with 3 and printed no
  summary, though its jobs had passed.
- **A skipped job no longer decides the status of its batch**, unless every job was skipped.
  One made a batch `FAILED`.
- **The error for a pathspec that mixes kinds names the items**, as in `Cannot mix paths (-f
  list.json) with jobs (zed): name only one kind`.  It said `Cannot mix scanpaths with specids`.
- **When there are no jobs to run because they passed, `canary run` says so:** `no jobs to
  run: 12 passed already; --only all runs them again`.
- **The help of `add`, `annotate`, `location`, `log` and `tag` shows one example a
  line.**  The examples ran together in one paragraph, and were prose in the command reference.
- **`canary run` says how many of the jobs you named have lost their test file.**  A tag
  with only such jobs ended with `no jobs to run` and no reason.
- **`canary init -h` says that the command creates a workspace.**  It said that it initializes a
  session.
- **The manual is reorganized.**  Exit codes, timeouts, testpaths files and concurrent sessions
  have pages of their own, and `concepts/test-files`, `concepts/runtime-environment` and
  `developer/plugins/plugins` are gone.
- **A job that cannot fit in the resource pool says which resource is short.**  It said
  `Cannot accommodate request requiring 1 node(s) from resource pool with 1 node(s)`, which
  reads as if it should fit.  It now says, for example, `a node needs 4 cpus, and the
  largest in the resource pool has 2`, or that the job needs more nodes than the pool has.
- **The command reference shows each command's examples as code.**  The pages for `fetch`,
  `info`, `install-skills`, `query`, `rm` and `runhook` printed them as `[pad]canary info -s
  LATEST`.  `canary install-skills -h` printed `[pad]` before two of its targets too.
- **`canary.directives` is no longer deprecated**, and has `description`, `setup` and `teardown`.
- **`depends_on(result=...)` and `depends_on(expect=...)`, and the `canary_subcommand` and
  `canary_generator` hooks say they go in January 2028.**  A plugin that implements either
  hook is named in a warning on every command.
- **`canary --cache-dir` is deprecated, and says so.**  It was accepted and ignored: the job
  cache stayed in `.canary/var/cache`.  It now warns, is hidden from help, and goes in
  January 2028.  Set the cache directory with `-c cache:dir:PATH`, the `cache:dir` setting,
  or `CANARY_CACHE_DIR`.
- **The dictionary form of `when` takes the singular names `option`, `platform`,
  `parameter` and `name`, as the string form does.**  `when={"platform": "linux"}` stopped
  collection with `TypeError: When.__init__() got an unexpected keyword argument 'platform'`.
- **The command reference lists the options plugins add.**  The `canary run` page left out
  about 30 of them, among them `--hpc-*`, `--repeat-*`, `--junit` and `--durations`; `config`,
  `find`, `flux` and `hpc` missed theirs too.
- **Deprecated commands, options and settings say they go in January 2028.**  The warnings
  said "will be removed in 2027", and `canary status -r` said "after 2027"; they keep
  working through 2027.
- **`canary status` lists the jobs that passed too, the first 10 of them.**  Like the table
  `canary run` ends with, it limits the passes to 10; when more passed, a row after them says
  how many are left out and to run `canary status --outcome all` (with the session, if
  given).  Every job that did not pass follows, failures last.  `--json` and
  `/canary/status` still answer the jobs that did not pass unless told otherwise.
- **`canary run`'s table names the command that lists the passes it leaves out**,
  `canary status --outcome all`.  It named `canary status`, which did not list them.
- **`canary status --sort-by` sorts.**  It was accepted and ignored.  It sorts within each
  category, by name (the default) or longest first.
- **`canary status --durations` and `--group` print when there is no table**, as when every
  job passed or none has the outcome asked for.  They were skipped.
- **A failure's reason is shown as written.**  Square brackets in it were read as markup:
  `[x]` vanished, and one such as `[/scratch/out.exo]` stopped `canary status`, and the
  table at the end of `canary run`, with `MarkupError`.
- **A job's name comes before an ID prefix, whether or not the job has run.**  A job named
  `c` that had only been added was taken for a job whose ID starts with `c` by `canary log c`
  (`canary info`, `canary annotate`, ...), and `canary run c` could pick such a job even
  after `c` had run.  Only names made of `0`-`9` and `a`-`f` were affected.  `canary run`
  also refuses a name that more than one job has, and an ID prefix that more than one job
  starts with, listing each job, as other commands do; it ran the first it found.  A name shared
  with a job whose file is gone (moved, say) names the job that is not.

Exit codes:

- **An odd exit code below 128 is about canary, an even one about the jobs.**  Changed:

  - a usage or configuration error: 5 (was 2, a diffed job).  `canary` with no command too (was 255)
  - Ctrl-C: 130 (was 2)
  - an operation of canary's own that timed out: 9 (was 4, a job that timed out)
  - a session canary crashed in: always 1 (was the bits of its jobs, if any did not pass)
  - `canary runhook canary_runtest_finish`: 1 if the hook failed (was the number of jobs it failed for)

  The codes for jobs, for nothing to run (7), and for a session that times out are the same.

Workspaces:

- **A newer canary brings an older workspace up to date** when it opens it, for workspaces
  made from the first release of 2027 on.  A database with other tables is rebuilt from the journal; before, any
  change to them meant that the workspace was refused.  Files that move are moved by steps
  run while no other canary uses the workspace.  An older canary still refuses a workspace
  a newer one has changed.
- **Several `canary run` or `canary add` commands can start at once in a directory with no
  workspace.**  One creates it and the others use it.  Before, all but the first could stop with
  `Directory not empty` and leave a `..canary.tmp-*` directory behind (#404).
- **NaN and infinite measurements are `null` in JSON output** and in the database.  They were
  written as `NaN` and `Infinity`, which are not JSON; SQLite before 3.42 refused them, and
  with them `canary status`.  The journal keeps them.
- **Text that is not UTF-8 is recorded**, with U+FFFD for what cannot be encoded.  One such
  measurement lost those recorded with it, and `/canary/query` of a job's `env` never answered.
- **`canary reindex` replaces a corrupt database.**  Before, it failed with SQLite's error, `file is
  not a database` or `database disk image is malformed`.  Other commands that fail with that error
  now say to run `canary reindex` (#403).

Dependencies:

- **A job's `testcase.lock` holds only the jobs it depends on directly**, not those further
  upstream.  For 200 jobs, one that depends on them all, and 200 that depend on that one, the
  workspace takes 60 MB instead of 233 MB.  `upstream` in `canary json` and `canary query JOB` is
  shorter in the same way.  In a job, `dependencies` still works at any depth: an upstream's are
  read from its own lock when asked for (#401).
- **Each dependency says what brought it**: `glob=PATTERN` for a pattern, or `job=NAME`.
  `canary info JOB --json` shows it as `labels`.  A `DependencySelector`'s `label` must be
  written that way.
- **`JobSpec.meta` is `JobSpec.launches`**: a hook tells an HPC batch's job by
  `case.spec.launches`.

Selecting tests:

- **`canary tag TAG` takes the pathspec `canary run` does**: `canary tag mesh ./mesh`,
  `canary tag coarse mesh.pyt::mesh.h=0.1`, `canary tag smoke -f paths.json`, job IDs, or
  tags (`canary tag all nightly or aria`, `canary tag broken FAILED`).  It names tests
  already in the workspace; a path brings those its tests depend on, and one with no tests
  is an error.  It replaces `--from`, and `-r/--from-root`, which dropped a test that
  depended on one outside the root.
- **`canary tag TAG` with no pathspec and no filter is an error.**  It tagged every test in
  the workspace: `canary tag TAG .` tags those under the current directory.
- **`canary tag -m MESSAGE TAG` gives a tag a message**, when it is made or later.
  `canary tag` lists it.  `-m` no longer renames: use
  `canary tag NEW OLD`, then `canary tag -d OLD`.
- **`canary tag --force` has no short form**: `-f` names a file of paths, as elsewhere.
- **`canary add --tag` and `canary run --tag` are removed**: use `canary tag`.  They
  replaced a tag of the same name without asking.
- **Parentheses group in a parameter expression.**  `-p '(n=1 or n=2)'` ran only `n=2`, and
  `(n=1)` matched nothing, as in `when="parameters=..."`: the name after a `(` was taken for
  a string.
- **`n=*` matches a parameter whatever its value**, 0 and the empty string included.
- **A malformed `-k` or `-p` is a usage error** (exit 5) that says what is wrong.  It matched
  nothing, and the run exited 7.  In a file's `when=` it is still false.
- **`CANARY_PLATFORMS` adds platform names, as documented**; only `CANARY_PLATFORM` did.

- **A filter on an `#VVT: include` and one on the same key inside the file both apply.**  With
  `or` in them, the directive never did.

CTest:

- **Projects that use `gtest_discover_tests` load.**  They stopped with `'backtrace'`.
- **Tests that share a name are all run**: those of two directories, and those such as `a/b`
  and `a_b` whose names canary makes the same.  Only the last was.  Of two in one directory,
  the one renamed gets a suffix.
- **`PASS_`, `FAIL_` and `SKIP_REGULAR_EXPRESSION` no longer search the lines canary writes
  before the test starts.**  Those include the test's name, so a failed test could pass (#395).
- **A test that ends in `error` or `broken` keeps that status.**  `WILL_FAIL` made it pass, and so
  could `PASS_REGULAR_EXPRESSION`, which searched canary's own traceback.
- **A test that exits with 80 fails (#399).**  It was `skipped`, as a `.pyt` test is.  CTest gives
  the code no meaning: to skip the test, set `SKIP_RETURN_CODE 80`.  Codes 64 and 68 are `failed`
  too, not `diffed` and `timeout`.
- **A test is `broken` if one of its `REQUIRED_FILES` does not exist (#399).**  The property was
  ignored, without the warning the documentation promised.
- **A test is `broken` if its `WORKING_DIRECTORY` does not exist (#439).**  It failed when the shell
  could not enter the directory, and `WILL_FAIL`, `PASS_REGULAR_EXPRESSION`, `SKIP_REGULAR_EXPRESSION`
  and `SKIP_RETURN_CODE` could turn that into a pass or a skip.
- **A skipped or disabled test no longer stops the tests that depend on it, as in CTest (#444).**
  A test that requires a fixture was blocked if the fixture's setup was skipped, and every test that
  depends on a disabled one was left out.
- **These tests no longer pass, as in CTest (#442)**: one killed by a signal, with `WILL_FAIL` or a
  `PASS_REGULAR_EXPRESSION` that matches; one whose `RESOURCE_GROUPS` ask for a type that the resource
  spec file does not have; one with an unknown operation in `ENVIRONMENT_MODIFICATION`; and one with
  `WILL_FAIL` whose program is not executable.
- **A test that CTest lists as not available is `invalid` (#442)**, as are all those of a
  multi-configuration build run without `--ctest-config`.  It was left out without a word.
- **`PASS_`, `FAIL_` and `SKIP_REGULAR_EXPRESSION` are read as CMake's regular expressions, not
  Python's (#443).**  `^` and `$` match only at the start and end of the whole output, not of each
  line; `.` also matches a newline; `\d` is the letter `d`; and `{3}` is literal text.  Check expressions
  written for Python's rules: their tests can change result.
- **One bad test no longer stops the others from loading (#443)**: an expression that does not compile
  never matches, and a test whose `WORKING_DIRECTORY` is empty is `broken`.
- **The slots that a `RESOURCE_GROUPS` entry asks for come from one resource (#445).**  Canary took them
  one by one, so a test with `gpus:3` could get slots of two GPUs and be `broken`, as when another test
  was using one of them.  A test that asks for more slots than any one GPU has is now
  left out of the run, with a message; it was `broken`.
- **List operations of `ENVIRONMENT_MODIFICATION` (`path_list_append`, ...) no longer add an empty entry
  to an unset or empty variable (#445).**  Appending `/x` to an unset `LD_LIBRARY_PATH` gave `:/x`, which
  also searches the current directory.
- **`SKIP_REGULAR_EXPRESSION` wins over `FAIL_REGULAR_EXPRESSION`**, as in CTest (#442).
- **A relative `WORKING_DIRECTORY` is taken from the top directory of the tests**, as CTest takes it,
  not from the directory canary is run from.
- **`TIMEOUT 0` is a week, not 0 seconds.**  CTest takes it for no limit.
- **A session whose jobs all have a timeout of 0 runs.**  It stopped with a division by zero.

Running jobs:

- **`canary.directives.copy(".")` no longer copies the workspace into itself.**  A directory is
  copied without the canary workspaces and results views in it.  Before, the copy nested until a
  path was too long, and the job was `broken` (#407).
- **A job named by the directory it ran in runs there again.**  Only missing files are added;
  measurements and records are kept.  Before, the view's directory was deleted, and a session's
  started a new session.
- **A job whose directory starts with a letter and a colon, such as `T:300`, can be run by name.**
  It was taken for a Windows drive, and once it had run, `canary run JOB`, `canary tag`, `canary
  junit` and others failed for every job of the workspace (#400).
- **`canary run` in a job stops with an error if it would run that job.**  `canary run .` in
  the job's directory ran the job again, which ran it again, until it timed out (#402).
- **`canary status` marks a job stale if a job it depends on ran again after it.**
- **`canary run FAILED` runs the jobs that failed.**  Every outcome is such a tag, as is
  `STALE`, and they combine with yours: `canary run nightly and STALE`.  `canary run .` says how many
  stale jobs it skips.
- **`canary run TAG` runs only the jobs tagged**, not those outside the tag that depend on
  them, unless `--include-downstream` is given.
- **`canary run JOB` runs only the jobs named**, not those that depend on them, which become
  stale.  `--include-downstream` runs those too; `--only stale` runs every stale job.
- **`canary rebaseline` refuses jobs whose job file differs from its source.**
- **A session whose canary was killed is closed where its first process reaps no orphans**, as
  in a container started without `--init`.  Exited processes left there counted as running.
- **A `%` in a job's environment is kept.**  `date +%s` became `date +{'cpu_ids': ...}`.  Only
  `%(cpu_ids)s` and the like are replaced (and `%%`, in a value that has one).
- **`copy` and `link` put a file at the `dst` given, directories included.**
  `dst="sub/x.txt"` made `./x.txt`.  A `dst` outside the job's directory is an error.
- **A test marked `xfail` that skips itself is `SKIPPED`**, not `XFAIL`.
- **A failed `xfail(code=N)` test's reason gives the code expected and the code returned.**
- **A job that reported its result as its worker was delayed is not marked as having died.**
- **An rc file can unset a variable** of the job's environment.
- **Input files are hashed in blocks**, not read whole into memory.
- **`canary rebaseline` reports a baseline script that fails**, rebaselines the other jobs,
  and exits 1.  It exited 0.  `/canary/rebaseline` answers `500`, naming the jobs.
- **`canary rebaseline` rebaselines nothing when nothing matches.**  With `-k` matching no
  job, or a directory with no tests, it rebaselined every job in the workspace.
- **`canary run TestResults` runs the jobs in the results view**, as `canary run
  TestResults/DIR` does.  It found no jobs to run, nor did `canary runhook HOOK TestResults`.
- **A job's log is scanned for errors in pieces**, not read whole into memory.

Command line and output:

- `canary docs` opens the latest manual.  The page it opened no longer exists.
- **`LATEST` names the latest session**: `canary status LATEST`.
- **`canary -f FILE` with no such file is an error** (exit 5).  It ran with the defaults.
- **`canary config set --global` creates `~/.config`** if need be.
- **`canary tui` shows each job's status, and whether it is stale, before its name.**  A dot
  marks the rows selected.  Passes in the HTML report have a check.
- **`canary json -o` and `canary junit -o` write to the path given**, so a symlink, a FIFO or
  `/dev/stdout` works.  Before, a new file replaced the symlink or FIFO (#405).  If canary is killed
  while it writes, the disk fills, or two canaries write the file at once, it no longer keeps
  the previous report, and may hold part of one.
- **`canary junit` writes UTF-8 in every locale.**
- **A second Ctrl-C no longer cuts short the cleanup of `canary run`.**  After one, tests that
  ignore SIGTERM could be left running, and `canary verify` could report from then on that the
  session's jobs changed (#406).
- **Ctrl-C no longer leaves tests of a `-b scheduler=shell` run behind.**  Those that ignore SIGTERM
  were left running (#421).
- **Names, failure reasons and tracebacks are shown as they are (#409).**  Parts of them were read as
  styles and emoji codes: `x[i]` in a traceback was shown as `x`, and `canary run ./a:b` named
  `./a🅱`.
- **`canary run NAME` says `no such file, job or tag` when it finds none.**  It said `not a valid test
  identifier`, or `Spec IDs require an active workspace` where there is no workspace.
- **`canary run --show-capture` shows logs as written.**  A `[/path]` in one stopped it there.
- **The tables of excluded tests show their reasons styled**, not with `[bold]` in them.
- **`canary run > FILE` from a terminal writes no escape codes to the file**,
  nor with `2>&1`.
- **`get_instance().output()` reads a log that is not UTF-8.**
- **Times in CDash reports name the time zone of their date**: `MDT` was given in winter.
- **`canary cdash make-gitlab-issues` uses its `--gitlab-api-url`**, which it required and
  ignored.
- **`sys.exit()` in a plugin command exits 0, and `sys.exit("message")` prints the message.**

Python:

- **A `Job` or `Executable` compares unequal to an object of another type** rather than raising.
- **`Executable(...)(expected_returncode=-1)` accepts any exit code**, as documented.
- **`Outcome(False)` of the resource pool needs a reason**, where it was true.

Plugins and environment:

- **Hooks called when a phase starts or finishes are all named `canary_PHASE_start` and
  `canary_PHASE_finish`.**  `canary_sessionstart`, `canary_sessionfinish`,
  `canary_collectstart`, `canary_generatestart`, `canary_selectstart`, `canary_rtselectstart`
  and `canary_runteststart` are now `canary_session_start`, `canary_session_finish`, and so
  on.  The former names still work, with no warning: for implementations (their own name, a
  `specname`, in a `canaryconf.py`), for calls through `pluginmanager.hook`, and for
  `canary runhook canary_sessionfinish`.  A plugin that defines both is called once.
- **`sys.exit()` is an error like any other in a `canary_session_start`, `canary_session_finish` or
  `canary_runtest_finish` hook, and while a `canaryconf.py` loads.**  Canary exited with the code
  it gave, so `sys.exit(0)` exited 0 with failed jobs, or before any job ran.  In
  `canary_runtest_finish` it went unreported (#396, #397).
- **The hooks `canary_resource_pool_count`, `canary_resource_pool_count_per_node`,
  `canary_resource_pool_types` and `canary_resource_pool_describe` are removed.**  Canary
  never called them.  A plugin that implements one still loads.
- **`CANARY_SMTP_HOSTS` names the mail servers** that `--mail-to` and `canary cdash summary
  --mailto` use, by default `localhost`.  Sandia's servers were built in, and are no longer
  tried: set the variable to go on using them.  `canary cdash summary` sends as
  `USER@HOST`, not `USER@sandia.gov`.
- **A GitLab merge request's `author_email` is `GITLAB_USER_EMAIL`**, not `USERNAME@sandia.gov`,
  and `None` if someone other than the author started the pipeline.
- **A page of the manual lists every `CANARY_*` variable.**
- **`CANARY_TESTCASE_POLLING_FREQUENCY` is no longer checked.**  Nothing used it.

## 26.12.22: collection and job results on FIPS-enabled Python, CTest suites report to CDash without options

Other changes:

- **`canary cdash create` and `canary cdash post` need no options for a CTest suite.**  They
  read the site, build name, subproject labels, server, and project from the CMake build
  directory's `DartConfiguration.tcl`.  If CTest started a dashboard run there in the 24
  hours before the tests (`Testing/TAG`), the report takes that run's build stamp, site,
  and build name, so Canary's tests join the CDash build with CTest's configure and build
  results.  Options win.  A CTest suite reported without `--site`, `--build`, or `--track`
  can therefore appear under a different site, build, or group than before.
- **`canary cdash post` takes `CDASH_URL` and `CDASH_PROJECT`** when `--url` and `--project`
  are not given.  With no server or project from anywhere it exits 3, not 2.
- **`--build-stamp` accepts a track with a dash in it**, such as `20261222-1830-My-Group`.
- **Spec collection and job journaling work on FIPS-enabled Python builds.**  There, the
  OpenSSL BLAKE2b that Canary used to tell whether a spec or a job's state changed rejects
  `digest_size`, so `canary run` stopped at collection with a `TypeError` and job results
  went unrecorded.  Canary now uses SHA-256 for these checks.  A workspace created by a
  build newer than release 26.12.2 records its unchanged specs once more on the next
  collection.  Thanks to goncharom (#246).

## 26.12.20: one job ID wherever the workspace is mounted, canary reindex --ids, canary rm -s removes a session, -j patterns, status --outcome

Breaking changes:

- **`canary rm` needs the workspace named: `canary rm PATH` (`canary rm .` for the one
  here).**  With neither PATH nor `-s SESSION` it is a usage error (exit 2), so a
  `canary rm` typed for `canary rm -s SESSION` no longer deletes the whole workspace.
- **A job in no checkout has an ID that does not depend on where the workspace is
  mounted.**  Its file's path is hashed from the workspace around it (the directory
  holding `.canary`), not from `/`, so a workspace used from two hosts that mount it at
  different places (`/rnfs01/.../project`, `/projects`) gives each file one ID on both; a run
  on the second host no longer runs again what the first ran.  A moved workspace keeps
  them too, so its next run adds to each job's runs.  Jobs in a checkout keep their IDs.  Every other job gets a new ID: `canary reindex --ids --dry-run` lists them,
  and the jobs that were one file on two hosts, which merge, with each one's runs and the
  run that will be the merged job's latest; `canary rm -s SESSION` sets a run aside first.
  `canary reindex --ids` then rewrites the journal with the new IDs, keeping the old one
  beside it, and the old IDs still name the jobs in `-j`.  Until then `canary run` refuses
  a job file collected before under another ID from another path, naming both IDs and
  files, where it collected it a third time.
- **`-j JOB` names one job, and a pattern names many.**  An ID prefix, a name, or a job
  file that names more than one job is an error that lists them, in every command that
  takes `-j`: `canary status -j slurm` and `canary log -j rod` no longer pick (status: all,
  log: the first).  A glob pattern names every job whose ID, name or full name it matches:
  `canary status -j 'slurm-*'`, `canary log -j 'rod.*' | grep REGEX`.  A pattern that
  matches nothing is an error, and the exit code is 1.  The error lists each job the name
  matches by ID and file, which tell apart two jobs of one name.
- **`canary status --outcome NAME[,NAME...]` chooses the jobs to list, and the size of the
  run no longer does.**  The table lists the jobs that did not pass, in a run of any size,
  and `--json` the same jobs; `--outcome` takes the names the Status column shows: an
  outcome (`SUCCESS`, `FAILED`, `DIFFED`, `TIMEOUT`, ...), a category (`PASS`, `FAIL`,
  `ABORTED`, `NOTRUN`), `RUNNING`, or `all`, in any case.  `-r CHARS`, `--all/-a` and
  `--failed` are gone, with no replacement option: `-rA` and `--all` are `--outcome all`,
  and `--failed` is the default.  With `-j`, every job named is listed.  A run of more than
  20 jobs no longer ends with a failure summary of its own; `--group` prints one.
- **Bare `canary info` adds the workspace's sessions**, those a batch launched under
  their own (`--json`: `sessions`), which is where a list of the sessions comes from.  In
  Python: `_canary.app.info.workspace_sessions`.
- **`canary tree` is removed**, with no replacement: use `tree` or `find`.
- **A job, a plugin or `canary annotate` may not add a record of kind `dependency`.**
  The kind is canary's own: it names the run of each upstream job a job used, and canary
  reads it back.  `add_record("dependency", ...)` now raises `ValueError`; give the record
  another kind, such as `inputs`.  Such records already in a workspace are kept and shown,
  and no longer read as an upstream's run.
- **`canary query -j JOB` no longer takes `--blockers` (with `--recursive` and
  `--signatures`), `--missing-inputs` or `--cache`.**  `canary info -j JOB` lists the
  failures upstream, at any depth, that blocked the job (the grouped signatures are
  `canary status --group`), its dependencies' outcomes, and its staged inputs whose source
  is gone; `canary info -s SESSION` the missing inputs of the session's jobs.  `--cache`,
  the scheduler's timing history of the job, is gone: it failed on every job with more
  than one run.
- **The request server has one route per command, and its body has the command's long
  options.**  `/canary/status`, `/canary/info`, `/canary/log`, `/canary/location`,
  `/canary/query`, `/canary/tag` and `/canary/annotate` take `job` (a list, as `-j`: an ID
  prefix, a name or a glob pattern) and `session` (as `-s`), and answer as the command's
  `--json` does: one job's value, or an object keyed by each job as named when several
  are.  A name or prefix that matches several jobs is a 400.  Removed:
  `/canary/query/job/...`, `/canary/query/session/...`, `/canary/query/sessions`,
  `/canary/query/jobs`, `/canary/query/failures`, the SQL route `/canary/query/db`,
  `/canary/location/{id}` (`/canary/location` with `job`), `/canary/collect`
  (`/canary/add`), `/canary/select` and `/canary/selection/...` (`/canary/tag`).
  `/canary/status` lists 7-character IDs unless `"full_ids": true`, and no longer lists
  jobs that never ran.  A work route's data is an object: the tag list is `{"tags": [...]}`.
- **`canary log -j JOB --json` prints the job's output**: `{"id", "name", "file", "text",
  "omitted"}` (`--tail N`: the last N lines; `omitted`: whether lines were left out), and
  an object keyed by each job as named when several are, as `canary query` does.  It was
  a list of `{"id", "name", "file"}` with the lines under `tail` only with `--tail`.
  `/canary/log` answers the same.

Other changes:

- **A record of kind `dependency` that a job added itself no longer breaks reading the
  job back from the journal.**  `canary reindex --ids` (and anything else rebuilding the
  job) stopped with `KeyError: 'id'`.
- **A `canary reindex --ids` that fails leaves the journal as it was, on NFS too.**  It
  rewrites a copy and swaps it in by renaming, and swaps back the same way, keeping the
  failed journal beside it (`journal.failed-ids-STAMP`).  Before, the rollback deleted the
  live journal while canary still held a file in it open; on NFS that stopped part way,
  leaving a half-deleted journal and only `journal.before-ids-STAMP` to recover from by
  hand.  The error that started the failure is now reported, not only the rollback's.  A
  lock file that cannot be written again is warned of and left: state is read from the
  journal.
- **`canary rm -s SESSION` removes a session from view, and `--hard` deletes it.**  A
  removed session is out of view and out of future use: none of its runs is its job's
  latest result any more, so `canary status`, `canary run --only` and `-s latest` see each
  job's run before it, or none (the job has not run).  It stays recorded, in `canary log`
  and in `canary info` (marked removed, also in its JSON), and on disk, so a later job that
  used its files still finds them.  The removal is a `session.remove` record in the
  journal, so it survives `canary reindex`, and `canary rm -s SESSION --undo` restores the
  session.  `--hard` deletes the session from the journal, the index and the disk, with the
  links later sessions made into it, and cannot be undone; it is refused, listing them,
  while later runs used what the session ran, unless `-f/--force` is given.  Either way the sessions its
  batches launched go with it; a running session is refused.  `canary rm --session` had
  been an error since 26.12.15.

- **`canary info -t TAG` and `canary info` print their values as written.**  Rich
  coloured the numbers and dates in a tag's metadata, and would have read a `[` in a
  value, a path or a tag name as markup; a job name with a `[` in a parameter value or
  its directory lost it in rich output.

- **`canary find -g` no longer draws a `│` under the last entry.**  The dependencies of
  the last job listed were drawn as `│   └── ...`, as if another entry followed; they are
  now indented with spaces.

- **Every deprecated form now warns that it will be removed in 2027, and names what to use
  instead.**  This covers the positional `JOB` of `log`, `location` and `status`,
  `canary collect`, `canary select`, `canary report`, `--snapshot-inputs`,
  the deprecated `canary.yaml` keys, and the `-b timeout` and `-b queue_timeout` options
  of `canary_hpc`.  None of them appears in help.

- **A job's name comes before an ID prefix.**  `-j a` named the job whose ID began with
  `a`, when one did, rather than the job named `a` (one time in sixteen for a one-letter
  name).

- **`canary run --dry-run` shows what a run would run, and runs nothing.**  It collects and
  selects as the run would (pathspec, filters, `--only`, the resource pool) and prints the
  jobs it would run on stdout, one a line (ID, name, latest outcome or `-`), with the
  exclusion table on stderr; nothing is added to the workspace, no session is made, and
  the exit code is 0.  `canary hpc run`, `flux run` and `dist run` take it too (the jobs,
  not their batches).  The request server's `/canary/run` and `/canary/hpc/run` take
  `dry_run` and answer `{"exit_code": 0, "jobs": [...], "excluded": {...}}`; in Python,
  `_canary.app.run.preview(options)`.

- **A job whose upstream a run excludes is listed as excluded**, as `dependency NAME
  excluded: REASON`, NAME being the excluded job its exclusion began from (a job needing
  more nodes than the pool has, say).  Such jobs were left out of both the exclusion table
  and the results, so the counts did not add up.

- **A job's `canaryconf.py` is found on a host other than the one that added it.**  The
  search started from the job's directory as recorded, so `canary runhook` on a host that
  mounts the workspace elsewhere (or after the workspace moved) found no `canaryconf.py`
  and ran no hook, reporting success.  The directory is now looked for where the
  workspace is here, or where `paths:remap` says, and the hooks' scope follows it.
  `canary runhook` warns of a job directory found neither way: its hooks do not run.

- **`canary query -j JOB` notes a job's earlier runs without counting removed ones**, and
  `canary run` names an excluded job's previous result `PASS` rather than
  `<Category.PASS: 'PASS'>`.

## 26.12.19: canary add, -j/--job and -s/--session, canary log for pipes, canary query of one job or session, canary info of a session or a job

Breaking changes:

- **`canary log`, `canary location`, `canary query`, `canary status`, `canary info`,
  `canary annotate` and `canary runhook` name a job with `-j/--job JOB` and a session with
  `-s/--session SESSION`.**  `-j` is repeatable and
  `-j -` reads job IDs from stdin, one per line; `-s` takes a name, a unique prefix, or
  `latest`.  Together, `-j JOB -s SESSION` is the job's run in that session (its output,
  its directory, its record, its result, the run to annotate or replay the hook on); `-s`
  alone is the session.  The bare `canary log
  JOB` (and `location JOB`, `status JOB`) still works, with a warning naming `-j`.
- **`canary log` does one thing per scope.**  With no scope it is the operation history
  (`--tail N`: the last N).  `-j JOB` is the job's output (`-e` its stderr, `--tail N` its
  last N lines); its runs are `canary info -j JOB`.  `-s SESSION` is
  what canary logged for that session: each session now keeps its own log,
  `canary-events.log` in the session's directory, with every record of the run, its job
  processes' too.  For a session an older canary wrote, it is the batch's
  `canary-events.log` if a batch launched it, else the workspace log's records from the
  start of the operation that made the session to its end, with a warning naming any
  operation that ran at the same time.  `-l`, `-f`, `--list`, `--events`, `--raw`, `--grep` and
  `--context` are gone, and so is `--stat`, now `canary info -j JOB`: each fails with a
  message naming its replacement (`canary log -j ID | grep REGEX` for `--grep`,
  `canary log -s SESSION --json` for `--events --raw`, `cat "$(canary location -j ID)/PATH"`
  for `-f PATH`).
- **Piped, `canary log -j` prints the files as they are.**  No `<path>:` header, no pager
  and no markup; the `--tail` note goes to stderr; with more than one job each line starts
  `JOB:`, as grep does for several files.  The file is streamed, `--tail` reads back from
  its end, and a reader that closes the pipe (`| head`) ends it quietly.  A job that does
  not exist is an error on stderr, and the exit code is 1.
- **`canary location` selectors are long options: `--workdir` (the default), `--log`,
  `--input` and `--source`.**  `-i`, `-l` and `-x` fail naming the long form, and `-s` now
  names a session: `canary location -s latest` prints its directory (an `-s` that names a
  job says to use `-j JOB --source`).
- **`canary status` shows the status of jobs, and nothing else.**  `-s SESSION` lists that
  session's results instead of each job's latest.  `-j JOB` is the job's latest result
  (`-j JOB -s SESSION` its result there), in the same table; an ID prefix names every job
  it begins, so `canary status -j slurm` is every Slurm batch's latest run.  `canary
  status JOB` was every run of the job, with a batch's jobs under it: that is now `canary
  info -j JOB`.  `--meta` is gone, with no replacement option: a session's batches, with
  the jobs each ran, are `canary info -s SESSION`.
- **`canary info -s SESSION` and `canary info -j JOB`.**  `-s` shows the session (its
  state, times, command and outcome counts) and the jobs that ran in it, a job that ran
  others in sessions of its own (an HPC batch) with those jobs under it.  `-j` shows the
  job (its file, keywords, parameters, timeout and dependencies) and each of its runs
  (session, the job that launched it, outcome, duration, exit code), a batch's runs with
  its jobs under them; with `-s SESSION`, only its run there.  `--json` prints the same.
  They replace `canary log -j JOB --history`, `canary query -j JOB --history` (one run's
  whole record is `canary query -j JOB -s SESSION`) and `canary describe JOB`:
  `canary describe` takes a job file only.  `canary info` and `canary info -t TAG` are as
  before.  In Python: `_canary.app.job_info` and `_canary.app.session_info`.

- **`canary add` replaces `canary collect`, and the API says add too.**  `canary add`
  takes the same arguments: `canary add -k fast --tag fast tests`, then `canary run
  fast`.  `canary collect` still works, with a warning, and is no longer listed in
  `canary -h`; switch scripts to `canary add`.  The server's `/canary/add` returns
  `{"added": N}`; `/canary/collect` still works and returns `{"collected": N}`.
  `canary log` lists new operations as `add` (older ones stay `collect`).  In Python,
  `_canary.app.collect` and `CollectOptions` are now `_canary.app.add` and `AddOptions`,
  with no alias.  Progress output says `Scanning DIR for generator files`.

- **`canary query` prints the record of one job or one session, and has no subcommands.**
  `canary query -j JOB [PATH]` is what `canary query job JOB [PATH]` was (`-s SESSION` for
  the job's run there, as `--session` was; `--blockers`,
  `--cache`, `--missing-inputs`, `--list` as before), and `canary query -s SESSION [PATH]`
  what `canary query session SESSION [PATH]` was.  With several `-j` the output is an
  object keyed by job.  The rest is gone, with no replacement option:
  - `jobs` and `sessions`: use `canary status --json -rA` (`-s SESSION` for one session's)
    and `canary log --json`, and filter with jq or a script; `--where`, `--digest`,
    `--with` and `session --expand-jobs` went with them.
  - `failures`: `canary status --group` now groups by the failure in the jobs' logs, as
    `failures` did, and `--json` prints the groups.  `--group-by`, `--frame-filter`,
    `--log` and `--include-pass-with-errors` are gone.
  - `compare` and `db`: a comparison is a short script over `canary status --json`, or
    `_canary.app.queries`.  SQL over the index is no longer offered.
  - `--watch`: the poll loop predates the workspace's request server, whose
    `/canary/run` request returns when the run ends.
  - `--all-runs`: a job's runs are `canary info -j JOB --json`.
  - `-c` and `-k/--skills`: use `canary learn capabilities` and `canary learn skills`.
  - The `canary_query_subcommand` and `canary_query_execute` plugin hooks.

  The request server's `/canary/query/...` routes are unchanged.

Other changes:

- **Loading a spec the index does not hold no longer fails.**  Loading a meta job's spec
  (an HPC batch's: it is in its lock only) asked for the dependency edges of no specs and
  got every edge in the workspace, and failed on the first.

- **`canary log -s SESSION --tail N` reads the session's log back from its end**, as
  `canary log -j JOB --tail N` does, rather than reading the whole file.  A session an
  older canary wrote, whose records are picked out of the workspace log, is still read
  whole.

- **`canary annotate` of a run whose lock file is gone keeps the annotation.**  It
  journaled the annotation under an attempt recomputed from the run's submission time as
  the index prints it, to the microsecond; a time on a half microsecond rounded the other
  way, the annotation matched no run, and it was dropped from every result, even after
  `canary reindex`.  The run's recorded attempt is used now.  An annotation already lost
  this way is still in the journal, under the wrong attempt, and is not shown.

- **A job read back from the index names its own run.**  Its submission time was printed
  from the stored REAL, and a time on a half microsecond rounded to a different attempt,
  so a status or result written through the loaded job went to an older run and lost to
  the one it should have replaced.  The time is now printed from the run's attempt.  Each
  workspace's index is rebuilt from the journal the first time this version opens it.

- **`canary runhook canary_runtest_finish` keeps the records the run made.**  Readying
  the jobs for the replay reset them, and each job's lock was saved with the hook's new
  records alone; the journal kept them all, so the index still had them.  A lock rewritten this way is put right by the next replay.

## 26.12.17: canary install-skills, multi-node resource IDs, examples grouped by topic, analysis with hooks in the tutorial, the database rebuilt from the journal

Breaking changes:

- **The whole workspace database is rebuilt from the journal.**  Collected specs and
  tags were written only to `workspace.sqlite3`, so `canary reindex` after the file was
  lost or damaged brought back results, sessions and operations but no tests and no
  tags.  `canary collect`, `canary run PATH` and `canary tag` now journal what they store
  (a `spec` record per changed spec, a `tag` record per tag created, replaced, renamed or
  deleted), and `canary reindex` rebuilds every table, even after the file is deleted.
  The workspace layout is 5.0.0: a workspace made by an earlier canary is refused; start
  a new one with `canary run -w`.
  `selection_meta` is gone from `canary query db`: the new `tags`
  table holds each tag's members and how it was made.
- **`canary install-skills` replaces `canary agent bootstrap`, and the guidance for
  agents other than Claude goes in `AGENTS.md`.**  `--claude`, `--opencode` and
  `--generic` (the default) choose the layouts, and `--all` writes all three.  Each
  writes one `SKILL.md` per skill (`.claude/skills/`, `.opencode/skills/`,
  `.agents/skills/`) and refreshes the Canary section of `CLAUDE.md` or `AGENTS.md`,
  between `<!-- BEGIN CANARY GUIDANCE -->` and `<!-- END CANARY GUIDANCE -->`, leaving
  the rest of the file alone.  `.agent/canary/` (`BOOTSTRAP.md`, `INDEX.md`, `skills/`)
  is no longer written; delete it.  `--brief`, `--force` and `--append` are gone: the
  section is always refreshed in place and the skill files always rewritten.
- **A multi-node job's `CANARY_<TYPE>_IDS` are grouped by node, and `CANARY_NODE_IDS`
  names its nodes.**  A job on two nodes with two CPUs each saw `CANARY_CPU_IDS=0,1,0,1`
  and could not tell its nodes apart; it now sees `CANARY_CPU_IDS=0,1:0,1` and
  `CANARY_NODE_IDS` with the two node IDs, and `%(cpu_ids)s`-style placeholders expand
  the same way.  `instance.node_ids` and `instance.resources_by_node` give the grouping
  in Python.  Single-node jobs see the same values as before.  IDs a pool recorded
  without a node come in one segment after the nodes'.  The IDs are the pool's
  labels: under a scheduler they do not name the hosts it chose.
- **`canary server start` no longer installs skills**: `--skills`, `--claude`,
  `--opencode` and `--generic` are gone.  Run `canary install-skills` beside the
  workspace instead.

Other changes:

- **An HPC batch that spans several nodes asks for enough time.**  The wall limit
  counted a batch's CPUs and GPUs as one pool, but a job runs on its own nodes and
  cannot use CPUs left free on others, so jobs that do not divide a node evenly could
  need more time than requested: forty 10 s, 9-CPU jobs on 4 nodes of 16 CPUs need
  100 s, one per node, and the batch asked for 93 s.  The batch is now simulated node
  by node, placing jobs as the resource pool inside the batch does.  Batches on one
  node, including all `nodes=same` batches of single-node jobs, ask for the same time
  as before.  The unused `canary_hpc.binpack` module is gone.
- **`parameterize(type=...)` takes a string: `"list"` (the default), `"centered"` or
  `"random"`.**  The `canary_pyt.enums` module is gone.  `canary.list_parameter_space`,
  `canary.centered_parameter_space`, `canary.random_parameter_space`, `canary.enums`
  and `canary_pyt.enums` still work and are now those strings, but
  `from canary_pyt.enums import ...` must become `from canary_pyt import enums`.  An
  unknown `type` is an error instead of silently meaning `"list"`.
- **Resolving dependency globs is hundreds of times faster.**  Each glob was tried on
  every spec, rebuilding the spec's names and splitting the pattern each time: a suite of
  5,000 specs, a fifth with glob dependencies, spent 231 s resolving and spends 0.15 s.
  The names are indexed once, and a glob is tried only on the names that start with its
  literal prefix or end with its literal suffix.  Resolution no longer runs in a thread
  pool, so the specs come out in the same order every time.
- **Collecting test files is faster on network filesystems.**  Each file resolved the
  symlinks of its test root twice and checked that it existed twice before opening it;
  the root is now resolved once.  A first `canary find` of 9,000 `.pyt` files on a
  FUSE mount takes 9.2 s instead of 13.5 s.
- **`--sorted-profile` sorts with cProfile even when pyinstrument is installed.**  It used
  pyinstrument, which ignored the sort keys and printed to stdout.
- **A job changed after its run keeps the change on macOS.**  Its submission time lost
  microseconds when read back, so the change could be filed under an older run and lost.
- **`canary tag -f NAME` that matches no tests leaves the tag `NAME` as it was.**  It
  deleted the tag and then said it was not created; it now warns that the tag was left
  unchanged and that `canary tag -d NAME` removes it.
- **Storing specs and tags is faster.**  A first `canary collect` of 27k specs on a slow
  filesystem spent 13 s writing the database and spends about 1 s; tagging is up to
  twice as fast, and `canary status` reads faster.  A write transaction no longer spills
  SQLite's 2 MiB page cache to the file before it commits, a new database has 16 KiB
  pages, and records written together go to the journal in one write.
- **New examples for documented features**, each run by the page that describes it:
  - `resources/gpus.pyt`, in "Running jobs on GPUs", runs against a declared pool
    (`canary -r gpus=4 run -o gpus`) and records the GPUs it was given.
  - `resources/nodes.pyt` (`-r nodes=2 run -o nodes`) records the CPUs a two-node job
    gets.
  - `resources/mpi.pyt` (`run -o mpi`) starts one MPI rank per CPU, and is skipped where
    neither `mpiexec` nor `mpirun` is on `PATH`.
  - `environment/source.pyt` sources a setup script with the `source` directive and
    with `canary.shell.source`.
  - `measurements/annotate.pyt` runs a shell wrapper that records a measurement, a
    `software` record and a note with `canary annotate`.
  - The GPU, node and MPI tests are off unless their `-o` option is given, so a plain
    `canary run ./examples` skips them.
- **The tutorial teaches analysis with hooks instead of writing a generator.**  Its
  last chapter, "Analyzing results with hooks", runs `examples/analysis`.  Its
  `canaryconf.py` records the problem and its provenance in `canary_runteststart`,
  measures and judges each job in `canary_runtest_finish`, computes a convergence order
  in `canary_sessionfinish`, and replays a changed tolerance with
  `canary runhook canary_runtest_finish`.  The generator chapter is gone; the
  "Adding a test-file format" page still shows one.
- **The CDash hooks are documented in the CDash user pages**, with
  `examples/plugins/cdash_report.py`, which sets labels, a subproject, and a verdict
  measurement.  The `canary-cdash-reporting` skill lists them.
- **The skills send scientific and exploratory analysis, one-off or not, to a Canary
  job.**  `canary-workflows-results` has a checklist (job, problem records, provenance,
  analysis in a hook tried with `canary runhook`) and a provenance section: code
  versions, loaded modules, compiler, MPI, machine, `-p canary_git`, and the saved
  environment.  `canary install-skills` writes the same advice into `CLAUDE.md`
  and `AGENTS.md`.
- **The packaged examples are grouped by topic, and each topic's tests carry its
  keyword**, so `canary run -k dependencies ./examples` runs one topic.  The examples
  page of the manual lists the directories and keywords.  Directories that
  `canary fetch examples` writes were renamed: `depends_on/` is `dependencies/`,
  `xstatus/` is `expected_status/`, `vvt/` is `vvtest/`, and `execute_and_analyze/` and
  `analyze_only/` are `aggregate/parameter_study.pyt` and
  `aggregate/multi_parameter.pyt`.  `random_space/` and `centered_space/` moved into
  `parameterize/`, the single-directive files at the top level into `pyt_file/`,
  `artifact.pyt` into `copy_and_link/`, `exclusive.pyt` into `resources/`, and
  `plugin/` is `plugins/`.  The plugin and `canaryconf.py` examples that only the manual
  had are now in `plugins/` and `canaryconf/study/`.  `timeoutx/` is gone;
  `status/timeout.pyt` shows the same timeout.

## 26.12.16: collect then run, canary tag, tag expressions, canary_resolve_pathspec, find --testpaths, faster pathspecs

Breaking changes:

- **The workspace holds the tests you asked for, and a bare `canary run` runs them.**
  `canary collect` and `canary run PATH` store only the tests their filters (`-k`, `-p`,
  `--owner`, `--regex`) and `file::case` selectors keep, with the tests those depend on;
  they used to store every test the files generate.  A bare `canary run` runs the
  workspace's tests whose latest result is not a pass, as before, so `canary collect -k
  fast tests; canary run` runs the fast tests under `tests` and a second bare `canary run`
  reruns only the ones that did not pass.  Each `collect` adds to the workspace.  The
  internal `:all:` tag a bare run used is gone, and `canary runhook` with no tests named
  still replays the latest session.
- **`canary run PATH` makes no tag unless you name one with `--tag`.**  It used to save
  every run's tests under a random tag, which piled up in `canary info`.
- **`canary collect` creates the workspace in the current directory when there is none**,
  as `canary run` does.  It used to fail.

- **Tags combine as `-k` keywords do: `canary run nightly or aria` runs the tests tagged
  either, `canary run nightly and not long` those tagged nightly but not long**, and
  parentheses group (`canary run '(nightly or aria) and not long'`).  `not long` is every
  test in the workspace not tagged long.  The words need no quotes.  Naming two tags
  without an operator is an error that shows the combinations; it used to run only the
  last.  A tag wins over a path of the same name:
  `canary run ./smoke` scans the directory `smoke`.
- **A new tag's name has letters, digits, `_` and `.`**, starting with a letter, digit
  or `_`, and is not `and`, `or` or `not`.  Existing tags of other names can still be run,
  renamed and deleted.
- **`repo@ROOT` is no longer a pathspec item.**  `git@ROOT` is unchanged.

Other changes:

- **`canary tag` lists how each tag was made**: its test count, when it was made, and
  the command that made it (plugin filters such as `--product` included), or the filters
  it recorded if it was made without one.  A tag also records `--from` and `--from-root`
  now, and `canary tag -m` keeps a tag's record (it was lost).
- **`canary log` names `canary tag` operations `tag`**; the deprecated `canary select`
  is still `select`.  (Both were `select`.)  The COMMAND column quotes the command line
  the way a shell would, so you can paste it back: `canary tag -k 'fast or slow' both`.
- **A tree named through a link is one test root.**  Every generator now records its
  root with links resolved, as `.pyt` files already did: `canary run ./examples`, where
  `examples` links to `src/canary/examples`, listed both in `canary info` (the CTest
  tests kept the link).
- **`canary status`'s failure summary shows names and reasons as text**, not colored as
  if they were Python values or read as markup, and its hints line up.
- **A test whose file is gone is masked as stale** (`stale: a.pyt no longer exists`)
  when a `collect` scans its directory or a `run` would run it, instead of erroring when
  its job starts.  It keeps its results and is shown, but never runs; collecting its
  file again unmasks it.  A test whose file exists is never stale.
- **`canary tag -f/--force TAG` re-tags an existing tag.**  A tag is otherwise fixed: a
  second `canary tag ... TAG` is an error, and collecting again does not change it.
- **`canary collect --tag TAG` also saves the tests it keeps as the selection `TAG`**,
  replacing a tag of that name: `canary collect -k fast --tag fast tests`, then `canary
  run fast` runs just those, whatever else the workspace has collected.
- **`canary tag` names the workspace's tests that match its filters**: `canary tag -k fast
  -k nightly fast_nightly`, then `canary run fast_nightly`.  A bare `canary tag` lists
  the tags and how many tests each has; `-m OLD NEW` renames a tag and `-d TAG` deletes
  it (its tests stay).  `--from TAG` and `--from-root ROOT` narrow the choice.  It never
  searches the file system: collect the tests first.
- **`canary select` is deprecated**, with a warning, and no longer listed in `canary -h`: `canary select TAG PATH ...` is
  `canary collect PATH ...` then `canary tag TAG`.  `/canary/collect` takes the filters
  too.
- **A missing tag's error names it once**: `No selection for tag 'x' found`, not
  `No selection for tag "no selection 'x'" found`.
- **A plugin can say what a pathspec item names: `canary_resolve_pathspec(item,
  workspace)`.**  `canary run`, `find` and every command taking a pathspec ask this
  first-result hook about each positional item.  Each kind of item canary knows is an
  implementation of it: view paths and session directories first, then `git@` paths,
  and filesystem paths last, so a plugin is asked before canary scans the item.  The
  items nothing recognizes are looked up as spec IDs in one go; tags and tag
  expressions are claimed before the hook is asked.
  A plugin reading a list of tests in a format of its own returns a
  `canary.ScanPathsRequest` of `file::case` selectors and gets selection's exact
  matching, the upstream dependencies, and an error for a case that matches nothing.
- **`canary find --testpaths [FILE]` writes the jobs it finds as a testpaths file.**  Each
  job is named by a `path::name` test case selector under its root, so `canary run -f
  FILE` runs exactly the jobs the filters found, and their dependencies.  The file is
  `testpaths.json` by default, and its `description` records the `find` command line
  (with any `-o` options the jobs were generated with).  `-l/--lock` is unchanged.
- **A long pathspec, or testpaths file, is resolved faster.**  The workspace's tags are
  read once, not once for each item, and a path is inserted into its root's sorted list
  instead of the list being sorted again for each item.  1,000 file items took 12 to 17
  s with the workspace on a network filesystem and now take under 1 s; 5,000 items on a
  local disk take 0.1 s.

## 26.12.15: run names the workspace it reuses, canaryconf.py imports stay in their directory, faster runs of many small jobs, view when=auto, collect journaled, nested checkouts get distinct IDs, faster collection

Breaking changes:

- **What a `canaryconf.py` changes in the environment, the working directory or `sys.path`
  when it is imported is undone, with a warning.**  The session's canary imports the
  `canaryconf.py` of every job it runs, and every job's process inherits those from it, so
  `os.environ["FOO"] = "BAR"` at the top of `A/B/canaryconf.py` reached `A/C/test.pyt`.
  It no longer reaches any job, including those in `A/B`.  Make such changes in a hook
  that takes the job, such as `canary_runteststart`.
- **The results view is updated a few seconds at a time by default (`workspace:view:when:
  auto`).**  A job appears in `TestResults/` within 5 s of starting and its result within
  5 s of finishing; before, the view was updated at every change of every job, which cost
  a few locks on the view per job and slowed runs of many short jobs.  `when: live` keeps
  the old behavior, and `when: always`, the old default, now means `live`.
- **Job IDs anchor at the outermost enclosing checkout.**  A test in a checkout nested in
  another (a `repo` workspace's project, a submodule) used to be anchored at the inner
  checkout, so two files at the same checkout-relative path, such as
  `eagle_rtest/eagle/x.test` and `goodyear_rtest/eagle_rtest/eagle/x.test`, got the same
  ID and collection failed with `Duplicate test IDs`.  Such tests now get new IDs, and
  their earlier history no longer matches.  The search for an enclosing checkout stops
  below `$HOME` and at mount points, so a dotfiles checkout of `$HOME` does not change
  the IDs of checkouts inside it.
- **The workspace layout is `4.0.0`.**  A workspace made by an earlier canary is refused
  with a message saying so; start a new one (`canary run -w`).  The database keeps what
  is read of a stored spec (its file, directory, options, output file and assets) in
  `specs_meta`, so `canary run` no longer parses every stored spec to find them.

Other changes:

- **The parsing policy is also a configuration setting, `parsing_policy`.**  `pedantic`
  (the behavior when it is unset) stops collection at a file that fails to parse;
  `permissive` keeps the file as a masked job whose reason names the file and the error.
  A plugin can supply it from `canary_configure` when it is unset, a configuration file
  can set it, and `-P/--parsing-policy` still decides for one command.  Under `permissive`
  a parse failure's traceback is logged at debug level only; the collection report shows
  the reason.
- **Collection names its slow files.**  With `-v`, a file that takes longer than 0.5 s
  (`$CANARY_SLOW_FILE_SECONDS`) to parse and lock is logged with its generator type and
  both times.  A dangling symbolic link in a scanned tree is skipped (logged at debug
  level) instead of warned about.
- **A `.pyt` file is scanned without importing the installed packages it imports.**  A
  test file is executed to record its directives, so its top-level imports ran when it was
  collected: on a network filesystem one cold `import scipy.interpolate` took 6.5 s, paid
  again by each collection worker.  While a `.pyt` file is scanned, a package from
  `site-packages` (or `dist-packages`) is an inert stand-in; stdlib, canary, and local
  modules import for real.  A file that uses a stand-in's value (its truth, length,
  items, text, or a comparison), or passes one to a directive, is scanned again with
  real imports, as is a file that imports inside a `try` or `with` at module level.  A
  suite of 1,763 files went from 5.9 s to 0.8 s cold.  `CANARY_PYT_STUB_IMPORTS=0` turns
  this off.  `importable("pkg.sub")` in a `.vvt` `skipif` no longer imports `pkg`.
- **`--sorted-profile` profiles.**  It printed nothing; `--profile` printed unsorted.
  Both now sort (by cumulative time unless `--sorted-profile` names keys) and print to
  stderr.  When the console is not a terminal, how long each collection step took is
  logged at debug level.
- **Blocking a plugin no longer stops canary when another plugin adds options to its
  commands.**  With canary-sierra installed, `canary -p no:canary_hpc ...` (or
  `CANARY_PLUGINS=no:canary_hpc`) failed on every command with `Unknown subcommand hpc`,
  because canary-sierra adds options to `hpc::run`.  Such an option is now left out of the
  commands that are not loaded.
- **Collecting a large suite is about three times faster.**  `canary find` on a tree of
  10,886 Sierra `.test` files (25,914 specs) on NFS took about 18.5 s and takes about 5.5 s;
  the start of `canary run` there, with its workspace on NFS, took 18–27 s, more with
  each run, and takes about 11 s.  Directories are listed by several threads, each file is
  read once instead of up to three times, files are parsed and locked in parallel by one
  pool of workers (a generator is locked where it was parsed, so it is not sent back and
  forth between pools; not when a plugin implements `canary_generatestart`), the workers
  are forked from canary's process where that is safe (Linux, no other threads) instead
  of each loading canary and its plugins again, a job ID's checkout anchor is found from
  one listing per directory, walked files are not looked up a second time, the cyclic
  garbage collector is paused while specs are built, and a `-k` expression is compiled
  once instead of once per spec.  `canary run` stores only the specs that changed since
  the last collection, and looks up stored specs without one read of the database per
  spec.
- **`canary run` and `canary server start` say which workspace they use when it is
  above the current directory.**  `Using canary workspace at /path (run 'canary init .'
  to start a separate one here)` is printed when the nearest workspace is in a parent
  directory; before, reusing it looked the same as creating one.  Nothing is printed when
  the workspace is in the current directory or named with `--canary-dir` or `CANARY_DIR`.
- **Many small jobs run about twice as fast.**  480 trivial jobs with 48 workers on NFS took
  27–29 s and take 14–19 s.  The session's canary no longer remakes a job's symlink in the
  results view each time its outcome changes, keeps the view's lock file open for the
  session, and writes log lines that have no markup without rendering them through Rich.
  A job's process no longer reloads the configuration its worker loaded, configuration
  schemas are checked once per process, and a job ends as soon as its test exits rather
  than up to 0.1 s later.
- **Experimental: `CANARY_EXECUTOR=forkserver` runs each job in one process forked from a
  fork server** (Linux and macOS), with no long-lived workers: about 58% less memory with
  many concurrent jobs.  It is not the default; see the executor's developer page.
- **`canary collect` is journaled, and `run`, `collect` and `select` journal what they were
  asked to do.**  `collect` was the one command that changed the workspace without an
  operation in the journal.  The `op.begin` of a `run`, `collect` or `select` now holds a
  `request`: its options, the paths it scans resolved, and for `select` whether it created,
  renamed or deleted a selection, so an operation can later be done again from the journal.
  `canary run PATH` now collects inside its operation, so a run whose collection fails is
  recorded as a failed run.

## 26.12.12: rerunning a job from its directory

Breaking changes:

- **`canary rm --session` is removed.**  A session stays in the workspace's history: a later
  job may depend on what it ran, by result and by the files in its directory, and removing
  it left that job's rerun without its upstream.  The option now exits 1 saying so.  Rerun a
  job to supersede its run; `canary rm` still removes the whole workspace.
- **The workspace follows the Linux filesystem hierarchy, and a canary reads only a
  workspace of its own layout.**  `config.json` is `etc/config.json`; the journal,
  `workspace.sqlite3` and the registered view are in `var/lib/`; the timing history
  (`cache/jobs`) is in `var/cache/`; the logs are in `var/log/`; the in-use and view
  locks are in `run/`; `sessions/` and `tmp/` are where they were.  `VERSION` is `3.0.0`.
  A workspace of another major version is refused with a message: keep using it with the
  earlier (or later) canary that made it, or start a new one with `canary run -w`.  `canary rm` removes either.  An
  archive (`canary archive`) now holds the journal.

- **`testcase.lock` is written when a job is set up and when it ends, and nothing else.**
  It no longer follows a running job (use `canary query job`), and writing to it changes
  nothing canary keeps.  `canary.get_instance().open()` and `canary annotate` inside a job
  record into the job's journal; the lock shows what they added once the run ends.  A done
  job's lock shows its allocation freed.  An asset copied or linked to `testcase.lock` or
  `.canary` in the job's directory breaks the job.
- **`canary log` without a job lists what changed the workspace** in the order it started:
  each `run`, `rebaseline`, `annotate`, `select`, `reindex` and `runhook`, with when it
  started, how long it took, its state (`running`, `finished`, or `interrupted` when its
  canary exited before it ended), return code, user and command, and for a run its session
  and the outcomes of its jobs.  `--tail N` shows the last `N` and `--json` prints
  them as JSON.  It printed the events canary logged (its JSONL event log), which
  `canary log --events` prints now (`--raw` and `--tail` apply to it as before).
- **`results` and `records` in `workspace.sqlite3` are read-only views of the journal's
  index.**  `canary query db` and scripts that read them see the same columns, without
  `rowid`.  The first command run in an existing workspace journals the results of its
  earlier sessions and replaces the table by the view; an older canary then refuses the
  workspace as written by a newer version.
- **Recording a measurement name a second time warns instead of raising
  `MeasurementExists`.**  The first value of a run is kept, as before; the second is kept
  only in the journal.  `canary annotate -m NAME=VALUE` on a name already recorded keeps the
  recorded value, warns and exits 0, and the API's `/canary/annotate` accepts it rather than
  answering `409`.  Pass `replace` to change a value, as before.
- **An HPC or distributed batch runs its jobs in a session of its own.**  The jobs'
  directories and results are in that session, whose `session.lock` names the batch as its
  `parent`; the batch's directory is in the session that submitted it,
  `sessions/<session>/<batch-short-id>/` (it was under `hpc.batches/` or `dist.batches/`),
  and `batch.lock` names the batch's session as `child_session`.  `meta.json` is
  `batches.json`.  Running `submit.sh` or `python3 -m canary_hpc.exec BATCH_DIR` again makes
  another session.  A session a batch launched runs no `canary_sessionstart` or
  `canary_sessionfinish`, as before.
- **An HPC batch is a job of the session that submits it.**  Its id is the backend's name
  and the sha256 of its jobs' sorted ids (`slurm-3f2a91c...`; it was a random UUID), so the
  same jobs batched again are another run of the same batch.  Its directory,
  `sessions/<session>/slurm-3f2a91c/`, holds the batch's `testcase.lock`, a meta job's
  (`spec.meta`) whose `hpc` attributes name its jobs, in place of `batch.lock`; the batch's
  record is that job's `batch` measurement and its last output time its `last_activity`
  measurement.  The session lists its batches as its jobs while they
  run, and the jobs they ran once it ends; `canary status`, the summary, reporters, the
  exit code and `canary query jobs --session` show the jobs the batches ran, and the jobs of
  a batch `--fail-fast` stopped before it started as `INTERRUPTED`.  Per-job hooks
  (`canary_runteststart`, `canary_runtest_finish`, ...) run for a batch's job too, in the
  submitting canary; a hook can tell it by `case.spec.meta`.  Batches are submitted by
  canary's own executor, at most `--workers` at a time (10 by default, as before).  A plugin
  that batches implements the new `canary_session_jobs` hook rather than `canary_runtests`.  `TestBatch` is
  `BatchJob`, and the old name still imports.
- **`canary hpc log`, `canary query batch` and `canary query batches` are removed.**  A
  batch is found like any job: `canary status slurm` lists every Slurm batch, each run with
  its jobs beneath it, and `canary status --meta` every batch's latest run in place of the
  jobs; `canary log BATCH_ID` prints its output and `--stat` its runs; and
  `canary query job BATCH_ID measurements.batch` prints its record.  A batch is named by its
  backend and the sha256 of its sorted job ids (`slurm-1f3a9c2…`), so the same jobs give the
  same id; its directory is `sessions/<session>/<backend>-<7 hex>/`.  The event log of the
  canary a batch ran is its directory's `canary-events.log` (it was
  `.canary/logs/canary.<batch>.log`), and `canary log --events BATCH_ID` prints it.
- **A distributed batch is a job of the session too, and `canary dist exec` is removed.**
  `canary dist run` batches as HPC does: a batch's id is `dist-` and the sha256 of its jobs'
  sorted ids, its directory `sessions/<session>/dist-<7 hex>/` holds its `testcase.lock` in
  place of `batch.lock`, and `canary status --meta`, `canary log` and `canary query job`
  find it.  On the host the server checked out, the batch runs
  `python3 -m canary_dist.exec BATCH_DIR`, which takes everything from the directory: run it
  again to rerun the batch by hand.  A batch checks out `--batch-width` CPUs and as many of
  each other resource as its largest job needs (it was CPUs and GPUs only).  Variables
  given with `--export` are written to the batch's `environment.json`, not its
  `submit.sh`.
- **`canary flux run` runs each job as `canary run` does, its command in the allocation.**
  A job is set up, journaled and finished by canary; its command runs as
  `flux run --nodes=1 --ntasks=1 --cores-per-task=C [--gpus-per-task=G] -- COMMAND`, or
  under `flux alloc --nodes=N` for a job of several nodes, and the job's `command_line`
  measurement shows it.  The job's memory and CPU measurements are those of the
  `flux run` client, which is all canary can see.  A job not started before the
  allocation ends is `SKIPPED` ("Flux allocation expired").  `python3 -m canary_flux.exec`, the jobs' submit directories
  (`<cache>/canary-flux/`), the `flux` timing measurement, the `flux:exec_prefix` setting
  and `canary.app.exec_job` are gone.  `--workers` bounds the jobs running at once, as
  under `canary run`, and canary runs no more than its pool of the allocation holds.
  `CANARY_GPU_IDS` and the other ids are canary's: they no longer copy
  `CUDA_VISIBLE_DEVICES` and say nothing of the devices Flux chose.  `--exec-prefix` must
  be visible on the allocation's nodes, since the job is set up where canary runs.
  `canary flux run` no longer needs Flux's Python bindings.
  A job that times out or is interrupted is cancelled in Flux: SIGTERM goes to the
  `flux run` client alone, since signalling its process group also killed its connection to
  the allocation and left the job running.  Canary's timeout decides `TIMEOUT`; the job's
  Flux limit is 60 seconds longer.
- **`canary exec` is removed.**  To see what a hook logs while jobs run, use
  `canary log --events`.
- **`CANARY_LEVEL` and `CANARY_LEVEL_OVERRIDE` are no longer read or set.**
  `canary_finish` runs in every canary but a batch and a canary a job runs that runs no
  session of its own (`canary annotate` in a test).

Other changes:

- **`canary reindex --close SESSION` ends a session a canary on another host left
  running when it died.**  Only the host that ran a canary can see it exit, so `canary run`
  and `canary reindex` close only their own host's; this one is on your word.  The
  session's unfinished jobs, and those of the sessions its batches launched, become
  `INTERRUPTED`.  `canary log` shows such a run as `running on HOST`, and `canary status`
  its running jobs as `RUNNING on HOST`.
- **`canary log` lists the sessions a run's batches launched,** indented under the run
  with the batch's id, and on a narrow terminal cuts the command, outcomes, user and
  session to fit.  `canary runhook` is listed with the operations, and `rebaseline`,
  `annotate` and `runhook` give the number of jobs they acted on.  `--json` gives each
  session its `children`, `environment` and `duration`.
- **canary reads sessions from the index, not `session.lock`.**  `latest` no longer reads
  every session's lock, nor `status --json` a lock per job.  `canary runhook
  canary_sessionfinish` replays the session's own jobs, command and environment, which it
  replaced with every job of the workspace and its own command.
- **Sessions are journaled like jobs, and `session.lock` is rendered from their records**
  (same name and format).  A session closed as crashed, by the next `canary run` or by its
  batch, now shows the summary of its jobs.  A session that ran nothing leaves no journal.
  The workspace layout is `3.0.0`: a workspace made before is refused, as above.
- **A session whose canary was killed no longer shows as running for ever.**  The next
  `canary run` or `canary reindex` on the same host marks it `crashed` and its unfinished
  jobs `INTERRUPTED`.
- **A job whose batch's node died before its `testcase.lock` reached the shared
  filesystem gets the batch's reason** (such as its time limit), not "Job did not finish
  before the session ended": the batch reads what the node journaled.
- **`canary status --meta` reads the batches without scanning every run:** 0.6–1.0 s →
  0.02 s at 100,000 jobs × 4 sessions on NFS.  An existing workspace gets the new index
  the next time canary writes to it.
- **A batch ends sooner:** its jobs are no longer journaled and rendered again by the batch
  once its session has done so, and packing a session whose records are already indexed
  does not read them again.  `-b backend=local` on the examples: 23.6 s → 20.2 s.
- **A workspace canary cannot write shows its current results.**  `status`, `log` and the
  other reports fold what the journal holds beyond the index into a copy in memory; they
  showed the index as it was last written.
- **`canary reindex` rebuilds the workspace's index of job state from its journal,** the
  record of every job's state that canary keeps in `var/lib/journal/`.  Use it if the
  index is damaged or a warning asks for it; what `status`, `log` and `query` show comes
  back unchanged.  It refuses while a canary command uses the workspace.  Deleting
  `var/lib/workspace.sqlite3` has the next command rebuild it, but loses selections.
- **`canary verify` checks the workspace's journal and index,** and exits 1 on a problem:
  a damaged journal file, an index that differs from the journal (`canary reindex` mends
  it), or a session whose jobs changed after it ended.  Each session is sealed when it
  ends, with a hash of its jobs' definitions, final states and record counts; annotations
  made later leave the seal as it was, and `verify` lists them.  `--json` prints the
  report.  It refuses while a canary command uses the workspace.
- **`canary log JOB --stat` lists each run of a job:** its session, the batch (the job that
  launched the session) that ran it, outcome, duration and exit code; `--json` prints them.
- **A session stopped by `--fail-fast` is `finished`,** with the jobs it stopped
  `INTERRUPTED`; it was `crashed`, with the error `StopExecution`.
- **`--fail-fast` with an HPC or distributed backend no longer crashes** with
  `'BatchStatus' object has no attribute 'is_diffed'`.
- **Runs also record each job's state, measurements and records in `.canary/var/lib/journal`,**
  one append-only file per process under `inflight/<session>/` while it runs and
  `completed/<month>/` after, merged into one file when the session ends, and index them
  in the workspace database.  `status`, `find`, `list`, `log`, the API, the TUI and the
  HTML report read job state from that index, through the views `job_results` and
  `job_latest_results`, which have the columns of `results`; the first command run in an
  existing workspace adds its earlier results to the journal.  `testcase.lock` is still
  written.  The result spool
  (`.canary/var/spool`) and the thread that drained it are gone.  A canary run started inside a job of another workspace journals into its own workspace.
- **`add_canary_test(... NO_DEFAULT_LINK)` and `add_parallel_canary_test(... NO_DEFAULT_LINK)`
  no longer link the program.**  `Canary.cmake` tested `NO_DEFAULT_LINK` rather than the
  parsed `PARSED_ARGS_NO_DEFAULT_LINK`, so the option had no effect.
- **The `.pyt` files `Canary.cmake` generates import `canary_pyt` and call
  `canary_pyt.directives`,** in place of the backward-compatible `canary.directives`.
- **`canary config show` prints plain text when stdout is not a terminal or color is off,**
  so `canary config show --format json` can be piped to a JSON reader.  It highlighted and
  numbered its lines regardless of `--color`.
- **`write_canary_config` writes the `cmake` section,** which reports read for the project
  and compiler (`canary -f build/canary.yaml ...`).  It wrote `build:`, which Canary
  ignored.  The `cmake` section accepts the `options` that `add_canary_test_options` sets.
- **AMD GPU discovery falls back to `rocm-smi`** when `amd-smi` is missing or finds no GPUs.
  The fallback was in an orphan `canary_gpu_list_gpus` hook that nothing called, so a node
  with only `rocm-smi` discovered no GPUs.
- **`vvtest_util.skip_exit_status` is 80, Canary's skip code,** so a `.vvt` job that exits
  with it is skipped.  It was vvtest's 63, which Canary counted as a failure, and a job
  depending on it with `result="skip"` was blocked.  A script that exits with a literal `63`
  still fails.
- **`canary config set` and `-c PATH:VALUE` read a YAML flow-style list or mapping,** as a
  configuration file writes it: `canary config set plugins "[myplug]"`.  Values were read as
  JSON only, so `[myplug]` stayed a string and failed validation.  Bare words, such as
  `no`, are still strings.
- **`canary config set` takes a setting in the same `PATH:VALUE` form as `-c`:**
  `canary config set --local timeout:fast:10`.  The two-argument form, `timeout:fast 10`,
  still works.  `-c` and `config set` now share one parser, so `-c 'timeout:{"fast": 3}'`
  is no longer split at the colon inside the mapping.
- **A relative path in `canary_pyt.directives.source()` is relative to the test file's
  directory,** as for `copy` and `link`.  It was sourced from whatever directory the worker
  was in, and usually failed with `FileNotFoundError`.
- **`aggregate(requires=...)` works at run time,** and an invalid value is an error when the
  file loads.  The directive's runtime stub had no `requires` argument, so every job of a
  file that gave it failed with `TypeError`; a non-string value then crashed the session
  with an `AssertionError`.
- **A job generated with `-o` options runs under a directory named for them:**
  `sessions/<session>/+baz+spam/<path>` and `TestResults/+baz+spam/<path>`.  The options
  entered the job ID but not its directory, so `canary run -o enable` after `canary run`
  failed with `Duplicate test exec paths`, and two variants could not run in one session.
  A job also takes on the options of its upstreams, so a test downstream of one collected
  with `-o big` is a variant too, and reaches its upstream as a sibling (`../solve`) under
  `+big`.  Names, `exec_path`, CDash names, and dependency patterns are unchanged; jobs that
  ignore `-o` keep their directories.  An option may not contain `/` or `+`.
- **`canary status` shows the options a job was generated with after its name,** `check +big`,
  so a test collected with and without `-o` options is told apart; `canary status --json`
  gives them as `options`.

- **`canary run` given a path inside a session's directory reruns the jobs that ran
  there,** and warns with the job IDs to use instead (`canary run ID`).  Since the test
  file is copied into the job directory, `canary -C $(canary location JOB) run .` collected
  that copy as a second test and failed with `Duplicate test exec paths in test suite`.  A
  path below a job (its artifacts) names that job, a session's directory names its jobs,
  and the sessions directory itself is an error.  `canary runhook` and the request server
  resolve paths the same way.
- **A plugin's `canary_finish` runs once, at the end of the run,** not also in each HPC
  batch and in-job command.  A plugin that cleaned up or
  sent a notification from `canary_finish` did it once per batch.  `canary_configure` still
  runs in every process.
- **`canary status` groups its failure summary by the reason in the Details column,** and
  reads no job's logs to build it.  On a large failing run it read every failed job's logs
  in full, on every call.  A failed job's logs are now scanned once, when it finishes, and
  what they hold (exception, frames, log and line) is its `failure` measurement, which
  `canary query failures` groups by.
- **A one-node resource pool with no CPUs gets the node's CPUs,** counted with
  `--enable-hyperthreads` as for any detected pool, and `--oversubscribe` multiplies them.
  A pool file or `resource_pool` section that listed only GPUs had no CPUs, so jobs needing
  CPUs could not run.  A CTest resource spec without CPUs (`--ctest-resource-spec-file`)
  gets them the same way, as before.

## 26.12.10: vvtest DEPDIRMAP, RESOURCE_TOTAL, script_util and configuration directories

Breaking changes:

- **`vvtest_util.DEPDIRMAP` maps each `depends on` pattern to the directories it matched,**
  as vvtest's does: `{"setup.np=*": ["/.../setup.np=1", "/.../setup.np=2"]}`.  Before, it
  mapped each dependency's name to its one directory, so `DEPDIRMAP["setup.np=*"]` was a
  `KeyError` and `DEPDIRMAP[name][0]` gave the directory's first character.  An analyze
  job's children, which no pattern names, are not in it, as in vvtest.
- **`vvtest_util.py` writes one `NAME = repr(value)` line each,** as vvtest does, in place of
  indented JSON.  Values with `true`, `false` or `null` in them (a `PARAM_DICT` with a
  boolean) no longer fail to import, and `script_util` can read the file.
- **`vvtest_util.DEPDIRS` is sorted,** as vvtest's is.

Other changes:

- **`vvtest_util.RESOURCE_TOTAL_np` and `RESOURCE_TOTAL_ndevice`** are the CPUs and GPUs of
  the resource pool the job runs on, 0 for a type the pool lacks.
- **`canary_vvtest` ships vvtest's `script_util`,** so `import script_util` works in a `.vvt`
  test.  It is vvtest's, with the libvvtest functions it imports vendored beside it.
  vvtest's `script_util.sh` is not shipped.
- **`canary run --vvtest-config DIR` (or `$VVTEST_CONFIGDIR`) names vvtest configuration
  directories.**  They, followed by `canary_vvtest`'s own, are `vvtest_util.CONFIGDIR` and are
  put on the `PYTHONPATH` and `PATH` of `.vvt` jobs, after the job's directory and its test
  file's, as vvtest puts them.
- **`DependencySelector(label=...)`** names the declaration a dependency came from.  Each
  resolved edge keeps the labels of the selectors that produced it in
  `SpecDependency.labels`, which `canary_vvtest` reads for `DEPDIRMAP`.  A selector of
  several patterns labeled with as many words labels each edge with the words whose
  patterns matched it, so `#VVT: depends on : a b*` gives `DEPDIRMAP` the keys `a` and
  `b*` while remaining one dependency, whose `expect` counts the matches of both.

## 26.12.9: batches and Flux jobs run from their directories, plugin options in batches, pools as written, batch.lock names submit.sh

Breaking changes:

- **An HPC batch runs with `python3 -m canary_hpc.exec BATCH_DIR`,** in place of `canary
  -C BATCH_DIR hpc exec --workers=N --backend=B --workspace=BATCH_DIR`; `canary hpc exec`
  is gone.  The batch takes everything else from its directory: its configuration,
  options, plugins and resource pool from `config.json`, and its environment variables
  from the new `environment.json`.  `submit.sh` holds the scheduler's directives and that
  one command, and exports only `PYTHONPATH`.  To debug a batch, run its `submit.sh`
  again, or `python3 -m canary_hpc.exec .canary/sessions/<session>/hpc.batches/<batch>`
  with the Python it names.
- **A `canary flux run` job runs with `python3 -m canary_flux.exec JOB_DIR`,** in place of
  `canary -C WORKSPACE flux exec --session SESSION JOB`; `canary flux exec` is gone.
  `canary flux run` writes `job.json`, `environment.json` and `config.json` to each job's
  submit directory (`<cache>/canary-flux/<session>/jobs/<job>`), and the job runs from
  them, as a batch does.
- **A `-p` plugin given as a file or directory is imported from that path alone,** and
  its directory is no longer put on `sys.path`.  At the front of `sys.path`, files beside
  the plugin shadowed modules canary imported later (`-p ./hooks.py` with a `json.py`
  beside it broke canary), and a module of the plugin's name already imported from
  elsewhere was registered in its place.  A plugin can no longer import a module beside
  it; put shared helpers in a package or on `PYTHONPATH`.  A plugin named like a module
  already imported, such as `json.py`, is an error that says to rename it.

Other changes:

- **The options of a run reach the jobs in its HPC batches and Flux jobs.**  A plugin
  option such as `canary run -b scheduler=slurm --my-option 3` read with
  `canary.config.getoption("my_option")` gave `None` in a batch's jobs, and in
  `canary flux run`'s, because the `canary hpc exec` and `canary flux exec` command lines
  replaced the run's options.  The jobs now see the run's options, as the jobs of a local
  run do.  `--hpc-allow-hyperthreading`, `--workers` and `-d` are no longer passed on to
  batches: they are in the batch's configuration.
- **A process that runs from a saved configuration runs on its resource pool as
  written.**  A batch, a Flux job and a job process take the pool their `config.json`
  holds, which the session (or `canary hpc run`, for a batch) built, without building it
  again: no pool hook runs, so `--oversubscribe` is not applied a second time and GPU
  discovery does not run.  Before, a single-node batch whose pool had no GPUs got the
  compute node's GPUs from `-p canary_nvidia` or `-p canary_amd`; it now gets the GPUs
  its pool has.
- **`batch.lock` names the batch's script `submit.sh`,** the file the scheduler runs; its
  `files.script` said `canary-inp.sh`, a file no batch has.

## 26.12.8: resource-pool configuration, session config.json, finish hooks after failures, environment variables for config sections, exec prefix setting, exec prefix under flux and canary exec, node id lists, -r requests a pool, timeout and cache sections, app.bootstrap, canary hpc info --backend, serve from Python, timeout fixes

Breaking changes:

- **The `resource_pool` section is a resource pool,** in the shape of a
  `--resource-pool-file`, so a configuration file can define the pool.  Per-type counts
  (`resource_pool: {cpus: 4}`) in a file are an error naming `-r`, and
  `resource_pool:file` is gone: put the pool in the section or pass
  `--resource-pool-file`.
- **`-r TYPE=N` requests a pool of one local node,** in place of a pool the configuration
  defines; before, it adjusted whichever pool was built.  CPUs that `-r` does not give are
  detected (logical ones with `--enable-hyperthreads`), `-r nodes=N` gives N such nodes
  and `-r slots_per_TYPE=N` N slots on each instance of TYPE, as before.
  `--resource-pool-file FILE` is `-r file=FILE`, the whole pool, and is an error with
  other `-r` requests or `--enable-hyperthreads`.  `-c resource_pool:TYPE:N` still acts
  as `-r TYPE=N`.
- **`canary --hpc-backend` is gone.**  The option before the command set the backend for
  every command, as `$CANARY_HPC_BACKEND` did; the variable now applies only to
  `canary hpc` and `canary run`.  To see a backend's resource
  pool, in place of `canary --hpc-backend=B config show resource-pool`, run
  `canary hpc info --backend=B`; to run on a backend, `canary hpc run --backend=B` (or
  `canary run --hpc-backend=B`).
- **Canary validates with JSON Schema (`jsonschema`) in place of the `schema` library,**
  which is no longer a dependency.  `config.add_section(name, schema, env, *, normalize)`
  takes a JSON Schema dict, and `normalize`, a function that converts a valid value or
  fills in defaults, as `Use()` and `Optional(..., default=)` did; `canary.schema` is
  gone.  Each configuration section rejects keys it does not define (`cache: {dirr: x}`
  was dropped without a word), while a top-level section no plugin added is still
  ignored.  A boolean setting or variable takes `true`/`false` or one of `1`, `on`,
  `yes`, `0`, `off`, `no`: `CANARY_DEBUG=maybe` is an error rather than true.  Error
  messages name the path of the bad value: `timeout:fast: 'abc' is not a duration ...`.

Other changes:

- **`canary hpc info` shows the backend's resource pool,** a summary of the pool
  `canary hpc run` gets from it, after the backend's description.  The backend may be
  given with `--backend` and defaults to `$CANARY_HPC_BACKEND`; `canary hpc info B`
  still works.
- **A request to the server parses no command line.**  `config.getoption` there answers
  a plugin the options of a plugin command (`/canary/hpc/run`'s), else canary's set-up
  options, else the caller's default; before, it answered every option's default as
  `canary run` would.  On the command line nothing changes, and `getoption` answers
  the job processes of a run as it answers the run.
- **`--style` and `--copy-all-resources` set settings:** `console_style` and
  `copy_all_resources`, which a configuration file can set too.  `--workers`,
  `--fail-fast`, `--empty-ok` and `-- ARGS` are passed to the run as arguments: the
  engine gives the runner `workers` and `fail_fast` (`runner.workers` and
  `runner.fail_fast` for plugins that implement `canary_runtests`) and each job its
  `script_args`, which `testcase.lock` records.  Core no longer reads options with
  `config.getoption`.
- **Timeouts come only from the `timeout` section.**  A test's timeout is
  `timeout:all`, else its first keyword's, else `timeout:default`; `--timeout K=T` sets
  `timeout:K` for the run and `--timeout all=T` (or `*=T`) `timeout:all`.  Before,
  `--timeout default=T` also replaced the configured keyword timeouts, and the session
  timeout was scaled only by a `--timeout multiplier=X`, not by a configured one.
  `config.get_timeout(name)` reads a timeout; `config.get_timeout_option` is its former
  name.
- **`canary.app.bootstrap(BootstrapOptions)` sets canary up without a command line:**
  the directory, workspace, plugins, `-f`/`-c` settings, log level and color that the
  main command-line options give.  `app.start` runs `canary_configure` and
  `app.shutdown` runs `canary_finish`.  The command line uses them too, and
  `tui.launch(options)` starts the TUI from Python with them.
- **The `run` configuration section is deprecated.**  Its timeouts are the top-level
  `timeout` section and its cache directory is `cache:dir`; `run:timeout` and `run:cache`
  are still read, with a warning, for this release.  `run:default_tag` is ignored, with
  a warning: a run that names no tests runs every test.
- **`CANARY_TIMEOUT_<KEY>` sets `timeout:<key>`.**  Before, these environment variables
  had no effect.
- **`config.add_section(env=...)` can convert a variable's value:** map the variable to
  `(path, convert)`.  The history section registers `CANARY_HISTORY_MODE` and
  `CANARY_DISABLE_HISTORY` this way, in place of a special case in core's
  environment-variable schema; they behave as before.
- **`-r`, `--enable-hyperthreads` and `--oversubscribe` apply only to the invocation that
  gives them.**  Processes that get the session's configuration (workers, batches, jobs)
  no longer apply `-r` and `--oversubscribe` a second time.  A saved pool keeps
  `allow_multinode`.  `-r` has the long form `--resource-pool`.
- **`canary hpc run` refuses a pool its backend did not build** (from `-r`,
  `--resource-pool-file` or the configuration), naming the pool's source.  It accepts
  `--oversubscribe`, which multiplies the slots of the backend's pool.  Each batch's pool
  is now the first nodes of the session's pool, as many as the batch needs, so the
  batches get the multiplied slots too; whether the scheduler accepts batches that ask
  for more slots per node than it has is up to it.
- **GPU discovery fills only a single-node pool without GPUs.**  `canary_nvidia` and
  `canary_amd` added the local GPUs to the first node of any pool, an HPC backend's
  included.
- **A session writes its configuration once, to `<session dir>/config.json`.**  It holds
  the merged configuration and the resource pool the session built.  `session.lock` names
  it (`"config": "config.json"`) instead of embedding a copy at every save, and jobs get
  it in `CANARYCFGFILE` instead of the whole configuration in `CANARYCFG64`.  An HPC
  batch's `config.json` is a layer over the session's that sets only the batch's pool,
  instead of a full copy.
- **`canary_runtest_finish` runs for a job whose setup or run raised.**  A job whose
  `canary_runteststart` raised (BROKEN) or whose `canary_runtest` raised (ERROR) skipped
  its finish hooks, so they could not clean up or take mitigation steps.  The job keeps
  its outcome and reason; a finish-hook failure is added to the reason.
- **`config.add_section(name, schema, env={VAR: path})` maps environment variables onto a
  plugin's settings,** above the configuration files and below `-c` and the command line.
  A process that loads its configuration from a snapshot (a batch, a job) does not read
  them.
- **`--exec-prefix` is the `exec_prefix` setting.**  A configuration file can set it, and
  `CANARY_EXEC_PREFIX` overrides the files as before.  `canary hpc run` keeps it for
  its batches in their configuration instead of adding `--exec-prefix` to each batch's
  command line.
- **`canary flux run --exec-prefix PATH` runs each job below `PATH`.**  `flux run` did
  not accept the option, and with `CANARY_EXEC_PREFIX` or the setting in a configuration
  file it redirected its own copies of the jobs, not the `canary flux exec` processes
  that run them.  The jobs ran in the session directory and finished BROKEN ("did not
  report a result").  The setting now reaches the `flux exec` processes, and `flux run`
  itself does not redirect.
- **`canary exec` honours `exec_prefix`.**  With `CANARY_EXEC_PREFIX` or the setting in a
  configuration file, the job runs below the prefix and is copied back to its session
  directory when it finishes.  If the process is killed first, its outputs stay below the
  prefix.
- **A resource-pool node's `id` may be a list of ids,** standing for one identical node per
  id: `{id: [n001, n002, n007], resources: {...}}`.  The ids may be any strings.  A saved
  pool (the session's `config.json`, `canary config show resource_pool`) lists each run of
  identical nodes as one entry, so an HPC session's configuration no longer holds every
  resource instance of every node of the cluster.
- **An HPC batch's wall limit includes `--timeout multiplier=M`.**  A single-job batch
  asked the scheduler for the job's own timeout, and a multi-job batch was capped at the
  sum of its jobs' timeouts, while `canary hpc exec` let each job run M times as long:
  the scheduler killed the batch first.  Both now use M times the timeouts.
- **A session timeout cancels the jobs that never started.**  At `--timeout session=T`
  every job still running or queued was reported `FAIL (ERROR)` "Job terminated with
  signal 12", which counted jobs that never ran as failures (and in the exit code).  Jobs
  that never started are now `CANCELLED` and running jobs `TIMEOUT`, each with a reason
  naming the session timeout, and a job's `testcase.lock` agrees with the results
  database instead of saying it was interrupted.
- **A duration with text between its units is an error.**  `30m,run=2h` was read as
  2h30m, skipping everything between the first and last unit, so
  `--timeout queue=30m,run=2h` set the queue timeout to 2h30m and dropped `run`.  Units
  may be separated only by whitespace (`1h 30m`); give each timeout its own `--timeout`.
  The canary_hpc and canary_flux docs used the comma form and now do not.
- **The request server can be started from Python:**
  `_canary.service.fs.server.serve(BootstrapOptions(...), accept_single_user=True)` sets
  canary up, serves the workspace as `canary server start` does and shuts canary down.
- **`_canary.config.argparsing` is `_canary.cli.argparsing`,** and the registry of
  built-in commands is `_canary.cli.commands`.  Plugins should keep using `canary.Parser`.
  The results table and `--durations` are reported by `_canary.plugins.reporting`, and
  `--oversubscribe` is registered by `_canary.resource_pool.hooks`.
  The built-in `canary query` subcommands are run by `_canary.cli.query`'s
  `canary_query_execute`.  `_canary.util.misc.ns2dict`, which nothing used, is gone.
- **Every request the server claims gets an answer.**  A request whose `cwd` held a NUL
  byte, or that failed in an unexpected way after the server claimed it, left no
  `result.json`, so its caller waited forever.  Such a request is now rejected with a
  400 or 500 result.
- **`server.json` keeps the workspace's file modes.**  The server rewrote it at each
  heartbeat with mode 0600 whatever `server:share` said, so a group sharing the
  workspace could not see that the server was running.
- **`carl` notices a server that is gone.**  It took a leftover `server.json` as a running
  server and then waited without end for a request nobody would answer.  It now
  exits 7 when the server's heartbeat does not advance, before sending or while waiting.
- **`canary query log --tail N` reads only the end of the log,** as `canary query
  failures` already does, rather than the whole file into memory.
- **A job that needs more than one node gets only what it asks for.**  A job whose
  counts did not fit on one node (`cpus=5` on 4-CPU nodes) was given every node it
  touched whole, and `case.cpus`/`case.gpus` counted every CPU and GPU on them.  It now
  gets its counts, split over the nodes, which other jobs may share, and
  `case.cpus`/`case.gpus` are always the counts a job asks for.  A node count
  (`nodes(N)`, a `nodes` parameter or vvtest's `nnode`) asks for N nodes' worth of
  every resource in the pool, which fill the nodes.

## 26.12.7: rerunning a results directory, jobs after a blocked dependency, ctest compatibility, rc files, TUI logs, server inbox and signals, overlapping dependencies, smaller lock files, utility fixes, cli fixes, --snapshot-inputs deprecated, vvtest options on reruns, configuration fixes, history and resource-pool settings

Breaking changes:

- **`canary run --snapshot-inputs` is deprecated and does nothing.**  It copied each job's
  inputs into the job's `.canary/inputs`; it now warns and copies nothing, and
  `canary query --missing-inputs` names a copy only for jobs run with it before.  Remove
  the option.

Other changes:

- **A VVT test sees the `-o` options it was generated with on every run.**  A rerun that
  did not repeat `-o` (`canary run JOB_ID`, or a rerun of the default tag) gave
  `vvtest_util.OPTIONS` as `[]`, although the job's spec was generated with the options.
  `OPTIONS` now holds the options its generation used, the ones in the job's id; an
  option that no `#VVT` directive tests is no longer in it.
- **Configuration fixes:**
  - `-p no:NAME` and `CANARY_PLUGINS=no:NAME` block the plugin `NAME`, as documented.
    They failed with `Error importing plugin 'no:NAME'`.  `canary config show plugin`
    no longer fails when a plugin is blocked.
  - `-c` and `-e` override only the keys they name in a `-f` file.  `canary -f f.yaml -c
    run:default_tag:x` dropped the file's other `run` settings, such as its timeouts.
  - The `environment` section of the site, global and workspace configuration and of a
    `-f` file is applied to the test environment.  Only `-c` and `-e` were applied.
- **The history mode and resource-pool overrides are configuration settings.**
  `history:mode` (`none`, `r`, `w` or `rw`) and the `resource_pool` section (per-type
  counts, `slots_per_TYPE`, `oversubscribe`, `file`, `enable_hyperthreads`) can be set
  in a configuration file, with `-c`, or with `--history-mode`, `-r`,
  `--oversubscribe`, `--resource-pool-file` and `--enable-hyperthreads` as before;
  `CANARY_HISTORY_MODE` and `CANARY_DISABLE_HISTORY` still work.  `canary hpc run`
  refuses resource-pool overrides from a configuration file too.
- **`canary run TestResults/<dir>` reruns the jobs under `<dir>`.**  It reported
  `no jobs to run` for any directory of the results view: only the exact path of a test
  file selected anything.  `canary rebaseline` and `canary runhook` given a results
  directory, and reruns by view path, were affected the same way.
- **Two `depends_on` patterns may match the same job.**  `depends_on("base.n=*")` with
  `depends_on("base.n=1")`, or the same pattern twice, aborted `canary run` with `UNIQUE
  constraint failed: spec_deps.spec_id, spec_deps.dep_id`; `.vvt` `depends on` lines did
  the same.  The job is now one dependency.  If the patterns disagree on the condition (one
  needs success, one accepts any result), collection fails with an error naming both.
- **Utility fixes:**
  - A program canary runs by name (`git`, `rsync`, the editor) is looked up only on
    `PATH`; an executable of that name in the current directory was run first.
  - Capturing a command's output that is not valid UTF-8 no longer fails the command with
    `Unknown failure occurred`; the bytes become replacement characters.
  - A duration written `MM:SS` is minutes and seconds: `1:30` is 90 s, so a `10:00`
    timeout is no longer 0.  `90:00` and `100:00:00` are accepted.
  - Log messages keep bracketed text that is not a style (`[abc]`, `[/tmp/x.log]`); one
    whose markup is invalid is printed as plain text rather than dropped with a
    `--- Logging error ---` traceback.
- **CLI fixes:**
  - A run that ends with `no jobs to run` no longer leaves a session behind, counted by
    `canary info` and listed by `canary query sessions` as running for ever.
  - `canary status --json` lists the jobs the table would: every job with `--all` or in
    a small run, only failures with `--failed`.  It listed only the default failure
    categories.  An explicit `-r` is now honoured in a small run's table too.
  - `canary status NAME` shows the history of the job `NAME` names, as `canary log` does;
    an argument naming no job is an error.  It matched only id prefixes, printed an
    empty table otherwise, and treated `%` and `_` as wildcards.
  - `canary query --where` compares numbers as numbers (`iters>2.5` and `big>1e2` on an
    int field) and booleans with `true`/`false`: `ok==false` matched the jobs where `ok`
    was true.
- **A job's `testcase.lock` grows with its upstream jobs, not with its paths to them.**
  Each dependency in a lock held its whole upstream job, which held its own, so a job
  reached by several paths was written once per path.  In 8 stages of 3 jobs, each stage
  depending on the one before, a last-stage lock was 36 MB and the run took 41 s.  A lock
  now stores each upstream job once, in an `upstream` table, and each dependency as
  `{"job": {"id": ...}, "when": ...}`; the same run writes 150 KB locks and takes 12 s.
  `canary query job`, which prints the lock, shows them that way, with the upstream jobs
  under `upstream`.  Older lock files still load.
- **The server keeps serving while it interrupts a request.**  Cancelling a running
  request, or stopping the server during one, blocked the server for as long as the
  request took to exit, up to 10 s after each of SIGINT, SIGTERM and SIGKILL: no
  heartbeat, inbox or reads.  Once the heartbeat was 10 s old, a second `canary server
  start` took over the workspace.  The signals are now sent from the server's loop, which
  goes on beating and serving, until all of the request's processes have exited.
- **Two signals in quick succession stop the server.**  A second SIGTERM, SIGINT or SIGHUP
  arriving while the first was being handled (`timeout`, closing a terminal, Ctrl-C twice)
  could hang the server for good, so that only `kill -9` ended it.
- **A deeply nested inbox envelope no longer stops the server from starting.**  A request
  file nested too deeply to parse (200,000 `[`) was never answered and stayed in the
  server's `accepting/` directory, and every later `canary server start` exited on it with
  `Stack overflow ... while decoding a JSON array`.  It is now answered `400 invalid JSON`.
  A file whose acceptance fails for any other unexpected reason is moved to `rejected/`,
  with the error as its reason.
- **`canary tui` reads arrow, Page, Home/End and Delete keys.**  They were read as Escape
  followed by stray characters, so Down quit the TUI (or cancelled a run in flight) and
  PageUp/PageDown closed the log.  Characters typed or pasted together arrive together;
  only the first used to, the rest waiting for another key.
- **Opening a job's log no longer exits `canary tui`.**  Enter on a job that was loaded
  but has not run (`NOTRUN`) exited with `no matching test job found`, and on a job whose
  output is not valid UTF-8 with `UnicodeDecodeError`.  The first now opens an empty log,
  the second shows the bytes as replacement characters, and any other error reading a log
  is shown in the footer.
- **An rc file is sourced when the environment holds a value that is not UTF-8.**
  Sourcing any rc file failed with `UnicodeEncodeError` when a variable in canary's own
  environment held bytes that are not valid UTF-8.  Such values now come back unchanged.
- **A job runs after a blocked dependency when it accepts any result.**  A job depending
  on another with `result="*"` (or `when="always"`) was itself reported `BLOCKED`, "Job
  could not be scheduled", when that dependency was blocked by a failure further up.
- **CTest `DEPENDS` only orders tests, as in ctest.**  A test whose `DEPENDS` test failed
  was reported `BLOCKED`; it now runs after it.  Fixtures are unchanged: a test whose
  `FIXTURES_SETUP` test failed is still not run, and `FIXTURES_CLEANUP` tests now also run
  when the setup test fails.
- **CTest projects with cleanup fixtures run.**  Any project with a `FIXTURES_CLEANUP`
  test failed to collect with `UNIQUE constraint failed: spec_deps.spec_id,
  spec_deps.dep_id`.  As in ctest, a fixture's cleanup tests now run after its setup and
  requiring tests even when those fail.
- **CTest resource specification files are accepted.**  `--ctest-resource-spec-file`
  rejected the format ctest itself reads (`version`, and `local` as a list) with
  `Key 'local' error`; it read only a canary-specific form with `local` as a single object.
  Both forms are read now.
- **`CTEST_RESOURCE_GROUP_<n>_<TYPE>` gives the slots allocated to the group.**  It gave the
  slots the resource had left, so two groups sharing a 4-slot GPU saw `slots:4` and
  `slots:2` instead of `slots:2` each.
- **CTest tests run and report as they do in ctest:**
  - A test whose executable CMake could not find is reported `INVALID`, failing the run;
    it was silently left out, so the run could pass.
  - `DEPENDS` on a test that does not exist is ignored with a warning; it stopped the
    whole run.
  - A test name containing `/` or `\` no longer stops the run: the test runs with those
    characters replaced by `_`, and a warning gives both names.
  - `SKIP_RETURN_CODE` is checked before `PASS_REGULAR_EXPRESSION`, `FAIL_REGULAR_EXPRESSION`
    and `WILL_FAIL`, so a test that exits with its skip code is skipped; with a pass
    expression it was reported as passing.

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
