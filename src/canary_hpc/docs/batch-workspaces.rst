.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Batch Workspaces
================

Batch workspaces are the core of Canary's HPC execution model, containing all the metadata, configuration, and results needed for nested batch execution. Understanding batch workspace structure is essential for debugging and troubleshooting HPC executions.

Batch Workspace Location
------------------------

Batch workspaces are created under the Canary session directory:

.. code-block:: text

   TestResults/sessions/<session>/batches/<batch-id-prefix>/

**Structure**:

- ``TestResults/sessions/<session>/``: Session directory
- ``batches/``: Batch workspace directory
- ``<batch-id-prefix>/``: Individual batch workspace (7-character prefix)

**Example**:

.. code-block:: text

   TestResults/sessions/<session>/batches/abc1234/

Batch Workspace Files
---------------------

batch.lock
~~~~~~~~~~

**Purpose**: The batch's record: what it holds, and how it is doing.  Written when the
batch is set up and rewritten on every state change, so it can be read on its own
(``canary query batch``) while the batch waits, runs, and after it finishes.

**Format**: JSON

**Example** (``schedule_metadata``, ``status``, ``timekeeper``, ``measurements`` and
``allocation`` abbreviated):

.. code-block:: json

   {
     "id": "16613fa5-cad5-4e09-8f9b-b2b1ed55dff8",
     "session": "2026-12-01T08-03-35.645144",
     "workspace": ".canary/sessions/2026-12-01T08-03-35.645144/hpc.batches/16613fa",
     "jobs": [{"id": "d39455...", "name": "ok"}, {"id": "87d46b...", "name": "bad"}],
     "files": {
       "script": ".../hpc.batches/16613fa/submit.sh",
       "stdout": ".../hpc.batches/16613fa/canary-out.txt"
     },
     "state": "finished",
     "scheduler": {"backend": "slurm", "jobid": "260496", "termination": null},
     "times": {
       "submitted_on": "2026-12-01T08:03:35.991644",
       "started_on": "2026-12-01T08:03:36.001135",
       "finished_on": "2026-12-01T08:03:37.001758",
       "queued": 0.01, "running": 0.12, "total": 1.01
     },
     "summary": {
       "total": 2,
       "outcomes": {"FAILED": 1, "SUCCESS": 1},
       "not_passed": [
         {"id": "87d46b...", "name": "bad", "outcome": "FAILED",
          "reason": "Test exited with exit code = 1", "dir": ".../2026-12-01T08-03-35.645144/bad"}
       ]
     },
     "estimated_runtime": 225.0,
     "schedule_metadata": {"...": "..."},
     "status": {"category": "FAIL", "outcome": "FAILED", "reason": "One or more jobs did not pass"},
     "timekeeper": {"...": "..."},
     "measurements": {"scheduler": {}},
     "allocation": {"...": "..."}
   }

- ``state`` is ``pending`` (not yet submitted), ``queued``, ``running`` or ``finished``.
  ``summary`` is ``null`` until the batch finishes.
- ``scheduler.termination`` explains a scheduler-ended allocation (for example, the
  ``--time`` limit) when the scheduler reports one.
- ``times.queued`` and ``times.running`` are in seconds; ``summary.not_passed`` lists
  every job in the batch that did not pass, with its reason and directory.

resource_pool.json
~~~~~~~~~~~~~~~~~~

**Purpose**: Batch-local topology-aware resource pool

**Content**:

- Node definitions and resources
- Resource properties and constraints
- Allocation metadata
- Topology information

**Format**: JSON

**Example**:

.. code-block:: json

   {
     "allow_multinode": false,
     "additional_properties": {
       "source": "batch-local",
       "batch_id": "abc1234"
     },
     "nodes": [
       {
         "id": "batch-node",
         "resources": {
           "cpus": [
             {"id": "0", "slots": 4, "node": "batch-node"},
             {"id": "1", "slots": 4, "node": "batch-node"}
           ],
           "gpus": [
             {"id": "0", "slots": 1, "node": "batch-node", "properties": {"vendor": "UNKNOWN"}}
           ]
         }
       }
     ]
   }

config.json
~~~~~~~~~~~

**Purpose**: The batch's configuration: a layer over the session's ``config.json`` that
sets the batch's resource pool (and ``exec_prefix``).  The batch runs with the
configuration, options, plugins and pool it records, as written.

**Format**: JSON

**Example**:

.. code-block:: json

   {
     "layer_of": "../../config.json",
     "data": {
       "resource_pool": {
         "allow_multinode": false,
         "additional_properties": {"source": "hpc-batch", "backend": "slurm", "node_count": 1},
         "nodes": [{"id": "0", "resources": {"cpus": [{"id": "0", "slots": 1}]}}]
       }
     }
   }

environment.json
~~~~~~~~~~~~~~~~

**Purpose**: The environment variables the batch runs with (``null`` unsets one).

**Format**: JSON

**Example**:

.. code-block:: json

   {
     "CANARY_BATCH_ID": "16613fa2-5d0e-4b8e-9d55-1b0d2a3c4f5e",
     "CANARY_DISABLE_KB": "1",
     "CANARY_HPC_BATCH": "16613fa2-5d0e-4b8e-9d55-1b0d2a3c4f5e",
     "CANARY_HPC_NODE_COUNT": "1",
     "CANARY_LEVEL": "1",
     "CANARY_LIVE": "0"
   }

submit.sh
~~~~~~~~~

**Purpose**: The script submitted to the scheduler.  It holds the scheduler's directives
and one command, which runs the batch from its directory.  Only ``PYTHONPATH`` is
exported, when set, since Python needs it to start; the batch sets the rest from
``environment.json``.

**Format**: Shell script

**Example** (the directives depend on the backend):

.. code-block:: bash

   #!/bin/bash
   #SBATCH --nodes=1
   #SBATCH --time=00:30:00

   /path/to/venv/bin/python3 -m canary_hpc.exec \
     /path/to/workspace/.canary/sessions/2026-12-01T08-03-35.645144/hpc.batches/16613fa

Run ``submit.sh`` again (or the command in it) to debug a batch.

canary-out.txt
~~~~~~~~~~~~~~

**Purpose**: Output from nested Canary execution

**Content**:

- Console output from batch execution
- Job results and status
- Execution logs
- Error messages

**Format**: Text

procinfo.json
~~~~~~~~~~~~~

**Purpose**: Process information from batch execution

**Content**:

- Process IDs and information
- Execution metadata
- Resource usage
- Timing information

**Format**: JSON (if written by source)

logs/
~~~~~

**Purpose**: Execution logs directory

**Content**:

- Job-specific logs
- Execution logs
- Debug logs
- Timestamps

**Format**: Text files

results/
~~~~~~~~

**Purpose**: Job results directory

**Content**:

- Job output files
- Result files
- Artifacts
- Metadata

**Format**: Various

Batch Workspace Creation
------------------------

**Creation Process**:

1. Batch ID generated (7-character prefix)
2. Workspace directory created
3. Metadata files written
4. Resource pool configured
5. Configuration snapshot saved
6. Input script generated
7. Workspace prepared for submission

**Nested Execution**:

1. Scheduler job starts
2. Input script executed
3. Nested Canary invoked
4. Batch-local resource pool loaded
5. Jobs executed with allocated resources
6. Results saved to workspace
7. Output captured
8. Workspace finalized

Batch Workspace Lifecycle
--------------------------

**Creation**:

- ``canary hpc run`` creates batch workspaces
- Workspaces prepared for submission
- Metadata and configuration saved

**Submission**:

- Batch submitted to scheduler
- Workspace path passed to scheduler
- Input script configured for execution

**Execution**:

- Scheduler starts job
- Input script executes
- Nested Canary runs in workspace
- Jobs execute with batch resources

**Completion**:

- Results saved to workspace
- Status updated
- Output files written
- Workspace finalized

**Cleanup**:

- Workspace retained for debugging
- Can be manually removed if needed
- Retention policy configurable

Batch Workspace Examples
------------------------

**Workspace Inspection**:

.. code-block:: console

   # List batch workspaces
   ls TestResults/sessions/<session>/batches/

   # Inspect specific workspace
   ls TestResults/sessions/<session>/batches/abc1234/

   # Read batch metadata
   cat TestResults/sessions/<session>/batches/abc1234/batch.lock

   # Check resource pool
   cat TestResults/sessions/<session>/batches/abc1234/resource_pool.json

**Workspace Debugging**:

.. code-block:: console

   # Check batch status
   canary hpc log abc1234

   # Inspect batch configuration
   cat TestResults/sessions/<session>/batches/abc1234/config.json

   # Review batch output
   cat TestResults/sessions/<session>/batches/abc1234/canary-out.txt

   # Check job results
   ls TestResults/sessions/<session>/batches/abc1234/results/

Batch Workspace Management
---------------------------

**Manual Inspection**:

.. code-block:: console

   # Find batch workspaces
   find TestResults/sessions/<session>/batches/ -type d

   # Check workspace contents
   tree TestResults/sessions/<session>/batches/abc1234/

   # Read specific files
   cat TestResults/sessions/<session>/batches/abc1234/batch.lock | jq .

**Manual Cleanup**:

.. code-block:: console

   # Remove specific workspace
   rm -rf TestResults/sessions/<session>/batches/abc1234/

   # Remove all workspaces
   rm -rf TestResults/sessions/<session>/batches/*

   # Remove HPC cache
   rm -rf TestResults/sessions/<session>/

Batch Workspace Best Practices
------------------------------

1. **Inspection**: Regularly inspect workspaces for debugging
2. **Retention**: Configure appropriate retention policies
3. **Cleanup**: Remove old workspaces to save space
4. **Backup**: Backup important workspace data
5. **Documentation**: Document workspace structure and contents
6. **Monitoring**: Monitor workspace creation and usage
7. **Validation**: Validate workspace contents before submission