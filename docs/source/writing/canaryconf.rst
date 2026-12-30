.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _user-canaryconf:

Project hooks with canaryconf.py
================================

A ``canaryconf.py`` is a Python file of hooks that applies only to jobs whose file is
in its directory or below, like pytest's ``conftest.py``.  Put the hooks for one
analysis beside its jobs: there is no ``-p`` to pass, no module name to keep unique,
and no need to check ``case.name`` inside the hook.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary runhook <canary-runhook>`
:See also: :doc:`/writing/dependencies`, :doc:`/running/runhook`, :doc:`/results/measurements`, :ref:`usage-plugins`

.. code-block:: text

   study/
     baseline/
       baseline.pyt
     follow_up/
       follow_up.pyt
       canaryconf.py        <- applies to study/follow_up/** only

.. code-block:: python

   # study/follow_up/canaryconf.py
   import canary

   @canary.hookimpl
   def canary_runtest_finish(case):
       # cwd is the job's workspace
       case.add_measurement("answer", float(open("answer.txt").read()))

.. code-block:: console

   canary run study

The hook runs for ``follow_up`` and never for ``baseline``.

Hooks and the job's process
---------------------------

Unlike pytest, Canary runs each job in its own process and the hooks in Canary's.  A
``canaryconf.py`` has no fixtures, and a monkeypatch in it does not reach the job.  To
give the job a value, set an environment variable for it:

.. code-block:: python

   @canary.hookimpl
   def canary_runtest_start(case):
       case.variables["MESH_DIR"] = "/data/meshes"

Do not import a ``canaryconf.py`` from a test file: many directories have one, so the
name is ambiguous.  Put code that test files and hooks share in a module with its own name.

Changes a ``canaryconf.py`` makes to ``os.environ``, ``sys.path`` or the working directory
when it is imported are undone, with a warning.

Shared tools and case-specific hooks
------------------------------------

Nest the files to share hooks across a study and keep each case's hooks with that case:

.. code-block:: text

   tools/
     rod_study_tools.py     <- helpers, on PYTHONPATH
   study/
     canaryconf.py          <- hooks for every job in the study
     baseline/
       canaryconf.py        <- hooks for the baseline only
       rod.pyt
     case-1/
       canaryconf.py        <- hooks for case-1 only
       rod.pyt

.. code-block:: python

   # study/case-1/canaryconf.py
   import canary
   from rod_study_tools import load_result  # from tools/, on PYTHONPATH

   @canary.hookimpl
   def canary_runtest_finish(case):
       case.add_measurement("study.case1.peak", load_result()["peak"])

.. code-block:: console

   PYTHONPATH=$PWD/tools canary run study

A job in ``case-1`` gets the hooks of ``study/canaryconf.py`` and
``study/case-1/canaryconf.py``, never those of ``baseline``, so no hook has to check
which job it is running for.

* A ``canaryconf.py`` is imported as a standalone module, and canary does not put its
  directory on ``sys.path``: it cannot import a module beside it.  Put shared helpers
  in a package that is installed, or in a directory on ``PYTHONPATH``, and use the
  same ``PYTHONPATH`` for every command that runs hooks (``canary run``,
  ``canary runhook``), so they resolve the same helpers.
* A ``canaryconf.py`` is imported in more than one process: by ``canary run`` while it
  builds the jobs, again in the process that runs each job's hooks, and by
  ``canary runhook``.  Keep expensive or side-effecting work out of its top level and
  inside the hooks.
* For one job, hooks of the inner file run before those of the outer one.  A case hook
  that needs a value the study hook records should mark the study hook
  ``@canary.hookimpl(tryfirst=True)``.
* Measurement names are shared by every hook on a job: when two files record one name,
  the first value is kept and the second logs a warning.  Name them by level (``study.error``,
  ``study.case1.peak``).

Scope
-----

* Every ``canaryconf.py`` from the workspace (the directory holding ``.canary``) down to a
  job's file applies to that job, outermost first, however the run names the jobs:
  ``canary run study/baseline`` still applies ``study/canaryconf.py``.  Nothing above the
  workspace is loaded; for tests outside any workspace the search stops at the test root.
  A sibling directory's file never applies.
* A job's directory is the one it was added from.  When that is not on this machine (a
  workspace used from two hosts, or moved), it is looked for where the workspace is now, or
  where ``paths:remap`` says (see :ref:`moving-a-workspace`); if it is not found,
  ``canary runhook`` warns that its hooks do not run.
* Hooks that take a ``case`` argument (``canary_runtest_start``, ``canary_runtest``,
  ``canary_runtest_finish``, ``canary_runtest_rebaseline``, ``canary_runtest_launcher``,
  and plugin hooks such as the CDash ones) do nothing for jobs outside the directory, nor for
  the batches of an HPC run, which are not jobs of any test file.
* Other hooks (``canary_session_start``, ``canary_session_finish``, ...) apply to the whole
  session once any job under the file is loaded.
* Hooks that fire before jobs exist (``canary_addoption``, ``canary_addcommand``,
  ``canary_configure``, ``canary_addconfig``, collection and generation hooks) are never
  seen from a ``canaryconf.py``.  Use ``-p``, ``CANARY_PLUGINS`` or ``canaryhooks.py``
  for those; see :ref:`usage-plugins`.

Loading
-------

A ``canaryconf.py`` is imported when a job under it is built or starts in a worker, so
reruns, ``canary runhook``, ``canary rebaseline``, reports and HPC batch children load it
the same way a fresh run does.  A file that fails to import is reported as an error
and skipped.  The jobs it governs still run, but a job that passes is marked
``PASS_WITH_ERRORS`` with the import error as its reason (other outcomes keep theirs
and gain the error in their reason), so missing notes and measurements do not go
unnoticed.

.. note::

   ``canary_setup`` and ``canary_teardown`` functions in a ``canaryconf.py`` no longer
   run (2026.12), and Canary warns when it finds them.  Make the setup a job and have
   the other jobs depend on it (:ref:`user-dependencies`).
