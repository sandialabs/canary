.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _exit-codes:

Exit codes
==========

.. _job-exit-codes:

Exit codes of a job
-------------------

A job's exit code sets its status.  In Python, raise the exception in the table rather than
exiting with the code:

.. list-table::
   :widths: 20 30 50
   :header-rows: 1

   * - Exit code
     - Status
     - Exception
   * - ``0``
     - ``success``
     -
   * - ``64``
     - ``diffed``
     - ``canary.TestDiffed``
   * - ``65``
     - ``failed``
     - ``canary.TestFailed``
   * - ``68``
     - ``timeout``
     - ``canary.TestTimedOut``
   * - ``80``
     - ``skipped``
     - ``canary.TestSkipped``
   * - other nonzero
     - ``failed``
     -

``.vvt`` files read the same codes from ``vvtest_util.skip_exit_status`` and ``vvtest_util.diff_exit_status``.  vvtest's own skip code, ``63``, is a failure in Canary.

In a CTest test, every nonzero code is a failure unless the test's properties say otherwise; see
:doc:`/integrations/cmake/ctest`.

.. _run-exit-codes:

Exit codes of ``canary run``
----------------------------

``canary run`` exits with a code that says how the session went, and ``session.lock`` records
it.  The code is ``0`` when every job passed, now or in an earlier run, or did not run because it
was skipped or blocked.  Otherwise it is the sum of one number for each kind of job that did not pass:

======  ==============================================
Code    Jobs
======  ==============================================
``2``   ``diffed``
``4``   ``timeout``
``8``   ``failed``, ``error``, ``broken`` or ``invalid``
``16``  ``cancelled`` or ``interrupted``
``32``  did not finish
``64``  any other status
======  ==============================================

A session with failed jobs returns ``8``, whatever their number.  One with a failed job and a
timed-out job returns ``12``.  A session that reaches its own timeout returns the sum for its
jobs.

An odd code is about Canary, not the jobs, and is not a sum.  Every command uses these:

==============  ========================================================================
Code            Meaning
==============  ========================================================================
``1``           The session crashed, or a command could not finish its work; read stderr
``3``           A job, session, tag, file or workspace that you named does not exist,
                or Canary failed; read stderr
``5``           A usage or configuration error, such as a missing subcommand
``7``           No job was selected: nothing matched, or nothing that ``--only`` allows
``9``           An operation of Canary's own timed out
==============  ========================================================================

A code from ``128`` up is ``128`` plus the number of the signal that stopped Canary, such as
``130`` for Ctrl-C.  A script that looks for one kind of job in the code should do so only when
the code is even and below ``128``.
