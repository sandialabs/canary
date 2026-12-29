.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _stability:

Compatibility
=============

Job files, hooks, scripts and workspaces that work with 27.1 should keep working with later
releases in 2027.  This applies to the documented commands and options, exit codes, JSON keys,
directives, :doc:`Python API </reference/python-api>`, :doc:`hooks </developer/plugins/hooks>` and
settings, and to :ref:`job IDs <basics-spec-id-stability>`.  Releases may add to any of these.

:See also: :doc:`/release/migration-26.12-to-27.1`, :doc:`/concepts/workspaces`

Some things may still change:

- :doc:`epics </concepts/epics>`, which are experimental, and the :doc:`request server
  </automation/server/index>`, which is in beta;
- modules whose names begin with an underscore, and the tables of the workspace's database; and
- the wording and layout of printed output.  Scripts should read ``--json``.

A workspace used with a newer release may not open in an older one.

Deprecated forms warn and name their replacement.  They will be removed in January 2028.
