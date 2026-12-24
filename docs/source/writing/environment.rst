.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-modules:
.. _usage-rcfiles:

Changing the job's environment
==============================

Some tests need an environment that differs from the one you launch Canary in: a
compiler loaded from an environment module, or variables set by a site setup script.
Canary can load modules and source shell scripts for a job.  Do this with a
directive, which applies to the whole job, or with a context manager, which applies to
a block of the test.

:Directives: :func:`~canary_pyt.directives.load_module`, :func:`~canary_pyt.directives.source`
:Environment: ``CANARY_MODULE_TIMEOUT``, ``CANARY_RCFILE_TIMEOUT``
:See also: :ref:`pyt-when`

Loading modules
---------------

Through the :func:`~canary_pyt.directives.load_module` directive:

.. code-block:: python

   import canary_pyt
   canary_pyt.directives.load_module("modulename", use="/path/to/modulefiles")

   def test():
       ...  # do work

or, for part of a test, through the ``canary.module.loaded`` context manager:

.. code-block:: python

   import canary

   def test():
       with canary.module.loaded("modulename"):
           ...  # do work

``use`` is a directory to prepend to ``MODULEPATH`` before the module is loaded.  The
context manager takes the same argument, and more module names:

.. code-block:: python

   def test():
       with canary.module.loaded("modulename", use="/path/to/modulefiles"):
           ...  # do work

A ``module`` command that takes longer than ``CANARY_MODULE_TIMEOUT`` seconds
(default ``300``) fails the job.

Sourcing rc files
-----------------

Through the :func:`~canary_pyt.directives.source` directive:

.. code-block:: python

   import canary_pyt
   canary_pyt.directives.source("setup-env.sh", when="platforms=linux")

   def test():
       ...  # do work

or through the ``canary.shell.source`` context manager:

.. code-block:: python

   import canary

   def test():
       with canary.shell.source("/path/to/setup-env.sh"):
           ...  # do work

Canary sources the file in a shell, and the variables it defines or changes become the
job's environment.  Only ``sh``-compatible files are supported.  The directive reads a
relative path from the test file's directory; ``canary.shell.source`` reads it from the
job's directory, where the test runs, so copy or link the file there or give the full
path.  A script that takes longer than ``CANARY_RCFILE_TIMEOUT`` seconds (default
``300``) fails the job.

An example
----------

This setup script exports the variables a solver needs:

.. literalinclude:: /examples/environment/setup-env.sh
   :language: sh

The test sources it with the directive, so the variables are set when its body starts,
and again for one block with ``canary.shell.source``, which restores the environment
afterwards:

.. literalinclude:: /examples/environment/source.pyt
   :language: python
   :lines: 5-

When the environment applies
----------------------------

The directives set up the job's environment before the test body starts: Canary loads
the modules first, then sources the rc files.  The changes last
until the job ends and do not leak into other jobs.  The context managers restore the
environment when the block exits, even if the block raises.
