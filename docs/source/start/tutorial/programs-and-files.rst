.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-programs-and-files:

2. Running programs and staging files
=====================================

Most tests run a program and check its output. Every job runs in its own
working directory, so the test must bring the files it needs into that
directory.

Run a program
-------------

``second.pyt`` links ``add.py`` into its working directory, runs it with
:class:`canary.Executable`, and checks what it prints:

.. literalinclude:: /examples/basic/second/second.pyt
   :language: python

.. literalinclude:: /examples/basic/second/add.py
   :language: python
   :caption: add.py

Run only this test by its keyword:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -k second ./basic", "cwd": "examples"}]

``-k`` takes a keyword expression such as ``second``, ``'basic and not
second'`` or ``'not slow'``.

Read a job's output
-------------------

Canary captures each job's output in ``canary-out.txt`` in its working
directory. ``canary log`` prints it:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run -k second ./basic", "cwd": "examples"}]
   :script: [{"args": "canary log -j second", "cwd": "examples"}]

Copy or link input files
------------------------

:func:`canary_pyt.directives.link` symlinks a file into the working directory.
:func:`canary_pyt.directives.copy` copies it, which you need when the test
modifies the file. Relative paths are relative to the test file, and
``${NAME}`` expands to the test's name:

.. literalinclude:: /examples/copy_and_link/copy_and_link.pyt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./copy_and_link", "cwd": "examples"}]

See also
--------

* :doc:`/writing/copy-and-link` for every staging option.
* :doc:`/reference/util/executable` for :class:`canary.Executable`.
* :doc:`/running/finding-tests` for keyword and parameter expressions.
