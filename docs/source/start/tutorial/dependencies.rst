.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-dependencies:

4. Dependencies between tests
=============================

A test can depend on other tests, for example to analyze what they produced.
Canary runs a job only after its dependencies finish. The job can read their
names, parameters, status and working directories.

Depend on another test
----------------------

:func:`canary_pyt.directives.depends_on` names the test to wait for:

.. literalinclude:: /examples/dependencies/basic/depends_on_a.pyt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./dependencies/basic", "cwd": "examples"}]

Run on failure, or always
-------------------------

By default a job runs only if its dependencies pass. To change that, give the
dependency as a mapping with ``when``. ``"on_failure"`` runs the job only if the
dependency failed, ``"always"`` runs it whatever the dependency's result, and an
outcome name such as ``"diffed"`` runs it on just that outcome:

.. literalinclude:: /examples/dependencies/result/depends_on_willfail.pyt
   :language: python
   :lines: 5-

``willfail`` fails, so the session's exit code is non-zero even though
``depends_on_willfail`` passes:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./dependencies/result", "returns": 8, "cwd": "examples"}]

Depend on one parameterization
------------------------------

Name a parameter value to depend on just that job. ``lunch`` depends only on
the ``dish=spam`` job of ``breakfast``:

.. literalinclude:: /examples/dependencies/parameter/lunch.pyt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./dependencies/parameter", "cwd": "examples"}]

Names may contain glob patterns, such as ``"ingredients.*"``. ``canary find
-g`` prints the dependency graph without running anything:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -k 'not kitchen_sink' -g ./dependencies/multi", "cwd": "examples"}]

Analyze all parameterizations together
--------------------------------------

:func:`canary_pyt.directives.aggregate` adds one more job that depends on every
parameterized job of the file. Here the same script both runs each case and,
as the aggregate job (a :class:`canary.TestMultiInstance`), checks them all:

.. literalinclude:: /examples/aggregate/parameter_study.pyt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./aggregate/parameter_study.pyt", "cwd": "examples"}]

See also
--------

* :doc:`/writing/dependencies` for every dependency form.
* :doc:`/writing/aggregate` for the execute-and-analyze pattern.
