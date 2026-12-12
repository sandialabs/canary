.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Everything is a plugin
----------------------

.. container:: fragment

   Canary defines a plugin *specification*:

   .. code-block:: python

      @canary.hookspec
      def canary_function_name() -> ReturnType: ...

.. container:: fragment

  And plugins provide the *implementation*:

  .. code-block:: python

     @canary.hookimpl
     def canary_function_name() -> ReturnType:
         # some implementation

.. revealjs-break::
    :data-transition: none

Canary calls :py:`canary_function_name` as

.. container:: fragment

   .. code-block:: python

      response = pluginmanager.hook.canary_function_name()

.. revealjs-fragments::

   * :py:`response` is a **list** of responses
   * one entry for each :py:`canary_function_name` hookimpl

Test case generator
^^^^^^^^^^^^^^^^^^^

.. revealjs-fragments::

   * Canary does not define a test file format, only a :pyc:`TestSpec`
   * :pyc:`TestSpec` objects are returned by a :pyc:`AbstractTestGenerator`
   * :pyc:`AbstractTestGenerator` are collected from the :py:`canary_testcase_generator` hook:

     .. code-block:: python

        @canary.hookspec
        def canary_testcase_generator() -> Type[AbstractTestGenerator]: ...

   * Plugins provide the :py:`canary_testcase_generator` hookimpls

.. revealjs-break::
    :data-transition: none

For example

.. code-block:: python

    @canary.hookimpl
    def canary_testcase_generator() -> Type[AbstractTestGenerator]:
        return PYTAdapter

:pyc:`PYTAdapter` is responsible for parsing ``.pyt`` files and creating :pyc:`TestSpec` objects.

.. revealjs-break::
    :data-transition: none

Plugin authors can enable other formats, like CTest: [3]_

.. code-block:: python

    @canary.hookimpl
    def canary_testcase_generator() -> Type[AbstractTestGenerator]:
        return CTestTestGenerator

.. [3] A CTest plugin is shipped with Canary

.. revealjs-break::
    :data-transition: none

Plugin authors can enable other formats, like CTest:

.. code-block:: python

    @canary.hookimpl
    def canary_testcase_generator() -> Type[AbstractTestGenerator]:
        return CTestTestGenerator

.. code-block:: python

    class CTestTestGenerator(canary.AbstractTestGenerator):

        file_patterns = ("CTestTestfile.cmake", )

        def __init__(self, file):
            self.file = file

        def lock(self, ...) -> list[canary.ResolvedTestSpec]:
            """Expand parameters, resolve fixtures.  Returns
            a list of test specs
            """"""""""""""""""""
            specs: list[canary.ResolvedTestSpec] = []
            ...
            return specs

.. revealjs-break::
    :data-transition: none

Writing your own format is easy.  Suppose your tests are provided in a YAML file:

.. code-block:: yaml

    tests:
    - name: a
      script: mpiexec -n 4 my-program a.inp
      cpus: 4
    - name: b
      script: mpiexec -n 16 my-program b.inp
      cpus: 16

.. revealjs-break::
    :data-transition: none

A simple generator might be

.. code-block:: python

   class YAMLTestGenerator(canary.AbstractTestGenerator):

       file_patterns = ("test_*.yaml", )

       def __init__(self, file):
           self.file = file

       def lock(self, ...) -> list[canary.ResolvedTestSpec]:
           specs: list[canary.ResolvedTestSpec] = []
           with open(self.file) as fh:
               entries = yaml.safe_load(fh)["tests"]
           for entry in entries:
               spec = canary.ResolvedTestSpec(
                   name=entry["name"],
                   parameters={"cpus": entry["cpus"]}
               )
               specs.append(spec)
           return specs


.. revealjs-break::
    :data-transition: none

Real world case study:

.. revealjs-fragments::

   * Sandia's Sierra Mechanics suite of codes has ~30,000 test cases
   * Test cases are defined in a derivative XML language
   * We wrote the ``SierraTestCaseGenerator`` and were able to run ~90% of Sierra's tests in Canary in a matter of weeks
