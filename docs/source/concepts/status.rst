.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-status:

Statuses
========

A job's status is the outcome of its last run.

:Commands: :ref:`canary status <canary-status>`
:Directives: :func:`~canary.directives.xfail`, :func:`~canary.directives.xdiff`, :func:`~canary.directives.skipif`
:See also: :doc:`/reference/exit-codes`, :doc:`/writing/expected-status`, :doc:`/results/status`

It is one of these:

.. hlist::
   :columns: 4

   * :ref:`stat-success`
   * :ref:`stat-xfail`
   * :ref:`stat-xdiff`
   * ``pass_with_errors``
   * :ref:`stat-failed`
   * :ref:`stat-diffed`
   * :ref:`stat-timeout`
   * ``error``
   * ``broken``
   * ``invalid``
   * :ref:`stat-cancelled`
   * :ref:`stat-interrupted`
   * :ref:`stat-skipped`
   * :ref:`stat-blocked`

The :ref:`table below <stat-categories>` gives each one's meaning and category.  Until a
job has an outcome, its phase says where it is: ``pending`` (waiting to start, or for its
dependencies), ``staging``, ``running``, ``finishing``, and ``done``.

.. _stat-cancelled:

cancelled
---------

The job had not started when the session timed out (``--timeout session=T``).  The jobs
running at that moment end ``timeout``.  In ``canary flux run``, the jobs that had not started
when the allocation ended are ``cancelled`` too.

.. _stat-interrupted:

interrupted
-----------

The job was running, or waiting to run, when the session was stopped by Ctrl-C or by
``--fail-fast``.

.. _stat-skipped:

skipped
-------

The job skipped itself: it raised ``canary.TestSkipped`` or exited with code ``80``.  A job that ``canary.directives.skipif`` excludes is left out when jobs are generated, and has no status.

.. _stat-diffed:

diffed
------

The job's output differs from what was expected: it raised ``canary.TestDiffed`` or exited with
code ``64``.

.. _stat-failed:

failed
------

The job raised ``canary.TestFailed``, or exited with a nonzero code that has no other meaning here.

.. _stat-timeout:

timeout
-------

The job ran past its :doc:`timeout </running/timeouts>`, or exited with code ``68``.

.. _stat-success:

success
-------

The job exited with code ``0``.

.. _stat-xfail:

xfail
-----

The job failed, as its test file :ref:`says it will <directive-xfail>`.

.. _stat-xdiff:

xdiff
-----

The job diffed, as its test file :ref:`says it will <directive-xdiff>`.

.. _stat-blocked:

blocked
-------

A job it depends on did not meet the condition the job set for it, so the job did not run.  By default
the condition is that the other job passed.  One that failed, diffed, timed out or was skipped then
blocks the jobs that depend on it.

.. _stat-categories:

Categories
----------

Each outcome belongs to a category: ``PASS``, ``FAIL``, ``ABORTED`` or ``NOTRUN``.  A job with no
result yet has the category ``NONE``.

.. list-table::
   :widths: 20 20 60
   :header-rows: 1

   * - Category
     - Outcome
     - Meaning
   * - ``PASS``
     - ``SUCCESS``
     - Job completed with exit code 0
   * - ``PASS``
     - ``XFAIL``
     - Job failed as expected (marked :ref:`xfail <directive-xfail>`)
   * - ``PASS``
     - ``XDIFF``
     - Job diffed as expected (marked :ref:`xdiff <directive-xdiff>`)
   * - ``PASS``
     - ``PASS_WITH_ERRORS``
     - Job passed, but something after it failed (a post-run hook
       raised); the reason says what.  Like ``XFAIL`` and ``XDIFF`` it counts as a pass
       (exit code 0), but ``canary status --group`` (and the API's ``/canary/status`` with ``group``)
       list it.  A job that did not pass keeps its outcome and
       gets the hook's error added to its reason.
   * - ``FAIL``
     - ``FAILED``
     - Job exited with a nonzero code
   * - ``FAIL``
     - ``DIFFED``
     - Job exited with the diff code (64)
   * - ``FAIL``
     - ``TIMEOUT``
     - Job exceeded its allowed run time
   * - ``FAIL``
     - ``ERROR``, ``BROKEN``, ``INVALID``
     - Canary could not run the job, its state is inconsistent, or its specification is invalid
   * - ``ABORTED``
     - ``CANCELLED``
     - Job was cancelled by the user, the session or the end of a Flux allocation
   * - ``ABORTED``
     - ``INTERRUPTED``
     - Job was interrupted by a signal
   * - ``NOTRUN``
     - ``SKIPPED``
     - Job skipped itself or exited with the skip code (80)
   * - ``NOTRUN``
     - ``BLOCKED``
     - Job could not run because a dependency did not meet its condition

The category is what summaries and reports group by.

A job's exit code sets its status; :ref:`job-exit-codes` lists the codes.
