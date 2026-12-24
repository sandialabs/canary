.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Contributing to Canary
======================

Bugs, questions, and requests are tracked in `GitHub issues
<https://github.com/sandialabs/canary/issues>`_.  Search them first: a comment on an open
issue helps more than a second one.

Reporting a bug
---------------

Say what you ran, what you expected, and what happened.  Include:

* the output of ``canary --version`` and ``python3 --version``, and the platform (Linux or
  macOS, and the scheduler if one is involved);
* the smallest test file and command that show the problem; and
* the whole output, with the traceback.  ``canary -d COMMAND`` prints debug messages.

Setting up a checkout
---------------------

Install Canary in editable mode, with the development extras, into a virtual environment:

.. code-block:: console

   git clone git@github.com:sandialabs/canary
   cd canary
   python3 -m venv venv
   source venv/bin/activate
   python3 -m pip install --editable .[dev]

:doc:`/developer/architecture` says where things are, and :doc:`/developer/style` how the
code is written.

Opening a pull request
----------------------

A change to behavior needs a test, and a change users see needs an entry in
``CHANGELOG.md``.

Run the checks before you open the pull request:

.. code-block:: console

   canary pre-commit

It formats and lints the code, checks its types, and runs the tests.  Then run
``canary pre-commit -e``, which runs only the examples.  Open the pull request against ``main``.

Changing the documentation
--------------------------

The manual's sources are in ``docs/source``, and the examples it uses are in
``src/canary/examples``.  :doc:`/developer/docs-style` describes how pages are organized and
written.  Build the manual as CI does, and fix every warning:

.. code-block:: console

   bin/check-docs

``bin/check-docs-strict`` also checks cross-references.
