.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Commands and configuration
==========================

``canary server`` has two commands, both for the operator of the server.  Callers never run canary:
they use the files described in :doc:`/automation/server/requests`.

:Commands: :ref:`canary server <canary-server>`
:Configuration: ``server``
:See also: :doc:`/automation/server/security`, :doc:`/automation/server/agents`

Starting a server
-----------------

.. code-block:: console

   canary server start --accept-single-user

The option acknowledges that the server is a beta capability for one user (see
:doc:`/automation/server/security`).  Without it, the command prints a warning and exits with 1.

The server serves the workspace found from the current directory, as ``canary run`` does, and
makes one there if there is none.  A workspace has one server at a time: a second is refused.
``-w`` first removes the workspace in the current directory, but not one in a directory above it
or one that has a server.

The command runs in the foreground until it is stopped.  Put it in the background with the shell:

.. code-block:: console

   canary server start --accept-single-user > server.log 2>&1 &

To keep it running after the terminal closes, use ``nohup``, ``tmux``, ``screen`` or a batch job.

It logs a line when a request is queued or starts, and one when it finishes, with the status code,
route, ID, user, state, duration, exit code and any error.  The output of the work is not in the
log.  It goes to ``requests/<id>/stdout`` and ``stderr``, which you can follow with ``tail -f``.

At start the server installs ``.canary/share/carl``, a client like curl that needs only ``sh`` (see
:doc:`/automation/server/agents`).  To have coding agents find the ``canary-server`` skill, run
``canary install-skills`` in the directory that holds ``.canary`` (see
:doc:`/automation/agents`).

Stopping a server
-----------------

.. code-block:: console

   canary server stop

This works from any machine that sees the workspace, and waits for the server to stop.  The work
that is running and any reads in progress end ``failed``.  Queued work stays queued for the next
server.  The signals SIGINT, SIGTERM and SIGHUP stop a server the same way.

Removing a workspace in use
---------------------------

``canary rm`` and ``canary run -w`` refuse to remove a workspace while a server runs in it, or a
``canary run``, ``add``, ``tag`` or ``rebaseline``.  The lock is released when the process that
holds it ends, however it ends, so a server that crashes does not leave the workspace locked.

If the workspace is removed some other way, the server kills the running request and exits.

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

The server reads them when it starts.

A path in a request, such as those of a ``pathspec``, must be inside the workspace or below one of
the ``allowed_roots``, after symbolic links are resolved.  Any other is refused with ``403``.

Results do not show a caller the server's own paths.  A path in the workspace is shown relative to
it, one below an allowed root as ``name:relative/path``, and any other by its last component,
``…/suite``.
