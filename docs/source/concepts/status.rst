.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-status:

Test statuses
=============

A job's status is the outcome of its last run:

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
running at that moment end ``timeout``.

.. _stat-interrupted:

interrupted
-----------

The job was running, or waiting to run, when the session was stopped by Ctrl-C or by
``--fail-fast``.

.. _stat-skipped:

skipped
-------

The job skipped itself: it raised ``canary.TestSkipped`` or exited with code ``80``.  A job that ``canary_pyt.directives.skipif`` excludes is left out when jobs are generated, and has no status.

.. admonition:: Tip

   In Python, raise ``canary.TestSkipped`` rather than exiting with ``80`` yourself.

.. _stat-diffed:

diffed
------

A test diffs if it exits with code ``64``.

.. admonition:: Tip

   In Python, raise ``canary.TestDiffed`` rather than exiting with ``64`` yourself.

.. _stat-failed:

failed
------

A test fails if it exits with any nonzero code not described here.  Exit code ``65`` is the code ``canary.TestFailed`` uses.

.. admonition:: Tip

   To mark a test as failed explicitly, raise ``canary.TestFailed``.

.. _stat-timeout:

timeout
-------

The test case exceeded its allowed run time, or exited with code ``68``.

.. _stat-success:

success
-------

A test is considered successfully passed if it exits with a ``0`` exit code.

.. _stat-xfail:

xfail
-----

The test case is marked as :ref:`expected to fail<directive-xfail>`

.. _stat-xdiff:

xdiff
-----

The test case is marked as :ref:`expected to diff<directive-xdiff>`

.. _stat-blocked:

blocked
-------

A test case that was expected to run was not run.  A job is ``blocked`` when a dependency did not meet the condition the job set for it.  By default that condition is that the dependency passed, so a dependency that failed, diffed, timed out, or was skipped blocks its dependents.

.. _stat-categories:

Two-level status model
----------------------

Internally, ``canary`` represents each status using two levels:

- **Category** — high-level result: ``PASS``, ``FAIL``, ``ABORTED``, ``NOTRUN``, or
  ``NONE`` (no result yet)
- **Outcome** — specific result that maps to the user-visible status names above

.. list-table:: Category / Outcome mapping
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
     - Job was cancelled by the user or the session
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

Exit codes
----------

A job's exit code sets its status.  Canary's own codes are the integer values of the outcomes:

.. list-table::
   :widths: 15 85
   :header-rows: 1

   * - Exit code
     - Status
   * - ``0``
     - ``success``
   * - ``64``
     - ``diffed``; raise ``canary.TestDiffed``
   * - ``65``
     - ``failed``; raise ``canary.TestFailed``
   * - ``68``
     - ``timeout``
   * - ``80``
     - ``skipped``; raise ``canary.TestSkipped``
   * - other non-zero
     - ``failed``

``.vvt`` files read the same codes from ``vvtest_util.skip_exit_status`` and ``vvtest_util.diff_exit_status``.  vvtest's own skip code, ``63``, is a failure in Canary.
