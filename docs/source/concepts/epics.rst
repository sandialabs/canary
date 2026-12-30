.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _epics:

Epics
=====

.. note::

   Epics are experimental and may change.

An *epic* collects the jobs that bear on a question.  It has a title, a description and
notes, and its members are jobs and other epics.  An epic does not run.  It reports how many of its
jobs ran and with which outcomes.

:Commands: :ref:`canary epic <canary-epic>`, :ref:`canary annotate <canary-annotate>`
:See also: :doc:`/running/selecting`, :doc:`/results/notes`

.. code-block:: console

   $ canary epic create 'Why does the solver diverge?' -m 'Find the setting responsible'
   e-5ec2e08
   $ canary epic create 'The time step is too large'
   e-91c04aa
   $ canary epic add e-91c04aa solve.dt=1 solve.dt=2 solve.dt=4
   $ canary epic add e-5ec2e08 e-91c04aa baseline.h=1 baseline.h=2
   $ canary epic
   ID         TITLE                         RUN  STATUS
   e-5ec2e08  Why does the solver diverge?  4/5  3 success, 1 failed
   e-91c04aa  The time step is too large    2/3  1 failed, 1 success

``RUN`` is how many of the jobs have run, and ``STATUS`` how many have each outcome or are running.
The epic itself does not pass or fail.  A running, blocked or skipped job is counted under
``STATUS`` but not under ``RUN``.  ``stale`` counts the jobs that are :ref:`stale <rerun-stale>`, and
``masked`` those that cannot run: their file is gone, or a condition excludes them here.  A job that
belongs to several members is counted once.

The ID never changes.  A prefix of it names the epic (``e-5ec``).  ``canary epic edit`` changes the
title or the description.

Members
-------

``canary epic add`` and ``canary epic rm`` put items in and take them out.  An item is a job
(its name or ID) or another epic (its ID).  ``-`` reads IDs from stdin, one per line.
To add the jobs of a tag:

.. code-block:: console

   $ canary info -t small_dt --json | jq -r '.specs[].id' | canary epic add e-91c04aa -

An epic can be a member of several epics.  A deleted epic stays in the list of members, marked
``gone``, and its jobs are no longer counted.

Run the jobs
------------

``canary epic jobs`` prints the IDs of an epic's jobs, one per line.  To run those that have
not passed:

.. code-block:: console

   $ canary epic jobs e-5ec2e08 | canary run --only not_pass -

``--json`` prints for each job its ``id`` and ``name``, the ``outcome`` (``RUNNING`` while it runs)
and ``session`` of its latest run, whether it ``ran`` and is ``stale``, and the ``masked_reason`` if
it cannot run.

Notes
-----

:ref:`canary annotate <canary-annotate>` adds a note to an epic.  Use it to say what you ran and what
it showed; ``canary run`` adds none.  A note is never changed or removed.

.. code-block:: console

   $ canary annotate e-91c04aa 'It diverges at any step'
   $ canary epic edit e-91c04aa --title 'The time step does not matter'
   $ canary epic show e-91c04aa
   The time step does not matter (e-91c04aa)
   3/3  2 failed, 1 success

   KIND  MEMBER                RUN  STATUS
   job   solve.dt=1 (3f1c9a2)  yes  failed
   job   solve.dt=2 (b80d417)  yes  failed
   job   solve.dt=4 (6ea52c0)  yes  success

   2026-12-26 08:55:02  canary  added job:3f1c9a2… and job:b80d417… and job:6ea52c0…
   2026-12-26 09:12:40  ann  It diverges at any step
   2026-12-26 09:13:05  canary  changed the title from "The time step is too large" to "The time step does not matter"

``canary epic add``, ``rm`` and ``edit`` add a note of what they changed, whose author is ``canary``.  It
names each job by its full ID, shortened here.  ``canary epic show`` dims these notes and cuts them at 200
characters; ``--json`` prints every note whole.

A study, question first
-----------------------

An epic is most use when it comes before its jobs.  A study is one workspace with its job files in one
flat directory, one file per input deck or variant family, named for what it computes.  The epics,
not directories, say which question each job answers:

.. code-block:: console

   $ canary epic create 'Is thermal softening the lever?'
   e-ba2952a
   $ canary annotate e-ba2952a 'Plan: lower the melt temperature; follows e-c9cce9d#e497f15'
   $ canary add runs/thermal_softening.pyt
   $ canary epic add e-ba2952a thermal_softening.TJO=1800 thermal_softening.TJO=900
   $ canary epic jobs e-ba2952a | canary run --only not_pass -
   $ canary annotate e-ba2952a 'A real lever, at a threshold: 9916274 and 0952a97 give vr 28 and 76 m/s'

Before the run the epic shows ``0/2``; the plan is on it, and each job lists the answer under
"Mentioned in" once it cites them.  A side finding gets its epic when it is found: add the jobs that
show it, which may have run already, and the new ones that explore it.  Put it under the study's epic
and cite it from the epics it revisits: an epic inside two parents counts its jobs in both.
