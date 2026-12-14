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
       database and the index it folds from the journal, runtime history, and
       resources.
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
duplicates what ``app`` does. An interface imports another only to start it: the CLI's
``canary tui``, ``canary server`` and ``canary agent`` commands, and the file server,
which is a transport for the API. Below the interfaces no module imports ``argparse``
or ``_canary.cli``, except ``plugins`` and the hook modules (``history.hooks``,
``resource_pool.hooks``), whose ``canary_addoption`` takes the parser.
``tests/layering.py`` checks both.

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
``RebaselineOptions``. Every field is declared with ``app.options.field()``: its
type, its default and a description. The dataclass knows nothing of the
interfaces that build it; each interface derives its own view of it:

* Each command adds its arguments itself, with the field's name as the dest and
  its description as the help::

     parser.add_argument("-k", dest="keywords", action="append", metavar="expression",
                         help=description(SelectionFilters, "keywords"))

  Commands that share fields share the functions that add them
  (``add_collect_arguments``, ``add_selection_arguments``, ``add_run_arguments``,
  ``canary_hpc.add_hpc_arguments``). ``cli.options.from_namespace(cls, ns)``
  builds the options object; ``argument_type`` and the ``Merge`` action serve
  arguments parsed from text (``--timeout session=10m``) or merged over repeated
  uses.
* ``api.options.request_model(cls)`` gives the API its pydantic request model,
  which rejects unknown keys. The API decides which fields a request may not
  set (``NOT_IN_REQUESTS``, such as ``wipe``).
* ``app.run`` passes what one run asks for (``workers``, ``fail_fast``,
  ``empty_ok``, ``script_args``, and the command and options ``session.lock``
  records) to ``Engine.run`` in a :class:`~_canary.engine.engine.RunRequest`. The
  runner gets ``workers`` and ``fail_fast``, and each job its ``script_args``.
  Options that are settings, likely kept from run to run (``--timeout``,
  ``--style``, ``--copy-all-resources``), set their configuration keys for the run
  (``timeout``, ``console_style``, ``copy_all_resources``), which every process of
  the session reads. Core never reads an option with ``config.getoption``. A
  plugin reads the options it registered that way, and ``install(options)`` makes
  a plugin command's own fields available to it. The hook modules in ``_canary``
  are plugins canary ships: each reads the options it adds, in its hooks, and
  gives anything else what it needs through them (a pool another plugin fills
  without CPUs gets them from the resource-pool hooks, counted as
  ``--enable-hyperthreads`` says). ``tests/layering.py`` checks that each package
  reads only the options it declares, that in ``_canary`` an option is read only in
  a hook of the module that adds it, and that nothing but ``config`` touches
  ``config.options``.

Before any operation, an interface sets canary up with ``app.bootstrap(BootstrapOptions)``
(:mod:`_canary.app.lifecycle`): the directory, the workspace directory, the plugins, the
``-f``/``-c`` settings, the log level and color.  ``app.start`` then runs
``canary_configure`` and ``app.shutdown`` runs ``canary_finish``.  ``main.main`` calls the
two steps of ``app.bootstrap`` separately: ``lifecycle.load`` before it parses the command
line, since the plugins it loads add subcommands and options, and ``lifecycle.configure``
with the parsed main options after.  ``tui.launch`` runs the TUI from Python the same way, and
``service.fs.server.serve`` the request server.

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

:doc:`/developer/flow` follows ``canary run`` from ``app.run`` through the engine to the
backends. Three pages describe the core that runs the jobs:

* :doc:`/developer/plugin-system` covers how plugins load and the order of the hooks in a run.
* :doc:`/developer/resource-pool` covers the resource pool, the queue and its
  largest-job-first order.
* :doc:`/developer/executor` covers the worker processes that run each job.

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
     - ``canary_session_jobs`` (``canary_hpc``, ``canary_dist``), ``canary_runtests``
       (``canary_dist``: its pool; ``canary_flux``: its allocation), ``canary_runtest_launcher``
       (``canary_flux``, ``canary_hpc``),
       ``canary_runteststart``,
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
* **Stored data:** put it in ``workspace`` or ``persistence``. Job state is
  appended to the journal by whichever process changes it and read from the
  index (:doc:`/developer/journal`); nothing writes results to the database.

See also
--------

* :doc:`/developer/flow`, :doc:`/developer/plugin-system`, :doc:`/developer/resource-pool`, :doc:`/developer/executor`
* :doc:`/developer/style`
* :ref:`extensions <extensions>`
