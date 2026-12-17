.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-execute-and-analyze:

Aggregate jobs
==============

An *aggregate job* is one extra job that a test file makes in addition to its
parameterized jobs.  It depends on all of them, so it runs after every one has
finished, and it can read all of their parameters and results.  Use it to compare or
combine the results of a parameter study, for example to check that an error shrinks
as a step size does.  Many tests are run in this execute-and-analyze pattern: the
parameterized jobs execute, and the aggregate job analyzes.

The :func:`~canary_pyt.directives.aggregate` directive adds the aggregate job to a
file.  Files written for older versions of Canary spell it ``analyze`` or
``generate_composite_base_case``, which remain as aliases.

:Directives: :func:`~canary_pyt.directives.aggregate`, :func:`~canary_pyt.directives.parameterize`
:See also: :doc:`/writing/parameterize`, :doc:`/writing/dependencies`, :doc:`/writing/instance`

An example
----------

This file parameterizes ``a`` over three values and asks for the aggregate job:

.. literalinclude:: /examples/aggregate/parameter_study.pyt
    :language: python
    :lines: 5-

The aggregate job has the file's name and depends on the three parameterized jobs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe aggregate/parameter_study.pyt", "cwd": "examples"}]

When the file runs, Canary runs the three ``a=`` jobs first and the aggregate job
after them:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./aggregate/parameter_study.pyt", "cwd": "examples"}]

If any parameterized job does not pass, the aggregate job is not run.  It gets the
status ``blocked`` (see :doc:`/writing/dependencies`).  The file must define at least
one parameter, or collection fails.

To run the aggregate job on another condition, give ``requires``.  It takes the values
that ``when`` takes for a dependency: ``on_failure``, ``always``, or an outcome name
such as ``diffed``.  ``requires="always"`` runs the aggregate job whatever its
parameterized jobs did, for example to summarize a study in which some jobs fail:

.. code-block:: python

   canary_pyt.directives.aggregate(requires="always")

One script for both kinds of job
--------------------------------

Every job made from the file runs the same script, so the script has to tell which
kind of job it is.  The aggregate job's instance is a ``canary.TestMultiInstance``,
and the parameterized jobs' instances are ordinary ``canary.TestInstance`` objects.
Branch on the type, and keep the work of each kind in its own function:

.. literalinclude:: /examples/aggregate/parameter_study.pyt
    :language: python
    :pyobject: run_case

.. literalinclude:: /examples/aggregate/parameter_study.pyt
    :language: python
    :pyobject: aggregate_results

.. literalinclude:: /examples/aggregate/parameter_study.pyt
    :language: python
    :pyobject: main

In the aggregate job, ``self.dependencies`` holds the instances of the parameterized
jobs.  Each has a ``working_directory``, where the job left the files the aggregate
job reads.

Reading the parameters of the parameterized jobs
------------------------------------------------

The parameters of each dependency are available from the dependency itself:

.. code-block:: python

    self = canary.get_instance()
    self.dependencies[0].parameters

or, all together, from the aggregate job's own ``parameters``, which hold one list
for each parameter name.  Consider this file:

.. literalinclude:: /examples/aggregate/multi_parameter.pyt
    :language: python
    :start-at: canary_pyt.directives.aggregate()
    :end-at: parameterize("a,b"

The values of ``cpus``, ``a``, and ``b`` for every dependency are then one
attribute away:

.. literalinclude:: /examples/aggregate/multi_parameter.pyt
    :language: python
    :start-at: assert sorted(case.parameters.cpus)
    :end-at: assert sorted(case.parameters.b)

The lists are in the order of ``dependencies``:
``self.dependencies[i].parameters.a == self.parameters.a[i]``.

Index ``parameters`` with a tuple of names for the table of those parameters, with one
tuple of values for each dependency:

.. literalinclude:: /examples/aggregate/multi_parameter.pyt
    :language: python
    :start-at: assert sorted(case.parameters[("cpus", "a", "b")])
    :end-before: for i, dep in enumerate

Options
-------

By default the aggregate job runs the same script as the other jobs.  Give
``flag="--name"`` to run the script with that argument for the aggregate job only, or
``script="other.py"`` to run a different script.  The argument list is in
:func:`~canary_pyt.directives.aggregate`.

Running only the aggregate job
------------------------------

After the jobs have run, the aggregate job can be run again without repeating the
parameterized jobs, which may be expensive.  Name the aggregate job's results
directory in the workspace view:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./aggregate/parameter_study.pyt", "cwd": "examples"}]
   :script: [{"args": "canary run ./TestResults/parameter_study", "cwd": "examples"}]

Or give its ID, which ``canary status`` and ``canary query`` list: ``canary run JOB_ID``.
Running ``canary run .`` from inside the job's directory works too, but prints a
warning that points to these two forms.
