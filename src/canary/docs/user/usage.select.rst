.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-select:

Creating and managing tagged selections
=======================================

``canary select TAG`` saves a filtered set of specs under a tag.  Given a pathspec, it
first discovers and generates the specs under those paths; without one, it selects
from the specs already collected in the workspace (or, with ``--from``, from another
selection's).

Use this page for the main workflows. For the complete command reference, see
:ref:`canary select <canary-select>`.

When to use ``select``
----------------------

Use it when you want to:

- save a filtered subset of specs under a stable name
- rerun the same subset repeatedly with ``canary run TAG``
- create one selection from another using additional filters
- rename or delete an existing selection

Create a selection from pathspecs
---------------------------------

After the tag, ``canary select`` accepts the same pathspec syntax as ``canary run``,
``canary find``, and ``canary collect``:

.. code-block:: console

   canary select basic ./basic
   canary select smoke ./tests/smoke
   canary select focused .:basic/first/first.pyt

This discovers specs from the given paths, applies any requested filters, and stores
the result in the workspace under the given tag.  ``-f FILE`` reads the paths from a
testpaths file instead (see ``canary help --pathfile``).

Create a basic selection from collected specs
---------------------------------------------

If specs are already collected into the workspace, create a tag with:

.. code-block:: console

   canary collect ./basic
   canary select basic

Then run it later with:

.. code-block:: console

   canary run basic

Create a filtered selection
---------------------------

``canary select`` uses the same selection filters as ``canary run`` and ``canary find``:

.. code-block:: console

   canary select fast-new ./tests -k fast
   canary select fast -k fast
   canary select nightly --owner team-a
   canary select gpu-tests -p gpus>0
   canary select io-regex --regex "restart|checkpoint"

This makes selections useful as named, repeatable views over a larger collected
spec set.

Restrict by source root
-----------------------

Use ``--from-root`` when the workspace contains collected specs from multiple
source trees and you want a tag built only from one or more roots:

.. code-block:: console

   canary select unit --from-root ./tests/unit
   canary select integration --from-root ./tests/integration

Build one selection from another
--------------------------------

Use ``--from`` to derive a new tag from an existing selection instead of from
the full collected spec set:

.. code-block:: console

   canary select nightly
   canary select nightly-failed --from nightly -k failed

This is useful when you want layered selections without recollecting specs.

Rename or delete a selection
----------------------------

Selections can be renamed or removed directly:

.. code-block:: console

   canary select renamed-tag --move old-tag
   canary select obsolete-tag --delete

How ``select`` differs from ``find`` and ``run``
------------------------------------------------

- Use ``canary find`` to inspect what Canary would discover and how filters affect the result.
- Use ``canary select`` to save a reusable tag, from pathspecs or from specs already collected.
- Use ``canary run`` to execute a selection immediately.

See also
--------

- :doc:`/user/usage.finding_tests` for discovery and inspection workflows
- :doc:`/user/usage.run` for executing a saved selection
- :doc:`/user/basics.workspace` for how selections fit into workspace state
