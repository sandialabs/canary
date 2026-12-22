.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-generator:

Adding a test-file format
=========================

Canary reads no test format itself.  A *generator* recognizes files by name and turns
each into job specs, and ``.pyt`` files, VVTest files, and CTest files each have one.  To
let Canary run tests defined in your own files, write a generator.

A generator is a subclass of ``canary.AbstractTestGenerator`` with these members:

``file_patterns``
   A tuple of ``fnmatch`` patterns for the file names it handles.  Canary compares
   each pattern with the file's base name, so ``("test_*.yaml",)`` matches
   ``mesh/test_hello.yaml``.

``lock(on_options=None)``
   Reads the file and returns a list of ``canary.JobSpec``, one per job.  Canary calls
   it when it generates jobs.  A job that the ``-o``/``on_options`` filter excludes
   should be masked rather than dropped.

``describe(on_options=None)``
   Optional.  Returns the text ``canary describe FILE`` prints.  The default is the
   generator's ``repr``.

``matches(path)``
   Optional class method.  The default checks ``file_patterns``.  Override it when a
   file name is not enough to decide.

The base class sets ``self.root``, ``self.path`` (relative to the root), and ``self.file``
(the full path) when it is constructed.

Register the class from the ``canary_collect_start`` hook:

.. code-block:: python

   @canary.hookimpl
   def canary_collect_start(collector) -> None:
       collector.add_generator(MyGenerator)

Each ``JobSpec`` needs ``file_root`` and ``file_path`` (from ``self.root`` and
``self.path``) and a ``command``, the argument list Canary runs in the job's
directory.  Set ``family`` to name the job; give jobs of one family distinct
``parameters`` so their names and IDs differ.  ``keywords``, ``attributes``,
``timeout``, ``environment``, ``dependencies`` and the other fields are optional;
see :class:`canary.JobSpec`.

Example
-------

This generator reads YAML files such as ``test_hello.yaml``:

.. literalinclude:: /examples/plugins/test_hello.yaml
   :language: yaml
   :caption: test_hello.yaml

It takes the cartesian product of ``parameters`` and creates a job for each
combination, substituting ``${name}`` in ``script``:

.. literalinclude:: /examples/plugins/yaml_generator.py
   :language: python
   :caption: yaml_generator.py
   :lines: 5-

It has three parts:

* ``canary_collect_start`` is a hook.  Canary calls it when collection starts, and the
  plugin registers its generator with the collector.
* ``file_patterns`` tells the collector which files the generator wants, here
  ``test_*.yaml``.
* ``lock()`` reads one file and returns its :class:`canary.JobSpec` objects.  Each spec
  carries the job's ``family`` (name), ``keywords``, ``parameters`` and the ``command``
  to run.  ``describe()`` is optional and backs ``canary describe``.

Load it with ``-p``.  The module must be importable, so this example puts its directory
on ``PYTHONPATH``.  To load a plugin without ``-p``, install it as a package with a
``canary`` entry point, as Canary's own plugins are.

.. doc-run::
   :before_script: [{"args": "cp $examples/plugins/yaml_generator.py $examples/plugins/test_hello.yaml ."}]
   :script: [{"args": "PYTHONPATH=. canary -p yaml_generator describe test_hello.yaml"}, {"args": "PYTHONPATH=. canary -p yaml_generator run ."}]

If Canary finds no jobs in your files, check first that the plugin is loaded:
``canary_collect_start`` never runs otherwise, and the generator is never registered.

The older ``canary_testcase_generator`` hook, which returns a generator for a given
path, still works.  New generators should use ``canary_collect_start``.

See also
--------

* :doc:`/developer/plugins/generators` for the generator interface in detail.
* :doc:`/concepts/jobs` for what a job is.
