.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _integrations-junit:

JUnit style reports
===================

Canary can generate `JUnit XML files <https://www.ibm.com/docs/en/developer-for-zos/16.0?topic=formats-junit-xml-format>`_ for a completed test session.  The JUnit XML report format is a standardized structure for representing the results of unit tests, commonly used in continuous integration and continuous deployment (CI/CD) pipelines. This format, which is based on XML (Extensible Markup Language), allows for the systematic recording of test outcomes, including details such as the number of tests run, passed, failed, and skipped, as well as specific error messages and stack traces for failed tests.

A JUnit report of the latest result of every job in the workspace can be generated with ``canary junit`` (default output ``junit.xml``).  ``canary run --junit`` writes ``junit.xml`` in the current directory when the session finishes:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "cwd": "examples", "ellipsis": 0}, {"args": "canary junit -o junit.xml", "cwd": "examples"}, {"args": "cat junit.xml", "cwd": "examples"}]

JUnit spec
----------

``canary`` supports the following tags and attributes:

.. code-block:: xml

    <?xml version="1.0" encoding="UTF-8"?>

    <!-- <testsuites> Usually the root element of a JUnit XML file.

    name        Name of the entire test run (default: Canary session)
    tests       Total number of tests in this file
    failures    Total number of failed tests in this file
    skipped     Total number of skipped tests in this file
    time        Aggregated time of all tests in this file in seconds
    timestamp   Date and time of when the test run was executed (in ISO 8601 format)
    -->

    <testsuites name="..." tests="..." failures="..." skipped="..." time="..." timestamp="...">

         <!-- <testsuite> A test suite represents tests in a common folder.

        name        Name of the test suite (folder name)
        tests       Total number of tests in this suite
        failures    Total number of failed tests in this suite
        skipped     Total number of skipped tests in this suite
        time        Aggregated time of all tests in this file in seconds
        timestamp   Date and time of when the test suite was executed (in ISO 8601 format)
        -->
        <testsuite name="..." time="...">
            <!-- <testcase> There are one or more test cases in a test suite.

            name        The name of this test case
            classname   The name of the parent folder (same as the suite's name)
            time        Execution time of the test in seconds
            file        Source code file of this test case
            -->
            <testcase name="..." classname="..." time="..." file="..."/>

            <!-- Test case that failed -->
            <testcase name="..." classname="..." time="..." file="...">

              <!-- <failure> The test failed. -->
              <failure message="..." type="..."> ... </failure>

              <!-- <system-out> Optional data written to standard out for the failed test case. -->
              <system-out> ... </system-out>
            </testcase>

            <!-- Test case that was skipped -->
            <testcase name="..." classname="..." time="..." file="...">

              <!-- <failure> The test failed. -->
              <skipped message="..."/>

            </testcase>
        </testsuite>
    </testsuites>
