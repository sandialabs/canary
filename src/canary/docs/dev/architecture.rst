.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-architecture:

Code layout
===========

This page shows how Canary's source is organized. Use it to find where a change
belongs before you open the code.

Repository
----------

.. code-block:: text

   src/
     _canary/      the implementation (layers below)
     canary/       the public import API for test files and plugins, plus these docs
     canary_*/     plugins shipped with Canary (generators, backends, reporters, ...)
   tests/          core tests; tests/layering.py enforces the layers
   examples/       example test suites, checked by ``canary pre-commit -e``
   dev/            the ``canary pre-commit`` command (editable checkouts only)
   bin/            release and docs helper scripts

Code outside ``_canary`` imports from ``canary``. ``canary`` re-exports the
supported names from ``_canary``.

Layers
------

``_canary`` is a stack of layers. A package may import a lower layer, never a
higher one. Packages in layer 3, ``execution`` and ``workspace``, must not
import each other. ``tests/layering.py`` fails on any new violation. Its
``KNOWN_VIOLATIONS`` table lists the exceptions that remain, each with a
reason.

.. imagesvg:: architecture.svg
    :width: 1000px

.. list-table::
   :header-rows: 1
   :widths: 10 25 65

   * - Layer
     - Packages
     - Responsibility
   * - 6
     - ``cli``, ``tui``, ``api``, ``service``, ``agent``, ``main``
     - Interfaces. They turn user input into an app call and present the result.
       They contain no business logic.
   * - 5
     - ``app``
     - Use cases. There is one implementation of each operation (run, collect,
       select, find, rebaseline, runhook, exec, reads), and every interface
       calls it.
   * - 4
     - ``engine``
     - :class:`~_canary.engine.engine.Engine` acts on a workspace: it collects
       and selects specs, builds a session's jobs, and runs them.
   * - 3
     - ``execution``, ``workspace``
     - ``execution`` turns jobs into processes: queue, executor, launchers and
       the default ``canary_runtests`` backend. ``workspace`` is the data: the
       on-disk layout, sessions, views and stored-job reconstruction.
   * - 2
     - ``generation``, ``persistence``, ``history``, ``resource_pool``
     - Domain services: finding test files and generating specs, the SQLite
       database and its result spool, runtime history, and resources.
   * - 1
     - ``core``, ``util``
     - Domain types (``JobSpec``, ``Job``, graphs, status, rules) and helpers.
   * - any
     - ``config``, ``plugins``, ``events``, ``stop``, ``version``
     - Free packages, importable from any layer. ``config`` holds settings and
       options, ``plugins`` holds the pluggy manager and hook specs, and
       ``events`` holds the job event bus.

Interfaces and the app layer
----------------------------

The CLI, TUI and API are siblings. Each one calls ``_canary.app`` and never
duplicates what ``app`` does.

.. code-block:: text

   canary run -k fast tests/          POST /canary/run {...}          TUI "rerun"
           |                                  |                          |
   cli/run.py                         service/fs inbox                    tui/app.py
   from_namespace(RunOptions, ns)     api.dispatch.accept                 RunOptions(...)
           |                          worker: from_request(RunOptions)    run_in_subprocess
           |                                  |                          |
           +----------------------> app.run(RunOptions) <----------------+

Each operation's inputs are a stdlib dataclass in ``app``, such as
``RunOptions``, ``CollectOptions``, ``SelectOptions``, ``FindOptions`` or
``RebaselineOptions``. Every field is declared with ``app.options.field()``, and
:mod:`_canary.app.options` derives each interface's view of the dataclass from
those fields:

* ``add_arguments(parser, cls)`` and ``from_namespace(cls, ns)`` give the CLI
  its argparse arguments and options object.
* ``request_model(cls)`` gives the API its pydantic request model, which
  rejects unknown keys. Fields declared with ``api=False``, such as ``-w``
  (wipe), are left out.
* ``install(options)`` writes the fields into ``config.options``. The engine
  and plugins then read them with ``config.getoption(dest)``, whichever
  interface supplied them.

Options compose by inheritance: ``RunOptions(SelectionFilters,
CollectOptions)``. Plugin commands extend them the same way. For example,
``canary_hpc.app.HPCRunOptions`` extends ``RunOptions`` and backs ``canary hpc
run``, ``/canary/hpc/run`` and the HPC conductor.

Reads go through :mod:`_canary.app.queries`, which ``canary status``,
``canary query``, ``/canary/status``, ``/canary/query/...`` and the TUI share.
Reads answer from result rows in the database and never rebuild jobs.
``tests/public_api/app_queries.py`` checks this. A command that is a single
``Workspace`` call with no logic of its own (``archive``, ``init``, ``rm``,
``view``, ``edit``, ``describe``) calls ``Workspace`` directly, without an
``app`` wrapper.

The API and its servers
-----------------------

``_canary.api`` is a set of typed, HTTP-style endpoints. Each endpoint has a
route, a request model and a synchronous handler that calls ``app``. Endpoints
register through the ``canary_addendpoint`` hook, core and plugins alike:

.. code-block:: python

   @hookimpl(specname="canary_addendpoint")
   def my_endpoints(registry) -> None:
       registry.register("/canary/status", status)            # read lane
       registry.register("/canary/run", run, lane="work")     # work lane

Every request goes through :func:`_canary.api.dispatch.accept`, which validates
it and routes it to a lane:

* ``read`` handlers run in the server.
* ``work`` handlers run one at a time, each in its own worker process
  (:mod:`_canary.service.fs.worker`).
* ``control`` handlers (cancel, stop) run at once and authorize the caller
  themselves.

The server does not know the endpoints. :mod:`_canary.service.fs` is the file
transport, started with ``canary server start``. Callers write
``var/server/inbox/<id>.json`` and read answers from ``requests/<id>/``. The
server also installs ``share/carl``, a client that needs only ``sh``. An HTTP
transport would call the same ``accept``.

Running a session
-----------------

:doc:`flow` follows ``canary run`` from ``app.run`` through the engine to the
backends. Three pages describe the core that runs the jobs:

* :doc:`plugins` covers how plugins load and the order of the hooks in a run.
* :doc:`resource-pool` covers the resource pool, the queue and its
  largest-job-first order.
* :doc:`executor` covers the worker processes that run each job.

Plugins
-------

The plugin manager, :mod:`_canary.plugins.pluginmanager`, registers the
built-in hook implementations first: CLI commands, core endpoints, the
generators, the launcher, the default ``canary_runtests`` and the resource
pool. It then loads the ``canary`` entry points from ``pyproject.toml``. Hook
specs are in :mod:`_canary.plugins.hookspec`.

.. list-table::
   :header-rows: 1
   :widths: 35 65

   * - Extension point
     - Hooks and examples
   * - Commands and options
     - ``canary_addcommand``, ``canary_addoption`` (read with
       ``config.getoption``)
   * - API endpoints
     - ``canary_addendpoint``
   * - Test-file formats
     - ``canary_generator`` (``canary_pyt``, ``canary_vvtest``)
   * - Collection and selection
     - ``canary_collect_modifyitems``, ``canary_select_modifyitems``,
       ``canary_rtselect_modifyitems``
   * - Running jobs
     - ``canary_runtests`` (``canary_hpc``, ``canary_dist``, ``canary_flux``),
       ``canary_runtest_launcher``, ``canary_runteststart``,
       ``canary_runtest_finish``
   * - Resources
     - ``canary_resource_pool_fill``, ``canary_resource_pool_update``
       (``canary_amd``, ``canary_nvidia``)
   * - Reports
     - ``canary_addcommand`` and ``canary_sessionfinish`` (``canary_junit``,
       ``canary_json``, ``canary_html``, ``canary_markdown``, ``canary_cdash``)

Where a change goes
-------------------

* **A new option for an existing command:** add a ``field()`` to the
  command's options dataclass in ``app``. The CLI flag and the API key both
  come from that field.
* **A new operation:** write the function and its options dataclass in
  ``app``. Then add a thin CLI command in ``cli`` and, if callers need it, an
  endpoint in ``api``. Both call the same function.
* **A new read:** add it to ``app/queries.py``, answering from result rows.
* **New run-time behavior:** put it in ``engine`` or ``execution``, or in a
  plugin that implements a hook. Never put it in an interface.
* **Stored data:** put it in ``workspace`` or ``persistence``. Only the parent
  process writes results to the database. Workers send results through the
  spool.

See also
--------

* :doc:`flow`, :doc:`plugins`, :doc:`resource-pool`, :doc:`executor`
* :doc:`style`
* :ref:`extensions <extensions>`
