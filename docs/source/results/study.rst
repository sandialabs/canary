.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary-study:

Studies
=======

.. note::

   ``canary study`` is experimental: its name and options may change.

An analysis often takes several rounds of jobs, and a :ref:`tag <canary-tag>` names the jobs
of one round.  A *study* collects the rounds and says what they were for:

.. code-block:: console

   $ canary tag -m 'Reproduce the prior result' baseline ./baseline
   $ canary tag -m 'Heat only the band' synthetic_heating ./heating
   $ canary study create plug -m 'What makes the plug form?' baseline synthetic_heating
   $ canary study annotate plug -r note text='Softening is enough' -m plug_velocity=355
   $ canary study describe plug
   plug  What makes the plug form?
     - note: text=Softening is enough
     - plug_velocity = 355
     baseline  Reproduce the prior result
       baseline/plate.h=1  SUCCESS
       baseline/plate.h=2  SUCCESS
     synthetic_heating  Heat only the band
       heating/heated.h=1  FAILED
       heating/heated.h=2  NOT RUN

A member of a study is a tag, a job (its ID or full name) or another study.  To add the jobs
of a path or a keyword, tag them first.  ``canary study add`` and ``canary study remove``
change the members.

A tag's jobs are fixed when it is added.  If the tag changes, the study does not, until
``canary study add`` adds the tag again.  A study within a study is held by name, so changes to
it show.

A study is not a job: it is not in the dependency graph and does not run.  ``canary study
annotate`` takes the records and measurements :ref:`canary annotate <canary-annotate>` does.
