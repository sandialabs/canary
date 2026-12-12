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

To look at results rather than run jobs, ``canary query`` answers most questions about a workspace.  These are the ones to try first when something fails:

.. code-block:: console

   canary query failures                    # failures grouped by signature
   canary query compare                     # compare sessions to find regressions
   canary query job JOBID --blockers        # why a job was blocked
   canary query job JOBID --missing-inputs  # which staged inputs are missing

``canary learn`` prints the capability and skill documentation that agents read.

See also: :doc:`/results/query`, :doc:`/automation/learn`, :doc:`/automation/agents`.
