.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-measurements:

Measurements
============

A job can save structured results with its run: the values it computed.  They are stored with
the run in the workspace, so you read them back with ``canary query`` instead of searching logs,
and reports and later jobs can use them.  What a result means, and how it was made, goes in a
:doc:`note </results/notes>`: text, beside the values.

:Commands: :ref:`canary measurement <canary-measurement>`, :ref:`canary query <canary-query>`
:API: :func:`canary.get_instance`
:See also: :doc:`/writing/canaryconf`, :doc:`/results/query`, :doc:`/results/provenance`, :doc:`/results/notes`, :doc:`/running/rerun`

A measurement has a name and a JSON value: a number, a string, a list, or a mapping.  NumPy scalars
and arrays, and tuples, are stored as numbers and lists.

.. list-table:: A measurement or a note?
   :header-rows: 1
   :widths: 24 38 38

   * -
     - Measurement
     - Note
   * - Holds
     - A value under a name
     - Text, with its author and date
   * - Put in it
     - What you will filter, compare or plot: error norms, timings, a verdict, a commit
     - What a reader needs to know: the purpose, the versions, the conclusion
   * - Written again
     - The first value is kept, unless you replace it
     - Another note is added
   * - Read with
     - ``canary query -j JOB measurements``
     - ``canary annotate JOB``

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

Names are one flat namespace per run.  The first value recorded under a name is kept.  A second
logs a warning and is kept only in the job's journal, so pass ``replace=True`` to
``f.add_measurement`` to change a value you set earlier.  A value under one of the
:ref:`names that Canary records itself <canary-measurements>` is ignored, whatever adds it, with a
warning: give yours a name such as ``solve_time``, not ``duration``.

Record from a hook
------------------

Most of what a study records does not need the job's code at all: what the job is for,
the software it ran, the numbers read from its output files.  Record those from hooks
in a ``canaryconf.py`` beside the jobs, so the test file stays thin and every job in
the study is described and measured the same way.  Hooks receive the
:class:`canary.Job` and call its ``add_note`` and ``add_measurement`` directly:

.. literalinclude:: /examples/analysis/canaryconf.py
   :language: python
   :pyobject: canary_runtest_finish

* ``canary_runtest_start`` runs before the job: note what it checks, the criterion it is
  judged against, and the software and modules it runs with (:doc:`/results/provenance`).
* ``canary_runtest_finish`` runs after the job, whether or not it passed, in the job's
  directory: read its output, record measurements, and note the verdict.
  Check that the output exists first; a job that failed early may not have written it.
* ``canary_session_finish`` runs once after every job.  ``session.add_measurement``
  records a value that combines several jobs, such as an observed convergence order.

Pass ``replace=True`` to ``add_measurement`` in a hook, so that ``canary runhook``
(:doc:`/running/runhook`) can replay the hook on saved results and update the value.  A replayed
hook adds its notes again.
:doc:`/start/tutorial/analysis` walks through a complete study.

Record from a shell script
--------------------------

A job that is not Python, such as a shell script or a solver wrapper, uses ``canary
measurement``.  Inside a job, it needs no argument to find the job: Canary sets
``CANARY_LOCKFILE`` (the job's ``testcase.lock``), ``CANARY_JOB_ID``, and
``CANARY_SESSION`` in every job's environment, and ``canary measurement`` records into
that job's run from any directory the job has moved to.

.. code-block:: console

   canary measurement '{"max_stress": 412.5, "solver.iterations": 17}'
   canary measurement - < result.json

The argument is one JSON object, and ``-`` reads it from standard input.  Each key is the name of a
measurement, exactly as written.  Each value is that measurement.
Several processes of one job may record at the same time.

For example, this wrapper records two of the solver's results and leaves a :doc:`note </results/notes>`:

.. literalinclude:: /examples/measurements/annotate.sh
   :language: sh

A ``.pyt`` file runs it as a job.  After the run, the values are saved with the job:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./measurements/annotate.pyt", "cwd": "examples"}]
   :script: [{"args": "canary query -j annotate measurements.max_stress", "cwd": "examples"}]

A name that the run already has keeps its value, with a warning.  ``--replace`` replaces it.

Add to a finished run
---------------------

Given a job, named as ``canary run`` names one (its name, a prefix of its ID or its file, with
``job:`` before it if you like), ``canary measurement`` adds to the job's latest run, or with
``-s SESSION`` (a name, a unique prefix or ``LATEST``) to its run in that session.  ``LATEST`` does not
name the session of a job that ran in a batch (:ref:`hpc-latest`).  Without the JSON, it lists the
run's measurements:

.. code-block:: console

   canary measurement rod.n=10 '{"verdict": "accepted"}'
   canary measurement 3f1c9a2 '{"verdict": "rejected"}' --replace
   canary measurement 3f1c9a2 -s 2026-12-26T08 '{"verdict": "rejected"}' --author ann
   canary measurement 3f1c9a2

Canary updates the run's lock file and its row in the workspace database.  If the lock file is
gone, only the database is updated, with a warning.  Canary refuses if the run is not done.

Measurements added after the fact also get a note, by the user or ``--author``, that names them,
with the value each replaced, so a value that someone added later is told apart from one the job
produced: ``added measurements: verdict = "rejected" (was "accepted")``.

Canary records the run of each upstream job a job used, as the session that produced its result
(an earlier session when only the downstream job is rerun), with the run itself; the job's lock
shows it under ``upstream``.

.. _canary-measurements:

What Canary records for every job
---------------------------------

These names are Canary's.  A value that a job, a hook or ``canary measurement`` gives one of them is
ignored, with a warning on the console, which for a batched run is the batch's log.  A
:doc:`note </results/notes>` on the run also says what a job or hook lost this way.  If a hook of yours
uses one of the names, rename the measurement there, and :doc:`canary runhook </running/runhook>` adds
it to the runs you already have.  Every job that ran to its end has:

``command_line``
   The command Canary ran.
``duration``
   Wall-clock seconds.
``inputs``
   The files staged into the job's directory.
``cpu_percent``, ``memory_rss_mb``, ``memory_vms_mb``, ``num_threads``
   Resource use of the job's process.
``samples``
   The number of resource-use samples these were taken from.

A job that failed also has ``failure``, and one that passed though its log holds a traceback or
error line has ``warning``: what Canary found in the log, which ``canary status --group`` and run
comparisons use.

Query measurements
------------------

A job's measurements are under ``measurements``:

.. code-block:: console

   $ canary query -j JOB_ID measurements
   $ canary query -j JOB_ID measurements.max_stress
   412.5
   $ canary query -j JOB_ID -s SESSION measurements

``-s SESSION`` shows the job's run in that session; ``canary info -j JOB_ID`` lists the
runs.  A session has measurements
too; ``canary query -s LATEST measurements`` shows them.  Write a name that contains dots as it is;
``jq`` needs it in quotes:

.. code-block:: console

   $ canary query -j JOB_ID measurements.solver.iterations
   $ canary status --json --outcome all -s LATEST | jq '.[] | select(.measurements."solver.iterations" > 20) | .name'

To compare across jobs, read the ``measurements`` of ``canary status --json`` rows; each row
is a job's latest result.  ``-s SESSION`` limits it to one session:

.. code-block:: console

   $ canary status --json --outcome all | jq '.[] | select(.measurements.max_stress != null) | [.name, .session, .measurements.max_stress]'

To compare across sessions, ``canary info -j JOB_ID`` lists every run of one job, and
``canary query -j JOB_ID -s SESSION`` shows the measurements of one of them.

Measurements stay in the database after a session's lock files are removed.

.. note::

   A job run :ref:`in place <rerun-in-place>` keeps the measurements of its last
   run.  A measurement it records again takes the new value.

If a measurement is missing
---------------------------

``canary query -j JOB_ID measurements`` lists what the job has, and the error for a
missing name lists the names that exist.  A value added inside the test process is
saved only through ``canary.get_instance().open()``; a bare call on the job object is
lost.  If a ``canaryconf.py`` should have added it, see
:ref:`developer-measurements-hooks`.
