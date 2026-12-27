.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _notes:

Notes
=====

A note is text that you or an agent leave on a job, a session or an :doc:`epic </concepts/epics>`: why it
was run, what it showed, whether the result is accepted.  A job can leave notes on its own run.

:Commands: :ref:`canary annotate <canary-annotate>`
:See also: :doc:`/results/measurements`, :doc:`/concepts/epics`

.. code-block:: console

   $ canary annotate job:3f1c9a2 'accepted for review'
   $ canary annotate 2026-12-26T08-54 'after the solver was rebuilt'
   $ canary annotate e-91c04aa 'It diverges at any step' --author Claude
   $ canary annotate e-91c04aa - < conclusion.txt

The first argument says what the note is on, and the second is its text.  ``-`` reads the text from
standard input.  ``--author`` names the person who writes it, by default you.  It cannot be ``canary``,
which marks the notes that Canary writes.

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - On
     - Written as
   * - A job
     - ``job:`` and the job's ID.  A name, or an ID without ``job:``, is an error.
   * - A session
     - The session's name, ``2026-12-26T08-54-31.250525``.  ``session:`` may come before it.
   * - An epic
     - The epic's ID, ``e-91c04aa``.  ``epic:`` may come before it.

A unique prefix of the ID or the name is enough.

Canary stores the text as you wrote it and never changes or removes a note.

List the notes
--------------

Without a text, ``canary annotate`` lists the notes, oldest first:

.. code-block:: console

   $ canary annotate job:3f1c9a2
   2026-12-26 08:54:33  solver-wrapper  (session 2026-12-26T08-54-31.250525)  converged in 17 iterations
   2026-12-26 09:20:11  ann  accepted for review

The notes on a job include those that the job left on its runs, each with the session of the run.

From inside a job
-----------------

Inside a job, leave out what the note is on, and it is on the run of that job:

.. code-block:: console

   canary annotate 'refined the mesh at the fillet'
   canary annotate

The second command lists the notes on the run.  A single argument that is written as a job, a session or an
epic in the table above is taken as one, and its notes are listed.  Only the job itself can add a note to one
of its runs; from outside, a note is on the job.
