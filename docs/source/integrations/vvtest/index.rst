.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary_vvtest:

VVTest
======

Canary runs test files written for Sandia's `vvtest <https://github.com/sandialabs/vvtest>`_
harness.  A ``.vvt`` file is a Python script whose ``#VVT:`` comment lines describe the
test: its keywords, parameters, dependencies, timeout, and the files it needs.  Canary finds
``.vvt`` files next to ``.pyt`` files, so an existing vvtest suite runs under Canary
unchanged and gets Canary's selection, resource scheduling, result database, and reports.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary rebaseline <canary-rebaseline>`
:Directives: :doc:`/integrations/vvtest/vvtest-directives`
:Environment: ``VVTEST_CONFIGDIR``
:See also: :doc:`/writing/pyt-file`, :doc:`/concepts/test-files`

The chapter has three pages.  :doc:`/integrations/vvtest/guide-vvtest` shows how to run a
suite and what a ``.vvt`` job sees at run time.
:doc:`/integrations/vvtest/vvtest-directives` is the reference for every ``#VVT:``
directive.  :doc:`/integrations/vvtest/vvtest-compatibility` lists where Canary differs from
vvtest and how to move a suite to ``.pyt`` files.

.. toctree::
   :maxdepth: 1

   /integrations/vvtest/guide-vvtest
   /integrations/vvtest/vvtest-directives
   /integrations/vvtest/vvtest-compatibility
