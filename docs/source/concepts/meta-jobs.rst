.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _meta-jobs:

Meta jobs
=========

.. note::

   Meta jobs are experimental and may change.

A *meta job* stands for other jobs, its dependencies.  It has an ID, records and
measurements like any job, but no file, and it never runs: the jobs below it do.  A meta job
can stand for other meta jobs.

A dependency is a job, a tag or another meta job.  A meta job follows its tags: when ``canary
tag`` replaces, renames or deletes one, the jobs it brought change with it.

Give its name or ID to these commands with ``-j``, or to ``canary run``:

``canary run``
   Runs the jobs below it that have not passed.
``canary status``
   ``NOT RUN``, then ``IN PROGRESS`` until all the jobs below it have run, then the status of
   the worst.  A meta job with dependencies has a row of its own but is not counted; ``--json`` shows only one
   named with ``-j``.
``canary info``
   The jobs below it, as a tree, those of a tag under it.
``canary log``
   The runs of the jobs below it.
``canary annotate``
   Adds records and measurements to it.  They stay when the jobs run again.
