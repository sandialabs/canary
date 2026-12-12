.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _intro-install:

Installing Canary
=================

Canary requires Python 3.11 or later.  The ``canary-wm`` package installs everything: the ``canary`` command, ``.pyt`` and ``.vvt`` support, CMake/CTest support, the scheduler integrations, and the report writers.

Install into a virtual environment so Canary and its dependencies stay out of your system Python:

.. code-block:: console

   python3 -m venv venv
   source venv/bin/activate
   python3 -m pip install canary-wm
   canary --version

Installing from source
----------------------

To work on Canary, or to run a version that has not been released, install from a clone.  An editable install imports Canary from the clone, so edits take effect without reinstalling:

.. code-block:: console

   git clone git@github.com:sandialabs/canary
   cd canary
   python3 -m pip install -e .

``pip`` can also install straight from the repository, with or without ``-e``:

.. code-block:: console

   python3 -m pip install git+https://github.com/sandialabs/canary

An editable install straight from a repository clones it to ``$VIRTUAL_ENV/src``.

The manual
----------

``canary docs build`` builds this manual, and ``canary docs open`` opens it in a browser.  The manual's sources are not installed with Canary, so building it works only from a source checkout, and you need the ``dev`` extra: ``python3 -m pip install -e ".[dev]"``.

Examples
--------

The examples used in this manual are installed with Canary.  ``canary fetch examples`` copies them to ``./examples``.
