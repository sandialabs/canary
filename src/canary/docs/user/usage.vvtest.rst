.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _canary-vvtest:

VVTest test scripts
===================

``canary`` can discover, interpret, and execute tests written in the ``vvtest`` format. This makes
it possible to run existing vvtest suites under ``canary`` while using ``canary`` features such as
filtering, reporting, and (when applicable) scheduled/HPC execution.

Quick start
-----------

Point ``canary`` at a directory containing ``.vvt`` files:

.. code-block:: console

    canary run path/to/vvtest-suite

Use this page when your goal is to run an existing vvtest suite under Canary.
For parser details, compatibility notes, and extension internals, see
:doc:`/extensions/exts/canary_vvtest/index`.

Directives
----------

``vvtest`` directives are ``#VVT:`` comment lines that appear before any executable code in a
``.vvt`` file.  Scanning stops at the first non-comment code token, so directives placed after
``import`` statements or other code lines are silently ignored.

Line syntax::

    #VVT: directive_name (option1, option2=value, ...) : arguments
    #VVT::  continuation of previous line's arguments

All directives accept the following **filtering options** in the ``(...)`` clause, which gate the
directive to matching test variants:

* ``testname="<expr>"`` — apply only when the test name matches the expression
* ``options="<expr>"`` — apply only when run with matching ``-o`` options
* ``platforms="<expr>"`` — apply only when the platform matches (supports ``not``, ``or``)
* ``parameters="<expr>"`` — apply only when parameter values match

Supported directives
~~~~~~~~~~~~~~~~~~~~

.. list-table::
   :widths: 20 80
   :header-rows: 1

   * - Directive
     - Description
   * - ``keywords``
     - ``#VVT: keywords : kw1 kw2 ...`` — attach keywords for filtering
   * - ``copy``
     - ``#VVT: copy : file1 file2 ...`` or ``#VVT: copy (rename) : src1,dst1 src2,dst2`` — copy
       files into the test working directory; the ``rename`` option enables ``src,dst`` pairs
   * - ``link``
     - ``#VVT: link : file1 ...`` or ``#VVT: link (rename) : src1,dst1`` — symlink files into
       the test working directory
   * - ``sources``
     - ``#VVT: sources : file1 file2`` — declare source files without staging them
   * - ``parameterize``
     - ``#VVT: parameterize (OPTIONS) : name1,name2 = val1,val2  val3,val4 ...`` — generate
       parameterized variants; OPTIONS: ``autotype``, ``int``, ``float``, ``str``, ``generator``.
       The special names ``np``, ``ndevice``, and ``nnode`` are always cast to ``int`` and map to
       ``canary``'s ``cpus``, ``gpus``, and ``nodes`` resource meta-parameters respectively.
   * - ``analyze``
     - ``#VVT: analyze : --flag`` or ``#VVT: analyze : script.py`` — declare an aggregate/analysis
       job; an argument starting with ``-`` is treated as a flag, otherwise as a script path
   * - ``timeout``
     - ``#VVT: timeout : 5m`` / ``1h 30m`` / ``HH:MM:SS`` — set per-test timeout
   * - ``skipif``
     - ``#VVT: skipif (reason="...") : <python-expr>`` — skip if expression is truthy;
       ``os``, ``sys``, and ``importable()`` are in scope
   * - ``baseline``
     - ``#VVT: baseline : src,dst`` or ``#VVT: baseline : --flag`` — declare rebaseline behavior
   * - ``enable``
     - ``#VVT: enable : true|false`` — enable or disable a test variant; bare ``enable`` = ``true``
   * - ``name`` / ``testname``
     - ``#VVT: name : my_name`` — create an additional named test family from the same file
   * - ``depends_on``
     - ``#VVT: depends on (expect=N, result="pass") : pattern`` — dependency on a glob pattern;
       ``result`` accepts ``pass``, ``diff``, ``fail``, ``skip`` (translated to ``canary`` status
       vocabulary at parse time)
   * - ``include``
     - ``#VVT: include : path/to/directives.txt`` — pull in directives from an external file;
       supports all filter options; recursive
   * - ``filter_warnings``
     - ``#VVT: filter_warnings : <python-expr>`` — suppress scan-time warnings if truthy
   * - ``preload``
     - ``#VVT: preload : source-script path/to/env.sh`` — accepted but has no execution effect in
       ``canary`` (see :ref:`differences` below)

.. _differences:

Differences from native vvtest
-------------------------------

The following behavioural differences apply when running ``.vvt`` tests under ``canary``:

* **``preload`` is a no-op.** The directive is accepted without error but has no effect.  Use
  ``canary_pyt.directives.source()`` or ``canary_pyt.directives.load_module()`` from a ``.pyt`` wrapper
  if environment setup is needed.

* **``OPTIONS`` lists the options the test was generated with.**  These are the ``-o`` options
  its ``enable``, ``parameterize`` and other filters consumed, not every ``-o`` given on the
  command line, and ``OPTIONS_OFF`` is empty.

* **``PLATFORM`` is Python's ``sys.platform``** (``linux``, ``darwin``), not a vvtest platform
  name.  ``platforms=`` filters also match ``$CANARY_PLATFORM`` and the ``SNL*`` variables, but
  ``vvtest_util.PLATFORM`` and ``script_util.platform_expr`` do not.

* **``analyze`` requires at least one ``parameterize``.** If ``#VVT: analyze`` is declared but
  no ``parameterize`` directive is present, ``canary`` raises an error.  Native vvtest allows
  analyze-only tests without parameters.

* **Stdout is redirected to ``execute.log``.** All ``.vvt`` jobs capture stdout and stderr to
  ``execute.log`` (rather than ``canary-out.txt`` used by ``.pyt`` jobs).

* **CDash test name format differs.** ``canary`` generates CDash test names as
  ``family[param1=val1,param2=val2]`` (bracket notation) rather than vvtest's dot-separated style.

* **Directive scanning stops at the first code token.** Directives placed after any ``import``
  statement or other code line are silently ignored.  Native vvtest scans the whole file.

vvtest_util and script_util
---------------------------

Each ``.vvt`` job's ``vvtest_util.py`` holds the values vvtest writes, one ``NAME = value``
line each, among them:

* ``DEPDIRS``: the sorted execution directories of the job's dependencies.
* ``DEPDIRMAP``: each ``depends on`` pattern, as written, mapped to the sorted execution
  directories it matched, as in vvtest.  ``#VVT: depends on : a b*`` gives the keys ``a``
  and ``b*``.  A dependency two patterns match is listed under the last, and an analyze
  job's children, which no pattern names, are not listed.  Unlike vvtest, the patterns of
  one ``depends on`` are one dependency: ``expect`` counts the matches of all of them.
* ``RESOURCE_np``/``RESOURCE_IDS_np`` and ``RESOURCE_ndevice``/``RESOURCE_IDS_ndevice``: the
  CPUs and GPUs the job was given; ``RESOURCE_TOTAL_np`` and ``RESOURCE_TOTAL_ndevice``: the
  CPUs and GPUs in the resource pool it runs on (a batch's pool, in an HPC batch), 0 for a
  type the pool lacks.
* ``CONFIGDIR``: the vvtest configuration directories (below).

``canary_vvtest`` ships vvtest's ``script_util`` Python package (``save_test_data``,
``read_test_data``, ``find_depdir``, ``simple_aprepro``, ``platform_expr``,
``parameter_expr``, ``option_expr``, ``runcmd``, ``unixdiff`` and the rest), so ``import
script_util`` works in a ``.vvt`` test.  vvtest's shell ``script_util.sh`` is not shipped:
``canary`` runs ``.vvt`` files with Python.

The configuration directories are those given with ``canary run --vvtest-config DIR``
(repeatable; ``DIR`` may be a colon-separated list), else ``$VVTEST_CONFIGDIR``, followed by
``canary_vvtest``'s own, which holds ``script_util``.  As in vvtest, they are
``vvtest_util.CONFIGDIR`` and are put on each ``.vvt`` job's ``PYTHONPATH`` and ``PATH``,
after the job's directory and its test file's, so a project's configuration directory can
provide its own modules or its own ``script_util``:

.. code-block:: console

   $ canary run --vvtest-config ./vvtest-config ./tests

See Also
--------

- :doc:`/extensions/exts/canary_vvtest/index`: VVTest extension landing page
- :doc:`/extensions/exts/canary_vvtest/vvtest-directives`: Extension directive reference
- :doc:`/extensions/exts/canary_vvtest/vvtest-compatibility`: Compatibility and migration notes
