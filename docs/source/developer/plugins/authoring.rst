.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _authoring-extensions:

Authoring a plugin package
==========================

A Canary plugin that other projects install is a Python package whose ``canary`` entry
point names a module of hook implementations.  This page covers the package: how it is
discovered, what it contains, and how it publishes capability and skill data.  The hooks
themselves are in :doc:`/developer/plugins/hooks`, and the other ways to load a plugin are in
:doc:`/automation/extending/plugins`.

Register the entry point
------------------------

Declare the module in ``pyproject.toml``:

.. code-block:: toml

   [project.entry-points."canary"]
   my_plugin = "my_package.plugin_module"

Canary loads every module in the ``canary`` entry-point group when the package is
installed.  Block one for a run with ``no:``:

.. code-block:: console

   canary -p no:my_plugin run .

Write hooks
-----------

Decorate module-level functions with ``@canary.hookimpl``.  A function takes the
arguments of the hook it implements, by name, and may omit any of them:

.. code-block:: python

   import canary

   @canary.hookimpl
   def canary_addoption(parser: canary.Parser) -> None:
       parser.add_argument(
           "--my-flag", action="store_true", group="my plugin", command="run",
           help="Enable my behavior.",
       )

   @canary.hookimpl
   def canary_configure(config: canary.Config) -> None:
       if config.getoption("my_flag"):
           ...

A module supplies one function per hook name.  To register several implementations of one
hook, register extra plugin objects from ``canary_addconfig``; see
:ref:`registering-extra-plugin-objects`.

Package layout
--------------

.. code-block:: text

   my_plugin/
     pyproject.toml
     src/my_plugin/
       __init__.py            hook implementations
       data/
         __init__.py
         capabilities.json
         skills.json
     tests/
       test_my_plugin.py

List the data files under ``[tool.setuptools.package-data]`` so they are installed:

.. code-block:: toml

   [tool.setuptools.package-data]
   my_plugin = ["data/*.json"]

Capabilities and skills
-----------------------

Implement ``canary_capabilities`` and ``canary_skills`` to make the plugin readable
through ``canary learn`` (see
:doc:`/automation/learn`):

.. code-block:: python

   from typing import Any

   import canary

   @canary.hookimpl
   def canary_capabilities() -> dict[str, Any] | None:
       return canary.load_query_data("my_plugin.data", "capabilities.json")

   @canary.hookimpl
   def canary_skills() -> dict[str, Any] | None:
       return canary.load_query_data("my_plugin.data", "skills.json")

Both files carry ``"schema_version": "2.0.0"`` and a ``"namespace"`` that becomes the
first component of the keys.  ``src/canary_pyt/data/capabilities.json`` and
``skills.json`` are complete examples.

Tests
-----

Test the hooks with ordinary ``pytest`` tests.  A test of the capability hook, for
example:

.. code-block:: python

   def test_capabilities():
       from my_plugin import canary_capabilities
       result = canary_capabilities()
       assert result["namespace"] == "my_plugin"

To test a hook against real jobs, run Canary in a temporary directory with
``canary -p my_plugin run ...`` and check the results with ``canary query``.

Documentation
-------------

A plugin documents itself in its own project.  Canary's manual describes only what
Canary itself does; see :doc:`/developer/plugins/docs` for how the manual is built.
