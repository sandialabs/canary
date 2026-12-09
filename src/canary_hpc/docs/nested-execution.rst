.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

Nested Execution
================

The ``canary_hpc`` extension uses a nested execution model where Canary runs inside batch workspaces. This enables HPC batch execution while maintaining Canary's test execution framework and resource management.

Nested Execution Model
----------------------

**Outer Execution** (Submission Host):

- ``canary hpc run`` command
- Batch formation and submission
- Resource pool management
- Status monitoring and aggregation

**Inner Execution** (Batch Workspace):

- ``python3 -m canary_hpc.exec BATCH_DIR``
- Batch-local resource pool
- Job execution with allocated resources
- Result generation and collection

**Communication**:

- Batch workspace contains metadata and configuration
- ``config.json`` holds the batch's configuration, options, plugins and resource pool
- ``environment.json`` holds the environment variables the batch runs with
- ``resource_pool.json`` defines batch-local resources
- ``batch.lock`` records batch state
- Results copied back to submission host

Nested Execution Flow
---------------------

1. **Batch Submission**:
   - Outer execution creates batch workspace
   - Batch submitted to HPC scheduler
   - Submit script (``submit.sh``) prepared for nested execution

2. **Scheduler Job Start**:
   - Scheduler allocates resources
   - Scheduler starts job execution
   - Submit script executed

3. **Nested Canary Invocation**:
   - ``python3 -m canary_hpc.exec <batch-workspace>``
   - The batch workspace is the only argument

4. **Batch Execution**:
   - Sets the variables in ``environment.json``
   - Loads the configuration in ``config.json``, and nothing else
   - Batch-local resource pool loaded as written
   - Jobs selected and filtered
   - Jobs executed with batch resources

5. **Result Collection**:
   - Job results saved to workspace
   - Output files generated
   - Status updated
   - Results copied back to submission host

Nested Execution Command
------------------------

**Command Structure**:

.. code-block:: console

   python3 -m canary_hpc.exec <batch-workspace>

The batch workspace is ``.canary/sessions/<session>/hpc.batches/<batch>``.  A relative
path is resolved against the current directory, so a batch can be run again by hand to
debug it, with the Python that its ``submit.sh`` names:

.. code-block:: console

   python3 -m canary_hpc.exec .canary/sessions/2026-12-09T10-00-00.000000/hpc.batches/abc1234

The batch runs with the configuration, options, plugins and resource pool in its
``config.json`` and the variables in its ``environment.json``, as written.  Options of
``canary run`` that plugins add reach the batch's jobs, as they reach the jobs of a local
run.  ``--oversubscribe`` and GPU discovery were applied when the pool was built, and are
not applied again.

Nested Execution Implementation
--------------------------------

``canary_hpc.exec`` handles batch execution:

1. **Set-up**:
   - Sets the variables in ``environment.json``
   - Loads ``config.json`` (``lifecycle.resume``) and runs ``canary_configure``

2. **Job Selection**:
   - Selects the jobs ``batch.lock`` lists
   - Masks jobs not in batch

3. **Resource Management**:
   - Runs on the batch-local resource pool in ``config.json``
   - Provides resources to jobs

4. **Execution**:
   - Calls ``Engine(workspace).run(..., only="all")``
   - Executes only jobs in batch
   - Respects batch constraints

**Implementation**:

.. code-block:: python

   # Simplified from canary_hpc/exec.py
   def run_batch_dir(batch_dir):
       os.environ.update(json.loads((batch_dir / "environment.json").read_text()))
       ctx = lifecycle.resume(batch_dir / "config.json")
       lifecycle.start(ctx)
       try:
           cfg = TestBatch.loadconfig(batch_dir)
           workspace = canary.Workspace.load(start=batch_dir)
           # Jobs outside the batch are masked; run in the parent's session
           return run_batch([job["id"] for job in cfg["jobs"]], cfg["session"], workspace)
       finally:
           lifecycle.shutdown(ctx)

Job Selection in Nested Execution
----------------------------------

**Batch Job Selection**:

- Only jobs in the batch are executed
- Jobs not in batch are masked
- Batch constraints enforced
- Resource requirements validated

**Selection Logic**:

.. code-block:: python

   def select_batch_jobs(batch, workspace):
       # Get all jobs from workspace
       all_jobs = workspace.jobs

       # Filter to jobs in batch
       batch_jobs = [job for job in all_jobs if job.id in batch.jobs]

       # Mask jobs not in batch
       for job in all_jobs:
           if job.id not in batch.jobs:
               job.mask = Mask.masked("Not in batch")

       return batch_jobs

Resource Management in Nested Execution
----------------------------------------

**Batch-Local Resource Pool**:

- Loaded from ``resource_pool.json``
- Provides resources to nested execution
- Validates job requirements
- Enforces batch constraints

**Resource Pool Loading**:

.. code-block:: python

   def load_batch_resource_pool(workspace):
       # Read resource pool file
       with open(workspace / "resource_pool.json") as f:
           data = json.load(f)

       # Create resource pool
       pool = ResourcePool.from_dict(data["resource_pool"])

       # Validate resources
       validate_resources(pool, workspace.jobs)

       return pool

Status Handling in Nested Execution
------------------------------------

**Batch Status**:

- ``TestBatch`` status derived from child jobs
- Base status for batch itself
- Display behavior from child jobs
- Success only when all child jobs pass

**Status Propagation**:

.. code-block:: python

   def compute_batch_status(batch):
       # Check child job status
       child_statuses = [job.status for job in batch.jobs]

       # Compute batch status
       if all(status == "SUCCESS" for status in child_statuses):
           return "SUCCESS"
       elif any(status == "FAILED" for status in child_statuses):
           return "FAILED"
       else:
           return "RUNNING"

Failure Handling in Nested Execution
-------------------------------------

**Preflight Failures**:

- Resource validation before execution
- Jobs marked ``BROKEN`` on failure
- Specific failure reasons provided
- Prevents wasted execution

**Execution Failures**:

- Incomplete jobs marked ``BROKEN``
- Jobs still running marked ``CANCELLED``
- Batch status reflects failures
- Detailed error information captured

**Failure Examples**:

.. code-block:: console

   # Job with insufficient resources
   canary hpc run --backend=slurm -p "cpus=100" ./basic

   # Job with invalid configuration
   canary hpc run --backend=slurm --batch-spec=invalid ./basic

Nested Execution Debugging
--------------------------

**Verbose Logging**:

.. code-block:: console

   # Nested execution with verbose logging
   canary -v hpc run --backend=slurm ./basic

   # Check nested execution logs
   cat TestResults/sessions/<session>/batches/abc1234/canary-out.txt

**Workspace Inspection**:

.. code-block:: console

   # Inspect batch workspace
   ls TestResults/sessions/<session>/batches/abc1234/

   # Check batch configuration
   cat TestResults/sessions/<session>/batches/abc1234/config.json

**Status Monitoring**:

.. code-block:: console

   # Check batch status
   canary hpc log abc1234

   # Monitor nested execution
   canary -v hpc run --backend=slurm ./basic

Nested Execution Examples
-------------------------

**Simple Nested Execution**:

.. code-block:: console

   # Basic nested execution
   canary hpc run --backend=slurm ./basic

**Nested with Batch Specification**:

.. code-block:: console

   # Nested execution with batch spec
   canary hpc run --backend=slurm --batch-spec=count=4 ./basic

**Nested with Resource Requirements**:

.. code-block:: console

   # Nested execution with resources
   canary hpc run --backend=slurm -p "nodes=2,cpus=8" ./basic

**Nested with Timeout Configuration**:

.. code-block:: console

   # Nested execution with timeouts
   canary hpc run --backend=slurm --timeout queue=30m --timeout session=2h ./basic

Nested Execution Limitations
----------------------------

1. **Complexity**: Nested execution adds debugging complexity
2. **Resource Isolation**: Batch resources isolated from parent
3. **Status Propagation**: Status must be propagated correctly
4. **Failure Handling**: Complex failure scenarios possible
5. **Workspace Management**: Workspace cleanup and retention
6. **Configuration**: Nested configuration must match batch requirements

Nested Execution Best Practices
--------------------------------

1. **Workspace Inspection**: Regularly inspect batch workspaces
2. **Logging**: Use verbose logging for nested execution
3. **Validation**: Validate batch configuration before submission
4. **Monitoring**: Monitor nested execution status
5. **Debugging**: Use workspace files for troubleshooting
6. **Documentation**: Document nested execution behavior
7. **Testing**: Test nested execution with simple batches first