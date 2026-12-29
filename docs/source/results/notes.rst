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

   $ canary annotate 'rod.n=10' 'accepted for review'
   3f1c9a2#9f3e2a1
   $ canary annotate 2026-12-26T08-54 'after the solver was rebuilt'
   2026-12-26T08-54-31.250525#71c0b8e
   $ canary annotate e-91c04aa 'It diverges at any step' --author Claude
   e-91c04aa#4b7d2e0
   $ canary annotate e-91c04aa - < conclusion.txt
   e-91c04aa#c2a9e15

The first argument says what the note is on, and the second is its text.  ``-`` reads the text from
standard input.  ``--author`` names the person who writes it, by default you: ``CANARY_AUTHOR`` if it is
set, else your login name.  Set it where canary runs under another account, in a container
or for an agent, so notes name the person.  It cannot be ``canary``, which marks the notes
that Canary writes.

Adding a note prints how another note cites it: what it is on, ``#`` and a prefix of its ID
(:ref:`note-references`).  A script that writes an answer and then a note that refers to it keeps
that line.

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - On
     - Written as
   * - A job
     - As ``canary run`` names it: its name (``rod.n=10``), a prefix of its ID (``3f1c9a2``) or
       its file.  ``job:`` may come before it.
   * - A session
     - The session's name, ``2026-12-26T08-54-31.250525``, or ``LATEST``.  ``session:`` may come before it.
   * - A job's run
     - ``JOB@SESSION``, as in ``3f1c9a2@2026-12-26T08``.
   * - An epic
     - The epic's ID, ``e-91c04aa``.  ``epic:`` may come before it.

A unique prefix of an ID or a session's name is enough.  A name two jobs share is an error that
lists both.

A note on a job goes on its latest finished run, or on the job if it has none.  A note on
``JOB@SESSION`` goes on that run, so the notes tell the story of the job's runs:

.. code-block:: console

   $ canary annotate 3f1c9a2@2026-12-26T08 "diverged: the time step is too large"
   $ canary run job:3f1c9a2
   $ canary annotate 3f1c9a2 "converges with dt halved"

The jobs of a batch run in a session of the batch's own, which ``LATEST`` does not name
(:ref:`hpc-latest`).  Name the job alone for its latest run, or take the session from
``canary info JOB``.

Canary stores the text as you wrote it and never changes or removes a note.

List the notes
--------------

Without a text, ``canary annotate`` lists the notes, oldest first:

.. code-block:: console

   $ canary annotate 3f1c9a2
   5d02c3e  2026-12-26 08:54:33  solver-wrapper  (session 2026-12-26T08-54-31.250525)  converged in 17 iterations
   9f3e2a1  2026-12-26 09:20:11  ann  (session 2026-12-26T08-54-31.250525)  accepted for review

Each note begins with a prefix of its ID, by which another note can refer to it
(:ref:`note-references`).

The notes on a job include those that the job left on its runs, each with the session of the run.

From inside a job
-----------------

Inside a job, leave out what the note is on, and it is on the run of that job:

.. code-block:: console

   canary annotate 'refined the mesh at the fillet'
   canary annotate

The second command lists the notes on the run.  A single argument that is a session's name, an epic's
ID or ``job:`` and a job is taken as one, and its notes are listed; any other is the text.  A note
from outside never goes on a run that is still going: it goes on the job's latest finished run.

From a hook
-----------

A hook adds a note with ``case.add_note(text)``, on the run, by the user unless ``author=`` names another:

.. code-block:: python

   @canary.hookimpl
   def canary_runtest_finish(case):
       case.add_note(f"error {error:.2e}: within tolerance")
       case.add_measurement("error", error)

A replayed hook (``canary runhook``) adds the note again.

.. _note-references:

References
----------

A note refers to a job, an epic, a session or another note by writing its ID, as GitLab refers to
an issue by ``#12``:

.. list-table::
   :header-rows: 1
   :widths: 35 65

   * - Written
     - Refers to
   * - ``3f1c9a2``
     - The job whose ID begins with it: 7 hex digits at least.  ``job:3f1c9a2`` works too.
   * - ``e-91c04aa``
     - The epic.
   * - ``2026-12-26T08-54-31.250525``
     - The session, by its whole name.
   * - ``3f1c9a2#9f3e2a1``
     - The note ``9f3e2a1`` on that job; ``e-91c04aa#9f3e2a1`` and ``SESSION#9f3e2a1`` likewise.
       Canary lists it as a mention of the job, epic or session.

.. code-block:: console

   $ canary annotate e-91c04aa "3f1c9a2 plugs at C_delta 2; b80d417#9f3e2a1 explains why"

The text is kept as written; what a reference names is found when it is read, so a short commit
SHA that begins no job's ID refers to nothing.  Text in backticks refers to nothing.

Listing an object's notes ends with the notes elsewhere that refer to it:

.. code-block:: console

   $ canary annotate 3f1c9a2
   5d02c3e  2026-12-26 08:54:33  solver-wrapper  (session 2026-12-26T08-54-31.250525)  converged in 17 iterations
   Mentioned in
     epic e-91c04aa#4b7d2e0  2026-12-27 10:02:11  ann  3f1c9a2 plugs at C_delta 2; b80d417#9f3e2a1 explains why

Each mention begins with the reference that cites it.  A reference that begins the ID of more than
one job is marked ``(ambiguous)`` under each.  Canary's own notes, such as the one
``canary epic add`` leaves on the epic, are not listed.

Cite what a note rests on
~~~~~~~~~~~~~~~~~~~~~~~~~

A reference made once is seen from both ends, so cite, by ID, what a note is about:

- A conclusion on an epic cites the jobs whose results it rests on.  Each of those jobs then lists
  it, and a reader can go from the claim to the runs.
- A note on a job that compares with another (an upstream, a baseline, a rerun) cites that job.  A
  hook can: ``case.add_note(f"within 1% of upstream {dep.job.id[:7]}")``, with ``dep`` from
  ``case.dependencies``.
- A note is never edited, so to correct or answer one, add a note that cites it,
  ``OWNER#NOTEID``: ``e-91c04aa#4b7d2e0 was wrong: the mesh was 0.4 mm``.
- Cite a job by its ID, not its name: a name in a note refers to nothing.  ``canary query NAME
  spec.id`` prints the ID, and ``canary status`` shows its first 7 characters.

In reports
----------

The HTML and Markdown reports (``canary html``, ``canary markdown``, or ``--html`` and
``--markdown`` on ``canary run``) show a job's notes on its page, oldest first, each with its date,
author and the session of its run, and then the notes elsewhere that refer to the job, each
linked to its job's page.  A CDash report adds a job's notes to the test as its ``Notes``
measurement.  ``canary json`` has them under each job's ``notes``.  ``canary query JOB notes``
prints the notes on one run.
