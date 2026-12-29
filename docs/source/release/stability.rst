.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _stability:

Stability in 2027
=================

What works with the first release of 2027, 27.1, works with every release of 2027.  Canary's
versions are dates, so the next release that may break something is the first of 2028.

:See also: :doc:`/release/migration-26.12-to-27.1`, :doc:`/developer/journal`

The promise covers:

- the commands and options in the :doc:`command reference </reference/commands/index>`, the
  :doc:`exit codes </reference/exit-codes>`, and the keys of the JSON that commands print;
- the directives in ``canary.directives``, also as ``canary_pyt.directives``, and the names in
  :doc:`/reference/python-api`, as ``.pyt`` files, hooks and plugins use them;
- the hooks in :doc:`/developer/plugins/hooks`;
- the settings in :doc:`/reference/configuration` and the variables in
  :doc:`/reference/environment-variables`;
- notes and measurements, and how they are added and read;
- the IDs of jobs, so scripts may store them.  A job keeps its ID while its name, its parameters, its
  file's path below :ref:`the anchor <spec-id-anchor>` and the ``-o`` options that shape it stay the same;
- how a job states the CPUs, GPUs and nodes it needs, and the options that choose a scheduler and
  form batches; and
- the workspace.  A later release opens the workspace of any earlier 2027 release, and brings it up
  to date if its format has changed.  An earlier release may refuse a workspace that a later one has
  changed.

New commands, options, hooks and JSON keys may be added, and bugs are fixed.

It does not cover:

- :doc:`epics </concepts/epics>`, which are experimental, and the :doc:`request server
  </automation/server/index>`, which is a beta;
- modules whose name begins with an underscore, such as ``_canary``, and the tables of the workspace's
  database; and
- the wording and layout of output meant for people.  Scripts should read ``--json``.

Deprecated forms
----------------

A deprecated form keeps working through 2027.  It warns, naming its replacement, and will be removed in
January 2028.  :doc:`/release/migration-26.12-to-27.1` lists them.  The former names of hooks, such as
``canary_sessionfinish``, work without a warning.
