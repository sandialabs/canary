.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _whats-new-2027:

What's new in 2027
==================

- :doc:`Notes </results/notes>` say in plain text what a reader should know about a job, session or
  epic.  :doc:`Measurements </results/measurements>` hold the values to filter, compare and plot.
- :doc:`Epics </concepts/epics>` (experimental) group the jobs of a longer study.
- ``canary log``, ``status``, ``info`` and ``query`` take a job, a session such as ``LATEST``, or
  ``JOB@SESSION`` for a job's run in one session.
- ``canary install-skills`` teaches a coding agent to use Canary.

Existing test files need no changes, unless one sets a timeout or a CPU count of zero or less, or a
CTest test exits with 80 to be skipped (set ``SKIP_RETURN_CODE 80``).  ``canary run PATH`` works as
before.  Workspaces made by 26.x cannot be opened: start a new one with ``canary run -w PATH``,
which deletes the old one, or move ``.canary`` aside first to keep it.

Command line changes
--------------------

Deprecated commands and options still work, and print what to use instead.  These have changed
or are gone:

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - 26.x
     - Now
   * - ``canary run --tag TAG PATH``
     - ``canary add PATH``, ``canary tag TAG PATH``, then ``canary run TAG``
   * - ``canary run JOB`` also ran the jobs that depend on it
     - ``canary run --include-downstream JOB``
   * - ``canary status --all``, ``--failed``
     - ``canary status --outcome all``, ``canary status``
   * - ``canary log --grep REGEX``
     - ``canary log JOB | grep REGEX``
   * - ``canary location -i``, ``-l``, ``-s``, ``-x``
     - ``--input``, ``--log``, ``--source``, ``--workdir``
   * - ``canary rm``
     - ``canary rm .``
   * - ``canary select --move OLD NEW``
     - ``canary tag NEW OLD``, then ``canary tag -d OLD``
   * - ``canary query job JOB PATH``, ``canary query session SESSION PATH``
     - ``canary query JOB PATH``, ``canary query SESSION PATH``
   * - ``canary query jobs``, ``sessions``, ``failures``
     - ``canary status --json --outcome all``, ``canary info --json``, ``canary status --group``
   * - ``canary query batches``, ``canary hpc log BATCH_ID``
     - ``canary info SESSION``, ``canary log BATCH_ID``
   * - ``canary hpc exec``, ``canary dist exec``, ``canary flux exec``
     - ``submit.sh`` in the batch's directory (:ref:`hpc-rerun-batch`)
   * - ``--timeout KEY=T`` with ``T`` zero or negative, ``-r cpus=0``
     - An error, except ``--timeout session=-1`` (no limit)
   * - ``canary flux run`` with no time limit given
     - Asks for one hour; it asked for no limit.  For more time, give ``--timeout allocation=T``
   * - Exit code 2 for a usage error or Ctrl-C
     - 5 for a usage error, 130 for Ctrl-C (:doc:`/reference/exit-codes`)

``CHANGELOG.md`` in the repository lists every change, including those to plugin hooks, settings
and the JSON that commands print.
