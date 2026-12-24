.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-report:

Adding a report
===============

Canary writes JUnit, JSON, HTML, and Markdown reports with ``canary junit``, ``canary
json``, ``canary html`` and ``canary markdown``, and each can also be written when
``canary run`` ends (``--junit``, ``--json``, ``--html``, ``--markdown``).  A plugin
adds a format the same two ways: a command that reports the latest result of every job
in the workspace, and a ``canary_session_finish`` hook that reports the jobs of the
session that just ran, switched on by a ``canary run`` option.

:See also: :doc:`/reports/index`, :doc:`/developer/plugins/reporters`, :doc:`/automation/extending/commands`

This plugin writes a CSV report both ways:

.. literalinclude:: /examples/plugins/csv_report.py
   :language: python
   :caption: csv_report.py
   :lines: 5-

Run the command on existing results, or ask ``canary run`` for the report:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary -p examples/plugins/csv_report.py run --csv examples/canaryconf/study"}]
   :script: [{"args": "cat canary.csv"}, {"args": "canary -p examples/plugins/csv_report.py csv -o report.csv"}, {"args": "cat report.csv"}]

``canary_session_finish`` runs only in the process that started the session, and only for a new
session that was not interrupted.  An error it raises does not change the results or the exit
code, but the hooks after it do not run, so catch and log your own errors, as ``csv_report.py``
does.  :doc:`/developer/plugins/reporters` describes the data a job holds and the helpers for
writing XML and JSON.
