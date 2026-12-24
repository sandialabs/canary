.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _running-testpaths:

Running a list of paths
=======================

A testpaths file lists what to run, so that a set of jobs chosen by hand, or by another
program, can be run again and kept in version control.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary add <canary-add>`, :ref:`canary find <canary-find>`
:See also: :doc:`/running/run`, :doc:`/running/selecting`

The file is JSON or YAML.  This one, ``tests.json`` in the examples, names two files:

.. literalinclude:: /examples/tests.json
    :language: json

Pass it with ``-f``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -f tests.json", "cwd": "examples"}]

Contents of the file
--------------------

.. code-block:: yaml

    description: Tests of the mesh reader
    testpaths:
    - root: src/tests
      paths:
      - mesh/read.pyt
      - mesh/large
      - mesh/write*.pyt
      - mesh/convert.pyt::convert.n=4

``root``
   A directory that holds the test files.  A relative one is relative to the file's own directory.
``paths``
   Files, directories or glob patterns below ``root``.  A file can have a
   :ref:`selector <run-case-selectors>` for some of its jobs.  Without ``paths``, all of
   ``root`` is searched.
``description``
   Optional: how the list was made.

Every root and path must exist.  If any does not, Canary lists all that are missing and runs
nothing.

Making a file from a filter
---------------------------

``canary find --testpaths`` writes a file that names each job it finds:

.. code-block:: console

   canary find --testpaths -k fast .
   canary run -f testpaths.json
