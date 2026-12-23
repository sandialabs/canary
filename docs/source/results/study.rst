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
   plug  FAIL  What makes the plug form?
     - note: text=Softening is enough
     - plug_velocity = 355
     baseline  Reproduce the prior result
       baseline/plate.h=1  SUCCESS
       baseline/plate.h=2  SUCCESS
     synthetic_heating  Heat only the band
       heating/heated.h=1  FAILED
       heating/heated.h=2  NOTRUN

A member of a study is a tag, a job (its ID or full name) or another study.  To add the jobs
of a path or a keyword, tag them first.  ``canary study add`` and ``canary study remove``
change the members, and ``canary study delete`` deletes a study but not its members.

``canary run plug`` runs the jobs below a study, each once.  A study's status is that of its
worst job, worked out when it is printed: ``INCOMPLETE`` if a member no longer exists.

A study holds a tag, or another study, by name: when that changes, so does the study.  A job is
fixed.  A tag that is deleted or renamed shows as ``REMOVED``.

A study is not a job: it is not in the dependency graph.  ``canary study
annotate`` takes the records and measurements :ref:`canary annotate <canary-annotate>` does.
