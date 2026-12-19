.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _user-dependencies:

Job dependencies
================

A job can depend on other jobs, to consume what they produced or to run only after
they finish.  Canary runs a job only after its dependencies are done, passes it their
instances, and gives it the status ``blocked`` when the outcome of a dependency does
not allow it to run.  Together, all of the dependencies form a directed acyclic graph
that fixes the order of execution.

:Directives: :func:`~canary_pyt.directives.depends_on`, :func:`~canary_pyt.directives.aggregate`
:Commands: :ref:`canary find <canary-find>`, :ref:`canary describe <canary-describe>`
:See also: :doc:`/writing/aggregate`, :doc:`/start/tutorial/dependencies`, :doc:`/writing/instance`

Depending on another job
------------------------

Name the job to run first:

.. code-block:: python

   import canary_pyt

   canary_pyt.directives.depends_on("setup")

At run time the dependency's instance is in the job's ``dependencies`` list:

.. literalinclude:: /examples/dependencies/basic/depends_on_a.pyt
   :language: python
   :lines: 5-

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./dependencies/basic", "cwd": "examples"}]

Naming the dependencies
~~~~~~~~~~~~~~~~~~~~~~~

The argument to ``depends_on`` is a pattern.  It matches a job if it equals, or is a
shell-style glob matching, the job's name (``breakfast.dish=spam``), its family
(``breakfast``), or the path of its test file.  Several patterns in one string,
separated by whitespace, are alternatives.

.. code-block:: python

   canary_pyt.directives.depends_on("breakfast.dish=spam")   # one job
   canary_pyt.directives.depends_on("ingredients.type=*")    # every job of a family
   canary_pyt.directives.depends_on("setup_db setup_cache")  # two jobs

A pattern must match at least one job, or Canary stops with an error naming the
pattern.  Use ``expects`` (below) to change how many matches are acceptable.

Parameters of the dependent job can be written into the pattern with ``${name}``, so
each job of a parameterized file depends on the matching job of another:

.. code-block:: python

   canary_pyt.directives.parameterize("size", ["small", "large"])
   canary_pyt.directives.depends_on("setup.size=${size}")

Here ``use.size=small`` depends on ``setup.size=small``, and ``use.size=large`` on
``setup.size=large``.  Print the resulting graph with ``canary find -g``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary find -k 'not kitchen_sink' -g ./dependencies/multi", "cwd": "examples"}]

Outcomes and counts
~~~~~~~~~~~~~~~~~~~

To say more than a name, pass a mapping with the key ``job`` and any of ``when`` and
``expects``:

.. code-block:: python

   canary_pyt.directives.depends_on({"job": "build", "when": "always", "expects": 1})

``when`` is the outcome of the dependency that lets this job run:

``on_success``
   The default.  The dependency passed, including an expected failure or diff.
``on_failure``
   The dependency failed, diffed, timed out, or ended in another failing outcome.
``always``
   Any result, once the dependency is done.  ``"*"`` is a synonym.
An outcome name
   Only that outcome: ``diffed``, ``failed``, ``timeout``, ``success``, ``xfail``,
   and so on, in lower case.

When the dependency's outcome does not satisfy ``when``, the dependent job does not
run.  It gets the status ``blocked``, with the reason ``Dependency NAME finished with
'FAILED'; needed 'on_success'``.  A job that diffs does not satisfy ``on_success``,
so a job that depends on a diffing job is blocked unless it asks for ``always`` or
``diffed``.

This example runs a recovery job only when ``willfail`` fails:

.. literalinclude:: /examples/dependencies/result/depends_on_willfail.pyt
   :language: python
   :lines: 5-

``willfail`` fails, so the session's exit code is non-zero even though the dependent
job passes:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./dependencies/result", "returns": 8, "cwd": "examples"}]

``expects`` is how many jobs the pattern must match: ``"+"`` for one or more (the
default), ``"?"`` for at most one, ``"*"`` for any number including none, or an
integer for exactly that many.

Several patterns that match the same job
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A job matched by more than one of a file's ``depends_on`` calls is one dependency,
not two.  With ``depends_on("base.n=*")`` and ``depends_on("base.n=1")``, ``base.n=1``
is a dependency once.

The calls must agree on the outcome.  If one needs the job to succeed and another
accepts any result, Canary does not choose between them.  It stops generating jobs with an
error naming both patterns and the job.  Narrow one of the patterns so that the job
matches only one of them.

Reading the dependencies
------------------------

Each element of ``canary.get_instance().dependencies`` is the instance of an upstream
job, with its ``name``, ``family``, ``parameters``, ``status``, and
``working_directory``.  Read the files the upstream job wrote from its working
directory.  ``get_instance().get_dependency("breakfast", dish="spam")`` returns the one
whose parameters match.  See :doc:`/writing/instance`.

Dependencies across files
-------------------------

A pattern is matched against every job generated in the run, so a dependency may be
in another file or directory, as long as the run generates both.  If a pattern matches
nothing, the run stops with an error such as ``a: pattern 'nothere' expected at least
1 match, got 0``.  It also stops, naming the cycle, when jobs depend on each other:
``Dependency cycle detected: a -> b -> a``.

Shared setup
------------

To set something up for several jobs, make the setup a job and have the others depend
on it.

Jobs that follow all the parameterizations of a file
----------------------------------------------------

A file that parameterizes itself can also make a job that depends on all of its own
parameterized jobs.  That is the :doc:`aggregate job </writing/aggregate>`.
