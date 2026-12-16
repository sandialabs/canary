.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-select:

Saving selections
=================

``canary select TAG`` saves a set of jobs under a name.  ``canary run ^TAG`` runs the
set again later, and other commands that take a pathspec accept ``^TAG`` too.  Use it for
a filtered subset you run often, such as a smoke suite.

:Commands: :ref:`canary select <canary-select>`, :ref:`canary run <canary-run>`
:See also: :doc:`/running/finding-tests`, :doc:`/concepts/workspaces`

Create a selection
------------------

Give ``canary select`` a tag and the same pathspecs that ``canary run`` takes.  It
finds the jobs under the paths, applies any filters, and stores the result in the
workspace:

.. code-block:: console

   canary select smoke ./tests/smoke
   canary select fast-new ./tests -k fast
   canary select focused .:basic/first/first.pyt

``-f FILE`` reads the paths from a testpaths file (``canary help --pathfile``).  Run the
selection by name:

.. code-block:: console

   canary run ^smoke

The filters are those of :doc:`/running/finding-tests`: ``-k``, ``-p``, ``--owner``,
``--regex``, and ``-o``.

Select from jobs already collected
----------------------------------

With no pathspec, ``canary select`` chooses from the jobs the workspace has already
collected, so you can filter without searching the file system again:

.. code-block:: console

   canary collect ./tests
   canary select fast -k fast
   canary select gpu-tests -p 'gpus>0'

``--from-root ROOT`` limits the choice to jobs whose files are under ``ROOT``, when the
workspace has collected several source trees:

.. code-block:: console

   canary select unit --from-root ./tests/unit

Build one selection from another
--------------------------------

``--from TAG`` filters an existing selection instead of everything collected:

.. code-block:: console

   canary select nightly
   canary select nightly-fast --from nightly -k fast

Rename or delete a selection
----------------------------

.. code-block:: console

   canary select new-tag --move old-tag
   canary select obsolete-tag --delete
