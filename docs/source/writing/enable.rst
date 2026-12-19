.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-enable:

Enabling and skipping jobs
==========================

A test file can keep itself out of a run, either always or unless a condition holds.
Use :func:`~canary_pyt.directives.enable` for conditions on the run, such as an
``-o`` option, a platform, or a parameter value, and
:func:`~canary_pyt.directives.skipif` for a condition you compute in Python.

:Directives: :func:`~canary_pyt.directives.enable`, :func:`~canary_pyt.directives.skipif`
:Commands: :ref:`canary run <canary-run>`, :ref:`canary find <canary-find>`
:See also: :ref:`pyt-when`, :doc:`/running/selecting`

Enabling a job with an option
-----------------------------

The following test runs when you pass ``-o enable`` to ``canary run``, and is left
out otherwise:

.. literalinclude:: /examples/enable/enable.pyt
    :language: python

Without the option, no job is selected, and ``canary run`` exits with code ``7``.
With the option, the job runs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./enable", "returns": 7, "cwd": "examples"}, {"args": "canary run -o enable ./enable", "cwd": "examples"}]

A job whose generation used an option runs in a directory under the options it used,
here ``+enable/enable``, so the job generated with and without ``-o enable`` keep
separate directories.  See :ref:`test-exec-dir`.

``enable(True, when=...)`` enables the job only where ``when`` holds, and
``enable(False, when=...)`` disables it where ``when`` holds.  ``enable(False)``
with no ``when`` disables the job in every run.  The first argument defaults to
``True``.  The conditions that ``when`` can test are listed in :ref:`pyt-when`:

.. code-block:: python

   canary_pyt.directives.enable(True, when="platforms='linux or darwin' options='not debug'")
   canary_pyt.directives.enable(False, when="parameters='size>1000'")

A job that is disabled is left out when Canary generates the jobs, so it never gets a
status.  To list which jobs were excluded and why, add ``--show-excluded-tests`` to
``canary run`` or ``canary find``.  The reason is ``enable=False`` or the condition
that did not hold.

Skipping a job
--------------

``skipif`` takes a Python value and a reason.  When the value is true, the job is
left out:

.. code-block:: python

   import sys
   import canary_pyt

   canary_pyt.directives.skipif(sys.platform == "darwin", reason="does not run on macOS")

``skipif`` has no ``when``, since its first argument can already say anything about
the environment.  Compute it from the platform, from environment variables, or from
whether a module is importable:

.. code-block:: python

   import importlib.util

   have_numpy = importlib.util.find_spec("numpy") is not None
   canary_pyt.directives.skipif(not have_numpy, reason="numpy is not installed")

The reason appears in the ``--show-excluded-tests`` listing.

Deciding inside the job
-----------------------

A job that finds, while it runs, that it cannot proceed ends as skipped by raising
``canary.TestSkipped("reason")``.  Unlike ``enable`` and ``skipif``, this gives the job
a status, ``skipped``, with the reason.  See :doc:`/concepts/status`.
