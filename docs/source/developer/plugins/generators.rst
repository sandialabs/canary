.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-generators:

Generators
==========

A generator turns one kind of job-definition file into job specs, so Canary runs jobs
without knowing the file format.  ``.pyt``, ``.vvt``, and CTest support are generators.
:doc:`/automation/extending/generators` shows one
being written; this page is the interface.

The base class
--------------

A generator subclasses ``canary.AbstractTestGenerator``:

.. code-block:: python

   from pathlib import Path

   import canary

   class MyGenerator(canary.AbstractTestGenerator):
       file_patterns = ("*.myformat",)

       def describe(self, on_options=None) -> str:
           return f"{self.file}: one job"

       def lock(self, on_options=None) -> list[canary.JobSpec]:
           return [canary.JobSpec(
               file_root=Path(self.root),
               file_path=Path(self.path),
               family=self.name,
               command=["sh", "-c", "echo hello"],
           )]

``AbstractTestGenerator(root, path=None)``
   Called by Canary with the scan root and the file's path relative to it.  It sets
   ``root`` (absolute), ``path``, ``file`` (the full path), ``name`` (the file's stem),
   ``sha256`` of the file's contents, and ``id``.  It raises ``FileNotFoundError`` if the
   file does not exist.

``file_patterns``
   Class attribute: a tuple of ``fnmatch`` patterns, matched against the base name of
   each file.  The collector scans for the union of the patterns of all registered
   generators.

``matches(path)``
   Class method that returns the matching pattern, or ``None``.  The default tests
   ``file_patterns``.  Override it when the name does not decide.

``lock(on_options=None)``
   Abstract.  Reads the file and returns the job specs, as ``canary.JobSpec`` (or
   ``canary.JobSpecIR``).  ``on_options`` are the options the user turned on with ``-o``;
   specs they exclude should be masked, not left out.

``describe(on_options=None)``
   Returns the text of ``canary describe``.  The default is ``repr(self)``.

Job specs
---------

``canary.JobSpec`` is a dataclass.  ``file_root`` and ``file_path`` are required and
locate the file.  ``command`` is the argument list Canary runs in the job's execution
directory.  ``family`` is the job's name (the file's stem by default); a family with
several jobs distinguishes them by ``parameters``.  The spec's ID derives from the family,
the file's path, and the parameters, so equal inputs give equal IDs on every machine.

The optional fields include ``keywords``, ``attributes``, ``timeout`` (seconds; by default
from the keywords), ``environment``, ``owners``, ``dependencies``, ``assets``,
``baseline``, ``artifacts``, ``xstatus``, ``exclusive``, and ``mask``.  See
:class:`~_canary.core.jobspec.JobSpec` for all of them.

Registering
-----------

Add the class to the collector from ``canary_collect_start``:

.. code-block:: python

   @canary.hookimpl
   def canary_collect_start(collector) -> None:
       collector.add_generator(MyGenerator)

``canary_testcase_generator(root, path)`` is the older route: it returns a generator
instance, or the class, for a given file, and the first non-``None`` result wins.  It
suits a file whose name does not identify it.  The ``canary_generator`` hook is deprecated
and will be removed in January 2028.

Testing a generator
-------------------

Create the file, build the generator, and call ``lock``:

.. code-block:: python

   def test_lock(tmp_path):
       (tmp_path / "a.myformat").write_text("test: example")
       gen = MyGenerator(str(tmp_path), "a.myformat")
       assert MyGenerator.matches("a.myformat")
       specs = gen.lock()
       assert specs[0].family == "a"

See also
--------

* :doc:`/automation/extending/generators` for a complete generator.
* :doc:`/developer/plugins/hooks` for the collection and generation hooks.
* :doc:`/concepts/jobs` for what a job is.
