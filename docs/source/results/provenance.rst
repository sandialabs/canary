.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-provenance:

Recording git provenance
========================

Canary can record the git commit and content hash of each job's file when the job
starts, so you can trace a result back to the source that produced it.  The record is
off by default.  Turn it on for one run with ``-p canary_git``, or for a project by adding
it to the ``plugins`` list in the configuration file:

.. code-block:: console

   canary -p canary_git run ./tests

.. code-block:: yaml

   plugins: [canary_git]

:Commands: :ref:`canary query <canary-query>`
:See also: :doc:`/results/measurements`, :doc:`/results/query`

What is recorded
----------------

When the job's file is tracked by git, the job gets a ``file`` record authored by
``canary_git``:

.. code-block:: json

   {
     "id": "...",
     "author": "canary_git",
     "date": "2026-11-28T12:37:00-07:00",
     "kind": "file",
     "record": {
       "commit": "1cb2f00...",
       "dirty": false,
       "root": "/path/to/repo",
       "path": "tests/foo.pyt",
       "sha256": "9f86d08..."
     }
   }

``commit``
   ``HEAD`` of the repository that contains the test file.
``dirty``
   ``true`` if the test file, staged or not, differs from ``HEAD``.  Changes to other
   files in the repository do not count.
``root``
   The repository's top-level directory.
``path``
   The test file's path relative to ``root``.
``sha256``
   The SHA-256 of the test file's content when the job started.

Read it back
------------

The record is saved with the job's other records (see :doc:`/results/measurements`):

.. code-block:: console

   canary query -j JOB_ID records

To find the jobs a given commit produced, read the records of every job and filter them:

.. code-block:: console

   canary status --json --outcome all --full-ids | jq -r '.[].id' | canary query -j - records \
     | jq -r 'to_entries[] | select(any(.value[]; .kind == "file" and ((.record.commit // "") | startswith("1cb2f00")))) | .key'

Limitations
-----------

- Canary records nothing when the test file is not tracked, the repository has no
  commits, ``git`` is not on ``PATH``, or a git command fails or takes longer than 10
  seconds.  A missing record never changes a job's status.
- Canary checks the file where the job runs.  In scheduler batches, ``git`` and the
  source tree must be available on the compute node.
- Only the test file is checked.  For CMake jobs the test file is the generated
  ``CTestTestfile.cmake`` in the build tree, which is usually not tracked.
