.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-learn:

Reading capabilities and skills
===============================

``canary learn`` prints the machine-readable documentation installed with Canary.  It
has two datasets: *capabilities*, which describe how Canary behaves (the job model, the
query language, hooks), and *skills*, which are step-by-step playbooks for a task such as
debugging a failed run.  Both are JSON, so a script or an agent can read them.

:Commands: :ref:`canary learn <canary-learn>`, :ref:`canary query <canary-query>`
:See also: :doc:`/automation/agents`

List what is installed
----------------------

Both datasets are trees of dotted keys.  ``--list`` shows the keys below a point in
the tree, and ``.`` is the root:

.. doc-run::
   :script: [{"args": "canary learn capabilities --list ."}, {"args": "canary learn skills --list core"}]

The first component of a key is the area that provides it (``core``, ``pyt``, ``hpc``,
and so on).

Read an entry
-------------

Give the key to print the entry:

.. code-block:: console

   canary learn capabilities core.overview
   canary learn skills core.canary-run-debug

A key below a branch, such as ``core.hooks``, prints everything under it.  Add
``--terse`` to ``canary learn capabilities`` for compact JSON.  Without a key it prints
a short description of how to query.

From a query command
--------------------

``canary query`` accepts the same lookups as options, which is handy when you are
already running queries:

.. code-block:: console

   canary query -c core.overview
   canary query --skills core.canary-orientation

``-c`` is ``--capabilities``, and ``-k`` is ``--skills``.  ``canary query -c overview``
works without the ``core.`` prefix.

Add your own
------------

A plugin can contribute capabilities and skills under its own key; see
:doc:`/developer/plugins/authoring`.

See also
--------

* :doc:`/automation/agents` for writing these files into a project for an agent.
* :doc:`/results/query` for the other query commands.
