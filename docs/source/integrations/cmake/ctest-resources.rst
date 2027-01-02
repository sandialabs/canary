.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _ctest-resource-groups:

CTest resource groups
=====================

A CTest test declares what it needs with the ``RESOURCE_GROUPS`` property, and CTest
tells the test what it was given through ``CTEST_RESOURCE_GROUP_*`` environment
variables.  Canary honors both.  It treats the groups as requirements on its own
:doc:`resource pool </concepts/resources>`, checks the resources out when the job
starts, and sets the variables.

:Commands: :ref:`canary run <canary-run>`
:See also: :doc:`/concepts/resources`, :doc:`/integrations/cmake/ctest`

Requesting resources
--------------------

``RESOURCE_GROUPS`` takes the form CTest defines: groups separated by ``;``, each
group a comma-separated list of ``type:slots`` entries, optionally starting with a
count that repeats the group:

.. code-block:: cmake

   add_test(my_test my_program)
   set_tests_properties(my_test PROPERTIES RESOURCE_GROUPS "2,gpus:2;gpus:4,crypto_chips:1")

This asks for three groups: two that each need 2 slots of a GPU, and one that needs 4
slots of a GPU and 1 slot of a crypto chip.  See the `CTest documentation
<https://cmake.org/cmake/help/latest/prop_test/RESOURCE_GROUPS.html>`_ for the
property itself.  The job starts when the pool can supply every group,
each entry from a single resource.  A test the pool could never supply is left out of the
run, with a message.

Variables set for the test
--------------------------

For each job with resource groups, Canary sets:

``CTEST_RESOURCE_GROUP_COUNT``
   The number of groups.

``CTEST_RESOURCE_GROUP_<N>``
   The comma-separated resource types in group ``N``, counting from 0.

``CTEST_RESOURCE_GROUP_<N>_<TYPE>``
   The resources of that type in group ``N``, upper-cased in the name, as
   ``id:<id>,slots:<slots>`` entries separated by ``;``.

For ``RESOURCE_GROUPS "2,gpus:1"`` the test sees:

.. code-block:: text

   CTEST_RESOURCE_GROUP_COUNT=2
   CTEST_RESOURCE_GROUP_0=gpus
   CTEST_RESOURCE_GROUP_1=gpus
   CTEST_RESOURCE_GROUP_0_GPUS=id:0,slots:1
   CTEST_RESOURCE_GROUP_1_GPUS=id:1,slots:1

GPU ids that Canary discovered with a vendor prefix (``NVIDIA:0``, ``AMD:0``) are given
without the prefix.

Filling the pool from a resource specification file
---------------------------------------------------

``--ctest-resource-spec-file FILE`` fills Canary's resource pool from a `CTest resource
specification file
<https://cmake.org/cmake/help/latest/manual/ctest.1.html#resource-specification-file>`_
instead of discovering the machine's resources:

.. code-block:: json

   {
     "version": {"major": 1, "minor": 0},
     "local": [
       {"gpus": [{"id": "0", "slots": 4}, {"id": "1", "slots": 4}]}
     ]
   }

.. code-block:: console

   canary run --ctest-resource-spec-file gpus.json CMAKE_BINARY_DIR

A test that asks for a type the file does not have is not run and is ``broken``.  Without a
file, such a type is ignored.

``slots`` defaults to 1.  If the file lists no ``cpus``, Canary adds the machine's CPUs.
Files written for earlier versions of Canary, in which ``local`` is a single
``{"<type>": [...]}`` object and there is no ``version``, are still read.

Example
-------

The CTest file below, from the examples that ship with Canary (``examples/ctest``), defines four tests.  ``ctest_test`` and ``after_ctest_test``, which runs after
it, need no resources.  The other two ask for resource groups and check the variables Canary sets.

.. literalinclude:: /examples/ctest/CTestTestfile.cmake
   :language: cmake

``resource_group_test_1`` asks for two groups of one GPU slot each, and checks both:

.. literalinclude:: /examples/ctest/resource_group_test_1.py
   :language: python
   :start-after: SPDX-License-Identifier: MIT

``resource_group_test_2`` asks for one group holding two GPU slots:

.. literalinclude:: /examples/ctest/resource_group_test_2.py
   :language: python
   :start-after: SPDX-License-Identifier: MIT

Run the example with a resource specification file that provides GPUs:

.. code-block:: console

   canary run --ctest-resource-spec-file gpus.json ./examples/ctest
