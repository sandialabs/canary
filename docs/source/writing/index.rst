.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _writing:

Writing tests and jobs
======================

A Canary job is described by a test file.  ``.pyt`` files, which are Python scripts, are the native format and are covered first.  The remaining pages cover what any job can do: take parameters, depend on other jobs, use input files, and check its results against baselines.  Existing CTest and VVTest suites are covered in :doc:`/integrations/index`.

:Directives: :doc:`/reference/directives/index`
:See also: :doc:`/start/tutorial/first-test`, :doc:`/concepts/test-files`, :doc:`/running/index`

The pages are in the order you usually need them.  Start with :doc:`/writing/pyt-file`,
which covers the layout of a file and the conditions that most directives accept.
:doc:`/writing/parameterize` and :doc:`/writing/dependencies` cover the two ways a file
becomes several jobs and several jobs become one workflow.  The pages after them each
cover one thing a job needs: its input files, the conditions under which it runs, the
result it is expected to give, and the environment it runs in.  The last page covers
hooks that apply to every job in a directory.

.. toctree::
   :maxdepth: 1

   /writing/pyt-file
   /writing/instance
   /writing/parameterize
   /writing/dependencies
   /writing/aggregate
   /writing/copy-and-link
   /writing/enable
   /writing/expected-status
   /writing/rebaseline
   /writing/environment
   /writing/canaryconf
