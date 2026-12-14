.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Commands and configuration
==========================

``canary server`` has two commands, both for the operator.  Callers never run canary:
they use the files described in :doc:`/automation/server/requests`.

``canary server start --accept-single-user [-w] [--skills TARGET ...]``
   ``--accept-single-user`` acknowledges that the server is a beta capability for
   single-user use (:doc:`/automation/server/security`); without it the command prints a warning
   and exits ``1`` before touching the workspace.  Serves the workspace found from the current directory, creating one here if there is
   none, as ``canary run`` does.  ``-w`` removes the workspace located exactly here and
   starts with a fresh one (never an enclosing workspace, and never one a live server
   owns).  Runs in the foreground until stopped, logging one line as each request is
   queued or starts, and one when it finishes: the status code, route, id, user, state,
   duration, a work request's exit code and any error -- what the caller gets back.  A
   work request's output is not shown; it goes to ``requests/<id>/stdout`` and
   ``stderr`` (``tail -f`` them to watch a run).  Background it with the shell
   (``canary server start --accept-single-user > server.log 2>&1 &``); to keep it running after the terminal
   closes, use ``nohup``, ``tmux``, ``screen`` or a batch job.  A second server for the
   same workspace is refused.  At start it installs ``.canary/share/carl``, the curl-like
   client callers can run with only ``sh`` (see :doc:`/automation/server/agents`).

   ``--skills TARGET`` (repeatable; ``generic``, ``opencode`` or ``claude``, or the
   shorthands ``--generic``, ``--opencode`` and ``--claude``) also installs that target's
   agent bootstrap files (see :doc:`/automation/agents`) in the directory holding
   ``.canary``, so agents working there find the ``canary-server`` skill:
   ``canary server start --accept-single-user --claude --opencode``.  Canary's managed files are overwritten,
   as ``canary agent bootstrap --force`` does, except an existing ``CLAUDE.md``, whose
   Canary block is refreshed (``--append``) and the rest kept.

``canary server stop``
   Asks the server to stop, from any machine that sees the workspace, and waits for it.
   The running work request and any reads in progress end ``failed``; queued work stays
   queued for the next server.  SIGINT, SIGTERM and SIGHUP stop the server the same way.

While a server runs -- or any ``canary run``, ``collect``, ``select`` or ``rebaseline`` --
the workspace is *in use* (a shared ``flock`` on ``.canary/run/in-use``), and ``canary rm``
and ``canary run -w`` refuse to remove it.  The lock goes away with its holder, however
it exits, so a crashed server never leaves the workspace locked.  If the workspace
disappears anyway, the server kills the running request and exits without recreating
anything.

From Python
-----------

:func:`_canary.service.fs.server.serve` runs the server without the command line.  It sets
canary up as :class:`~_canary.app.lifecycle.BootstrapOptions` say (the directory, plugins
and settings that ``canary -C DIR -p NAME -c ...`` would give), serves the workspace found
from that directory as ``canary server start`` does, and returns when the server stops:

.. code-block:: python

   from _canary.app.lifecycle import BootstrapOptions
   from _canary.service.fs.server import serve

   serve(BootstrapOptions(cwd="project", plugins=["myplugin"]), accept_single_user=True)

``accept_single_user=True`` is the ``--accept-single-user`` acknowledgement; without it
:func:`~_canary.service.fs.server.serve` raises ``ValueError``.  ``wipe=True`` is ``-w``.

Environment
-----------

Work runs in the server's environment as of ``canary server start`` (modules, ``PATH``,
``LD_LIBRARY_PATH``, ...).  Nothing from a caller's environment is carried; a request
adds variables only through its envelope's ``env``.  Load what the jobs need *before*
starting the server.

Configuration
-------------

In any canary configuration file (see :doc:`/concepts/configuration/index`):

.. code-block:: yaml

   server:
     read_workers: 4      # reads run concurrently in this many threads
     read_timeout: 300    # seconds a read may run once started
     retain_days: 7       # finished requests older than this are pruned at start
     allowed_roots:       # trees outside the workspace requests may name (default: none)
       src: /projects/app/src

The server reads them when it starts.  A request may name filesystem paths (a run's
``pathspec``, ``/canary/collect``'s ``pathspec``, ...) only inside the workspace or under an
``allowed_roots`` entry, symbolic links resolved; anything else is refused with ``403``.
Results show a job's absolute paths (``file_root``, ``exec_dir``) relative to the
workspace, as ``name:relative/path`` under an allowed root, and anywhere else only by their
last component (``…/suite``), so no server path is published that a caller did not name.
