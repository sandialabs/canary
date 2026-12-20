.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-status:

Test statuses
=============

Tests can receive one of the following statuses:

.. hlist::
   :columns: 4

   * :ref:`stat-pending`
   * :ref:`stat-ready`
   * :ref:`stat-running`
   * :ref:`stat-success`
   * :ref:`stat-xfail`
   * :ref:`stat-xdiff`
   * :ref:`stat-failed`
   * :ref:`stat-diffed`
   * :ref:`stat-timeout`
   * :ref:`stat-blocked`
   * :ref:`stat-skipped`
   * :ref:`stat-cancelled`

.. _stat-pending:

pending
-------

The test case is waiting for one or more dependencies.

.. _stat-ready:

ready
-----

The test case is ready to run.

.. _stat-running:

running
-------

The test case is currently running.

.. _stat-cancelled:

cancelled
---------

The test case was cancelled while running (usually by a keyboard interrupt).

.. _stat-skipped:

skipped
-------

The test case did not run because the test skipped itself (for example with ``canary_pyt.directives.skipif``) or exited with code ``80``.

.. admonition:: Tip

   Don't write the code ``80`` yourself.  Exit with ``canary.skip_exit_status`` or raise ``canary.TestSkipped``.

.. _stat-diffed:

diffed
------

A test diffs if it exits with code ``64``.

.. admonition:: Tip

   Don't write the code ``64`` yourself.  Instead, exit with ``canary.diff_exit_status`` or raise a ``canary.TestDiffed`` exception.

.. _stat-failed:

failed
------

A test fails if it exits with any nonzero code not described here.  Exit code ``65`` is the code ``canary.fail_exit_status`` and ``canary.TestFailed`` use.

.. admonition:: Tip

   To explicitly mark a test as failed, exit with ``canary.fail_exit_status`` or raise a ``canary.TestFailed`` exception.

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

A test case that was expected to run was not run.  A job is ``blocked`` when a dependency did not meet the condition the job set for it.  By default that condition is that the dependency passed, so a dependency that failed, diffed, timed out, or was skipped blocks its dependents.  A session stopped early also leaves jobs ``blocked``.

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
     - ``diffed``; use ``canary.diff_exit_status`` or raise ``canary.TestDiffed``
   * - ``65``
     - ``failed``; use ``canary.fail_exit_status`` or raise ``canary.TestFailed``
   * - ``68``
     - ``timeout``
   * - ``80``
     - ``skipped``; use ``canary.skip_exit_status`` or raise ``canary.TestSkipped``
   * - other non-zero
     - ``failed``

``.vvt`` files read the same codes from ``vvtest_util.skip_exit_status`` and ``vvtest_util.diff_exit_status``.  vvtest's own skip code, ``63``, is a failure in Canary.
