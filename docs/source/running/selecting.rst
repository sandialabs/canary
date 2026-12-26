.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-select:

Adding and tagging jobs
=======================

``canary add`` adds jobs to the workspace without running them, and ``canary tag`` gives a name to
some of them.  ``canary run`` then runs the whole workspace, or a tag, without scanning the test
files again.

:Commands: :ref:`canary add <canary-add>`, :ref:`canary tag <canary-tag>`, :ref:`canary run <canary-run>`
:See also: :doc:`/running/finding-tests`, :doc:`/concepts/workspaces`

Add, then run
-------------

.. code-block:: console

   canary add -k fast ./tests
   canary run

``canary add`` takes the same paths and filters as ``canary run`` (see
:doc:`/running/finding-tests`).  It adds the jobs that the filters keep, and the jobs they depend
on.  If there is no workspace, it makes one in the current directory.

``canary run`` without a path runs every job in the workspace whose latest result is not a pass.  Run
it again after a fix, and only what still fails runs.  ``--only`` chooses a different set (see
:doc:`/running/rerun`).

Each ``canary add`` adds to what is there, and so does ``canary run PATH``.  For an unrelated set of
jobs, use another directory, or start over with ``canary init -w``.

When a test file is deleted
~~~~~~~~~~~~~~~~~~~~~~~~~~~

A job whose test file is gone stays in the workspace with its results, and ``canary status`` still
shows it, but it does not run.  Canary notices when ``canary add`` scans the file's directory, or
when a run would include the job.  If the file comes back, add it again.

This happens only when the file is gone.  A job that ``canary add`` does not make with other ``-o``
options still runs.

Tag jobs
--------

.. code-block:: console

   canary add ./tests
   canary tag unit ./tests/unit
   canary tag coarse ./tests/mesh.pyt::mesh.h=0.1
   canary tag -k fast fast_unit ./tests/unit
   canary tag -k fast -k nightly fast_nightly
   canary tag -p 'gpus>0' gpu_tests
   canary run fast_unit

``canary tag TAG`` tags the jobs you name, those that pass its filters, or both.  Name jobs by path,
``file::job``, job ID, a testpaths file (``-f``) or other tags.  To tag every job under the current
directory, use ``canary tag TAG .``; ``canary tag TAG`` alone is an error.  ``canary run TAG`` runs the jobs of the tag that have not passed.

Rules for what a tag holds:

* The jobs must be in the workspace already.  A path with none is an error.
* A path also brings the jobs that its jobs depend on.  A job ID or a tag does not.
* A job that a filter leaves out takes with it the jobs that depend on it.

A tag's name has letters, digits, ``_`` and ``.``.

A tag or job wins over a file or directory of the same name, so write ``./name`` for
the path.  ``canary add``, ``canary find`` and ``canary run -w`` take only paths, and there the
path wins.

See the tags
~~~~~~~~~~~~

``canary tag`` alone lists the tags, with the number of jobs in each, when it was made, and the command
that made it:

.. code-block:: console

   $ canary tag
   TAG           TESTS  CREATED           MADE BY                                     MESSAGE
   fast_nightly  12     2026-12-16 16:32  canary tag -k fast -k nightly fast_nightly
   gpu_tests     4      2026-12-16 16:33  canary tag -p 'gpus>0' gpu_tests            All pass on the A100s

``canary info -t TAG`` lists the jobs of a tag.

Say what a tag is for
---------------------

``-m MESSAGE`` gives a tag a message, when it is made or later:

.. code-block:: console

   canary tag -m 'Reproduce the published result' baseline ./baseline
   canary run baseline
   canary tag -m 'Within 2% at every mesh' baseline

A tag has one message, and a new one replaces it.  ``canary tag`` shows its first line.
``canary info -t TAG`` shows all of it, with its author and date.

Combine tags
------------

Combine tags with ``or``, ``and``, ``not`` and parentheses, as ``-k`` combines keywords:

.. code-block:: console

   canary run nightly or aria               # the jobs with either tag
   canary run nightly and not long          # the nightly jobs that are not long
   canary run '(nightly or aria) and not long'

``not A`` alone is every job in the workspace without the tag ``A``.  Parentheses need quotes, and the
words do not.  Two tags without an operator between them are an error.

To keep a combination, tag it: ``canary tag nightly_short nightly and not long``.

.. _result-tags:

Name jobs by result
-------------------

Canary keeps a tag for each outcome (``FAILED``, ``DIFFED``, ``TIMEOUT``, ``BLOCKED`` and so on), with
the jobs whose latest result it is.  ``STALE`` holds the :ref:`stale <rerun-stale>` jobs.  They
combine with your own tags:

.. code-block:: console

   canary run FAILED
   canary run FAILED or BLOCKED
   canary run nightly and STALE

These run their jobs even if they passed.  You cannot use the names for tags of your own, but you
can keep the jobs of one: ``canary tag broken FAILED`` tags those that fail now.

Re-tag or delete a tag
----------------------

A tag is a fixed set of jobs, as a git tag is a fixed commit.  Jobs you add later are not in it, even
if they would pass its filters.  Make the tag again with ``--force`` to include them:

.. code-block:: console

   canary tag --force -k fast fast
   canary tag --delete obsolete_tag

Deleting a tag leaves its jobs in the workspace.  To rename a tag, make the new
tag from the old one, then delete the old one:

.. code-block:: console

   canary tag new_tag old_tag
   canary tag --delete old_tag

The message is not copied, nor are jobs that cannot run, such as those whose file is gone.  An
:doc:`epic </concepts/epics>` that holds ``old_tag`` does not get ``new_tag``: add it with ``canary epic
add``, and remove ``old_tag`` with ``canary epic rm``.

Deprecated commands
-------------------

These still work, with a warning, and will be removed in January 2028.

``canary select TAG PATH``
   Use ``canary add PATH``, then ``canary tag TAG PATH``.
``canary collect PATH``
   Use ``canary add PATH``.
