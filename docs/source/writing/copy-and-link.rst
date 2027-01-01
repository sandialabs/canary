.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _basics-copy-and-link:

Input files and artifacts
=========================

Each job runs in its own directory, so files the job needs from the source tree must
be put there first.  The :func:`~canary.directives.copy` and
:func:`~canary.directives.link` directives copy files, or link them, from their
source locations into the job's directory before the job starts.
:func:`~canary.directives.artifact` goes the other way, naming files the job
writes that reporters should keep.

:Directives: :func:`~canary.directives.copy`, :func:`~canary.directives.link`, :func:`~canary.directives.artifact`
:Commands: :ref:`canary run <canary-run>`
:See also: :doc:`/concepts/workspaces`, :doc:`/reports/index`

Copying and linking
-------------------

.. literalinclude:: /examples/copy_and_link/copy_and_link.pyt
    :language: python

.. doc-run::
   :before_script: [{"args": "cp -R $examples/copy_and_link ."}]
   :script: [{"args": "canary run ./copy_and_link/", "ellipsis": 0}, {"args": "ls -l $(canary location copy_and_link)/*.txt"}]

Names are relative to the directory of the test file.  Absolute paths are accepted
but tie the test to one machine.  A copy is independent of the original.  A link
shares it, so a job that changes a linked file changes the file in your source tree.
Prefer a link for large inputs a job only reads, and a copy for a file the job
modifies.

To give a file another name in the job's directory, or put it in a directory below it, use
``src`` and ``dst``:

.. code-block:: python

   canary.directives.copy(src="file1.txt", dst="file1_copy.txt")

A directory is copied with everything in it, except any canary workspace (``.canary``) or
results view (``TestResults`` by default).

The positional form and the ``src``/``dst`` form cannot be mixed in one call.

Patterns and names
~~~~~~~~~~~~~~~~~~

A name with ``*``, ``?``, or ``[...]`` is a glob, expanded in the source directory.
Canary warns when a glob matches nothing, and it ignores ``dst`` when a glob matches
more than one file.  A name that is not a glob must exist: a job whose source file is
missing fails when its directory is set up.

The names can refer to the job's parameters and to the file's name.  ``${NAME}`` is
the file's name, and ``${p}`` or ``${P}`` is the value of parameter ``p``.  The
example above copies ``copy_and_link.1.txt`` and ``copy_and_link.2.txt`` with
``"${NAME}.*.txt"``.  This copies a different input for each parameter value:

.. code-block:: python

   canary.directives.parameterize("breakfast", ("spam", "eggs"))
   canary.directives.copy("${breakfast}.txt")

Add ``when`` to copy or link a file only in some runs; see :ref:`pyt-when`.

Always copying
~~~~~~~~~~~~~~

``canary run --copy-all-resources`` turns every ``link`` into a copy, so jobs never
touch the source tree.  The same behavior is set by ``copy_all_resources: true`` in a
configuration file.

The test file itself is always copied into the job directory, so the job keeps the
version it ran.  Canary puts the file's source directory on ``PYTHONPATH``, so the test
can still import modules that sit beside it.

Recording a file without copying it
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``canary.directives.sources("input.csv")`` notes that the job uses a file, without
copying or linking it.  The job finds the list in ``instance.sources``.

Artifacts
---------

An artifact is a file the job writes that you want kept with the results, such as a
log or an output file.  Name it relative to the job's directory:

.. code-block:: python

   canary.directives.artifact("output.txt")
   canary.directives.artifact("debug.log", save_on="failure")

``save_on`` limits when the file is saved: ``"always"`` (the default, except for jobs
that time out), ``"success"``, or ``"failure"`` (a job that fails or diffs).  The
artifact directive does nothing while the job runs.  A reporter that supports
attachments, such as the CDash reporter (:doc:`/integrations/cdash/index`), saves the
named files when it reports the job.  ``canary gc`` keeps them, including those of a job that
timed out.
