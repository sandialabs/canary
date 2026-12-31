.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _writing-instance:

Reading job data in the test
============================

A running job reads its parameters, resources, dependencies, and working directory
from the job instance, which ``canary.get_instance()`` returns.  The instance is
built from the job's ``testcase.lock`` file, so a script can also read it after the
fact, from the job's directory.  Canary writes that file when the job is set up and when
it ends; writing to it changes nothing canary keeps.

:API: ``canary.get_instance``, ``canary.TestInstance``, ``canary.TestMultiInstance``
:See also: :doc:`/writing/parameterize`, :doc:`/writing/aggregate`, :doc:`/results/measurements`

.. code-block:: python

   import canary

   def test():
       self = canary.get_instance()
       print(self.name, self.parameters.a, self.cpus)

``get_instance()`` finds the job through the lock file in the current directory, or
through the ``CANARY_LOCKFILE`` environment variable.  When it finds neither, as when
you run the script by hand outside a job, it returns an object that is false in a
boolean test and raises an error on any attribute, so test ``if not instance`` before
you rely on it.

Attributes
----------

``name``, ``family``, ``id``
   The job's name (``a.size=1``), the family it belongs to (``a``), and its ID.
``file``, ``file_root``, ``file_path``
   The test file's path, its collection root, and its path below the root.
``parameters``
   The job's parameters.  Read one as ``self.parameters.size`` or
   ``self.parameters["size"]``, use ``self.parameters.get("size", default)`` for an optional
   one, and test ``"size" in self.parameters``.  ``cpus`` and ``gpus`` are included
   when the job has them, whether set by a directive or by ``parameterize``.
``keywords``
   The job's keywords.
``cpu_ids``, ``gpu_ids``, ``cpus``, ``gpus``
   The IDs of the CPUs and GPUs assigned to the job, and their counts.  For a job on
   several nodes the IDs of all its nodes are in one list, so the same ID can appear
   more than once.
``node_ids``, ``resources_by_node``
   The IDs of the job's nodes, in allocation order, and the IDs it was given on each:
   ``self.resources_by_node[node]["cpus"]``.  See :ref:`resource-env-vars`.
``timeout``
   The job's timeout in seconds.
``working_directory``
   The directory the job runs in.  Input files copied or linked by the job are here.
``dependencies``
   The instances of the jobs this job depends on, in the order they are declared.
   Each has the same attributes, including ``working_directory``, ``parameters``,
   ``status``, and ``returncode``.  A dependency's own ``dependencies`` are the jobs it
   depends on, and so on to any depth.  They are read from that dependency's lock file, so
   the session it ran in must still exist.
``attributes``
   The values set with ``set_attribute``.
``status``, ``state``, ``returncode``, ``start``, ``stop``
   The job's status, its phase, its exit code, and its start and stop times.
``ofile``, ``efile``, ``lockfile``
   The names of the output and error files, and the path of the lock file.
``sources``
   The files the job copies, links, or only records, grouped by action.
``variables``
   Environment variables Canary defines for the job.

Methods
-------

``get_dependency(name, **params)``
   Returns the dependency named ``name`` (a job name or a family) whose parameters
   include ``params``, or ``None``.
``output()``
   Returns the text the job has written to its output and error files.
``logfile()``
   Returns the path of the output file.
``open()``
   Returns a context manager for recording measurements and notes on the job's run:

   .. code-block:: python

      with self.open() as f:
          f.add_measurement("max_stress", 412.5)
          f.add_note("solved with my_fe_solver 2026.2")

   Canary journals them when the block exits; the job's lock file shows the measurements
   once the run ends, and ``canary annotate JOB`` the notes.  See :doc:`/results/measurements`.

Aggregate jobs
--------------

The job made by ``aggregate`` is a ``canary.TestMultiInstance``.  It has the same
attributes, and its ``parameters`` hold one list per parameter name with one entry
per dependency, in the order of ``dependencies``.  :doc:`/writing/aggregate` shows how
to use it.
