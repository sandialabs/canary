.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _intro-getting-help:

Getting help
============

``canary -h`` lists the subcommands:

.. doc-run::
   :script: [{"args": "canary -h"}]

``canary SUBCOMMAND -h`` describes one subcommand and its options, for example:

.. doc-run::
   :script: [{"args": "canary run -h"}]

``canary help`` covers topics that are not a single command, such as the format of a pathspec file (``canary help --pathfile``).  ``canary docs open`` opens this manual in a browser.

To look at results rather than run jobs, ``canary status``, ``canary log`` and ``canary query`` answer most questions about a workspace.  These are the ones to try first when something fails:

.. code-block:: console

   canary status --group                    # failures grouped by signature
   canary log -j JOBID                      # a job's output
   canary query -j JOBID --blockers         # why a job was blocked
   canary query -j JOBID --missing-inputs   # which staged inputs are missing

``canary learn capabilities TOPIC`` and ``canary learn skills SKILL`` print the capability and skill documentation that agents read; ``--list`` shows the topics.  ``canary learn capabilities overview`` is a good start.

See also: :doc:`/results/query`, :doc:`/automation/learn`, :doc:`/automation/agents`.
