.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _reporting-junit:
.. _integrations-junit:

JUnit report
============

``canary junit`` writes the latest result of every job in the workspace as a `JUnit XML <https://www.ibm.com/docs/en/developer-for-zos/16.0?topic=formats-junit-xml-format>`_ file, the format that CI systems read to show test results.

:Commands: :ref:`canary junit <canary-junit>`, :ref:`canary run <canary-run>`
:Environment: ``CANARY_JUNIT_MAX_OUTPUT``
:See also: :doc:`/reports/json`, :doc:`/integrations/gitlab/index`

The default output is ``junit.xml``; ``-o FILE`` names another path.  ``canary run --junit`` writes ``./junit.xml`` when the session finishes:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "cwd": "examples", "ellipsis": 0}, {"args": "canary junit -o junit.xml", "cwd": "examples"}, {"args": "cat junit.xml", "cwd": "examples"}]

Contents of the report
----------------------

The root ``testsuites`` element is named ``Canary Session``.  Under GitLab CI it is named ``Merge Request N`` in a merge request pipeline (from ``CI_MERGE_REQUEST_IID``) and after the CI job otherwise (``CI_JOB_NAME``, with ``:`` replaced by a space).

Each ``testsuite`` holds the jobs whose test files are in one directory.  Its name is the name of that directory, or the job's ``classname`` attribute if the job sets one.  ``testsuites`` and ``testsuite`` carry the same attributes:

``tests``, ``failures``, ``skipped``
   The number of jobs, jobs that failed (including ``timeout``, ``diffed``, ``cancelled`` and ``interrupted``), and jobs that were skipped.

``errors``
   The number of jobs that have not finished and have no result yet.

``time``, ``timestamp``
   Seconds from the first job's start to the last job's end, and the first start in ISO 8601 form (``NA`` if no job ran).

Each ``testcase`` has the attributes ``name`` (the job's display name), ``classname`` (the suite name), ``time`` (seconds the job ran), and ``file`` (the test file's path).  A job counted in ``failures`` adds ``failure`` with ``type`` set to its outcome and ``message`` set to the outcome and reason, and ``system-out`` with the job's output.  A job that was skipped adds ``skipped`` with the reason as its message:

.. code-block:: xml

   <testsuite name="basic" tests="2" errors="0" skipped="0" failures="1" time="0.9" timestamp="2026-12-12T14:47:39">
     <testcase name="first" classname="basic" time="0.65" file="basic/first.pyt"/>
     <testcase name="bad" classname="basic" time="0.25" file="basic/bad.pyt">
       <failure message="FAILED: Test exited with exit code = 1" type="FAILED"/>
       <system-out><![CDATA[ ... ]]></system-out>
     </testcase>
   </testsuite>

``CANARY_JUNIT_MAX_OUTPUT`` limits the number of characters of output embedded for each job.
