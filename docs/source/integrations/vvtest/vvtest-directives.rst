.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _vvtest-directives:

vvtest directives
=================

A ``.vvt`` file describes its test in ``#VVT:`` comment lines.  This page gives the line
syntax and then each directive in turn.

:Commands: :ref:`canary run <canary-run>`, :ref:`canary describe <canary-describe>`
:See also: :doc:`/integrations/vvtest/guide-vvtest`, :doc:`/integrations/vvtest/vvtest-compatibility`, :doc:`/reference/directives/index`

Line syntax
-----------

A directive line has this form:

.. code-block:: text

   #VVT: name (option, option=value, ...) : arguments

Either ``:`` or ``=`` may precede the arguments, and the option list is optional.  A
directive name of several words is joined with underscores, so ``depends on`` is
``depends_on`` and ``filter warnings`` is ``filter_warnings``.  Names are case sensitive.

A line that begins ``#VVT::`` continues the arguments of the previous directive:

.. code-block:: text

   #VVT: keywords : fast
   #VVT:: regression smoke

Canary reads directives from the top of the file and stops at the first line of code.  Blank
lines, comments, and strings (such as a module docstring) do not stop the scan.  A directive
placed after an ``import`` is ignored without a warning.  Canary stops with an error that
names the file and line when a directive is malformed or unknown.

Filter options
~~~~~~~~~~~~~~

Most directives accept these options in the parentheses.  The directive applies only to the
test variants that match.

``testname="expr"``
   The name of the test, for a file that defines several (see :ref:`vvtest-directive-name`).
``options="expr"``
   The ``-o`` options in effect.
``platforms="expr"``
   The platform.  The expression may use ``not`` and ``or``.
``parameters="expr"``
   The values of the job's parameters, such as ``parameters="np>1"``.

The singular forms ``option``, ``platform``, and ``parameter`` are accepted.  Quote a value
that contains spaces or any of ``* ? = > < !``.  ``name``, ``skipif``, and ``filter_warnings`` ignore
filter options.

When more than one directive that sets a single value (``timeout``, for example) matches a
variant, the last one in the file wins.  ``keywords`` and ``copy`` accumulate.

.. _vvtest-directive-include:

include
-------

Syntax
~~~~~~

.. code-block:: text

   #VVT: include (filter options) : file

Arguments
~~~~~~~~~

``file``
   The file to read.  Canary looks for it relative to the current directory, then
   relative to the directory of the file that includes it.  ``insert_directive_file`` is
   a synonym for ``include``.

Behavior
~~~~~~~~

Canary reads the directives in ``file`` as if they were written at the ``include`` line.  An
included file may include others.  The filter options on ``include`` are combined with those
of each included directive, with ``and``.  A missing file, or an include cycle, is an error.

Example
~~~~~~~

.. literalinclude:: /examples/vvtest/include.vvt
   :language: python
   :lines: 5-

.. literalinclude:: /examples/vvtest/common_directives.vvtinc
   :language: python

.. _vvtest-directive-name:

name, testname
--------------

Syntax
~~~~~~

.. code-block:: text

   #VVT: name : test-name

Arguments
~~~~~~~~~

``test-name``
   The name of the test.

Behavior
~~~~~~~~

By default a test is named for its file, without the extension.  ``name`` replaces that
name, and a file with several ``name`` lines defines several tests.  Give a directive the
``testname`` filter to apply it to one of them.  ``testname`` is a synonym for ``name``.

Example
~~~~~~~

.. code-block:: text

   #VVT: name : fit
   #VVT: name : fit_refined
   #VVT: parameterize (testname=fit_refined) : level = 1 2 3
   #VVT: timeout (testname=fit_refined) : 10m

This file defines the jobs ``fit``, ``fit_refined.level=1``, ``fit_refined.level=2``, and
``fit_refined.level=3``.

keywords
--------

Syntax
~~~~~~

.. code-block:: text

   #VVT: keywords (filter options) : keyword ...

Arguments
~~~~~~~~~

``keyword``
   One or more whitespace-separated words.

Behavior
~~~~~~~~

Each word becomes a keyword of the test.  Select tests by keyword with ``canary run -k``.

Example
~~~~~~~

.. code-block:: text

   #VVT: keywords : fast regression
   #VVT: keywords (options=gpu) : accelerated

enable
------

Syntax
~~~~~~

.. code-block:: text

   #VVT: enable (filter options) : true | false

Arguments
~~~~~~~~~

``true`` or ``false``
   Enable or disable the test.  With no argument, the test is enabled.  Any other
   argument also enables it.

Behavior
~~~~~~~~

A disabled test is not run.  Combine ``enable`` with a filter option to turn a test off
for a platform or an option.

Example
~~~~~~~

.. code-block:: text

   #VVT: enable (platforms=darwin) : false

skipif
------

Syntax
~~~~~~

.. code-block:: text

   #VVT: skipif (reason="text") : expression

Arguments
~~~~~~~~~

``expression``
   A Python expression, or a JSON ``true``, ``false``, or integer.
``reason``
   The text to show when the job is skipped.  The default quotes the expression.

Behavior
~~~~~~~~

Canary evaluates the expression when it reads the file.  If it is true, the job is skipped
with the reason.  The only name the expression can use is ``importable(module)``, which is
true when the module can be imported.  An expression that fails to evaluate is an error.
``skipif`` ignores filter options.

Example
~~~~~~~

.. code-block:: text

   #VVT: skipif (reason="needs numpy") : not importable("numpy")

timeout
-------

Syntax
~~~~~~

.. code-block:: text

   #VVT: timeout (filter options) : duration

Arguments
~~~~~~~~~

``duration``
   Seconds (``30``), a number with a unit (``5m``, ``1.5h``, ``2 days``), several of them
   (``1h 30m``), ``MM:SS``, or ``HH:MM:SS``.  A run of digits and units without spaces,
   such as ``2h30m``, is not valid.  Units are ``s``, ``m``, ``h``, ``d``, ``mo``, and
   ``y`` and their long forms.

Behavior
~~~~~~~~

A job that runs longer than its timeout is killed and given the status ``timeout``.  An
invalid duration is an error.

Example
~~~~~~~

.. code-block:: text

   #VVT: timeout : 1h 30m

.. _vvtest-directive-parameterize:

parameterize
------------

Syntax
~~~~~~

.. code-block:: text

   #VVT: parameterize (type, filter options) : name1,name2 = v1,v2 v1,v2 ...
   #VVT: parameterize (generator) : script [arguments]

Arguments
~~~~~~~~~

``name1,name2``
   The parameter names, separated by commas.
``v1,v2``
   One row of values per job, with commas between columns and whitespace between rows.
   Every row has one value for each name.
``type``
   ``int``, ``float``, ``str``, or ``autotype``.  One type applies to every name, or give
   one per name in order, as in ``(int,float)``.  The default is ``str``.  ``autotype``
   reads a value as an integer, then a float, then a string.
``generator``
   Run ``script`` for the rows, as described below.

Behavior
~~~~~~~~

The directive makes one job per row.  The names ``np``, ``ndevice``, and ``nnode`` are always
integers, and they set the job's CPUs, GPUs, and nodes.  Canary keeps the text of each value
as you wrote it and uses it in the job's directory name, so ``x = 1.234e6`` gives
``x=1.234e6``.  Two ``parameterize`` directives multiply: two names of two values each give four
jobs.

A generator script runs in the directory of the ``.vvt`` file, and ``python`` or ``python3``
as the command means the Python that runs Canary.  It prints one JSON document per line.  The
first is a list of objects, one per job, each giving every parameter.  An optional second is a
list with one entry per job, which is null, the name of a test the job depends on, or an
object mapping a test name to that test's parameters.  A second list of the wrong length is an
error.  Type options are ignored, with a warning, because JSON carries the types.

Example
~~~~~~~

.. code-block:: text

   #VVT: parameterize (int) : np = 1 2 4
   #VVT: parameterize : mode,size = fast,10 slow,100

This makes six jobs, such as ``study.mode=fast.np=1.size=10``.  A generator:

.. code-block:: text

   #VVT: parameterize (generator) : python make_cases.py --count 3

.. _vvtest-directive-analyze:

analyze
-------

Syntax
~~~~~~

.. code-block:: text

   #VVT: analyze (filter options) : [--flag | script]

Arguments
~~~~~~~~~

``--flag``
   An argument that begins with ``-`` is a command-line flag.  With no argument, the
   flag is ``--analyze``.
``script``
   Any other argument is a script to run.  Canary runs it as an executable, so it needs
   execute permission.

Behavior
~~~~~~~~

An analyze job is added to the test.  It depends on every parameterized job of the test and
runs after all of them.  Canary runs the ``.vvt`` file again with the flag, or runs the
script.  The job has the test's name, and its ``vvtest_util.is_analyze`` is true.
``vvtest_util.PARAM_<names>`` holds the tables of parameter values.  ``analyze`` needs at least
one ``parameterize``; without one Canary raises an error.

The options ``flag``, ``script``, and ``requires`` are also accepted, as in the
:ref:`aggregate <directive-aggregate>` directive.

Example
~~~~~~~

.. code-block:: text

   #VVT: parameterize : config = a b c
   #VVT: analyze : --analyze

This makes the jobs ``test.config=a``, ``test.config=b``, ``test.config=c``, and ``test``,
which depends on all three.

.. _vvtest-directive-depends-on:

depends on
----------

Syntax
~~~~~~~~

.. code-block:: text

   #VVT: depends on (expect=count, result=expression, filter options) : pattern ...

Arguments
~~~~~~~~~

``pattern``
   A glob pattern matched against job names, such as ``setup`` or ``fit.*size=10``.  Several
   patterns, separated by spaces, form one dependency.
``expect``
   How many jobs the patterns must match: an integer, ``+`` for one or more, ``?`` for at
   most one, or ``*`` for any number including none.  The default is ``+``.
``result``
   Which results of the dependency let this job run: ``pass``, ``diff``, ``fail``, or
   ``skip``, combined with ``or`` and ``not``, or ``*`` for any.  The default is ``pass``.

Behavior
~~~~~~~~

A job runs after the jobs its patterns match, and its ``vvtest_util.DEPDIRS`` lists their
directories.  If a dependency finishes with a result that ``result`` does not accept, the
job does not run.  When the number of matches does not satisfy ``expect``, Canary reports an
error when it resolves dependencies.  ``expect`` counts the matches of all the patterns
together.  vvtest counts each pattern separately.

Example
~~~~~~~

.. code-block:: text

   #VVT: depends on : setup
   #VVT: depends on (result="pass or diff", expect=2) : fit.*size=10 fit.*size=20

.. _vvtest-directive-copy:

copy, link, sources
-------------------

Syntax
~~~~~~

.. code-block:: text

   #VVT: copy (rename, filter options) : file ...
   #VVT: link (rename, filter options) : file ...
   #VVT: sources (filter options) : file ...

Arguments
~~~~~~~~~

``file``
   A file or directory next to the test file, or a glob pattern.  With ``rename``, each
   argument is a ``src,dst`` pair.

Behavior
~~~~~~~~

``copy`` copies the files into the job directory, and ``link`` symlinks them there.
``sources`` names files the test uses without placing them in the job directory.  With
``rename``, the file ``src`` is placed as ``dst``.  A pair that is not two names is an error.

Example
~~~~~~~

.. code-block:: text

   #VVT: copy : input.dat
   #VVT: copy (rename) : template.in,run.in
   #VVT: link : mesh/

.. _vvtest-directive-baseline:

baseline
--------

Syntax
~~~~~~

.. code-block:: text

   #VVT: baseline (filter options) : src,dst ...
   #VVT: baseline (filter options) : --flag

Arguments
~~~~~~~~~

``src,dst``
   A file the job produces and the reference file it replaces.
``--flag``
   A command-line flag for the test script.

Behavior
~~~~~~~~

:ref:`canary rebaseline <canary-rebaseline>` copies each ``src`` over its ``dst``.  With a
flag, it runs the test script again with the flag, and the script writes the new reference
files itself; ``vvtest_util.is_baseline`` is true in that run.  Any other form of argument is
an error.

Example
~~~~~~~

.. code-block:: text

   #VVT: baseline : result.txt,gold/result.txt

filter_warnings
---------------

Syntax
~~~~~~

.. code-block:: text

   #VVT: filter_warnings : expression

Arguments
~~~~~~~~~

``expression``
   A JSON boolean or integer, or a Python expression as for ``skipif``.

Behavior
~~~~~~~~

When the expression is true, Canary does not write warnings to the console while it scans
the file.  Filter options are ignored.

preload
-------

Syntax
~~~~~~

.. code-block:: text

   #VVT: preload (filter options) : [source-script] file

Behavior
~~~~~~~~

Canary accepts the directive and does nothing with it.  To set up the environment of a
``.vvt`` test, load modules or source files in the test script, or move the test to a
``.pyt`` file and use ``load_module`` or ``source`` (see :ref:`directive-load-module` and
:ref:`directive-source`).

Directives from Canary
----------------------

A ``.vvt`` file also accepts these directives, which vvtest does not have.  Each behaves
as the ``.pyt`` directive of the same name, described in :doc:`/reference/directives/index`.

.. list-table::
   :widths: 40 60
   :header-rows: 1

   * - Syntax
     - Meaning
   * - ``#VVT: description : text``
     - See :ref:`directive-description`.
   * - ``#VVT: owners : name ...``, ``#VVT: owner : name``
     - See :ref:`directive-owners`.
   * - ``#VVT: cpus : N``, ``gpus : N``, ``nodes : N``
     - Set a resource count.  See :ref:`directive-cpus`, :ref:`directive-gpus`,
       and :ref:`directive-nodes`.
   * - ``#VVT: set_id : template``
     - See :ref:`directive-set-id`.
   * - ``#VVT: set_attribute (key=value, ...)``
     - Also ``set_attribute : key=value ...``.  See :ref:`directive-set-attribute`.
   * - ``#VVT: load_module (use=path) : module``
     - See :ref:`directive-load-module`.
   * - ``#VVT: source : file ...``
     - See :ref:`directive-source`.
   * - ``#VVT: artifact (save_on=when) : pattern ...``
     - ``when`` is ``always`` (the default), ``never``, ``success``, or ``failure``.
       See :ref:`directive-artifact`.
   * - ``#VVT: execution_path : path``
     - See :ref:`directive-execution-path`.
   * - ``#VVT: exclusive``
     - See :ref:`directive-exclusive`.
   * - ``#VVT: xfail (code=N)``, ``#VVT: xdiff``
     - See :ref:`directive-xfail` and :ref:`directive-xdiff`.
   * - ``#VVT: aggregate (flag=..., script=..., requires=...)``
     - See :ref:`directive-aggregate`.  ``generate_composite_base_case`` is a synonym.
