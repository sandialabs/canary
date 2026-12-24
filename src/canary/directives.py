# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""\
Before running a test, ``canary`` reads the test file looking for "test
directives".   Test directives are instructions for how to setup and allocate
resources needed by the test.  The ``.pyt`` and ``.vvt`` file types use
different directive styles.  In the ``.pyt`` file type, directives are python
commands contained in the ``canary_pyt.directives`` namespace.  In the ``.vvt`` file
type, text directives are preceded with ``#VVT:`` and ``canary`` will stop
processing further ``#VVT:`` directives once the first non-comment
non-whitespace line has been reached in the test script.

The general format for a directive is

``.pyt``:

.. code-block:: python

   import canary_pyt
   canary_pyt.directives.directive_name(*args, **kwargs)

``.vvt``:

.. code-block:: python

    #VVT: directive_name [<option spec>] [: <args>]

where the optional ``option spec`` takes the form:

.. code-block:: console

    (name=value[, ...])

``.vvt`` directives can be continued on subsequent lines by starting them with ``#VVT::``:

.. code-block:: python

    #VVT: directive_name : args
    #VVT:: ...
    #VVT:: ...

Which is equivalent to

.. code-block:: python

    #VVT: directive_name : args ... ...

.. raw:: html

   <font size="+2"> Conditional directive activation </font>

Most directives take the optional keyword argument ``when``, which is an expression that limits
when the directive is activated.  For example, to restrict a directive to be activated only on
``linux`` platforms, add the following:

.. code-block:: python

   import canary_pyt
   canary_pyt.directives.directive_name(*args, when='platforms=linux')

or, to restrict processing to ``linux`` platforms and when the user has defined the ``opt`` option
(by passing ``-o opt`` on the command line), add the following:

.. code-block:: python

   import canary_pyt
   canary_pyt.directives.directive_name(*args, when='platforms=linux options=opt')

``when`` also accepts a ``dict``, so the previous example can be expressed equivalently as

.. code-block:: python

   import canary_pyt
   canary_pyt.directives.directive_name(*args, when={"platforms": "linux", "options": "opt"})

The ``when`` expression recognizes the following conditions:

``testname``
  Restrict processing of the directive to this test name
``platforms``
  Restrict processing of the directive to certain platform or platforms
``options``
  Restrict processing of the directive to command line -o options
``parameters``
  Restrict processing of the directive to certain parameter names and values

.. raw:: html

   <font size="+3"> Directives: </font>

"""

# --------------------------------------- NOTE -------------------------------------------------- #
# This module has empty stubs for each directive.  When a test is loaded, it replaces             #
# (monkeypatches) each method with its own so that side-effects of each directive are applied to  #
# the particular test.                                                                            #
# ----------------------------------------------------------------------------------------------- #

from typing import Any
from typing import Sequence

from typing_extensions import deprecated

from _canary.core.jobspec_ir import DependencySelector
from canary_pyt.paramset import ParameterSpaceType

WhenType = str | dict[str, str]
DependencyType = str | dict[str, Any] | DependencySelector


@deprecated(
    "canary.directives.artifact is deprecated and will be removed in January 2028; use canary_pyt.directives.artifact"
)
def artifact(file: str, *, when: WhenType | None = None, save_on: str = "always") -> None:
    """Save ``file`` as an artifact.  This directive is not used by the test directly.  Reporters
    can save a test's artifacts at their destination.  For instance, the artifacts may submitted to
    CDash as part of the test submission.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.artifact(file, *, when=..., save_on=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: artifact (save_on=...) : pattern ...

    Parameters
    ----------

    * ``when``: Restrict processing of the directive to this condition
    * ``save_on``: Define when to save the artifact, based on the status of the job.
      * ``success``: Save artifacts only when the job succeeds.
      * ``failure``: Save artifacts only when the job fails or diffs.
      * ``always``: Always save artifacts (except when jobs time out).

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.artifact("file.txt", when="platforms='not darwin'", save_on="success")
    """


@deprecated(
    "canary.directives.baseline is deprecated and will be removed in January 2028; use canary_pyt.directives.baseline"
)
def baseline(
    *,
    src: str | None = None,
    dst: str | None = None,
    when: WhenType | None = None,
    flag: str | None = None,
) -> None:
    """Rebaseline a test by running ``canary rebaseline ...`` in the test session directory (or one of its subdirectories)

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.baseline(src=..., dst=..., when=...)
       canary_pyt.directives.baseline(flag=..., when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: baseline (options=..., platforms=..., testname=...) : src,dst
       #VVT: baseline (options=..., platforms=..., testname=...) : flag

    Parameters
    ----------

    * ``src``: The source file.
    * ``dst``: The destination file to replace with ``src``
    * ``when``: Restrict processing of the directive to this condition
    * ``flag``: Run the test script with the ``--FLAG`` option on the command
      line to perform rebaselining.  ``flag`` should start with a hyphen (``-``).  The script should
      parse this value and perform the appropriate rebaselining.

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.baseline(
           src="file.exo", dst="file.base_exo", when="platforms='not darwin'"
       )

    .. code-block:: python

       # VVT: baseline (platforms="not darwin") : file.exo,file.base_exo

    will replace ``file.base_exo`` with ``file.exo`` when ``canary rebaseline`` is run on the
    job's results:

    .. code-block:: console

       $ canary run [options]
       $ canary rebaseline JOB


    """


@deprecated(
    "canary.directives.copy is deprecated and will be removed in January 2028; use canary_pyt.directives.copy"
)
def copy(
    *files: str, src: str | None = None, dst: str | None = None, when: WhenType | None = None
) -> None:
    """Copy files from the source directory into the execution directory.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.copy(*files, when=...)
       canary_pyt.directives.copy(src=..., dst=..., when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: copy (rename, options=..., platforms=..., parameters=..., testname=...) : files ...

    Parameters
    ----------

    * ``files``: File names to copy
    * ``src``: Source file to copy
    * ``dst``: Copy ``src`` to this destination
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    .. note::

       The ``files`` positional arguments and ``src,dst`` keyword arguments are mutually exclusive.

    Examples
    --------

    Copy files ``input.txt`` and ``helper.py`` from the source directory to the
    execution directory

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.copy("input.txt", "helper.py")

    .. code-block:: python

       #VVT: copy : input.txt helper.py

    ----

    Copy files ``file1.txt`` and ``file2.txt`` from the source directory to the
    execution directory and rename them

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.copy(src="file1.txt", dst="file1_copy.txt")
       canary_pyt.directives.copy(src="file2.txt", dst="file2_copy.txt")

    .. code-block:: python

       #VVT: copy (rename) : file1.txt,file1_copy.txt file2.txt,file2_copy.txt

    ----

    Copy files ``spam.txt`` and ``eggs.txt`` from the source directory to the
    execution directory if the parameter ``breakfast=spam`` or ``breakfast=eggs``, respectively

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.parameterize("breakfast", ("spam", "eggs"))
       canary_pyt.directives.copy("spam.txt", when={"parameters": "breakfast=spam"})
       canary_pyt.directives.copy("eggs.txt", when={"parameters": "breakfast=eggs"})

    .. code-block:: python

       #VVT: parameterize : breakfast = spam eggs
       #VVT: copy (parameters='breakfast=spam') : spam.txt
       #VVT: copy (parameters='breakfast=eggs') : eggs.txt

    """


@deprecated(
    "canary.directives.depends_on is deprecated and will be removed in January 2028; use canary_pyt.directives.depends_on"
)
def depends_on(*arg: DependencyType, when: WhenType | None = None, **kwargs) -> None:
    """
    Require that test ``arg`` run before this test.

    Usage
    -----

    ``.pyt``:

    .. code:: python

       import canary_pyt
       canary_pyt.directives.depends_on(name, when=...)
       canary_pyt.directives.depends_on({"job": name, "when": ..., "expects": ...}, when=...)
       canary_pyt.directives.depends_on([{"job": name, "when": ..., "expects": ...}], when=...)

    ``.vvt``:

    .. code:: python

       #VVT: depends on (result=..., expect=..., options=..., platforms=..., testname=...) : arg

    Parameters
    ----------

    * ``arg``: The test that should run before this test.  Wildcards are allowed.
    * ``arg`` may instead be a mapping ``{"job": name, "when": ..., "expects": ...}``.
      Its ``when`` is the dependency outcome that lets this test run: ``on_success``
      (the default), ``on_failure``, ``always``, or an outcome name such as ``diffed``.
    * ``when``: Restrict processing of the directive to this condition

    VVT Parameters
    --------------

    * ``result``: Control whether or not this test runs based on the result of the
      dependent test.  By default, a test runs only if its dependencies pass.
    * ``expect``: How many dependencies to expect.

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform
      or platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Examples
    --------

    Run ``spam`` if ``baz`` passes.

    ``.pyt``:

    .. code-block:: python

       # spam.pyt
       import canary_pyt
       canary_pyt.directives.depends_on("baz")

       def test():
           self = canary.testinstance
           baz = self.dependencies[0]
           print(f"baz's results can be found in {baz.working directory}")

    ``.vvt``:

    .. code-block:: python

       # spam.vvt
       # VVT: depends on: baz
       import vvtest_util as vvt

       def test():
           working directory = vvt.DEPDIRS[0]
           print(f"baz's results can be found in {working directory}")

    -------

    Run ``spam`` regardless of ``baz``'s result:

    ``.pyt``:

    .. code-block:: python

       # spam.pyt
       import canary_pyt
       canary_pyt.directives.depends_on({"job": "baz", "when": "always"})

       def test():
           self = canary.testinstance
           baz = self.dependencies[0]
           print(f"baz's results can be found in {baz.working directory}")

    ``.vvt``:

    .. code-block:: python

       # spam.vvt
       # VVT: depends on (result=*) : baz
       import vvtest_util as vvt

       def test():
           working directory = vvt.DEPDIRS[0]
           print(f"baz's results can be found in {working directory}")

    -------

    ``spam`` depends only on the serial ``baz`` test:

    ``.pyt``:

    .. code-block:: python

       # spam.pyt
       import canary_pyt
       canary_pyt.directives.depends_on("baz.cpus=1")

       def test():
           self = canary.testinstance
           baz = self.dependencies[0]
           print(f"baz's results can be found in {baz.working directory}")

    ``.vvt``:

    .. code-block:: python

       # spam.vvt
       # VVT: depends on: baz.np=1
       import vvtest_util as vvt

       def test():
           working directory = vvt.DEPDIRS[0]
           print(f"baz's results can be found in {working directory}")

    """


@deprecated(
    "canary.directives.exclusive is deprecated and will be removed in January 2028; use canary_pyt.directives.exclusive"
)
def exclusive(*, when: WhenType | None = None) -> None:
    """Do not run this test in parallel with any other test.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.exclusive(*, when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: exclusive

    Parameters
    ----------

    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.exclusive(when="platforms='not darwin'")
    """


@deprecated(
    "canary.directives.aggregate is deprecated and will be removed in January 2028; use canary_pyt.directives.aggregate"
)
def aggregate(
    *,
    when: WhenType | None = None,
    flag: str | None = None,
    script: str | None = None,
    requires: str = "success",
) -> None:
    """Create a composite base job that depends on all of the parameterized jobs
    generated by this file.

    The composite base job runs after all of the parameterized jobs and can check their
    overall behavior.  For example, a parameter may be a step size, and the composite base
    job may verify convergence as the step size is reduced.

    The composite base job has access to all of parameterized jobs' parameters through the
    ``dependencies`` attribute.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.aggregate(*, flag=None, script=None, requires="success", when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: analyze (options=..., platforms=..., testname=...) : (flag|script)

    Parameters
    ----------

    * ``when``: Restrict processing of the directive to this condition
    * ``flag``: Run the test script with the ``--FLAG`` option on the command
      line.  ``flag`` should start with a hyphen (``-``).  The script should
      parse this value and perform the appropriate analysis.
    * ``script``: Run ``script`` during the analysis phase (instead of the test file).
    * ``requires``: The outcome each parameterized job must have for the composite job to
      run, as for the ``when`` of :func:`depends_on`: ``success`` (the default),
      ``on_success``, ``on_failure``, ``always``, or another outcome name.

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    References
    ----------

    * Writing an execute/analyze test

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.aggregate(flag="--base", when="platforms='not darwin'")
       canary_pyt.directives.parameterize("a,b", [(1, 2), (3, 4)])

    .. code-block:: python

       # VVT: analyze (platforms="not darwin") : --analyze
       # VVT: parameterize : a,b = 1,2 3,4

    will run an analysis job after jobs ``a=1.b=2`` and ``a=3.b=4`` have run
    to completion.  ``canary.get_instance()`` and the ``vvtest_util`` module
    will contain information regarding the previously run jobs so that a
    collective analysis can be performed.

    For either file type, the script must query the command line arguments to
    determine the type of test to run:

    .. code-block:: python

       import argparse
       import sys

       import canary_pyt
       canary_pyt.directives.aggregate(flag="--base", when="platforms='not darwin'")
       canary_pyt.directives.parameterize("a,b", [(1, 2), (3, 4)])


       def test() -> int:
           ...

       def base() -> int:
           ...

       def main() -> int:
           parser = argparse.ArgumentParser()
           parser.add_argument("--base", action="store_true")
           args = parser.parse_args()
           if args.base:
               return base()
           return test()


       if __name__ == "__main__":
           sys.exit(main())
    """


analyze = aggregate  # ty: ignore[deprecated]
generate_composite_base_case = aggregate  # ty: ignore[deprecated]


@deprecated(
    "canary.directives.enable is deprecated and will be removed in January 2028; use canary_pyt.directives.enable"
)
def enable(*args: bool, when: WhenType | None = None) -> None:
    """
    Explicitly mark a test to be enabled (or not)

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.enable(arg, when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: enable (options=..., platforms=..., testname=...) : arg

    Parameters
    ----------

    * ``arg``: Optional (default: ``True``).  If ``True``, enable the test.  If ``False``, disable the test
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter names and values

    Examples
    --------

    Explicitly disable a test

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.enable(False)

    .. code-block:: python

       #VVT: enable : false

    ----

    Enable the test if the platform name is not "ATS"

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.enable(True, when="platforms='not ATS'")

    .. code-block:: python

       #VVT: enable (platform="not ATS") : true

    ----

    More examples:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.enable(True, when="testname=foo platform='Darwin or Linux'")
       canary_pyt.directives.enable(True, when="platform='not Windows' options='not debug'")
       canary_pyt.directives.enable(False, when="testname=foo")

    The above examples are equivalent to:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.enable(True, when={"testname": "foo", "platform": "Darwin or Linux"})
       canary_pyt.directives.enable(True, when={"platform": "not Windows", "options": "not debug"})
       canary_pyt.directives.enable(False, when={"testname": "foo"})

    The ``vvt`` equivalent are

    .. code-block:: python

       #VVT: enable (testname=foo, platform="Darwin or Linux") : true
       #VVT: enable (platform="not Windows", options="not debug") : true
       #VVT: enable (testname=foo) : false

    """


@deprecated(
    "canary.directives.include is deprecated and will be removed in January 2028; use canary_pyt.directives.include"
)
def include(file: str, *, when: WhenType | None = None) -> None:
    r"""Include the contents of ``file`` at the point where the directive appears.

    Usage
    -----

    ``.pyt``: ``NA``

    ``.vvt``:

    .. code-block:: python

       #VVT: include (options=..., platforms=...) : file
       #VVT: insert directive file (options=..., platforms=...) : file

    Parameters
    ----------

    * ``file``: The file to include
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``platforms``: Restrict processing of the directive to certain platform or platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options

    Notes
    -----

    * ``include``\ d files can ``include`` other files
    * If ``file`` is a relative path, it is assumed relative to the file ``includ``\ing it
    * The alias ``insert directive file`` is also recognized

    Examples
    --------

    .. code-block:: python

       # VVT: include : file.txt

    will include directives from ``file.txt`` into the current test.

    """


@deprecated(
    "canary.directives.keywords is deprecated and will be removed in January 2028; use canary_pyt.directives.keywords"
)
def keywords(*args: str, when: WhenType | None = None) -> None:
    """Mark a test with keywords.  The main use of test keywords is to filter a
    set of tests, such as selecting which tests to run.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.keywords(*args, when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: keywords (parameters=..., testname=...) : args...

    Parameters
    ----------

    * ``args``: list of keywords
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Implicit keywords
    -----------------

    The job's name and its family (the test name) are keywords too.

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.keywords("3D", "mhd", "circuit")

    .. code-block:: python

       #VVT: keywords : 3D mhd circuit

    ----

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.keywords("3D", "mhd", when="testname=spam parameters='cpus>1'")

    .. code-block:: python

       #VVT: keywords (testname=spam, parameters="np>1") : 3D mhd
    """


@deprecated(
    "canary.directives.link is deprecated and will be removed in January 2028; use canary_pyt.directives.link"
)
def link(
    *files: str, src: str | None = None, dst: str | None = None, when: WhenType | None = None
) -> None:
    """Link files from the source directory into the execution directory.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.link(*files, when=...)
       canary_pyt.directives.link(src=..., dst=..., when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: link (rename, options=..., platforms=..., parameters=..., testname=...) : files ...

    Parameters
    ----------

    * ``files``: File names to link
    * ``src``: Source file to link
    * ``dst``: Link ``src`` to this destination
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    .. note::

       The ``files`` positional arguments and ``src,dst`` keyword arguments are mutually exclusive.

    Examples
    --------

    Link files ``input.txt`` and ``helper.py`` from the source directory to the
    execution directory

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.link("input.txt", "helper.py")

    .. code-block:: python

       #VVT: link : input.txt helper.py

    ----

    Link files ``file1.txt`` and ``file2.txt`` from the source directory to the
    execution directory and rename them

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.link(src="file1.txt", dst="file1_link.txt")
       canary_pyt.directives.link(src="file2.txt", dst="file2_link.txt")

    .. code-block:: python

       #VVT: link (rename) : file1.txt,file1_link.txt file2.txt,file2_link.txt

    """


@deprecated(
    "canary.directives.owners is deprecated and will be removed in January 2028; use canary_pyt.directives.owners"
)
def owners(*args: str) -> None:
    """Specify a test's owner[s]

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.owners("name1", "name2", ...)

    ``.vvt``:

    .. code-block:: python

       #VVT: owners : name ...

    Parameters
    ----------

    * ``args``: The list of owners

    """


owner = owners  # ty: ignore[deprecated]


@deprecated(
    "canary.directives.parameterize is deprecated and will be removed in January 2028; use canary_pyt.directives.parameterize"
)
def parameterize(
    names: str | Sequence[str],
    values: Sequence[Sequence[Any] | Any],
    *,
    when: WhenType | None = None,
    type: ParameterSpaceType = "list",
    samples: int = 10,
    random_seed: float = 1234.0,
) -> None:
    """Add new invocations to the test using the list of argvalues for the given
    argnames.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.parameterize(argnames, argvalues, when=..., type=...)


    ``.vvt``:

    .. code-block:: python

       #VVT: parameterize (options=...,platforms=...,testname=...) : argnames = argvalues

    Parameters
    ----------

    * ``argnames``: A comma-separated string denoting one or more argument
      names, or a list/tuple of argument strings.
    * ``argvalues``: If only one ``argname`` was specified, ``argvalues`` is a
      list of values.  If ``N`` ``argnames`` were specified, ``argvalues`` is a
      2D list of values where each column are the values for its respective
      ``argname``.
    * ``when``: Restrict processing of the directive to this condition
    * ``type``: (``.pyt`` only) How to generate parameters from ``values``: ``"list"``
      (default), ``"centered"``, or ``"random"``
    * ``samples``: (``.pyt`` only) Generate this many random elements
      (applicable only if ``type="random"``)

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platform``: Restrict processing of the directive to certain platform or platforms
    * ``option``: Restrict processing of the directive to command line ``-o`` options

    Special argnames
    ----------------

    * ``cpus`` interpreted to mean "number of processing cores".
      If the ``cpus`` parameter is not defined, the test is assumed to use 1
      processing core.
    * ``gpus`` interpreted to mean "number of gpus".
      If the ``gpus`` parameter is not defined, the test is assumed to use 0
      gpus.

    References
    ----------

    * Parameterizing Tests

    Examples
    --------

    The following equivalent test specifications result in 4 test instantiations

    ``test1.pyt``:

    .. code-block:: python

       # test1
       canary_pyt.directives.parameterize("cpus", (4, 8, 12, 32))

    ``test1.vvt``:

    .. code-block:: python

       # test1
       #VVT: parameterize : np = 4 8 12 32

    .. code-block:: console

       4 test jobs:
       ├── test1.cpus=4
       ├── test1.cpus=8
       ├── test1.cpus=12
       ├── test1.cpus=32

    ----

    ``argnames`` can be a list of parameters with associated ``argvalues``, e.g.

    ``test1.pyt``:

    .. code-block:: python

       # test1
       canary_pyt.directives.parameterize("a,b", ((1, 2), (3, 4), (5, 6)))

    ``test1.vvt``:

    .. code-block:: python

       # test1
       #VVT: parameterize : a,b = 1,2 3,4 5,6

    .. code-block:: console

       3 test jobs:
       ├── test1.a=1.b=2
       ├── test1.a=3.b=4
       ├── test1.a=5.b=6

    ----

    ``parameterize`` can be called multiple times.  When multiple parameterize
    directives are given, the Cartesian product of each is taken to form the set
    of parameters, e.g.

    ``test1.pyt``:

    .. code-block:: python

       # test1
       canary_pyt.directives.parameterize("a,b", [("a1", "b1"), ("a2", "b2")])
       canary_pyt.directives.parameterize("x", ["x1", "x2"])

    results in the following test invocations:

    .. code-block:: console

       4 test jobs:
       ├── test1.a=a1.b=b1.x=x1
       ├── test1.a=a1.b=b1.x=x2
       ├── test1.a=a2.b=b2.x=x1
       ├── test1.a=a2.b=b2.x=x2

    """


@deprecated(
    "canary.directives.cpus is deprecated and will be removed in January 2028; use canary_pyt.directives.cpus"
)
def cpus(arg: int, *, when: WhenType | None = None) -> None:
    """This test requires this many CPUs

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.cpus(arg, when=...)


    ``.vvt``:

    .. code-block:: python

       #VVT: cpus : N

    Parameters
    ----------

    * ``arg``: The number of CPUs required by this test.

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platform``: Restrict processing of the directive to certain platform or platforms
    * ``option``: Restrict processing of the directive to command line ``-o`` options

    Notes
    -----

    * Use ``cpus(int)`` to set a single, fixed resource requirement for a job without
      creating additional test instantiations.
    * Test naming reflects only parameters introduced via `parameterize()`. Therefore,
      when CPUs are set via ``cpus(arg)``, ``cpus=<arg>`` are not
      appended to the generated test name. If you want distinct named variants such as
      ``...cpus=8``, use ``parameterize("cpus", ...)`` instead.

    """


@deprecated(
    "canary.directives.nodes is deprecated and will be removed in January 2028; use canary_pyt.directives.nodes"
)
def nodes(arg: int, *, when: WhenType | None = None) -> None:
    """This test requires this many nodes

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.nodes(arg, when=...)


    ``.vvt``:

    .. code-block:: python

       #VVT: nodes : N

    Parameters
    ----------

    * ``arg``: The number of nodes required by this test.

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platform``: Restrict processing of the directive to certain platform or platforms
    * ``option``: Restrict processing of the directive to command line ``-o`` options

    Notes
    -----

    * Use ``nodes(int)`` to set a single, fixed resource requirement for a job without
      creating additional test instantiations.
    * Test naming reflects only parameters introduced via `parameterize()`. Therefore,
      when nodes are set via ``nodes(arg)``, ``nodes=<arg>`` are not
      appended to the generated test name. If you want distinct named variants such as
      ``...nodes=8``, use ``parameterize("nodes", ...)`` instead.

    """


@deprecated(
    "canary.directives.gpus is deprecated and will be removed in January 2028; use canary_pyt.directives.gpus"
)
def gpus(arg: int, *, when: WhenType | None = None) -> None:
    """This test requires this many GPUs

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.gpus(arg, when=...)


    ``.vvt``:

    .. code-block:: python

       #VVT: gpus : N

    Parameters
    ----------

    * ``arg``: The number of GPUs required by this test.

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platform``: Restrict processing of the directive to certain platform or platforms
    * ``option``: Restrict processing of the directive to command line ``-o`` options

    Notes
    -----

    * Use ``gpus(int)`` to set a single, fixed resource requirement for a job without
      creating additional test instantiations.
    * Test naming reflects only parameters introduced via `parameterize()`. Therefore,
      when GPUs are set via ``gpus(arg)``, ``gpus=<arg>`` are not
      appended to the generated test name. If you want distinct named variants such as
      ``...gpus=8``, use ``parameterize("gpus", ...)`` instead.

    """


@deprecated(
    "canary.directives.preload is deprecated and will be removed in January 2028; use canary_pyt.directives.preload"
)
def preload(arg: str, *, when: WhenType | None = None, source: bool = False) -> None:
    """Load a shell script before test execution

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.preload(arg, *, when=..., source=False):

    ``.vvt``:

    .. code-block:: python

       # VVT: preload (options=..., platforms=..., testname=...) : [source-script] script_name

    .. warning::

       The ``preload`` currently has no effect.  Use ``canary.shell.source`` instead,
       see :ref:`usage-rcfiles`.


    """


@deprecated(
    "canary.directives.load_module is deprecated and will be removed in January 2028; use canary_pyt.directives.load_module"
)
def load_module(name: str, *, use: str | None = None, when: WhenType | None = None) -> None:
    """Load a module before a test is executed.

    Usage
    -----

    ``.pyt``:

    .. code:: python

       import canary_pyt
       canary_pyt.directives.load_module(name, when=..., use=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: load_module (use=path) : module

    Parameters
    ----------

    * ``name``: The name of the module
    * ``use``: Add this directory to ``MODULEPATH``
    * ``when``: Restrict processing of the directive to this condition

    Examples
    --------

    .. code:: python

       import sys
       import canary_pyt
       canary_pyt.directives.load_module("gcc")

    will load the ``gcc`` module before the test is executed.

    """


@deprecated(
    "canary.directives.source is deprecated and will be removed in January 2028; use canary_pyt.directives.source"
)
def source(name: str, *, when: WhenType | None = None) -> None:
    """Source a shell rc file before a test is executed.

    Usage
    -----

    ``.pyt``:

    .. code:: python

       import canary_pyt
       canary_pyt.directives.source(name, when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: source : file ...

    Parameters
    ----------

    * ``name``: The name of the rc file.  A relative path is relative to the test file's
      directory.
    * ``when``: Restrict processing of the directive to this condition

    Examples
    --------

    .. code:: python

       import sys
       import canary_pyt
       canary_pyt.directives.source("setup-env.sh")

    will source the ``setup-env.sh`` file before the test is executed.

    """


@deprecated(
    "canary.directives.set_id is deprecated and will be removed in January 2028; use canary_pyt.directives.set_id"
)
def set_id(id: str, *, when: WhenType | None = None) -> None:
    """Set an explicit SHA-like ID, or ID template, for this test.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.set_id("deadbeef")

    For parameterized tests, the ID may be a template expanded with parameter
    values:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.parameterize("p", [1, 2])
       canary_pyt.directives.set_id("deadbeef{p}")

    which generates IDs ``deadbeef1`` and ``deadbeef2``.

    ``.vvt``:

    .. code-block:: python

       #VVT: set_id : template

    Parameters
    ----------

    * ``id``: Explicit test ID or ID template. After expansion, the ID must be
      hexadecimal with optional underscores and at least 8 characters long.
    * ``when``: Restrict processing of the directive to this condition

    Template Expansion
    ------------------

    Templates may reference test parameters and meta-parameters using either
    ``str.format`` syntax or ``string.Template`` syntax:

    .. code-block:: python

       canary_pyt.directives.set_id("deadbeef{p}")
       canary_pyt.directives.set_id("deadbeef${P}")

    Parameter names are available in both their original and uppercase forms.
    For composite/analyze parent cases, parameter template values are expanded
    as empty strings.

    Notes
    -----

    Expanded IDs must match ``[0-9a-f_]{8,64}`` after lower-casing. Explicit
    IDs must be unique across the generated test suite. Duplicate IDs are
    detected during generation.

    This directive is intended for tests that need stable externally referenced
    IDs.
    """


@deprecated(
    "canary.directives.execution_path is deprecated and will be removed in January 2028; use canary_pyt.directives.execution_path"
)
def execution_path(path: str, *, when: WhenType | None = None) -> None:
    """Override the directory in which the job executes.

    By default a job executes in a directory derived from the test file's
    location and the job name.  ``execution_path`` sets an explicit execution
    directory for the job (``JobSpec.exec_path``).

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.execution_path(path, when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: execution_path : path

    Parameters
    ----------

    * ``path``: The execution directory for the job.  A relative path is
      interpreted relative to the test file's directory.
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.execution_path("custom/exec/dir")

    will run the job in ``custom/exec/dir`` instead of the default
    location.
    """


@deprecated(
    "canary.directives.set_attribute is deprecated and will be removed in January 2028; use canary_pyt.directives.set_attribute"
)
def set_attribute(*, when: WhenType | None = None, **attributes: Any) -> None:
    """Set an attribute on the test

    Usage
    -----

    ``.pyt``:

    .. code:: python

       import canary_pyt
       canary_pyt.directives.set_attribute(*, when=..., **attributes)

    ``.vvt``:

    .. code-block:: python

       #VVT: set_attribute (key=value, ...)

    Parameters
    ----------

    * ``when``: Restrict processing of the directive to this condition
    * ``attributes``: ``attr:value`` pairs

    Examples
    --------

    .. code:: python

       import sys
       import canary_pyt
       canary_pyt.directives.set_attribute(program="program_name")

    will set the attribute ``program`` on the job with value "program_name".

    """


@deprecated(
    "canary.directives.filter_warnings is deprecated and will be removed in January 2028; use canary_pyt.directives.filter_warnings"
)
def filter_warnings(arg: bool) -> None:
    """Don't write warnings to the console when scanning files.

    Usage
    -----

    ``.pyt``:

    .. code:: python

       import canary_pyt
       canary_pyt.directives.filter_warnings(arg)

    ``.vvt``:

    .. code:: python

       #VVT: filter_warnings : python_expression

    Parameters
    ----------

    * ``arg``: If ``True``, warnings raised while the file is scanned are not written to the
      console.

    .vvt Parameters
    ---------------

    * ``python_expression``: String that is evaluated and cast to a ``bool``. If
      the result is ``True`` warnings at file scanning time will be filtered.

    Examples
    --------

    .. code:: python

       import canary_pyt
       canary_pyt.directives.filter_warnings(True)

    .. code:: python

       #VVT: filter_warnings : true

    Evaluation namespace
    --------------------

    In a ``.vvt`` file, ``python_expression`` is evaluated with no builtins and only the
    ``importable`` function in scope.

    """


@deprecated(
    "canary.directives.skipif is deprecated and will be removed in January 2028; use canary_pyt.directives.skipif"
)
def skipif(arg: bool, *, reason: str) -> None:
    """Conditionally skip tests

    Usage
    -----

    ``.pyt``:

    .. code:: python

       import canary_pyt
       canary_pyt.directives.skipif(arg, *, reason)

    ``.vvt``:

    .. code:: python

       #VVT: skipif : python_expression

    Parameters
    ----------

    * ``arg``: If ``True``, the test will be skipped.
    * ``reason``: The reason the test is being skipped.

    .vvt Parameters
    ---------------

    * ``python_expression``: String that is evaluated and cast to a ``bool``. If
      the result is ``True`` the test will be skipped.

    Examples
    --------

    .. code:: python

       import sys
       import canary_pyt
       canary_pyt.directives.skipif(
           sys.platform == "darwin", reason="Test does not run on macOS"
       )

    will skip the test on macOS.

    .. code:: python

       #VVT: skipif (reason=Test needs numpy) : not importable("numpy")

    will skip the test if ``numpy`` cannot be imported.

    If ``reason`` is not defined, ``canary`` reports the reason as
    ``"python_expression evaluated to True"``.

    Checking module availability
    ----------------------------

    A test may be skipped if a module is not importable by using the
    ``importable`` function. ``importable(module_name)`` evaluates to ``True``
    if ``module_name`` can be imported otherwise, ``False``. For example,

    .. code-block:: python

       #VVT: skipif : not importable("numpy")

    would skip the test if ``numpy`` was not available.

    Evaluation namespace
    --------------------

    In a ``.vvt`` file, ``python_expression`` is evaluated with no builtins and only the
    ``importable`` function in scope.

    """


@deprecated(
    "canary.directives.sources is deprecated and will be removed in January 2028; use canary_pyt.directives.sources"
)
def sources(*args: str, when: WhenType | None = None) -> None:
    """Record that the test uses files from its source directory, without copying or linking
    them into its execution directory.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.sources(file1, file2, ..., when=...)

    ``.vvt``:

    .. code-block:: python

       #VVT: sources (options=..., platforms=..., parameters=..., testname=...) : file1 file2 ...

    Parameters
    ----------

    * ``args``: Files the test uses, relative to its source directory.
    * ``when``: Restrict processing of the directive to this condition

    The test finds the files in ``canary.get_instance().sources["none"]``, a list of
    ``(src, None)`` pairs.

    Examples
    --------

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.sources("input.csv")

    """


@deprecated(
    "canary.directives.testname is deprecated and will be removed in January 2028; use canary_pyt.directives.testname"
)
def testname(arg: str) -> None:
    """Set the name of a test to one different from the filename and/or define
    multiple test names (multiple test instances) in the same file.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.testname(arg)

    ``.vvt``:

    .. code-block:: python

       #VVT: testname : arg

    Parameters
    ----------

    * ``arg``: The alternative test name.

    Examples
    --------

    For the test file ``a.pyt`` containing

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.testname("spam")
       ...

    a test instance with name "spam" would be created, even though the file is
    named ``a.pyt``.

    -------

    ``testname`` can be called multiple times.  Each call will create a new test
    instance with a different name, e.g.

    ``.pyt``:

    .. code:: python

       import canary
       import canary_pyt
       canary_pyt.directives.testname("foo")
       canary_pyt.directives.testname("bar")

       def test():
           self = canary.get_instance()
           if self.name == "foo":
               do_foo_stuff()
           elif self.name == "bar":
               do_bar_stuff()

    ``.vvt``:

    .. code:: python

       #VVT: testname : foo
       #VVT: testname : bar

       import vvtest_util as vvt

       def test():
           if vvt.NAME == "foo":
               do_foo_stuff()
           elif vvt.NAME == "bar":
               do_bar_stuff()

    This file would result in two tests: "foo" and "bar".

    """


name = testname  # ty: ignore[deprecated]


@deprecated(
    "canary.directives.timeout is deprecated and will be removed in January 2028; use canary_pyt.directives.timeout"
)
def timeout(arg: str | float | int, *, when: WhenType | None = None) -> None:
    """Specify a timeout value for a test

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.timeout(arg, when=...)

    ``.vvt``:

    .. code-block:: python

       # VVT: timeout (options=..., platforms=..., parameters=..., testname=...) : arg

    Parameters
    ----------

    * ``arg``: The time in seconds.  Natural language forms such as "20m", "1h
      20m", and HH:MM:SS such as "2:30:00" are also allowed and converted to
      seconds.
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    Notes
    -----

    The timeout for a test is determined based on the following rules:

    * if the test has an explicit timeout set by ``canary_pyt.directives.timeout``, use it;
    * if the test has a keyword that appears in the ``timeout`` configuration section,
      use it;
    * otherwise, use the default timeout.

    """


@deprecated(
    "canary.directives.xdiff is deprecated and will be removed in January 2028; use canary_pyt.directives.xdiff"
)
def xdiff(*, when: WhenType | None = None) -> None:
    """The test is expected to diff.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.xdiff(when=...)

    Parameters
    ----------

    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    """


@deprecated(
    "canary.directives.xfail is deprecated and will be removed in January 2028; use canary_pyt.directives.xfail"
)
def xfail(*, code: int = -1, when: WhenType | None = None) -> None:
    """The test is expected to fail (return with a non-zero exit code).  If
    ``code > 0`` and the exit code is not ``code``, the test will be considered
    to have failed.

    Usage
    -----

    ``.pyt``:

    .. code-block:: python

       import canary_pyt
       canary_pyt.directives.xfail(code=-1, when=...)

    Parameters
    ----------

    * ``code``: The expected return code.  ``-1`` considers any non-zero return code to be a pass.
    * ``when``: Restrict processing of the directive to this condition

    The ``when`` expression is limited to the following conditions:

    * ``testname``: Restrict processing of the directive to this test name
    * ``platforms``: Restrict processing of the directive to certain platform or
      platforms
    * ``options``: Restrict processing of the directive to command line ``-o`` options
    * ``parameters``: Restrict processing of the directive to certain parameter
      names and values

    """
