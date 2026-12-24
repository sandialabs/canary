.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _getting-started:

Quick start
===========

Install Canary, get the examples, and run one of them:

.. code-block:: console

   python3 -m pip install canary-wm
   canary fetch examples
   cd examples

``basic/first/first.pyt`` is a test file, a Python script that Canary runs as a job:

.. literalinclude:: /examples/basic/first/first.pyt
   :language: python
   :lines: 5-

``canary run`` finds the test files under a path and runs them:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./basic", "cwd": "examples"}]

``canary status`` shows the latest result of each job.  Results stay in the ``.canary``
directory, so you can ask at any time:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./basic", "cwd": "examples"}]
   :script: [{"args": "canary status", "cwd": "examples"}]

``canary log -j NAME`` prints what a job wrote.

The :doc:`tutorial </start/tutorial/index>` starts from this test and explains each step.  See
:doc:`/start/installing` for virtual environments and installing from source.
