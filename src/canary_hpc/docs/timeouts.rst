.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Timeouts
========

``canary hpc run`` takes the same ``--timeout KEY=T`` settings as ``canary run`` (see
:ref:`configuration-sections`), one ``KEY=T`` per ``--timeout``.  ``queue``, ``session``
and ``multiplier`` are the settings below; any other key names a test keyword, so
``--timeout long=1h`` gives tests with the ``long`` keyword a 1-hour timeout.

Timeout Types
-------------

Queue Timeout
~~~~~~~~~~~~~

**Description**: Maximum time a batch may wait in the scheduler queue.

**Option**: ``--timeout queue=T`` (``-b queue_timeout=T`` with ``canary run
--hpc-backend`` is a deprecated spelling)

**Behavior**:

- Starts when the batch is submitted to the scheduler
- Ends when the batch starts running
- A batch that has not started by then is cancelled; schedulers keep a pending job
  indefinitely, so canary enforces this limit itself
- Defaults to 4 hours

**Examples**:

.. code-block:: console

   # 30 minute queue timeout
   canary hpc run --backend=slurm --timeout queue=30m ./basic

   # 2 hour queue timeout
   canary hpc run --backend=slurm --timeout queue=2h ./basic

Batch Wall Limit
~~~~~~~~~~~~~~~~

**Description**: The time limit canary asks the scheduler for when it submits a batch.
The scheduler ends the batch when it runs out.

**Option**: none; canary computes it unless it is pinned with ``--time`` (see
`Scheduler Time Limits`_)

**Behavior**:

- A batch of one job gets ``M`` times the job's timeout, where ``M`` is the timeout
  multiplier
- A batch of several jobs gets 1.25 times the packer's bound on the batch's run time,
  computed from the jobs' runtime estimates, capped at ``M`` times the sum of the jobs'
  timeouts
- Never less than 5 minutes
- If canary loses contact with the scheduler, it cancels a batch that has run for twice
  its wall limit

Session Timeout
~~~~~~~~~~~~~~~

**Description**: Maximum time for the whole run.

**Option**: ``--timeout session=T``

**Behavior**:

- Starts when canary starts running batches
- At ``T``, the jobs of batches still running end ``INTERRUPTED`` and the jobs of batches
  not yet started end ``CANCELLED``
- A job whose timeout is not less than ``T`` is excluded before the run starts
- No limit by default

**Examples**:

.. code-block:: console

   # Stop the whole run after 2h30m
   canary hpc run --backend=slurm --timeout session=2h30m ./basic

Timeout Multiplier
~~~~~~~~~~~~~~~~~~

**Description**: Scales every test's timeout, and the scheduler wall limit with it.

**Option**: ``--timeout multiplier=M``

**Behavior**:

- The batch (``python3 -m canary_hpc.exec``) kills a job at ``M`` times its timeout
- A single-job batch requests ``M`` times the job's timeout as its wall limit
- A multi-job batch's wall limit, sized from runtime estimates, is capped at ``M`` times
  the sum of its jobs' timeouts; the estimates themselves are not multiplied

**Examples**:

.. code-block:: console

   # Slow filesystem: give every test, and every batch, three times as long
   canary hpc run --backend=slurm --timeout multiplier=3 ./basic

Scheduler Time Limits
---------------------

**Description**: A wall limit given in the scheduler arguments, used in place of the
computed one.

**Behavior**:

- ``--time``, ``-t`` or ``--time-limit`` in the scheduler arguments (``--submit-arg``)
- The last one given wins
- ``HH:MM:SS``, ``MM:SS`` or a duration such as ``2h``; a bare number is minutes for
  ``--time`` and ``-t``, and seconds for ``--time-limit``
- canary reads only these flags; another backend's own spelling (PBS's
  ``-l walltime=``) is passed to the scheduler but does not replace the computed wall
  limit

**Examples**:

.. code-block:: console

   # Slurm time limit
   canary hpc run --backend=slurm --submit-arg="-t 2:00:00" ./basic

   # PBS walltime
   canary hpc run --backend=pbs --submit-arg="-l walltime=2:00:00" ./basic

   # Flux time limit
   canary hpc run --backend=flux --submit-arg="--time=2h" ./basic

Timeout Configuration
---------------------

**Combined Timeout Configuration**:

.. code-block:: console

   # Queue, session, and keyword timeouts
   canary hpc run --backend=slurm \
     --timeout queue=30m --timeout session=3h --timeout long=1h \
     --submit-arg="-t 2:30:00" \
     ./tests

**Default Timeout Behavior**:

- Queue timeout: 4 hours
- Session timeout: none
- Timeout multiplier: 1
- Batch wall limit: computed from the batch's jobs

Timeout Behavior
----------------

**Queue Timeout Behavior**:

- Batch submitted to the scheduler queue
- Queue timeout starts
- If the timeout is exceeded before the batch starts: the batch is cancelled
- If the batch starts before the timeout: the scheduler's wall limit applies from then on

**Wall Limit Behavior**:

- Batch starts running
- If the wall limit is exceeded: the scheduler ends the batch
- Inside the batch, each job is killed at ``M`` times its timeout

**Session Timeout Behavior**:

- canary starts running batches
- Session timeout starts
- If the session timeout is exceeded: running batches are stopped and batches not yet
  started are cancelled, whatever their phase

Timeout Examples
----------------

Basic Timeout Examples
~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: console

   # 30 minute queue timeout
   canary hpc run --backend=slurm --timeout queue=30m ./basic

   # 1 hour scheduler wall limit
   canary hpc run --backend=slurm --submit-arg="--time=1:00:00" ./basic

   # Queue and session timeouts
   canary hpc run --backend=slurm --timeout queue=30m --timeout session=2h ./basic

Advanced Timeout Examples
~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: console

   # Queue, session, and keyword timeouts
   canary hpc run --backend=slurm \
     --timeout queue=30m --timeout session=2h --timeout fast=2m --timeout long=1h \
     ./tests

   # With scheduler time limit
   canary hpc run --backend=slurm \
     --timeout queue=30m \
     --submit-arg="-t 2:30:00" \
     ./tests

Backend-Specific Timeout Examples
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

**Slurm**:

.. code-block:: console

   # Slurm with time limits
   canary hpc run --backend=slurm \
     --timeout queue=30m \
     --submit-arg="-t 2:30:00" \
     ./tests

**PBS**:

.. code-block:: console

   # PBS with walltime
   canary hpc run --backend=pbs \
     --timeout queue=30m \
     --submit-arg="-l walltime=2:30:00" \
     ./tests

**Flux**:

.. code-block:: console

   # Flux with time limit
   canary hpc run --backend=flux \
     --timeout queue=30m \
     --submit-arg="--time=2h30m" \
     ./tests

Timeout Debugging
-----------------

**Timeout Inspection**:

.. code-block:: console

   # Check timeout configuration
   canary -v hpc run --backend=slurm --timeout queue=30m --timeout session=2h ./basic

   # Monitor timeout behavior
   canary -v hpc run --backend=slurm --timeout queue=5m --timeout session=10m ./basic

**Timeout Validation**:

.. code-block:: console

   # Test short timeouts
   canary -v hpc run --backend=slurm --timeout queue=1m --timeout session=5m ./basic

   # Check scheduler time limits
   canary -v hpc run --backend=slurm --submit-arg="-t 5m" ./basic
