.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _extending-configuration:

Options and configuration
=========================

A plugin adds command-line options with ``canary_addoption``, adds a section to
Canary's configuration with ``canary_addconfig``, and reads both back with
``canary.config``.

Command-line options
--------------------

``parser.add_argument`` takes the arguments of ``argparse`` plus ``command`` (the
subcommand the option belongs to) and ``group`` (the heading it is listed under):

.. code-block:: python

   @canary.hookimpl
   def canary_addoption(parser: canary.Parser) -> None:
       parser.add_argument(
           "--my-timeout", type=float, default=30.0, command="run", group="my plugin",
           help="Seconds to wait for my service",
       )

Options that a plugin adds are listed under "plugin options" in ``--help``.  Read an
option with ``canary.config.getoption("my_timeout")``, using the destination name.

Validate options in ``canary_configure``, which runs after the command line is parsed:

.. code-block:: python

   @canary.hookimpl
   def canary_configure(config: canary.Config) -> None:
       if config.getoption("my_timeout") <= 0:
           raise ValueError("--my-timeout must be positive")

Configuration sections
----------------------

``canary_addconfig`` runs early in every startup path, including in worker processes
and batches that restore a configuration snapshot.  Command-line options are not parsed
yet, so do not read them there.  Use it to register a section with a JSON Schema (draft
2020-12, checked with ``jsonschema``):

.. code-block:: python

   MY_SCHEMA = {
       "type": "object",
       "properties": {"enabled": {"type": "boolean"}, "threshold": {"type": "number"}},
       "additionalProperties": False,
   }

   @canary.hookimpl
   def canary_addconfig(config: canary.Config) -> None:
       config.add_section(name="my_plugin", schema=MY_SCHEMA)

A schema only validates.  To convert a value or fill in defaults, pass ``normalize``, a
function that takes a copy of the section and returns the setting:

.. code-block:: python

   def normalize(section):
       return {"enabled": True, **section}

   config.add_section(name="my_plugin", schema=MY_SCHEMA, normalize=normalize)

``env`` maps environment variables to the settings they set.  Their values sit above the
configuration files and below ``-c`` and the command line.  A process that loads its
configuration from a snapshot (a batch, a job's nested ``canary``) does not read them.
The value is the variable's text, so the schema must accept a string and ``normalize``
must convert it:

.. code-block:: python

   MY_SCHEMA = {
       "type": "object",
       "properties": {"threshold": {"type": ["number", "string"], "pattern": "^[0-9.]+$"}},
   }

   def normalize(section):
       if "threshold" in section:
           section["threshold"] = float(section["threshold"])
       return section

   env = {"MY_THRESHOLD": "my_plugin:threshold"}
   config.add_section(name="my_plugin", schema=MY_SCHEMA, env=env, normalize=normalize)

To convert the text first, map the variable to ``(path, convert)``.  When two variables
set the same path, the later one in ``env`` wins:

.. code-block:: python

   env = {
       "MY_DISABLE": ("my_plugin:enabled", lambda raw: raw.lower() not in ("1", "true")),
       "MY_ENABLE": ("my_plugin:enabled", lambda raw: raw.lower() in ("1", "true")),
   }
   config.add_section(name="my_plugin", schema=MY_SCHEMA, env=env)

Precedence is the one in :doc:`/concepts/configuration/index`: the command line, then
the local and global configuration files, then defaults.

.. _registering-extra-plugin-objects:

Registering extra plugin objects
--------------------------------

A plugin module supplies one function per hook name.  To add independent
implementations of one hook, such as several ``canary_runtest_finish`` post-processors,
register them as plugin objects from ``canary_addconfig``:

.. code-block:: python

   class _ExtraPostprocessor:
       @canary.hookimpl
       def canary_runtest_finish(self, case):
           case.add_measurement("extra_metric", compute_metric(case))

   @canary.hookimpl
   def canary_addconfig(config):
       pm = config.pluginmanager
       if not pm.get_plugin("my_extra_postprocessor"):
           pm.register(_ExtraPostprocessor(), name="my_extra_postprocessor")

The ``get_plugin`` check prevents registering twice, because ``canary_addconfig`` runs
once for each registered plugin, and the module is one.

Do not call ``canary.config.pluginmanager.register(...)`` when the module is imported.
When Canary restores a snapshot in a worker or batch, it rebuilds the plugin manager, and
registrations made at import time go to the old one and are discarded.  ``canary_addconfig``
runs after the new manager is ready.

See also
--------

* :doc:`/developer/plugins/hooks` for the configuration hooks.
* :doc:`/concepts/configuration/index` for the configuration scopes.
* :doc:`/reference/configuration` for the settings Canary defines.
