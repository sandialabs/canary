.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _running-timeouts:

Timeouts
========

A job that runs past its timeout is killed and given the status ``timeout``.  The timeout
comes from the test file, from the job's keywords, or from the configuration.  A run can also
have a limit of its own, for the whole session.

:Commands: :ref:`canary run <canary-run>`
:Directives: :func:`~canary.directives.timeout`, :func:`~canary.directives.keywords`
:Configuration: :ref:`timeout <config-timeout>`
:See also: :doc:`/running/hpc/timeouts`, :doc:`/running/flux/timeouts`

A job's timeout
---------------

Set it in the test file, in seconds or as a string such as ``"20m"``:

.. code-block:: python

   import canary
   canary.directives.timeout("20m")

Without the directive, a job gets the timeout of its keywords: 2 minutes with ``fast``, 15
minutes with ``long``, and 5 minutes with neither.  Change these for a project in a
configuration file:

.. code-block:: yaml

   timeout:
     fast: 60s
     long: 1h
     default: 10m

or for one run with ``--timeout``:

.. code-block:: console

   canary run --timeout fast=60s --timeout default=10m .

``inf`` is for a job with no limit.  Canary gives it a week, since a batch must ask the scheduler
for a finite time.

``--timeout all=T`` gives every job the same timeout.  Any keyword can have one of its own; see
:ref:`config-timeout`.

The clock starts when the job's script starts.  Copying and linking its files does not count.

Give every job more time
------------------------

On a slow machine, or under a debugger or a sanitizer, multiply every timeout:

.. code-block:: console

   canary run --timeout multiplier=4 .

Limit the whole session
-----------------------

``--timeout session=T`` stops the session after ``T``, a duration such as ``40s``, ``1h20m``
or ``4h30m30s``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run --timeout session=10m ./basic", "cwd": "examples"}]

When the time is up, the jobs still running end ``timeout`` and those that have not started
end ``cancelled``.

A job whose own timeout, with the multiplier, is not shorter than the session's is left out,
with the reason ``runtime of job exceeds session timeout``.  That includes a job whose timeout
is ``inf``, unless the session's is longer than a week.  The default job timeout is 5 minutes,
so with ``--timeout session=1m`` no job runs unless its timeout is shorter.
