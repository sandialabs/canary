.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-refinement:

9. A mesh refinement pipeline on a cluster
==========================================

Developing a finite element code means running the same pipeline many times: make a mesh, solve,
post-process, compare.  This chapter builds one for a small code and runs it on a laptop and then under
a scheduler.  It uses parameters, dependencies, hooks and batches from the earlier chapters.

The code
--------

``refinement/fem1d.py`` stands in for your code.  It is a program with no knowledge of Canary: ``fem1d.py
mesh`` writes a mesh, and ``fem1d.py solve`` solves a Poisson problem on it with linear elements, writes the
solution to a binary file, and prints its error norms.

The steps
---------

Each step is a test file.  ``mesh.pyt`` makes one mesh for each resolution ``n``:

.. literalinclude:: /examples/refinement/mesh.pyt
   :language: python
   :start-at: import subprocess

``poisson.pyt`` has the same values of ``n``.  ``depends_on("mesh.n=${n}")`` pairs each solve with the mesh
of its own resolution:

.. literalinclude:: /examples/refinement/poisson.pyt
   :language: python
   :start-at: import subprocess

``convergence.pyt`` waits for every solve, and computes the order of convergence from the two finest:

.. literalinclude:: /examples/refinement/convergence.pyt
   :language: python
   :start-at: canary_pyt.directives.keywords
   :end-before: if __name__

It is a test as well: it fails if an order is not the one the theory gives.  Print the graph before you
run it:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -g ./refinement", "cwd": "examples"}]

Notes and measurements
----------------------

The solves and the convergence check write their numbers to ``result.json``, and the hooks pass over
what a job did not write, so one ``canaryconf.py`` serves all three steps:

.. literalinclude:: /examples/refinement/canaryconf.py
   :language: python
   :start-at: CODE

The start hook asks the code for its version, so each run says which build made it.  While you are
changing the code, note its git commit too, as in :doc:`/results/provenance`, and commit before you run:
nobody can rebuild an uncommitted version.

Run it
------

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./refinement", "cwd": "examples"}]

Then compare the resolutions, and read the orders:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./refinement", "cwd": "examples"}]
   :script: [{"args": "canary query poisson.n=8 measurements.fem1d.error_l2", "cwd": "examples"}, {"args": "canary query poisson.n=16 measurements.fem1d.error_l2", "cwd": "examples"}, {"args": "canary query poisson.n=32 measurements.fem1d.error_l2", "cwd": "examples"}, {"args": "canary query poisson.n=64 measurements.fem1d.error_l2", "cwd": "examples"}, {"args": "canary query convergence measurements.fem1d.order_l2", "cwd": "examples"}, {"args": "canary annotate poisson.n=64", "cwd": "examples"}]

After you change the post-processing, ``canary run convergence`` runs that step alone, on the solutions
you have.  After you change the solver, ``canary run --only changed ./refinement`` runs the meshes and
the solves, because they link ``fem1d.py``, and then ``convergence``, because it depends on them.

.. _tutorial-large-files:

Large files
-----------

Meshes and solutions are often too big to copy into every job that uses them.

- Read a file where the job that made it left it, as ``poisson.pyt`` reads the mesh, through the
  dependency's ``working_directory``.  A code that insists on finding its input in the current directory
  can have a symbolic link: ``os.symlink(mesh, "mesh.json")``.
- Leave a large output in the job's directory, and record its path as a measurement, as the hook does
  for ``solution.bin``.  A path relative to the job's directory stays right when the workspace moves;
  ``canary location JOB`` prints the directory.
- If the output has to go elsewhere, such as a scratch file system, have the job write it there and
  record the absolute path.  Canary does not manage that file: put the session (``CANARY_SESSION``) in its
  path, so that the next run does not overwrite it, and delete it yourself.
- Do not put the contents of a field in a measurement.  Measurements are stored in the database, so keep
  them to norms, extrema and timings.

Under a scheduler
-----------------

The same files run in batches.  This submits them to Slurm:

.. code-block:: console

   $ canary hpc run --backend slurm --submit-arg="-A ABC123,-q debug" --batch-spec atomic ./refinement

The batch spec matters for a pipeline.  By default a step waits for the batches of the step before it, so
this pipeline would wait in the queue three times.  ``atomic`` keeps jobs that depend on each other in one
batch, which waits once.  Use the default, ``duration=30m``, when a step has enough work to fill batches
of its own.  :doc:`/running/hpc/batching` describes the choices.

Canary asks for wall time from the jobs' timeouts, and later from how long they took, so give each test file a
realistic ``timeout``.  A code that runs in parallel states what it needs as parameters:

.. code-block:: python

   canary_pyt.directives.parameterize("n,cpus", [(8, 1), (16, 4), (32, 32), (64, 256)])

and starts one rank for each CPU it was given:

.. code-block:: python

   self = canary.get_instance()
   subprocess.run(["mpiexec", "-n", str(self.cpus), "my_solver", "mesh.g"], check=True)

Without a scheduler at hand, ``--backend shell`` runs the batch here:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary hpc run --backend shell --batch-spec atomic ./refinement", "cwd": "examples"}, {"args": "canary info LATEST", "cwd": "examples"}]

The results read the same as after a local run, with one catch: do not write ``JOB@LATEST``.
``LATEST`` is the session that submitted the batch, and the jobs ran in the batch's own
(:ref:`hpc-latest`).

See also
--------

* :doc:`/running/hpc/index` for the options, timeouts and monitoring of batches.
* :doc:`/running/rerun` for choosing what to run again.
* :doc:`/writing/dependencies` and :doc:`/writing/aggregate` for other ways to connect jobs.
* :doc:`/results/measurements` for recording and querying values.
