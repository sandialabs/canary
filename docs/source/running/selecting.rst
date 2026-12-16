.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-select:

Collecting and tagging tests
============================

``canary collect`` adds the tests that match its filters to the workspace, and a bare
``canary run`` runs the workspace's tests that have not passed.  ``canary tag TAG`` names
a subset of the workspace's tests, and ``canary run ^TAG`` runs that subset.

:Commands: :ref:`canary collect <canary-collect>`, :ref:`canary tag <canary-tag>`,
   :ref:`canary run <canary-run>`
:See also: :doc:`/running/finding-tests`, :doc:`/concepts/workspaces`

Collect, then run
-----------------

Give ``canary collect`` the pathspecs and filters ``canary run`` takes.  It finds the
tests under the paths and stores the ones the filters keep, with the tests they depend
on, in the workspace.  It creates the workspace in the current directory if there is
none.  Then run them:

.. code-block:: console

   canary collect -k fast ./tests
   canary run

The filters are those of :doc:`/running/finding-tests`: ``-k``, ``-p``, ``--owner``,
``--regex``, and ``-o``.  ``-f FILE`` reads the paths from a testpaths file
(``canary help --pathfile``).  A ``file::case`` item collects only that case.

A bare ``canary run`` runs every test in the workspace whose latest result is not a pass,
so running it again after a fix reruns only what still fails.  ``--only`` chooses a
different set (:doc:`/running/rerun`).

Each ``canary collect`` adds to the workspace; it does not replace what an earlier one
collected.  ``canary run PATH`` with filters adds the tests it runs in the same way.
Start over in a new workspace (``canary init -w``, or another directory) for an
unrelated set.

Tag tests
---------

``canary tag TAG`` names the workspace's tests that match its filters:

.. code-block:: console

   canary collect ./tests
   canary tag -k fast -k nightly fast-nightly
   canary tag -p 'gpus>0' gpu-tests
   canary run ^fast-nightly

A bare ``canary tag`` lists the tags and the number of tests in each.  ``canary tag``
never searches the file system: collect the tests first.

``--from-root ROOT`` limits the choice to tests whose files are under ``ROOT``, when the
workspace has collected several source trees, and ``--from TAG`` filters the tests of an
existing tag instead of the whole workspace:

.. code-block:: console

   canary tag --from-root ./tests/unit unit
   canary tag --from nightly -k fast nightly-fast

Rename or delete a tag
----------------------

Deleting a tag leaves its tests in the workspace.

.. code-block:: console

   canary tag --move old-tag new-tag
   canary tag --delete obsolete-tag

``canary select``
-----------------

``canary select`` is deprecated.  ``canary select TAG PATH ...`` is ``canary collect PATH
...`` followed by ``canary tag TAG``, and ``canary select TAG`` with no paths is
``canary tag TAG``.  It still works, with a warning.
