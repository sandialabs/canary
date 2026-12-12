.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-report:

Adding a report
===============

Canary writes JUnit, JSON, HTML, and Markdown reports with ``canary junit``, ``canary
json``, ``canary html`` and ``canary markdown``, and each can also be written when
``canary run`` ends (``--junit``, ``--json``, ``--html``, ``--markdown``).  A plugin
adds a format the same two ways: a command that reports the latest result of every job
in the workspace, and a ``canary_sessionfinish`` hook that reports the jobs of the
session that just ran, switched on by a ``canary run`` option.

This plugin writes a CSV report both ways:

.. literalinclude:: /automation/extending/examples/csv_report.py
   :language: python
   :caption: csv_report.py
   :lines: 5-

Run the command on existing results, or ask ``canary run`` for the report:

.. doc-run::
   :before_script: [{"args": "cp -R ${doc_source_dir}/examples ."}, {"args": "canary -p examples/csv_report.py run --csv examples/study"}]
   :script: [{"args": "cat canary.csv"}, {"args": "canary -p examples/csv_report.py csv -o report.csv"}, {"args": "cat report.csv"}]

Each job has ``name``, ``status``, ``timekeeper.total()`` (seconds), ``measurements.data``
(a dict of name to value), and ``spec.artifacts``.

``canary_sessionfinish`` runs only in the process that started the session, and only for
a new session that was not interrupted.  If one implementation raises, Canary logs the
error and the results and exit code do not change, but the implementations after it do
not run.  Catch and log your own errors, as ``csv_report.py`` does.

For XML and JSON writers, ``canary.xmlsafe`` (``xml_safe``, ``cdata_nodes``,
``text_node``, ``set_attribute``, ``strip_ansi``) and ``canary.serialize`` are available.
``canary cdash`` and ``canary gitlab-mr`` are ordinary commands of the first kind.

See also
--------

* :doc:`/reports/index` for the report formats Canary writes.
* :doc:`/developer/plugins/reporters` for writing a reporter in detail.
