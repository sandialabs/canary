.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Callers and agents
==================

A caller writes a request, waits for its result, and reads it.  This page shows how to do so with
the workspace's ``carl``, or with a few lines of shell.

:See also: :doc:`/automation/server/requests`, :doc:`/automation/server/endpoints`, :doc:`/automation/agents`

``carl`` works like curl:

.. code-block:: sh

   CARL=/path/to/ws/.canary/share/carl
   WS=file:///path/to/ws

   $CARL POST $WS/canary/run -d '{"pathspec": ["tests"], "only": "all"}'   # wait, print the result
   $CARL POST $WS/canary/status -s -d '{"outcome": "FAILED"}'            # a read: the failed jobs
   $CARL POST $WS/canary/run -d @request.json -H 'Idempotency-Key: nightly-1' -m 3600
   $CARL GET  $WS/requests/nightly-1                                       # its result (or status)
   $CARL POST $WS/requests/nightly-1/cancel
   $CARL POST $WS/canary/run --cwd tests --env OMP_NUM_THREADS=4 -d '{"pathspec": ["."]}'

The route is the URL's path after the workspace.  ``PUT`` is the same as ``POST``, and a ``POST`` to
the workspace itself takes a whole envelope.  ``carl --help`` lists every option.  These are the
common ones:

``-d BODY``
   The body: JSON, ``@file``, or ``@-`` for standard input.
``-m SECONDS``
   Stop waiting after this time and exit with 28.  The request goes on.
``-f``
   Exit with 22 if the result is an error.

``carl`` exits with 7 if no server is running.  Ctrl-C cancels the request.

Without ``carl`` it is still only files.  This is all of it, in POSIX shell:

.. code-block:: sh

   S=/path/to/ws/.canary/var/server          # the server directory

   submit() {  # ID JSON
       printf '%s\n' "$2" > "$S/inbox/$1.json.tmp" && mv "$S/inbox/$1.json.tmp" "$S/inbox/$1.json"
   }
   result() {  # ID: wait for the result, print it
       until [ -f "$S/requests/$1/result.json" ]; do sleep 1; done
       cat "$S/requests/$1/result.json"
   }

   id="run-$(date +%Y%m%dT%H%M%S)-$$"
   submit "$id" '{"path": "/canary/run", "request": {"pathspec": ["tests"], "only": "all"}}'
   tail -f "$S/requests/$id/stdout" &         # optional: watch the output
   result "$id"

   submit s1 '{"path": "/canary/status", "request": {"outcome": "FAILED"}}'
   result s1                                  # the failed jobs

   touch "$S/requests/$id/cancel"             # cancel a request

Practical notes:

* Make ids unique: a reused id is rejected (``409``).  A timestamp plus ``$$`` or
  ``uuidgen`` will do.
* Check that the server is alive before you rely on it: ``server.json`` exists and its ``beat``
  changes within a few seconds.
* ``/canary/help`` lists every route, what it does and its fields.  ``/canary/schema`` has each
  body's JSON schema.
* The skills say ``canary learn capabilities TOPIC`` and ``canary learn skills SKILL``; without
  canary, ``/canary/learn/capabilities`` and ``/canary/learn/skills`` (``{"topic":
  ...}``) return the same data.  The ``canary-server`` skill maps the other commands to
  routes.
* Read ``data.exit_code`` for work, not only ``state``: a run whose tests fail is still
  ``done``.  :ref:`run-exit-codes` lists the codes, and so does ``/canary/help``, as
  ``exit_codes``.  ``7`` means that no job was selected.  Jobs that passed do not run again
  when you name them by path or tag, and the code is then ``0``; send ``only: "all"`` to run them.
* Send relative paths.  They mean the same wherever each machine mounts the workspace.  The server
  looks for an absolute path on its own machine, where it may not exist.
* Reads (status, queries) answer while work runs; work requests wait their turn.
