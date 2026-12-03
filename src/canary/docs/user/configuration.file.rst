.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _configuration-file:

Configuration file
==================

In addition to the command line, configuration variables can be explicitly set ``yaml`` formatted files.  ``canary`` first looks for the "global" configuration in ``~/.config/canary/config.yaml``.  You can modify the location of this file by setting the ``CANARY_CONFIG_DIR`` or ``XDG_CONFIG_HOME`` environment variables, in which case the configuration will be found in ``$CANARY_CONFIG_DIR/config.yaml`` or ``$XDG_CONFIG_HOME/canary/config.yaml``.  Setting ``CANARY_CONFIG_DIR=null`` will cause ``canary`` to ignore this configuration scope.

The next place ``canary`` looks is the workspace's ``.canary/config.json``.  Values in this "local" configuration scope take precedence over values in the global configuration scope.  It holds the same ``canary`` mapping as the YAML files, written as JSON (``{"canary": {...}}``); ``canary config set --local`` edits it for you.  A workspace created before 26.12.3 has a ``.canary/config.yaml`` instead, which canary converts to ``config.json`` the first time it opens the workspace.

Configuration scope precedence
------------------------------

Values from the global, local, and command line configuration scopes overwrite values in the
previous scope.

.. _spec-id-anchor:

Spec ID anchoring
-----------------

``canary`` generates a stable, content-independent ID for each job based on its family name,
the test file's path relative to an *anchor* directory, and parameters.  The anchor is the
nearest directory, from the test file upward, that is the root of a version-control checkout:
one holding ``.git`` (Git), ``.hg`` (Mercurial), ``.jj`` (Jujutsu), ``.sl`` (Sapling),
``.bzr`` (Bazaar/Breezy), ``_darcs`` (Darcs), ``.pijul`` (Pijul), ``.fslckout`` or ``_FOSSIL_``
(Fossil), or ``.repo`` (the Android ``repo`` tool).

The anchor depends only on where the file is, not on how a command names it, so the same checkout
gives the same IDs on every machine.  If no anchor is found the filesystem root ``/`` is used,
which makes IDs depend on the file's absolute path: moving the tree changes them.
