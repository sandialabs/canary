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

:Commands: :ref:`canary meta <canary-meta>`
:See also: :doc:`/running/selecting`, :doc:`/results/measurements`

.. code-block:: console

   $ canary meta create -m 'Reproduce the prior result' baseline plate.h=1 plate.h=2
   $ canary meta create -m 'What makes the plug form?' ASB baseline
   $ canary tag -m 'Heat only the band' heating ./heating
   $ canary meta dep add ASB heating
   $ canary run ASB
   $ canary annotate -j ASB -r note text='Softening is enough'
   $ canary info -j ASB
   ASB (3cd20a1)  FAIL (FAILED): 3 of 3 jobs have run, 1 did not pass
     - description: text=What makes the plug form?
     - note: text=Softening is enough
     baseline (9f1b6e0)  PASS (SUCCESS): 2 of 2 jobs have run
       - description: text=Reproduce the prior result
       plate.h=1 (2afa175)  SUCCESS
       plate.h=2 (a35c0ec)  SUCCESS
     heating (tag)  Heat only the band
       heated.h=1 (eaf093f)  FAILED

A dependency is a job, a tag or another meta job.  A meta job follows its tags: when ``canary
tag`` replaces, renames or deletes one, the jobs it brought change with it.  A job whose file
was removed or moved stays below the meta job, shown as gone, but no longer counts in its
status; ``canary meta dep rm`` and ``dep add`` swap it for the job that replaced it.

Give its name or ID to these commands with ``-j``, or to ``canary run``:

``canary run``
   Runs the jobs below it that have not passed.  A job you name beside it runs even if it
   passed.
``canary status``
   ``NOT RUN``, then ``IN PROGRESS`` until all the jobs below it have run, then the status of
   the worst.  A skipped job counts only if all were skipped.  Details says how many of the jobs
   are :ref:`stale <rerun-stale>`, which does not change the status.  A meta job has a row of
   its own but is not counted; ``--json`` shows only one named with ``-j``.
``canary info``
   The jobs below it, as a tree, those of a tag under it.
``canary log``
   The runs of the jobs below it.
``canary query``
   Its record: ``status``, ``records``, ``measurements`` and ``dependencies``, so
   ``canary query -j META records`` reads its notes as it does a job's.
``canary meta rm`` and ``canary meta mv``
   Remove it, or rename it.  The jobs below it stay.  A meta job that another stands for is
   not removed: take it out with ``canary meta dep rm`` first.  Renamed, it keeps its
   records, measurements, dependencies and its place in the meta jobs above it; its ID
   comes from its name, so it gets a new one, and the old one still names it.
``canary annotate``
   Adds records and measurements to it.  They stay when the jobs run again.  Each record
   it adds (a measurement adds one too) is stamped with its ``basis``, the latest run of
   each job below it (ID, name, session and outcome), and ``canary info`` marks the record
   out of date once those jobs have changed: one ran again, or one was added or removed.
