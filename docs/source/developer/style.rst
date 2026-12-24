.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _developers-style:

Python style guide
==================

Run ``canary pre-commit`` before every commit, and then ``canary pre-commit -e``, which
checks only the examples. The first formats and lints the code with ``ruff``, scans it with ``bandit``,
type-checks it, and runs the test suites. Their settings are in
``pyproject.toml``.

Beyond what those tools enforce:

* Follow `PEP 8 <https://peps.python.org/pep-0008/>`_ naming: ``CamelCase``
  for classes and exceptions, ``underscore_case`` for everything else.
* Give new code `type hints <https://docs.python.org/3/library/typing.html>`_.
* Write docstrings in `Google style
  <https://google.github.io/styleguide/pyguide.html>`_. NumPy style is not
  supported.
* Respect the package layers in :doc:`/developer/architecture`. ``tests/layering.py``
  fails on an import that goes up a layer.
