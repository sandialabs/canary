.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-measurements:

Measurements and records
========================

A job can save structured results with its run: the numbers it computed (measurements)
and facts about how the run came to be (records).  Both are stored with the run in the
workspace, so you read them back with ``canary query`` instead of searching logs, and
reports and later jobs can use them.

:Commands: :ref:`canary annotate <canary-annotate>`, :ref:`canary query <canary-query>`
:API: :func:`canary.get_instance`
:See also: :doc:`/writing/canaryconf`, :doc:`/results/query`, :doc:`/results/provenance`, :doc:`/running/rerun`

A measurement has a name and a JSON value: a number, a string, a list, or a mapping.  A
record has a ``kind`` (``software``, ``note``, ...) and a dictionary of fields.  Measurements
describe what the job produced; records describe the run: the code versions it used, what it
was meant to check, what a person concluded.

Record from a ``.pyt`` file
---------------------------

``canary.get_instance()`` returns the job the script is running as.  Its ``open()``
method gives you a writer for the job's run, and the values you add are journaled when
the block exits; the job's ``testcase.lock`` shows them once the run ends:

.. literalinclude:: /examples/measurements/measurements.pyt
   :language: python
   :pyobject: test

Canary keeps what you added whether the job passed, failed, or timed out.  If the job is
killed inside the ``with`` block, the values from that block are lost.

Names are one flat namespace per run.  The first value recorded under a name is kept: a
second logs a warning and is kept only in the job's journal, so pass ``replace=True`` to
``f.add_measurement`` to change a value you set earlier.  Canary records some
measurements itself (see below), so give yours specific names: ``solve_time``, not
``duration``.

Record from a hook
------------------

Most of what a study records does not need the job's code at all: what the job is for,
the software it ran, the numbers read from its output files.  Record those from hooks
in a ``canaryconf.py`` beside the jobs, so the job file stays thin and every job in
the study is described and measured the same way.  Hooks receive the
:class:`canary.Job` and call its ``add_record`` and ``add_measurement`` directly:

.. literalinclude:: /examples/analysis/canaryconf.py
   :language: python
   :pyobject: canary_runtest_finish

* ``canary_runtest_start`` runs before the job: record the ``description``,
  ``requirement``, ``software``, and ``configuration`` there.
* ``canary_runtest_finish`` runs after the job, whether or not it passed, in the job's
  directory: read its output, record measurements, and add a ``note`` with the verdict.
  Check that the output exists first; a job that failed early may not have written it.
* ``canary_session_finish`` runs once after every job.  ``session.add_measurement``
  records a value that combines several jobs, such as an observed convergence order.

Pass ``replace=True`` to ``add_measurement`` in a hook, so that ``canary runhook``
(:doc:`/running/runhook`) can replay the hook on saved results and update the value.
:doc:`/start/tutorial/analysis` walks through a complete study.

Record from a shell script
--------------------------

A job that is not Python, such as a shell script or a solver wrapper, uses ``canary
annotate``.  Inside a job, it needs no arguments to find the job: Canary sets
``CANARY_LOCKFILE`` (the job's ``testcase.lock``), ``CANARY_JOB_ID``, and
``CANARY_SESSION`` in every job's environment, and ``canary annotate`` records into
that job's run from any directory the job has moved to.

.. code-block:: console

   canary annotate -m max_stress=412.5 -m solver.iterations=17
   canary annotate -r software name=my_fe_solver version=2026.2
   canary annotate -r note text="refined mesh at fillet" --author Claude
   canary annotate -r file '{"path": "out.exo", "bytes": 1024}'

For example, this wrapper records the solver's version, two of its results and a note:

.. literalinclude:: /examples/measurements/annotate.sh
   :language: sh

A ``.pyt`` file runs it as a job.  After the run, the values are saved with the job:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./measurements/annotate.pyt", "cwd": "examples"}]
   :script: [{"args": "canary query -j annotate measurements.max_stress", "cwd": "examples"}, {"args": "canary query -j annotate records", "cwd": "examples"}]

``-m NAME=VALUE`` adds a measurement.  The value is parsed as JSON and kept as a string
if it is not JSON.  ``-r KIND`` adds a record, with fields given as ``KEY=VALUE`` (always
strings, so ``version=2026.10`` stays ``"2026.10"``) or as one JSON object when you need
numbers or nested values; ``-`` reads the object from standard input.  Repeat ``-m`` and
``-r`` as needed.  Each call is one locked write, so several processes of one job may
call it at the same time.  ``--author`` names who is adding the record and defaults to
you.  ``--replace`` replaces measurements already recorded.

Annotate a finished run
-----------------------

With ``--job``, ``canary annotate`` adds to a run that is done: the job's latest run, or
its run in ``--session``.  This is how a person or an agent records a judgment of a
result:

.. code-block:: console

   canary annotate -j JOB_ID -r note text="accepted for review" -m verdict=accepted
   canary annotate -j JOB_ID -s SESSION -m verdict=rejected --replace

Canary updates the run's lock file and its row in the workspace database.  Annotating an
older run does not change which run is the job's latest.  If the lock file is gone, only
the database is updated, with a warning.  Canary refuses to annotate a run that is not
done.

Each measurement added after the fact also gets a ``measurement`` record, with the
``name``, the ``value``, and the ``previous`` value if it replaced one, so a value that
someone added later is told apart from one the job produced.

Records
-------

Canary stamps each record with an ``id``, the ``date``, and the ``author``:

.. code-block:: json

   {
     "id": "5d0c0c3e9f8b4a51a0f6c1d2e3b4a5f6",
     "author": "Claude",
     "date": "2026-11-28T12:37:00-07:00",
     "kind": "note",
     "record": {"text": "refined mesh at the fillet"}
   }

The ``author`` is a person, an agent, a Canary feature such as the git provenance
record (:doc:`/results/provenance`), or the job itself.  ``kind`` groups records.  The
common kinds are ``description``, ``note``, ``software``, ``file``, ``dependency``,
``run``, and ``measurement``, and a study adds ``requirement`` (the criterion a job is
judged against) and ``configuration`` (its inputs and settings); you can use others.  A
job's records are only ever appended to.

Give each job a ``description`` record that says what it checks and why, and a ``note``
with its result in words, with a verdict or headline numbers, so the results explain
themselves to whoever reads them later.  To write these for every job in a study
without repeating the code in each file, record them from a ``canaryconf.py`` (see
:doc:`/writing/canaryconf`).

Record what a result depends on, too, so a run can be traced and repeated: a
``software`` record for each code that matters, with its version and where it came from
(the module that provided it, its path, the commit and dirty state of a source build),
and the loaded modules, compilers, and machine in a ``configuration`` record.  A run of
``alegra`` 18 with three modules loaded should say so in its records, not leave it to
be rebuilt from logs.  ``-p canary_git`` adds the commit of each job's file
(:doc:`/results/provenance`), and every job also keeps a raw snapshot of its
environment, ``canary query -j JOB_ID env``, but neither replaces records that name
what the result depends on.

Canary adds a ``dependency`` record for each upstream job when a job starts.  It says
which run of the upstream the job used, as the session that produced that result, which
is an earlier session when only the downstream job is rerun.  The kind is Canary's own: a
job or a person adding a record of kind ``dependency`` gets an error, so name your own
record of a job's inputs ``inputs``.

What Canary records for every job
---------------------------------

Every job has these measurements:

``command_line``
   The command Canary ran.
``duration``
   Wall-clock seconds.
``inputs``
   The files staged into the job's directory.
``cpu_percent``, ``memory_rss_mb``, ``memory_vms_mb``, ``num_threads``
   Resource use of the job's process.
``samples``
   The resource-use samples these were taken from.

Query measurements and records
------------------------------

A job's measurements and records are under ``measurements`` and ``records``:

.. code-block:: console

   $ canary query -j JOB_ID measurements
   $ canary query -j JOB_ID measurements.max_stress
   412.5
   $ canary query -j JOB_ID records
   $ canary query -j JOB_ID -s SESSION records

``-s SESSION`` shows the job's run in that session; ``canary info -j JOB_ID`` lists the
runs.  A session has measurements
too; ``canary query -s latest measurements`` shows them.  Quote a name that contains
dots:

.. code-block:: console

   $ canary query -j JOB_ID 'measurements."solver.iterations"'
   $ canary status --json --outcome all -s latest | jq '.[] | select(.measurements."solver.iterations" > 20) | .name'

To compare across jobs, read the ``measurements`` of ``canary status --json`` rows; each row
is a job's latest result.  ``-s SESSION`` limits it to one session:

.. code-block:: console

   $ canary status --json --outcome all | jq '.[] | select(.measurements.max_stress != null) | [.name, .session, .measurements.max_stress]'

To compare across sessions, ``canary info -j JOB_ID`` lists every run of one job, and
``canary query -j JOB_ID -s SESSION`` shows the measurements and records of one of them.  Records across jobs come in one call, an object
keyed by job ID:

.. code-block:: console

   $ canary status --json --outcome all --full-ids | jq -r '.[].id' | canary query -j - records

Records and measurements stay in the database after a session's lock files are removed.

.. warning::

   Rerunning jobs in place, from the view, replaces that run's measurements and records.
   Avoid it (see :ref:`rerun-in-place`): rerun jobs by name or ID, which keeps both runs.

If a measurement is missing
---------------------------

``canary query -j JOB_ID measurements`` lists what the job has, and the error for a
missing name lists the names that exist.  A value added inside the test process is
saved only through ``canary.get_instance().open()``; a bare call on the job object is
lost.  If a ``canaryconf.py`` should have added it, see
:ref:`developer-measurements-hooks`.
