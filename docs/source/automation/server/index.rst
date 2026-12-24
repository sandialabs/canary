.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_server:

Request server
==============

``canary server`` runs a request server for a workspace.  It is a beta capability for
single-user use (see :doc:`/automation/server/security`).  You start it once, on the machine
that should do the work.  Callers then send it requests and read the results.  A caller can be
another terminal, another machine on the same shared filesystem, a CI job or an agent.  It needs
neither Canary nor Python, only a POSIX shell.

Requests travel as files in the workspace (``.canary/var/server/``).  Each request names
an HTTP-style route (``/canary/run``, ``/canary/status``, ...) and carries a JSON body,
so the same routes and documents will serve an HTTP binding later.

:Commands: :ref:`canary server <canary-server>`
:Configuration: ``server`` (see :doc:`/automation/server/commands`)
:See also: :doc:`/automation/agents`, :doc:`/concepts/workspaces`, :doc:`/running/hpc/index`

Starting the server and sending a request
-----------------------------------------

On the machine that should run the jobs, in the workspace:

.. code-block:: console

   $ module load my-app             # work runs in the environment the server starts in
   $ canary server start --accept-single-user &   # blocks; background it with the shell

From anywhere that sees the workspace, with only a shell, use the server's ``carl`` (a
small curl-like script the server installs in ``.canary/share/``):

.. code-block:: console

   $ /path/to/ws/.canary/share/carl POST file:///path/to/ws/canary/run -d '{"pathspec": ["tests"]}'
   carl: submitted carl-20261124T101500-4242
   {"version": 1, "id": "carl-20261124T101500-4242", "path": "/canary/run",
    "status_code": 200, "state": "done", "data": {"exit_code": 0}, ...}

or the files themselves (this is all ``carl`` does):

.. code-block:: console

   $ S=/path/to/ws/.canary/var/server
   $ echo '{"path": "/canary/run", "request": {"pathspec": ["tests"]}}' > $S/inbox/r1.json.tmp
   $ mv $S/inbox/r1.json.tmp $S/inbox/r1.json
   $ until [ -f $S/requests/r1/result.json ]; do sleep 1; done
   $ cat $S/requests/r1/result.json
   {"version": 1, "id": "r1", "path": "/canary/run", "status_code": 200, "state": "done",
    "data": {"exit_code": 0}, ...}

Stop the server with ``canary server stop`` (on any machine that sees the workspace).

.. toctree::
   :maxdepth: 1
   :caption: Contents:

   /automation/server/commands
   /automation/server/requests
   /automation/server/endpoints
   /automation/server/agents
   /automation/server/security

Limitations
-----------

* The server runs one work request at a time.  Work requests do not share the resource
  pool, so they run in sequence.  That costs little for local runs, since each fills the
  machine, but ``/canary/hpc/run`` holds the work lane while its batches wait on the
  scheduler.  Reads (status, queries) answer while work runs.
* Work runs in the environment the server had at ``canary server start``.  To change
  modules, restart the server.  A request can only add variables (``env``).
* Until the HTTP binding exists, callers and the server meet in the workspace's files,
  so they must share a filesystem.
* Requests run as the server's user, so granting anyone else work grants them code
  execution; see :doc:`/automation/server/security`.
* Past ``server:read_timeout`` a read gets its ``failed`` result and its database query
  is interrupted, but a read busy elsewhere keeps its thread until it returns.
* A work request has no live progress table.  Its output is the text a terminal would
  show, in ``requests/<id>/stdout``.
* In-process Python runs (``_canary.app.run``) and local ``canary`` commands do not go
  through the server; they work on the workspace directly.
