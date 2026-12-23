.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-select:

Adding and tagging tests
========================

``canary add`` adds the tests that match its filters to the workspace, and a bare
``canary run`` runs the workspace's tests that have not passed.  ``canary tag TAG`` names
a subset of the workspace's tests, and ``canary run TAG`` runs that subset.

:Commands: :ref:`canary add <canary-add>`, :ref:`canary tag <canary-tag>`,
   :ref:`canary run <canary-run>`
:See also: :doc:`/running/finding-tests`, :doc:`/concepts/workspaces`

Add, then run
-------------

Give ``canary add`` the pathspecs and filters ``canary run`` takes.  It finds the
tests under the paths and stores the ones the filters keep, with the tests they depend
on, in the workspace.  It creates the workspace in the current directory if there is
none.  Then run them:

.. code-block:: console

   canary add -k fast ./tests
   canary run

The filters are those of :doc:`/running/finding-tests`: ``-k``, ``-p``, ``--owner``,
``--regex``, and ``-o``.  ``-f FILE`` reads the paths from a testpaths file
(``canary help --pathfile``).  A ``file::case`` item adds only that case.

A bare ``canary run`` runs every test in the workspace whose latest result is not a pass,
so running it again after a fix reruns only what still fails.  ``--only`` chooses a
different set (:doc:`/running/rerun`).

Each ``canary add`` adds to the workspace; it does not replace what an earlier one
added.  ``canary run PATH`` with filters adds the tests it runs in the same way.
Start over in a new workspace (``canary init -w``, or another directory) for an
unrelated set.

A test whose file has been deleted is masked as stale (``stale: a.pyt no longer
exists``) when an ``add`` scans its directory, or when a ``run`` would run it.  It
keeps its results and shows in ``canary status``, but never runs; if the file comes
back, adding it again unmasks it.  A test whose file exists is never stale, though an
``add`` with other ``-o`` options may not generate it.

Tag tests
---------

``canary tag TAG`` names the workspace's tests in a pathspec, those that match its
filters, or both.  The pathspec is that of ``canary run``: paths, ``file::case``, ``-f
FILE``, job IDs, or an expression of tags.

.. code-block:: console

   canary add ./tests
   canary tag unit ./tests/unit
   canary tag coarse ./tests/mesh.pyt::mesh.h=0.1
   canary tag -k fast fast_unit ./tests/unit
   canary tag -k fast -k nightly fast_nightly
   canary tag -p 'gpus>0' gpu_tests
   canary run fast_nightly

``canary run TAG`` runs the tagged tests that have not passed, and with
``--include-downstream`` those that depend on them.

A tag name has letters, digits, ``_`` and ``.``.  In a pathspec, a tag wins over a file
or directory of the same name: write ``./name`` for the path.

A bare ``canary tag`` lists the tags: the number of tests in each, when it was made, and
the command that made it (or, for a tag made through the API or server, the filters it
recorded):

.. code-block:: console

   $ canary tag
   TAG           TESTS  CREATED           MADE BY                                     MESSAGE
   fast_nightly  12     2026-12-16 16:32  canary tag -k fast -k nightly fast_nightly
   gpu_tests     4      2026-12-16 16:33  canary tag -p 'gpus>0' gpu_tests            All pass on the A100s

``canary info -t TAG`` shows a tag's tests.  ``canary tag`` adds no tests: a path
names the tests added from it, so ``canary add`` them first.  A path with none is an error,
as is a match of a glob with none or a ``git@`` path.  As in ``canary run``, a path brings
the tests that its tests depend on, and a job ID or tag does not.  A filter that leaves out
one of the tests named leaves out those that depend on it.

``canary tag TAG .`` tags every test under the current directory; a bare ``canary tag TAG``
is an error.

Say what a tag is for
---------------------

``-m MESSAGE`` gives a tag a message, when it is made or later:

.. code-block:: console

   canary tag -m 'Reproduce the published result' baseline ./baseline
   canary run baseline
   canary tag -m 'Within 2% at every mesh' baseline

A tag has one message: a new one replaces it.  ``canary tag`` shows its first line, and
``canary info -t TAG`` all of it, with its author and date.

Combine tags
------------

``or``, ``and``, ``not`` and parentheses combine tags, as ``-k`` combines keywords:
``A or B`` runs the tests tagged ``A`` or ``B``, ``A and B`` those tagged both, and ``A
and not B`` those tagged ``A`` but not ``B``.  ``not A`` is every test in the workspace
not tagged ``A``.  The words need no quotes; parentheses do.  Naming two tags without an
operator is an error.

.. code-block:: console

   canary run nightly or aria               # the nightly tests and the aria tests
   canary run nightly and not long          # the nightly tests that are not long
   canary run '(nightly or aria) and not long'

To keep a combination, tag it: ``canary tag nightly_short nightly and not long``.

.. _result-tags:

Name jobs by result
-------------------

Each outcome (``FAILED``, ``DIFFED``, ``TIMEOUT``, ``BLOCKED``, ...) is a tag of the jobs whose
latest result it is.  ``STALE`` is the :ref:`stale <rerun-stale>` jobs.  They combine with
your tags:

.. code-block:: console

   canary run FAILED
   canary run FAILED or BLOCKED
   canary run nightly and STALE

They run even jobs that passed.  You cannot give these names to a tag, but ``canary tag
broken FAILED`` tags the jobs that fail now.

Re-tag, rename or delete a tag
------------------------------

A tag is a fixed set of tests, as a git tag names a fixed commit: adding again adds
tests to the workspace, not to its tags.  ``--force`` re-tags: ``canary tag --force -k
fast fast`` makes ``fast`` the tests with keyword ``fast`` now.

Deleting a tag leaves its tests in the workspace.

.. code-block:: console

   canary tag --move old-tag new-tag
   canary tag --delete obsolete-tag

``canary select``
-----------------

``canary select`` is deprecated.  ``canary select TAG PATH ...`` is ``canary add PATH
...`` then ``canary tag TAG PATH ...``.  It still works, with a warning.  So does ``canary
run --tag TAG PATH``.

``canary collect``
------------------

``canary collect`` is the deprecated name of ``canary add``.  It takes the same arguments
and still works, with a warning.
