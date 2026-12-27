.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-runhook:

Replaying hooks on stored results
=================================

When you are writing a ``canary_runtest_finish`` hook in a ``canaryconf.py``, you do
not want to rerun the jobs each time you change it.  ``canary runhook`` loads jobs from
stored results and calls the hook for each one, so you can iterate on the hook alone.

:Commands: :ref:`canary runhook <canary-runhook>`
:See also: :doc:`/writing/canaryconf`, :doc:`/results/measurements`

Replay the finish hook
----------------------

.. code-block:: console

   canary runhook canary_runtest_finish

With no other arguments this replays the hook for every job in the latest session.
``canary runhook canary_session_finish`` replays the session hook the same way.

``runhook`` does not run the job's script.  The hook runs in the job's execution
directory, as it does during a run, so a hook that reads the job's output files finds
them.  Measurements and notes the hook adds are saved with the job's run.  A hook that
raises does not change the job's status, but ``canary runhook`` then exits with a nonzero
code.

Choose which jobs
-----------------

``-k`` and ``--only`` narrow the jobs, with the same meaning as in ``canary run``
(see :doc:`/running/rerun`).  Unlike ``canary run``, ``--only`` defaults to ``all`` here.

.. code-block:: console

   canary runhook canary_runtest_finish --only failed -k accuracy

Name jobs with ``-j`` (an ID prefix or a name; repeatable, and ``-j -`` reads IDs from
stdin), or by a path in the view or a selection tag:

.. code-block:: console

   canary runhook canary_runtest_finish -j a1b2c3d
   canary runhook canary_runtest_finish TestResults/fail
   canary runhook canary_runtest_finish smoke

A named job's hook is replayed on its latest run.  ``-s`` picks a session's runs instead,
by name, prefix or ``LATEST``: alone, every job of that session; with ``-j``, those jobs'
runs in it.

.. code-block:: console

   canary runhook canary_runtest_finish -s 2026-11-04T11-34
   canary runhook canary_runtest_finish -j a1b2c3d -s 2026-11-04T11-34
