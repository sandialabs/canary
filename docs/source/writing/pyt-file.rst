.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_pyt:

The .pyt file
=============

A ``.pyt`` file is a Python script with two parts: *directives* at module scope,
which tell Canary how to build jobs from the file, and a body that runs when the
file is executed as a job.  Directives come from the ``canary_pyt`` module, and the
body reads what it needs from the running job through ``canary.get_instance()``.

:Directives: :doc:`/reference/directives/index`
:See also: :doc:`/concepts/test-files`, :doc:`/start/tutorial/first-test`, :doc:`/writing/instance`

Layout of a file
----------------

Put imports first, then the directives, then the test body, and start the body
only under ``if __name__ == "__main__"``:

.. literalinclude:: /examples/basic/first/first.pyt
   :language: python
   :lines: 5-

The file passes when it exits with code ``0``.  Canary defines other exit codes for
a diff, a skip, and a timeout; see :doc:`/writing/expected-status` and
:doc:`/concepts/status`.

Canary imports the file to read its directives, and it does this while generating
jobs, before anything runs.  During that import ``__name__`` is ``"__load__"``, each
directive records its call instead of acting, and the body is never entered.  Three
consequences follow:

* Code at module scope runs once for every collection, so keep it free of side
  effects such as printing, reading files, or starting programs.
* A directive is recorded only if it executes at module scope.  A directive inside a
  function, or under ``if __name__ == "__main__"``, is silently ignored.
* The arguments to a directive are ordinary Python.  Compute them with variables,
  loops, or ``sys.platform`` as long as the computation has no side effects.

Import directives with ``import canary_pyt`` and call them as
``canary_pyt.directives.NAME(...)``.  The ``canary`` module is the other import a test
usually needs, for ``canary.get_instance()`` and the exceptions described in
:doc:`/writing/expected-status`.

Directives
----------

Every directive is documented, with its arguments, in :doc:`/reference/directives/index`.
This table says which page of this chapter covers each group.

.. list-table::
   :header-rows: 1
   :widths: 28 40 32

   * - Purpose
     - Directives
     - Page
   * - Describe the job
     - :func:`~canary_pyt.directives.keywords`, :func:`~canary_pyt.directives.owners`,
       :func:`~canary_pyt.directives.description`, :func:`~canary_pyt.directives.set_attribute`
     - This page
   * - Name and place the job
     - :func:`~canary_pyt.directives.testname`, :func:`~canary_pyt.directives.set_id`,
       :func:`~canary_pyt.directives.execution_path`
     - This page
   * - Generate variants
     - :func:`~canary_pyt.directives.parameterize`
     - :doc:`/writing/parameterize`
   * - Resources and time
     - :func:`~canary_pyt.directives.cpus`, :func:`~canary_pyt.directives.gpus`,
       :func:`~canary_pyt.directives.nodes`, :func:`~canary_pyt.directives.exclusive`,
       :func:`~canary_pyt.directives.timeout`
     - This page
   * - Order jobs
     - :func:`~canary_pyt.directives.depends_on`, :func:`~canary_pyt.directives.aggregate`
     - :doc:`/writing/dependencies`, :doc:`/writing/aggregate`
   * - Input files and output files
     - :func:`~canary_pyt.directives.copy`, :func:`~canary_pyt.directives.link`,
       :func:`~canary_pyt.directives.artifact`
     - :doc:`/writing/copy-and-link`
   * - Select or skip
     - :func:`~canary_pyt.directives.enable`, :func:`~canary_pyt.directives.skipif`
     - :doc:`/writing/enable`
   * - Expected results
     - :func:`~canary_pyt.directives.xfail`, :func:`~canary_pyt.directives.xdiff`,
       :func:`~canary_pyt.directives.baseline`
     - :doc:`/writing/expected-status`, :doc:`/writing/rebaseline`
   * - Environment
     - :func:`~canary_pyt.directives.load_module`, :func:`~canary_pyt.directives.source`
     - :doc:`/writing/environment`
   * - Per-job setup and cleanup
     - :func:`~canary_pyt.directives.setup`, :func:`~canary_pyt.directives.teardown`
     - This page
   * - Quiet collection warnings
     - :func:`~canary_pyt.directives.filter_warnings`
     - This page

Calling a directive more than once
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Some directives accumulate.  Every ``keywords`` call adds keywords, every ``copy``
adds files, and every ``depends_on`` adds a dependency.  ``parameterize`` calls
combine into the cartesian product of their values (see :doc:`/writing/parameterize`).

For a setting that has one value, such as ``timeout``, the last call that applies
wins.  This lets a conditional call override a default:

.. code-block:: python

   canary_pyt.directives.timeout("5m")
   canary_pyt.directives.timeout("30m", when="options=large")

.. _pyt-when:

Restricting a directive with ``when``
-------------------------------------

Most directives accept ``when``, which limits the directive to the jobs and runs
where it holds.  ``when`` is a string of ``name=expression`` terms, all of which must
be true, or an equivalent ``dict``:

.. code-block:: python

   canary_pyt.directives.parameterize("cpus", [1, 4], when="platforms=linux options=large")
   canary_pyt.directives.parameterize("cpus", [1, 4], when={"platforms": "linux", "options": "large"})

The names are:

``options``
   The ``-o`` options of this run: ``canary run -o large`` makes ``options=large``
   true.  The expression is boolean, so ``options="not dbg"`` and ``options="a or b"``
   work.
``platforms``
   The platform names of the machine, ``linux`` or ``darwin`` for instance.  Set
   ``CANARY_PLATFORMS`` to add names, to activate platform-specific directives on a
   machine that does not report them.
``parameters``
   A condition on the job's parameters, such as ``parameters='cpus>1'`` or
   ``parameters='a=6'``.
``testname``
   The job's test name, which is the file name unless ``testname`` renames it.

``option``, ``platform``, ``parameter``, and ``name`` are accepted as singular
spellings of these.  Any other name is an error.

``when`` takes a different meaning inside the dictionary form of ``depends_on``,
where it states which outcome of the upstream job lets this job run.  See
:doc:`/writing/dependencies`.

Not every directive can test every name.  The page for a directive in the reference
lists the conditions it accepts, and ``skipif`` takes no ``when`` at all: its first
argument is already a Python expression.

When a directive is limited by ``when``, a job for which it does not hold behaves
as if the line was absent:

.. code-block:: python

   canary_pyt.directives.parameterize("size", [10, 20])
   canary_pyt.directives.cpus(8, when="parameters='size>10'")

Describing the job
------------------

:func:`~canary_pyt.directives.keywords` labels the job for selection with
``canary run -k``.  A job also carries implicit keywords: its name, the file's base
name, the names of its parameters, and its result (``pass``, ``fail``, ``diff``,
``timeout``, ``ready``).  :func:`~canary_pyt.directives.owners` records who to ask
about the job and is selectable with ``--owner``.  :func:`~canary_pyt.directives.description`
stores a sentence for reports, and :func:`~canary_pyt.directives.set_attribute` stores
arbitrary name and value pairs, which the job reads back from
``canary.get_instance().attributes``.

.. code-block:: python

   canary_pyt.directives.keywords("fast", "regression")
   canary_pyt.directives.owners("alice")
   canary_pyt.directives.set_attribute(program="solver")

Names, IDs, and directories
---------------------------

A file makes one family of jobs named after the file.  :func:`~canary_pyt.directives.testname`
changes that name, and calling it several times makes one family per name from the
same file, so the body has to branch on ``canary.get_instance().name``.

Job names are the family name followed by ``name=value`` for each parameter, with the
parameters sorted by name: ``parameterize4.a=1.b=100000.cpus=4``.  A ``cpus``,
``gpus``, or ``nodes`` set with its own directive is not a parameter and stays out of
the name.

Each job also has an ID, derived from the family, the file's path, and the
parameters.  :func:`~canary_pyt.directives.set_id` replaces it for tests that other
tools refer to by ID.  The ID must match ``[0-9a-f_]{8,64}`` after lower-casing and
must be unique in the run.  A parameterized file gives each job its own ID by using a
template that names the parameters:

.. code-block:: python

   canary_pyt.directives.parameterize("p", [1, 2])
   canary_pyt.directives.set_id("deadbeef{p}")

This generates the IDs ``deadbeef1`` and ``deadbeef2``.  ``${p}`` works as well, and
upper-case spellings of the parameter names are accepted.  For an
:doc:`aggregate job </writing/aggregate>` the parameters expand to empty strings.

:func:`~canary_pyt.directives.execution_path` sets the directory the job runs in,
relative to the test file's directory, in place of the default location derived from
the file and the job name.

Resources and timeout
---------------------

A job asks for one CPU and no GPUs unless it says otherwise.
:func:`~canary_pyt.directives.cpus`, :func:`~canary_pyt.directives.gpus`, and
:func:`~canary_pyt.directives.nodes` set a fixed requirement for every job the file
makes:

.. code-block:: python

   canary_pyt.directives.cpus(4)
   canary_pyt.directives.gpus(1)

To make a family of jobs that differ in their resources, parameterize ``cpus`` or
``gpus`` instead (see :ref:`cpus-gpus-parameters`).  Then the count appears in each
job's name.  Canary schedules jobs against the resource pool described in
:doc:`/concepts/resources`, and the job reads what it was given from
``instance.cpu_ids`` and ``instance.gpu_ids``.

A job that runs an MPI program starts it with as many ranks as it was given CPUs.
Canary does not wrap the program in ``mpiexec``; the test does, and finds the
launcher itself.  This test is skipped where MPI is not installed, and is off unless
the run turns it on with ``-o mpi``:

.. literalinclude:: /examples/resources/mpi.pyt
   :language: python
   :lines: 5-

:func:`~canary_pyt.directives.exclusive` keeps a job from running alongside any
other job.

:func:`~canary_pyt.directives.timeout` takes seconds or a string such as ``"20m"``,
``"1h 20m"``, or ``"2:30:00"``.  Without it, the timeout comes from the job's
``fast`` or ``long`` keyword or from the default; see :doc:`/concepts/runtime-environment`.

Setup and teardown functions
----------------------------

Decorate a top-level function with ``@canary_pyt.directives.setup`` to run it in the
job's process just before the body, and with ``@canary_pyt.directives.teardown`` to
run it after the body whatever its result.  Each receives the running job.  A file
has at most one of each, and a job whose setup function raises is marked broken
without running its body.  Both run in the job's workspace.  Here setup writes the
input the body reads, and teardown records the body's answer as a measurement:

.. literalinclude:: /examples/pyt_file/setup_teardown.pyt
    :language: python
    :lines: 5-

After the run, the job's workspace holds both files and the answer is saved with the job:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./pyt_file/setup_teardown.pyt", "cwd": "examples"}]
   :script: [{"args": "ls $(canary location -j setup_teardown_example)", "cwd": "examples"}, {"args": "canary query job setup_teardown_example measurements.answer", "cwd": "examples"}]

For setup that several jobs share, make the setup a job and have the others depend on
it (see :doc:`/writing/dependencies`).

Quiet collection warnings
-------------------------

``canary_pyt.directives.filter_warnings(True)`` suppresses the warnings Canary prints
about this file while it generates jobs.
