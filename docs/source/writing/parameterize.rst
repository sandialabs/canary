.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-parameterize:

Parameterizing tests
====================

A single test file can generate many jobs, each with different parameters, using the
:func:`~canary_pyt.directives.parameterize` directive.  The test body reads the
parameter names and values from its job instance and runs one variation.  For
example

.. code-block:: python

    canary_pyt.directives.parameterize("odd,even", [(1, 2), (3, 4)])

creates two jobs: one with parameters ``odd=1`` and ``even=2``, and a second with
``odd=3`` and ``even=4``.  Each job runs in its own directory and reads its values
from ``canary.get_instance().parameters``.

:Directives: :func:`~canary_pyt.directives.parameterize`
:See also: :doc:`/writing/instance`, :doc:`/concepts/jobs`, :doc:`/writing/aggregate`

Job names
---------

A job's name is the file's name followed by ``name=value`` for each parameter, joined
with ``.`` and sorted by parameter name, as ``parameterize3.a=1.b=100000`` below.
Use that name to select a job on the command line or to depend on it.

.. _cpus-gpus-parameters:

Special parameter names
-----------------------

The ``cpus`` and ``gpus`` parameters are the number of CPUs and GPUs the job needs.
A job that does not define them needs one CPU and no GPUs.  Because they are
parameters, they appear in the job name, which makes ``parameterize("cpus", [1, 2, 4])``
the way to write a scaling study.  To give every job the same requirement without
changing its name, use the :func:`~canary_pyt.directives.cpus` and
:func:`~canary_pyt.directives.gpus` directives instead.

.. admonition:: vvtest compatibility

    The ``np`` and ``ndevice`` parameters are taken to be synonyms for ``cpus`` and ``gpus``, respectively.

The type argument
-----------------

``parameterize`` takes an optional ``type`` that sets how the parameters are generated
from ``values``.  There are three:

* :ref:`"list" <list-parameter-space>` (default)
* :ref:`"centered" <centered-parameter-space>`
* :ref:`"random" <random-parameter-space>`

The older spellings ``canary.list_parameter_space``, ``canary.centered_parameter_space``,
and ``canary.random_parameter_space`` are still accepted; they are these same strings.

.. _list-parameter-space:

type="list"
~~~~~~~~~~~

``names`` is a comma-separated string of names, or a tuple of names.  ``values`` is
the list of values such that ``values[i]`` holds the parameter values of the ``i``\ th
job.  Consequently ``len(names) == len(values[i])`` for all ``i``.  For example,

.. literalinclude:: /examples/parameterize/parameterize1.pyt
    :language: python

produces two jobs, one with ``a=1`` and another with ``a=4``, each executed in its own
directory:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe parameterize/parameterize1.pyt", "cwd": "examples"}]

.. image:: /dot/Simple.png
    :align: center

Several names can be given at once:

.. literalinclude:: /examples/parameterize/parameterize2.pyt
    :language: python

which results in these two jobs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe parameterize/parameterize2.pyt", "cwd": "examples"}]

.. _centered-parameter-space:

type="centered"
~~~~~~~~~~~~~~~

The centered parameter space computes parameter sets along one coordinate vector per
parameter, centered about the initial values.  ``names`` is a tuple or comma-separated
string of names, and ``values[i] = (initial_value, step_size, num_steps)`` gives the
initial value, the step size, and the number of steps for the ``i``\ th parameter.

The type is modeled on the capability of the same name in `Dakota
<https://www.sandia.gov/app/uploads/sites/241/2023/03/Users-6.13.0.pdf>`_.  It steps
along each dimension independently, ``num_steps`` times in each direction, so the
study has :math:`1 + 2\sum{n}` points.

.. literalinclude:: /examples/parameterize/centered_space.pyt
    :language: python

This example has two parameters with two steps each, so :math:`1 + 2(2 + 2) = 9` jobs,
plus the aggregate job that the file asks for:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe ./parameterize/centered_space.pyt", "cwd": "examples"}]

.. _random-parameter-space:

type="random"
~~~~~~~~~~~~~

The random parameter space draws random values.  ``names`` is as above, and
``values[i] = (start, stop)`` gives the range from which ``samples`` values (default
``10``) are drawn for the ``i``\ th parameter.  The draw is repeatable: ``random_seed``
defaults to ``1234.0``, so the same file generates the same jobs each time.

.. literalinclude:: /examples/parameterize/random_space.pyt
    :language: python

generates four jobs, with ``a`` drawn from ``0:5`` and ``b`` from ``6:10``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe ./parameterize/random_space.pyt", "cwd": "examples"}]

Combining multiple parameter sets
---------------------------------

When a file calls ``parameterize`` more than once, the jobs are the cartesian product
of the parameter sets:

.. image:: /dot/General.png
    :align: center

.. literalinclude:: /examples/parameterize/parameterize3.pyt
    :language: python

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe ./parameterize/parameterize3.pyt", "cwd": "examples"}]

Similarly,

.. literalinclude:: /examples/parameterize/parameterize4.pyt
    :language: python

results in these six jobs:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe ./parameterize/parameterize4.pyt", "cwd": "examples"}]

Parameterizing under a condition
--------------------------------

Add ``when`` to apply a parameter set only in some runs.  This file makes two jobs
normally, and four, one for each ``mode``, when you run ``canary run -o full``:

.. code-block:: python

    canary_pyt.directives.parameterize("size", [10, 20])
    canary_pyt.directives.parameterize("mode", ["fast", "slow"], when="options=full")

The conditions are described in :ref:`pyt-when`.

Running a job over its parameters afterward
-------------------------------------------

To run one more job after all of a file's parameterized jobs, to compare or combine
their results, add the :func:`~canary_pyt.directives.aggregate` directive.  See
:doc:`/writing/aggregate`.
