.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-agent:

Working with coding agents
==========================

``canary agent bootstrap`` writes guidance files that tell a coding agent how to use
Canary in a project: what Canary is, which commands to start with, and the skills
installed with it.  The agent reads them from the project instead of guessing at
Canary's behavior or opening files under ``.canary`` by hand.

:Commands: :ref:`canary agent <canary-agent>`, :ref:`canary learn <canary-learn>`, :ref:`canary query <canary-query>`
:See also: :doc:`/automation/learn`, :doc:`/automation/server/index`

Write the guidance files
------------------------

Run the command in the project's top-level directory:

.. code-block:: console

   canary agent bootstrap [TARGET]

``TARGET`` names the layout to write.  It is one of ``generic`` (the default),
``claude``, or ``opencode``.

``generic``
   Writes ``.agent/canary/INDEX.md``, ``.agent/canary/BOOTSTRAP.md``, and one file per
   skill in ``.agent/canary/skills/``.  Any agent that can read files can use them.

``claude``
   Writes a ``CLAUDE.md`` and one ``SKILL.md`` per skill under ``.claude/skills/``.

``opencode``
   Writes the ``generic`` files and one ``SKILL.md`` per skill under
   ``.opencode/skills/``.

Running the command again refreshes the files Canary wrote earlier, so run it after
upgrading Canary to bring the guidance up to date.  Canary refuses to replace a file
that has the name of one of its files but not its contents (for example a ``CLAUDE.md``
you wrote yourself); ``--force`` replaces it anyway.  With the ``claude`` target,
``--append`` adds the Canary section to an existing ``CLAUDE.md``, or refreshes it, and
leaves the rest of the file alone.

Add ``--brief`` to write only the short entry file (``BOOTSTRAP.md`` for ``generic``,
``CLAUDE.md`` for ``claude``) and no skill files.  The agent can still read the skills
on demand with ``canary learn skills``.

What the agent is told
----------------------

The guidance tells the agent to ask Canary rather than read its files:

* ``canary query`` and ``canary status`` for results.  They answer from the workspace
  database, so the agent does not parse ``testcase.lock`` or ``session.lock`` or open
  the SQLite file.
* ``canary query -c TOPIC`` for how a feature works, and ``canary query --skills
  SKILL`` for a task playbook.  Both read the same data as ``canary learn``; see
  :doc:`/automation/learn`.
* ``canary query failures`` first when a session has failures, since it groups the
  failed jobs by failure signature.

An agent working in a workspace on a machine without Canary can use the workspace's
request server instead; see :doc:`/automation/server/index`.

Check what is installed
-----------------------

List the skills and capability topics the agent will find:

.. code-block:: console

   canary learn skills --list .
   canary learn capabilities --list .

See also
--------

* :doc:`/automation/learn` for reading capabilities and skills.
* :doc:`/results/query` for the query commands the guidance steers agents toward.
* :ref:`canary agent <canary-agent>` for the command reference.
