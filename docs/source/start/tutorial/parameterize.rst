.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-parameterize:

3. Parameterizing a test
========================

One test file can produce many jobs. :func:`canary_pyt.directives.parameterize`
gives the file a parameter and its values, and Canary creates one job spec per
value.

One parameter
-------------

.. literalinclude:: /examples/parameterize/parameterize1.pyt
   :language: python
   :lines: 5-

The test reads its own parameters through :func:`canary.get_instance`.
``canary describe`` shows the specs a file produces without running anything:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe parameterize/parameterize1.pyt", "cwd": "examples"}]

Each job runs in its own directory, named after the test and its parameters:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run parameterize/parameterize1.pyt", "cwd": "examples"}, {"args": "ls -F TestResults", "cwd": "examples"}]

Several parameters
------------------

Name several parameters together to give them values as rows. Here each row
is one ``(a, b)`` pair:

.. literalinclude:: /examples/parameterize/parameterize2.pyt
   :language: python
   :start-at: parameterize("a,b"
   :end-at: parameterize("a,b"

Separate ``parameterize`` calls combine as a Cartesian product. Two values of
``a`` times three of ``b`` give six specs:

.. literalinclude:: /examples/parameterize/parameterize3.pyt
   :language: python
   :start-at: parameterize("a"
   :end-at: parameterize("b"

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary describe parameterize/parameterize3.pyt", "cwd": "examples"}]

Parameters that request resources
---------------------------------

``cpus`` and ``gpus`` are not ordinary parameters. They tell Canary how many
of each resource the job needs, and Canary runs it only when that many are
free. Any other parameter named after a resource in the resource pool works
the same way. :doc:`/start/tutorial/resources` covers the pool.

.. literalinclude:: /examples/parameterize/parameterize4.pyt
   :language: python
   :start-at: parameterize("a,b"
   :end-at: parameterize("cpus"

Select jobs by parameter
------------------------

``-p`` selects jobs by a parameter expression, as ``-k`` does by keyword:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run -p 'a==4' ./parameterize", "cwd": "examples"}]

See also
--------

* :doc:`/writing/parameterize` for centered and random parameter spaces.
* :doc:`/running/finding-tests` for parameter expressions.
