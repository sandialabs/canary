.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-provenance:

Recording provenance
====================

A result is worth as much as what you know about how it was made: which version of the code under
study, which inputs, which modules.  Canary already keeps the job's file (copied into its directory),
its parameters, its environment (``canary query -j JOB_ID env``) and the run of each job it depended
on.  The rest only your project knows; say it in a :doc:`note </results/notes>`.

:Commands: :ref:`canary annotate <canary-annotate>`
:See also: :doc:`/results/notes`, :doc:`/results/measurements`, :doc:`/writing/canaryconf`

From a hook
-----------

A ``canaryconf.py`` beside the jobs notes it once, for every job:

.. code-block:: python

   import subprocess

   import canary


   @canary.hookimpl
   def canary_runtest_start(case: canary.Job) -> None:
       sha = subprocess.run(
           ["git", "-C", "/path/to/solver", "rev-parse", "HEAD"], capture_output=True, text=True
       ).stdout.strip()
       case.add_note(f"results generated using my_solver 2026.2, git sha `{sha}`", author="study")

From a job
----------

A job that knows its own code can note it as it runs, from the shell (``canary annotate TEXT``) or
from Python:

.. code-block:: python

   with canary.get_instance().open() as f:
       f.add_note("solved with my_solver 2026.2 (git sha `1cb2f00`)")

Read it back
------------

The SHA is in backticks so that it is never read as a :ref:`reference <note-references>` to a job
whose ID it happens to begin.

``canary annotate JOB`` lists the notes on a job, each with the session of its run.  When a
value is one you will filter or compare on, such as a commit you want to find every result of,
record it as a :doc:`measurement </results/measurements>` instead:

.. code-block:: python

   case.add_measurement("solver.commit", sha)
