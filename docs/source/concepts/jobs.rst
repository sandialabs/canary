.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-job:

Jobs
====

A job is one command that Canary runs in a directory of its own.  A
:ref:`test file <basics-testfile>` defines one job, or several when it has
:doc:`parameters </writing/parameterize>`.

:Commands: :ref:`canary find <canary-find>`, :ref:`canary info <canary-info>`
:Directives: :func:`~canary_pyt.directives.parameterize`, :func:`~canary_pyt.directives.testname`, :func:`~canary_pyt.directives.set_id`
:See also: :doc:`/writing/instance`, :doc:`/writing/copy-and-link`, :doc:`/concepts/status`

From file to job
----------------

Canary reads a test file and makes a *job specification* for each job in it: the command,
parameters, resources, dependencies, timeout and environment.  Specifications are kept in the
workspace, so a later run uses them without reading the file again unless you name it.
Running a specification in a session makes a *job*, which has a directory, resources, and a
result.

The script learns which job it is from ``canary.get_instance()``.  :doc:`/writing/instance`
lists what it returns.

Names
-----

A job's name is its *family*, the test file's name without its suffix, followed by each parameter
in alphabetical order.  This file

.. literalinclude:: /examples/parameterize/parameterize1.pyt
    :language: python
    :start-at: import canary
    :end-at: parameterize("a", (1, 4))

makes the jobs ``parameterize1.a=1`` and ``parameterize1.a=4``.  Commands that take a job take
its name or its ID.  When two files in different directories make jobs of the same name, use the
ID, or the full name, which starts with the file's directory.

.. _basics-spec-id-stability:

IDs
---

A job's ID is a hash of its family, its parameters, its file's path, and any ``-o`` options that
changed how it was made.  Commands print its first 7 characters and accept any unique prefix.

The file's contents are not part of the ID.  You can edit a test and its earlier results and run
times still belong to it.  Renaming or moving the file, or changing a parameter's value, makes
a different job.

.. _spec-id-anchor:

What the path is relative to
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The path in the ID is relative to an *anchor*, so that a checkout gives the same IDs on every
machine.  Canary uses the first of these that it finds:

1. The root of the version-control checkout that holds the file.  If checkouts are nested, it
   is the outermost one, so that files at the same path in two of the inner checkouts get
   different IDs.
2. The directory that holds the ``.canary`` workspace around the file.
3. The filesystem root, ``/``.  The ID then depends on the absolute path, and moving the files
   changes it.

A checkout's root is a directory with ``.git`` (Git), ``.hg`` (Mercurial), ``.jj`` (Jujutsu),
``.sl`` (Sapling), ``.bzr`` (Bazaar or Breezy), ``_darcs`` (Darcs), ``.pijul`` (Pijul),
``.fslckout`` or ``_FOSSIL_`` (Fossil), or ``.repo`` (Android's ``repo``).

The search for a checkout stops below ``$HOME`` and at mount points, so a checkout of your home
directory, for dotfiles, does not anchor the checkouts inside it.  If there is none below
those stops, Canary uses the nearest one above, even if it is ``$HOME``.

A canary before 26.12.20 used ``/`` for every file outside a checkout.
``canary reindex --ids`` gives the jobs of such a workspace the IDs this canary computes; see
:ref:`canary-reindex-ids`.

.. _test-exec-dir:

Where a job runs
----------------

A job runs in ``<session>/<path>/<name>``, where ``path`` is the test file's directory relative
to the directory you gave ``canary run``.  With ``canary run /the/search/root``, a job of
``/the/search/root/some/sub_directory/file.pyt`` runs in
``<session>/some/sub_directory/<name>``.  The ``TestResults`` view shows it at
``TestResults/some/sub_directory/<name>``.

If ``-o`` options changed how the job was made, its directory is below one named for the
options, each with a ``+`` before it, in alphabetical order.  After ``canary run -o spam -o baz``,
such a job is in ``<session>/+baz+spam/some/sub_directory/<name>``.  This applies when an
``options=`` condition in its file held, or when a job it depends on used the options.  The
job made with the options and the one made without them can then run in the same
session.  The job's name does not change.  An option may not contain ``/`` or ``+``.

To use the output of a job yours depends on, do not build its path.  Read the
``working_directory`` of each of ``canary.get_instance().dependencies``.
