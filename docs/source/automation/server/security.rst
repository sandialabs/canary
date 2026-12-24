.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_server_security:

Security model
==============

The request server is a beta capability, meant for one user: you start it, and
you are the only one who sends it requests.  ``canary server start`` refuses to run until
you say so with ``--accept-single-user``.

:Commands: :ref:`canary server <canary-server>`
:Configuration: ``server:principals``, ``server:allowed_roots``, ``server:env_allow``, ``server:env_deny``
:See also: :doc:`/automation/server/commands`, :doc:`/automation/server/requests`

Work is code execution
----------------------

A work request (``/canary/run``, ``/canary/hpc/run``, ...) runs tests, ``canaryhooks.py``,
``canaryconf.py`` files and plugins as the server's user.  So:

* Whoever may send work requests may run any code as you.  No setting can grant "run
  these tests" without granting "run code".
* Whoever can write the test tree or the workspace's directory can run code as you the
  next time a request runs those tests.  The server does not yet refuse to start in a
  tree others can write.

Who may send requests
---------------------

The server knows a caller by the user owning the inbox file (the kernel vouches for it).
The server's own user may do anything.  Anyone else may do only what
``server:principals`` grants, by user name, uid or ``@group``:

.. code-block:: yaml

   server:
     principals:
       alice: [read, work]     # work includes read: alice can run code as you
       "1002": [read]
       "@team": [read]

``read`` allows the read routes, ``work`` the work routes and ``admin`` everything,
including stopping the server and cancelling others' requests.  A caller with no scope
gets ``401`` and the file goes to ``rejected/``; one without the route's scope gets
``403``.  A caller other than the server's user names requests ``u<uid>~ID`` (carl does
this), so one caller cannot take another's ids.  The routes let only a request's owner, or
an ``admin``, read or cancel it (in shared mode the files are readable anyway; see below).

Private and shared mode
-----------------------

Without ``server:principals`` the server's directory (``.canary/var/server``) is yours
alone: directories ``0700``, files ``0600``.

With any ``server:principals`` entry the server runs in shared mode, which is beyond
single-user use: its directories become group-readable (``2750``; ``inbox/`` is ``1770``,
sticky), and status and result files ``0640``.  Every member of the directory's group
can read every request's status, result and output, not only their own.  A request's
``request.json`` stays ``0600``, but a rejected envelope in ``rejected/``, ``env``
included, is currently group-readable.  Choose the group with ``chgrp`` on the server's
directory.

The environment denylist
------------------------

A request may add environment variables (``env``), except ones that change how programs
load or start: ``LD_*``, ``PYTHON*``, ``PATH``, ``HOME``, ``BASH_ENV``, ``CANARY_*`` and
others.  ``server:env_deny`` adds patterns and ``server:env_allow`` permits some.  This is
hardening, not a boundary: a caller who may send work can already run code.

Not yet in place
----------------

* Tokens (for an HTTP binding) and per-workspace restrictions.
* A check that refuses to start when others can write the test tree.
* Caller-supplied text in the server's log is not yet escaped.
