.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-generator:

Adding a test-file format
=========================

Canary reads no test format itself.  A *generator* recognizes files by name and turns
each into job specs, and ``.pyt`` files, VVTest files, and CTest files each have one.  To
let Canary run tests defined in your own files, write a generator.

:See also: :doc:`/developer/plugins/generators`, :doc:`/automation/extending/plugins`, :doc:`/concepts/jobs`

This one reads YAML files such as ``test_hello.yaml``:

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
  to run in the job's directory.  Jobs of one family need different ``parameters``, so that
  their names and IDs differ.

:doc:`/developer/plugins/generators` describes every member of the generator and of
``JobSpec``.

Load it with ``-p``.  The module must be importable, so this example puts its directory
on ``PYTHONPATH``.  To load a plugin without ``-p``, install it as a package with a
``canary`` entry point, as Canary's own plugins are.

.. doc-run::
   :before_script: [{"args": "cp $examples/plugins/yaml_generator.py $examples/plugins/test_hello.yaml ."}]
   :script: [{"args": "PYTHONPATH=. canary -p yaml_generator describe test_hello.yaml"}, {"args": "PYTHONPATH=. canary -p yaml_generator run ."}]

If Canary finds no jobs in your files, check first that the plugin is loaded:
``canary_collect_start`` never runs otherwise, and the generator is never registered.
