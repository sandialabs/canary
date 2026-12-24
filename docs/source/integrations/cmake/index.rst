.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary-cmake:
.. _canary-cmake-overview:

CMake and CTest
===============

Canary works with CMake projects in two ways.  It runs the tests CTest knows about
directly from a CMake build directory, with no change to the project.  And it
provides a CMake module, ``Canary.cmake``, whose functions write Canary test files
from your ``CMakeLists.txt``.  Results from either can be reported to
:doc:`CDash </integrations/cdash/index>`.

To run an existing CTest suite, pass the build directory to ``canary run``:

.. code-block:: console

   canary run path/to/build

:Commands: :ref:`canary run <canary-run>`, :ref:`canary find <canary-find>`, :ref:`canary fetch <canary-fetch>`
:Configuration: ``timeout:ctest`` (see :ref:`ctest-timeouts`)
:See also: :doc:`/concepts/resources`, :doc:`/integrations/cdash/index`

.. toctree::
   :maxdepth: 1

   /integrations/cmake/ctest
   /integrations/cmake/ctest-resources
   /integrations/cmake/cmake-module
