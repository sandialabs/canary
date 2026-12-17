.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-agent:

Working with coding agents
==========================

``canary install-skills`` writes guidance that tells a coding agent how to use Canary in
a project: what Canary is, which commands to start with, and the skills installed with
it.  The agent reads it from the project instead of guessing at Canary's behavior or
opening files under ``.canary`` by hand.

:Commands: :ref:`canary install-skills <canary-install-skills>`, :ref:`canary learn <canary-learn>`, :ref:`canary query <canary-query>`
:See also: :doc:`/automation/learn`, :doc:`/automation/server/index`

Install the skills
------------------

Run the command in the project's top-level directory, with one flag for each agent the
project uses:

.. code-block:: console

   canary install-skills [--claude] [--opencode] [--generic] [--all]

``--claude``
   Writes one ``SKILL.md`` per skill under ``.claude/skills/`` and the Canary section of
   ``CLAUDE.md``.

``--opencode``
   Writes one ``SKILL.md`` per skill under ``.opencode/skills/`` and the Canary section
   of ``AGENTS.md``.

``--generic`` (the default)
   Writes one ``SKILL.md`` per skill under ``.agents/skills/`` and the Canary section of
   ``AGENTS.md``, which tells the agent where the skills are.  Any agent that reads
   ``AGENTS.md`` can use them.

``--all`` writes all three.  The Canary section sits between ``<!-- BEGIN CANARY
GUIDANCE -->`` and ``<!-- END CANARY GUIDANCE -->`` comments.  Canary replaces only that
section, or appends it to a file that has none, and leaves the rest of ``CLAUDE.md`` or
``AGENTS.md`` alone.  The skill files are Canary's and are rewritten every time.  Run the
command again after upgrading Canary to bring the guidance up to date.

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
* :ref:`canary install-skills <canary-install-skills>` for the command reference.
