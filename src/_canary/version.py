# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The version of the ``canary-wm`` distribution.

``__version__`` is a plain ``YY.M.D`` literal (year minus 2000), stamped by ``canary
pre-commit``.  ``pyproject.toml`` reads it from here (``[tool.setuptools.dynamic]``), so
this file is the only place it is written and nothing is looked up at runtime.
"""

__version__ = "26.12.14"
version = __version__

_major, _minor, _micro = (int(part) for part in __version__.split("."))
#: ``(major, minor, micro, local)``; *local* is always empty.
version_info: tuple[int, int, int, str] = (_major, _minor, _micro, "")
__version_info__ = version_info
