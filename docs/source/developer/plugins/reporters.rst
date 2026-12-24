.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-reporters:

Reporters
=========

A reporter writes Canary's results in another format or sends them to another system.
It is an ordinary plugin with either or both of:

* a command that reports the latest result of every job in the workspace, and
* a ``canary_session_finish`` hook that reports the jobs of the session that just ran.

:doc:`/automation/extending/reports` has a complete reporter that does both, and
``src/canary_junit/__init__.py`` is the one behind ``canary junit``.

Built-in reporters
------------------

.. list-table::
   :header-rows: 1

   * - Command
     - ``canary run`` option
     - Default output
   * - ``canary junit [-o FILE]``
     - ``--junit``
     - ``junit.xml``
   * - ``canary json [-o FILE]``
     - ``--json``
     - ``canary.json``
   * - ``canary markdown [-o DIR]``
     - ``--markdown``
     - ``MARKDOWN/``
   * - ``canary html [-o DIR] [--serve]``
     - ``--html``
     - ``HTML/``

The ``canary run`` options write to the directory ``canary`` was invoked from, under the
default name.  ``canary html --serve`` serves an existing report from a local HTTP server
instead of writing one.  ``canary cdash`` and ``canary gitlab-mr`` are commands of the
first kind.

The command
-----------

Register it with ``canary_addcommand`` and a ``canary.CanarySubcommand`` (see
:doc:`/developer/plugins/commands`).  ``canary.Workspace.load().load_jobs()`` returns
the latest result of each job.  Setting ``group = "reporting"`` lists the command with
the other reporters in ``canary --help``.

The session hook
----------------

Write the report from ``canary_session_finish`` and gate it with an option you add to the
``reports`` group of ``canary run``: ``parser.add_argument("--csv", ..., command="run",
group="reports")``.  The hook runs only in the parent process, for a new session that was
not interrupted.  An exception from one implementation is logged and does not change
results or the exit code, but pluggy skips the implementations after it, so catch and log
your own errors.

``canary_runtests_finish`` still runs before ``canary_session_finish``.  Use it for
teardown in the process that ran the jobs, not for reports.

Job data
--------

.. code-block:: python

   for job in jobs:
       name = job.name
       status = job.status
       duration = job.timekeeper.total()
       measurements = job.measurements.data   # a dict of name -> value
       artifacts = job.spec.artifacts

Writer helpers
--------------

``canary.xmlsafe``
   ``xml_safe``, ``cdata_nodes``, ``text_node``, ``set_attribute`` and ``strip_ansi``,
   for XML writers.

``canary.serialize(obj)``
   Expands an object to JSON primitives using its ``__serialize__`` method.

If the command is not found, the plugin is not loaded or does not implement
``canary_addcommand``.  If ``canary run`` writes no file, check that the option was
passed; the hook does not run for an interrupted session or in a session a batch launched.

See also
--------

* :doc:`/automation/extending/reports` for a complete reporter.
* :doc:`/reports/index` for the report formats.
* :doc:`/developer/plugins/hooks` for the session hooks.
