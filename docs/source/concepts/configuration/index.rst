.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _configuration-overview:

Configuration
=============

Canary runs without any configuration.  ``canary config show`` prints the configuration in effect, with every source merged:

.. doc-run::
   :script: [{"args": "canary config show"}]

``canary config show SECTION`` prints one section, for example ``canary config show timeout``.

:Commands: :ref:`canary config <canary-config>`
:Environment: ``CANARY_SITE_CONFIG``, ``CANARY_GLOBAL_CONFIG``, ``XDG_CONFIG_HOME``
:See also: :ref:`configuration-sections`

Sources and precedence
----------------------

Canary reads configuration from these sources.  Each overrides the ones above it:

1. Built-in defaults.
2. The site file, ``etc/canary/config.yaml`` under the Python environment's prefix (``CANARY_SITE_CONFIG`` names another file).
3. The global file, ``~/.config/canary.yaml`` (``CANARY_GLOBAL_CONFIG`` names another file).  If ``XDG_CONFIG_HOME`` is set and ``$XDG_CONFIG_HOME/canary/config.yaml`` exists, that file is used instead.
4. The workspace file, ``.canary/etc/config.json``.
5. A file named with ``canary -f FILE``.
6. ``-c`` and ``-e`` on the command line.

``canary config show -p`` lists the configuration files in use.

.. _configuration-file:

Configuration files
-------------------

The site and global files are YAML; the workspace file is JSON.  All three hold the same ``canary`` mapping, for example:

.. code-block:: yaml

   canary:
     timeout:
       default: 10m

The workspace file is the one you commit to version control to share settings with your team.  A workspace created before 26.12.3 has ``.canary/config.yaml`` instead; Canary converts it to ``config.json`` the first time it opens the workspace.

.. _configuration-cli:

Setting values on the command line
----------------------------------

``-c`` sets a configuration value for one command.  It takes the setting as
``PATH:VALUE``: one or two colon-separated keys, then the value.  The value is read as
JSON, or as a YAML list or mapping, and is otherwise a string:

.. code-block:: console

   canary -c timeout:default:10m run .
   canary -c "plugins:[myplug]" run .

``-e`` sets an environment variable in the environment of the jobs:

.. code-block:: console

   canary -e VAR1=VAL1 -e VAR2=VAL2 run .

Options go before the subcommand.  Values given on the command line override every file.

Saving values with ``canary config set``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``canary config set`` saves a setting to a file, in the same ``PATH:VALUE`` form as ``-c``.
``--local`` writes the workspace file and ``--global`` the global file:

.. code-block:: console

   canary config set --local timeout:default:10m

The path and value may also be given as two arguments, ``timeout:default 10m``.

.. _spec-id-anchor:

Spec ID anchoring
-----------------

``canary`` generates a stable, content-independent ID for each job based on its family name,
the test file's path relative to an *anchor* directory, and parameters.  The anchor is the
outermost directory, from the test file upward, that is the root of a version-control checkout:
one holding ``.git`` (Git), ``.hg`` (Mercurial), ``.jj`` (Jujutsu), ``.sl`` (Sapling),
``.bzr`` (Bazaar/Breezy), ``_darcs`` (Darcs), ``.pijul`` (Pijul), ``.fslckout`` or ``_FOSSIL_``
(Fossil), or ``.repo`` (the Android ``repo`` tool).  Anchoring at the outermost checkout keeps
nested checkouts apart: a ``repo`` workspace whose project ``goodyear`` holds
``eagle/x.test`` gets a different ID for it than for the workspace's own ``eagle/x.test``.

The upward search for an enclosing checkout stops below ``$HOME`` and at mount points, so a
checkout of the home directory itself (for dotfiles) does not anchor the checkouts inside it.
If no checkout is found below those stops, the nearest one is used, even if it is ``$HOME``.

The anchor depends only on where the file is, not on how a command names it, so the same checkout
gives the same IDs on every machine.  A file in no checkout is anchored at the workspace around
it, the nearest directory holding a ``.canary`` workspace, so a workspace mounted at
``/rnfs01/.../ASB`` on one host and at ``/projects`` on another gives its jobs the same IDs on
both.  If neither is found the filesystem root ``/`` is used, which makes IDs depend on the
file's absolute path: moving the tree changes them.

A canary before 26.12.20 anchored a file in no checkout at ``/``.  ``canary reindex --ids``
gives a workspace's jobs the IDs this canary computes (see :ref:`canary-reindex-ids`).
