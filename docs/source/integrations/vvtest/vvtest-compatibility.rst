.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _vvtest-compatibility:

Differences from vvtest and migrating to .pyt
=============================================

Canary runs ``.vvt`` files to the behavior vvtest documents, with the exceptions listed
here.  Read this page before you compare the results of a suite under the two tools, and
when you decide whether to convert ``.vvt`` files to ``.pyt`` files.

:See also: :doc:`/integrations/vvtest/guide-vvtest`, :doc:`/integrations/vvtest/vvtest-directives`, :doc:`/writing/pyt-file`

.. _differences:

Differences from vvtest
-----------------------

Directives
~~~~~~~~~~

- ``preload`` is accepted and has no effect.  Load modules or source files in the test, or
  use ``load_module`` and ``source`` in a ``.pyt`` file.
- ``skipif`` and ``filter_warnings`` evaluate their expression with only
  ``importable(module)`` in scope.  ``os`` and ``sys`` are not available, and neither
  directive accepts filter options.
- ``analyze`` requires at least one ``parameterize`` directive.  vvtest allows an analyze-only
  test with no parameters; Canary raises an error.
- The patterns of one ``depends on`` are a single dependency, and ``expect`` counts the
  matches of all of them.  vvtest counts the matches of each pattern.
- Directives must come before the first line of code.  Canary ignores a directive after an
  ``import`` without a warning, while vvtest reads the whole file.
- An unknown directive, a missing include file, an include cycle, and a malformed
  ``parameterize`` or ``baseline`` are errors, reported with the file and line.  ``timeout``
  accepts the forms listed in :doc:`/integrations/vvtest/vvtest-directives`, and ``2h30m`` is
  not one of them.

Run time
~~~~~~~~

- Standard output and standard error go to ``execute.log``, not ``canary-out.txt``.
- ``vvtest_util.PLATFORM`` is Python's ``sys.platform`` (``linux``, ``darwin``), not a vvtest
  platform name.  A ``platforms=`` filter also matches ``$CANARY_PLATFORM`` and the ``SNL*``
  variables, but ``vvtest_util.PLATFORM`` and ``script_util.platform_expr`` do not.
- ``vvtest_util.OPTIONS`` lists the ``-o`` options the job's directives used, not every
  option on the command line, and ``OPTIONS_OFF`` is empty.
- ``vvtest_util.DEPDIRMAP`` lists a dependency that two patterns match under the last one,
  and leaves out the children of an analyze job.
- vvtest's shell ``script_util.sh`` is not provided.  Canary runs ``.vvt`` files with Python.

Reports
~~~~~~~

- CDash test names are ``family[param1=val1,param2=val2]``, not vvtest's dot-separated form.
- Results use Canary's statuses.  ``pass``, ``diff``, ``fail``, and ``skip`` in a
  ``depends on`` ``result`` mean the Canary statuses ``success``, ``diffed``, ``failed``,
  and ``skipped``.

Migrating to .pyt files
-----------------------

You do not have to convert a suite to run it.  Convert a test when you want what only
``.pyt`` files offer, such as directives written in Python.  A directory can hold both
kinds of file, so you can convert one test at a time.  Run the suite after each one and
compare the results.

Most ``#VVT:`` directives have a ``.pyt`` directive of the same name in
``canary_pyt.directives``.  The exceptions are ``analyze``, which is ``aggregate``, and ``name``, which is ``testname``.
A ``.vvt`` file:

.. code-block:: text

   #VVT: keywords : fast
   #VVT: parameterize : size = 10 20
   #VVT: timeout : 5m

becomes, in a ``.pyt`` file:

.. code-block:: python

   import canary_pyt

   canary_pyt.directives.keywords("fast")
   canary_pyt.directives.parameterize("size", [10, 20])
   canary_pyt.directives.timeout("5m")

See :doc:`/writing/pyt-file` for the file format and
:doc:`/reference/directives/index` for each directive.
