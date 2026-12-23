.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _usage-rebaseline:

Rebaselining tests
==================

A baseline is a file of accepted output that a test compares its own output against.
When a code change legitimately changes the output, the baseline has to be updated.
:ref:`canary rebaseline <canary-rebaseline>` does that for the jobs you select, using
the baseline instructions each test file declares with the
:func:`~canary_pyt.directives.baseline` directive.

:Directives: :func:`~canary_pyt.directives.baseline`, :func:`~canary_pyt.directives.copy`, :func:`~canary_pyt.directives.xdiff`
:Commands: :ref:`canary rebaseline <canary-rebaseline>`
:See also: :doc:`/writing/expected-status`, :doc:`/running/runhook`

Declaring a baseline
--------------------

``baseline`` says how to update a baseline file in the source tree from the output of
a job.  The comparison itself is up to the test: it typically copies the baseline into
its directory with ``copy``, as the example below does, and raises ``canary.TestDiffed``
when its output differs.  The directive has two forms.

``src`` and ``dst`` name two files.  Rebaselining replaces the source-tree file
``dst``, named relative to the test file's directory, with the file ``src`` that the
job wrote, named relative to the job's directory:

.. literalinclude:: /examples/rebaseline/rebaseline.pyt
    :language: python
    :lines: 5-

``flag`` names an option that starts with a hyphen.  Rebaselining runs the test script
in the job's directory with that option, and the script does its own update.  Use it
when updating takes more than copying a file, such as several outputs or a conversion:

.. code-block:: python

   canary_pyt.directives.baseline(flag="--rebaseline")

   if __name__ == "__main__":
       if "--rebaseline" in sys.argv:
           sys.exit(update_baselines())
       sys.exit(test())

Add ``when`` to declare a baseline only in some runs.

Rebaselining
------------

``canary rebaseline`` takes the results to update as arguments and updates every
selected job that declares a baseline.  Jobs without a ``baseline`` directive are not
changed.  Run it from a results directory, a workspace view, or with ``canary -C PATH``:

.. code-block:: console

   canary -C TestResults rebaseline

Each argument is a job ID, a job name, or a directory: a results directory, a session
directory, or a directory of test files.  Pass IDs to rebaseline specific jobs:

.. code-block:: console

   canary rebaseline ID1 ID2 ID3

Arguments may mix IDs, names, and directories.  Canary resolves them all before it
updates any baseline, so an unknown ID stops the command without changing anything,
and a job selected by more than one argument is rebaselined once.

Canary also refuses, and changes nothing, if the job file of any selected job differs from
its source, because you edited the copy in the job's directory or changed the source since
the run.  The new baseline would hold results that the source does not give.  Make the source
what you want to keep, run the job in a new session, and rebaseline that.

To rebaseline one job, change to its directory and run ``canary rebaseline .``:

.. code-block:: console

   cd $(canary location -j ID)
   canary rebaseline .

``-k EXPRESSION`` restricts the selection to jobs whose keywords, the ones the test
files declare, match the expression, and applies to every argument.  It does not
select by result.  To rebaseline only the jobs that diffed, pass their IDs, which
``canary status`` lists.

A baseline script that fails does not stop the other jobs from being rebaselined.
``canary rebaseline`` then names the jobs it did not rebaseline and exits 1.

Review the changes in your source tree afterward, as you would any other edit, and
run the jobs again to see them pass.

To derive measurements or artifacts from existing results rather than update a
baseline, see :doc:`/running/runhook`.
