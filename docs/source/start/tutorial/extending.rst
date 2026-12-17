.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-extending:

8. Writing a plugin: a new test format
======================================

Canary's core does not read any test format. A *generator* plugin recognizes
files and turns each into job specs. ``.pyt``, ``.vvt`` and CTest files all
work this way. This chapter adds a YAML format in under 100 lines.

The test file
-------------

.. literalinclude:: /examples/plugins/test_hello.yaml
   :language: yaml
   :caption: test_hello.yaml

Each entry under ``tests`` becomes a job that runs ``script`` in a shell. Each
value of ``a`` gives one job spec, with ``${a}`` substituted into the script.

The plugin
----------

.. literalinclude:: /examples/plugins/yaml_generator.py
   :language: python
   :caption: yaml_generator.py
   :lines: 5-

It has three parts:

* ``canary_collectstart`` is a hook. Canary calls it when collection starts,
  and the plugin registers its generator with the collector.
* ``file_patterns`` tells the collector which files the generator wants, here
  ``test_*.yaml``.
* ``lock()`` reads one file and returns its :class:`canary.JobSpec` objects.
  Each spec carries the job's ``family`` (name), ``keywords``, ``parameters``
  and the ``command`` to run. ``describe()`` is optional and backs ``canary
  describe``.

Run it
------

Load the plugin with ``-p MODULE``. It must be importable, so this example
puts its directory on ``PYTHONPATH``:

.. doc-run::
   :before_script: [{"args": "cp ${doc_source_dir}/../../examples/plugins/yaml_generator.py ${doc_source_dir}/../../examples/plugins/test_hello.yaml ."}]
   :script: [{"args": "PYTHONPATH=. canary -p yaml_generator describe test_hello.yaml"}, {"args": "PYTHONPATH=. canary -p yaml_generator run ."}]

To load a plugin without ``-p``, install it as a package with a ``canary``
entry point, as Canary's own plugins are.

If the YAML files are not found, check first that the plugin is loaded. If it
is not, ``canary_collectstart`` never runs and the generator is never
registered.

Other hooks
-----------

Generators are one of many hooks. Others add commands and API endpoints,
filter collected specs, launch or run jobs (the HPC backends replace
``canary_runtests``), fill the resource pool, and write reports.

See also
--------

* :doc:`/automation/extending/generators` for the generator interface.
* :doc:`/automation/extending/index` for adding hooks, commands, and test formats to a project, and :doc:`/developer/plugins/index` for every hook.
* :doc:`/developer/architecture` for where plugins fit in Canary.
