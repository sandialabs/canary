.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-report:

User defined reports
====================

``canary`` ships report plugins for ``JUnit``, ``JSON``, ``HTML`` and ``Markdown``: ``canary junit``, ``canary json``, ``canary html`` and ``canary markdown``.  A plugin can add a report format in two ways:

* an ordinary command, added with ``canary_addcommand``, that loads the jobs from the workspace; and
* a ``canary_sessionfinish`` hook that writes the report from ``session.jobs`` when ``canary run`` finishes, enabled by a ``canary run`` option added with ``canary_addoption``.

The following writes a plain-text report both ways.  It is modeled on the ``canary_junit`` plugin.

.. code-block:: python

   import argparse
   from pathlib import Path

   import canary

   logger = canary.get_logger(__name__)


   def write_txt(jobs, output: Path) -> None:
       with open(output, "w") as fh:
           for job in jobs:
               fh.write("====\n")
               fh.write(f"Name: {job.name}\n")
               fh.write(f"Duration: {job.timekeeper.total():.2f} s\n")
               fh.write(f"Status: {job.status.outcome.name}\n")


   @canary.hookimpl
   def canary_addoption(parser: canary.Parser) -> None:
       parser.add_argument(
           "--txt",
           action="store_true",
           default=False,
           command="run",
           group="reports",
           help="Write a text report of this session's jobs to ./canary-report.txt",
       )


   @canary.hookimpl
   def canary_sessionfinish(session: canary.Session) -> None:
       if not canary.config.getoption("txt"):
           return
       try:
           write_txt(session.jobs, Path(canary.config.invocation_dir, "canary-report.txt"))
       except Exception:
           logger.exception("Failed to write the text report")


   @canary.hookimpl
   def canary_addcommand(parser: canary.Parser) -> None:
       parser.add_command(Txt())


   class Txt(canary.CanarySubcommand):
       name = "txt"
       description = "Write a text report of the latest result of every job in the workspace"

       def setup_parser(self, parser: canary.Parser) -> None:
           parser.add_argument("-o", "--output", default="canary-report.txt")

       def execute(self, args: argparse.Namespace) -> int:
           jobs = canary.Workspace.load().load_jobs()
           write_txt(jobs, Path(args.output).absolute())
           return 0

.. code-block:: console

   $ canary txt -o report.txt
   $ canary run --txt ./tests

``canary_sessionfinish`` runs only in the parent process, for a new session that was not interrupted.  An exception from one implementation is logged and does not change results or the exit code, but pluggy skips the implementations after it.  Catch and log your own errors.

``canary report`` was replaced by these commands.  Helpers for XML and JSON writers are available as ``canary.xmlsafe`` (``xml_safe``, ``cdata_nodes``, ``text_node``, ``set_attribute``, ``strip_ansi``) and ``canary.serialize``.
