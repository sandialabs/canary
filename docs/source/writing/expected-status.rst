.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-xstatus:

Marking a test expected to diff or fail
=======================================

The :func:`~canary_pyt.directives.xdiff` and :func:`~canary_pyt.directives.xfail`
directives mark tests that you expect to diff or to fail.  Use them for a known bug
or for a platform where a result is known to differ, so that the run still reports a
clean result while the problem is open, and so that the day the test starts to pass
you are told.

:Directives: :func:`~canary_pyt.directives.xdiff`, :func:`~canary_pyt.directives.xfail`
:See also: :doc:`/concepts/status`, :doc:`/writing/rebaseline`

How a job reports a result
--------------------------

A job's exit code sets its status.  ``0`` is a pass, ``64`` is a diff, and any other
non-zero code is a failure.  Instead of choosing the code yourself, raise one of the
exceptions in the ``canary`` module, which the job's exit turns into the right code
and uses as the status reason:

* ``canary.TestDiffed``, for output that differs from what was expected
* ``canary.TestFailed``, for an explicit failure
* ``canary.TestSkipped``, to skip the job
* ``canary.TestTimedOut``, for a job that runs out of time

The message passed to the exception becomes the job's status reason.  For any other
non-zero exit, Canary uses the first error it finds in the job's log: the exception line
of a traceback, a known error such as ``command not found``, or the first line
starting with ``ERROR:`` or ``error:``.

Expecting a diff
----------------

For example, the following test is expected to :ref:`diff <stat-diffed>`:

.. literalinclude:: /examples/expected_status/xdiff.pyt
    :language: python

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./expected_status/xdiff.pyt", "cwd": "examples"}]

The status is :ref:`stat-xdiff`, which counts as a successful outcome.

Expecting a failure
-------------------

``xfail`` does the same for a failure.  A job marked ``xfail`` whose exit code is
non-zero gets the status :ref:`stat-xfail`, which is also a success.

If a job marked to :ref:`diff <stat-diffed>` or :ref:`fail <stat-failed>` does not,
the job is considered a failure.  There is no separate "unexpected pass" status:

.. literalinclude:: /examples/expected_status/xfail-fail.pyt
    :language: python

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./expected_status/xfail-fail.pyt", "returns": 8, "cwd": "examples"}]

Specifying a nonzero exit code
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

If you expect a particular exit code, use ``canary_pyt.directives.xfail(code=N)``.
Any other exit code, including ``0``, is then a failure.  Without ``code``, any
non-zero exit code is expected.

.. literalinclude:: /examples/expected_status/xfail-code.pyt
    :language: python

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./expected_status/xfail-code.pyt", "returns": 0, "cwd": "examples"}]

Expecting a result in some runs only
------------------------------------

Both directives take ``when``, so a result can be expected on one platform or for
some parameters only (see :ref:`pyt-when`):

.. code-block:: python

   canary_pyt.directives.xfail(when="platforms=darwin")
   canary_pyt.directives.xdiff(when="parameters='cpus>4'")

A file can have one expected status for a job.  When several calls apply, the last
one wins.
