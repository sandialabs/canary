.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-reporters:

Reporters
=========

A reporter writes Canary's execution data in another format or sends it to another system.  A reporter is an ordinary plugin.  It has two parts, and a plugin can provide either or both:

- a command that reports the latest result of every job in the workspace, and
- a ``canary_sessionfinish`` hook that reports the jobs of the session that just ran.

``src/canary_junit/__init__.py`` is the reference implementation.

Built-in Reporters
------------------

These plugins are loaded by default.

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

The ``canary run`` options write to the directory ``canary`` was invoked from, under the default name.  Use the commands for another path.  ``canary html --serve`` serves an existing report from a local HTTP server instead of writing one.  ``canary cdash`` and ``canary gitlab-mr`` are also ordinary commands.

Report Command
--------------

Add the command with ``canary_addcommand`` and a ``canary.CanarySubcommand`` subclass.  Load the jobs from the workspace:

.. code-block:: python

   import argparse
   from pathlib import Path

   import canary

   @canary.hookimpl
   def canary_addcommand(parser: canary.Parser) -> None:
       parser.add_command(Csv())


   class Csv(canary.CanarySubcommand):
       name = "csv"
       group = "reporting"
       description = "Write a CSV report of the latest result of every job"

       def setup_parser(self, parser: canary.Parser) -> None:
           parser.add_argument("-o", "--output", default="canary.csv")

       def execute(self, args: argparse.Namespace) -> int:
           jobs = canary.Workspace.load().load_jobs()  # latest result of each job
           with open(Path(args.output), "w") as fh:
               fh.write("name,status,duration\n")
               for job in jobs:
                   fh.write(f"{job.name},{job.status.outcome.name},{job.timekeeper.total()}\n")
           return 0

.. code-block:: console

   $ canary csv -h
   $ canary csv -o report.csv

Report at the End of a Session
------------------------------

Write the report from ``canary_sessionfinish`` and gate it with an option of your own.  Add the option to the ``reports`` group of ``canary run``:

.. code-block:: python

   logger = canary.get_logger(__name__)

   @canary.hookimpl
   def canary_addoption(parser: canary.Parser) -> None:
       parser.add_argument(
           "--csv",
           action="store_true",
           default=False,
           command="run",
           group="reports",
           help="Write a CSV report of this session's jobs to ./canary.csv",
       )

   @canary.hookimpl
   def canary_sessionfinish(session: canary.Session) -> None:
       if not canary.config.getoption("csv"):
           return
       try:
           write_csv(session.jobs, Path(canary.config.invocation_dir, "canary.csv"))
       except Exception:
           logger.exception("Failed to write the CSV report")

``canary_sessionfinish`` runs only in the parent process, for a new session that was not interrupted.  An exception from one implementation is logged and does not change results or the exit code.  Pluggy skips the implementations after it, so catch and log your own errors.

``canary_runtests_finish`` still runs before ``canary_sessionfinish``.  Use it for executor-level teardown, not for reports.

Session and Job Data
--------------------

.. code-block:: python

   for job in jobs:
       name = job.name
       status = job.status
       duration = job.timekeeper.total()
       measurements = job.measurements.data  # a dict of name -> value
       artifacts = job.spec.artifacts

Writer Helpers
--------------

- ``canary.xmlsafe``: ``xml_safe``, ``cdata_nodes``, ``text_node``, ``set_attribute`` and ``strip_ansi`` for XML writers.
- ``canary.serialize(obj)``: expand an object to JSON primitives using its ``__serialize__`` method.

Best Practices
--------------

- Use standard formats where possible.
- Validate output paths and report file errors with a clear message.
- Stream large outputs.
- In ``canary_sessionfinish``, catch and log errors.

Troubleshooting
---------------

**Command not found**: Ensure the plugin is loaded and ``canary_addcommand`` is implemented.

**No file after** ``canary run``: Check that the run option was passed.  The hook does not run for an interrupted session or in a nested process.

See Also
--------

- :doc:`plugins`: Plugin registration
- :doc:`hooks`: Session hooks
- :doc:`../user/reporting`: Result data structure
- :doc:`../user/extending.report`: User defined reports
