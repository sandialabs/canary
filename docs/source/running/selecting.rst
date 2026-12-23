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

To run just what one ``add`` kept, name it with ``--tag``: the tag holds that
``add``'s tests, replacing a tag of the same name, while the workspace keeps everything
added so far.

.. code-block:: console

   canary add -k fast --tag fast ./tests
   canary run fast

Tag tests
---------

``canary tag TAG`` names the workspace's tests that match its filters:

.. code-block:: console

   canary add ./tests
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
   TAG           TESTS  CREATED           MADE BY
   fast_nightly  12     2026-12-16 16:32  canary tag -k fast -k nightly fast_nightly
   gpu_tests     4      2026-12-16 16:33  canary tag -p 'gpus>0' gpu_tests

``canary info -t TAG`` shows a tag's tests.  ``canary tag``
never searches the file system: add the tests first.

``--from-root ROOT`` limits the choice to tests whose files are under ``ROOT``, when the
workspace holds tests from several source trees, and ``--from TAG`` filters the tests of an
existing tag instead of the whole workspace:

.. code-block:: console

   canary tag --from-root ./tests/unit unit
   canary tag --from nightly -k fast nightly_fast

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

To keep a combination, tag the tests of one tag that match filters (``canary tag --from
nightly -k 'not long' nightly_short``), or add with ``--tag``.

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

They run even jobs that passed.  You cannot give these names to a tag.

Re-tag, rename or delete a tag
------------------------------

A tag is a fixed set of tests, as a git tag names a fixed commit: adding again adds
tests to the workspace, not to its tags.  ``-f/--force`` re-tags: ``canary tag -f -k
fast fast`` makes ``fast`` the tests with keyword ``fast`` now.

Deleting a tag leaves its tests in the workspace.

.. code-block:: console

   canary tag --move old-tag new-tag
   canary tag --delete obsolete-tag

``canary select``
-----------------

``canary select`` is deprecated.  ``canary select TAG PATH ...`` is ``canary add --tag
TAG PATH ...``, and ``canary select TAG`` with no paths is
``canary tag TAG``.  It still works, with a warning.

``canary collect``
------------------

``canary collect`` is the deprecated name of ``canary add``.  It takes the same arguments
and still works, with a warning.
