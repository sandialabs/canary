.. Copyright NTESS. See COPYRIGHT file for details.

   SPDX-License-Identifier: MIT

.. _tutorial-results:

5. Working with results
=======================

Once a suite has failures, the work is finding out why, fixing them and
rerunning only what is needed. The examples in ``./status`` produce a pass, a
skip, a diff, a failure and a timeout.

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}]
   :script: [{"args": "canary run ./status", "returns": 14, "cwd": "examples"}]

The exit code adds one bit per kind of job that did not pass: ``2`` for
diffed, ``4`` for timed out, ``8`` for failed. ``14`` means all three occurred.

Look at what failed
-------------------

``canary status`` lists the latest result of each job: the first 10 that passed, then
every one that did not, failures last:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary status", "cwd": "examples"}]

``canary log -j NAME`` prints a job's output, including the traceback of a
failing test:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary log -j fail", "cwd": "examples"}]

``canary query`` returns the same data as JSON for scripts and agents. For
example, ``canary query -j NAME status`` returns a job's status:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary query -j fail status", "cwd": "examples"}]

To group the failures by their error, use ``canary status --group``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary status --group", "cwd": "examples"}]

Rerun what did not pass
-----------------------

``canary run`` without a path reruns jobs in the existing workspace. By
default it reruns the jobs whose latest result did not pass, and ``--only``
chooses a different set: ``all``, ``failed``, ``not_run``, ``changed`` or ``stale``. The
selection options work too:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary run -k diff", "returns": 2, "cwd": "examples"}]

Each run is a new session. ``canary status`` and ``TestResults`` show each
job's latest result, whichever session produced it. A job rerun without its
upstreams finds them in its new session directory all the same: each upstream from
an earlier session is linked in at its usual path, so a test that reads
``../NAME.p=1/out.txt`` works on a rerun as on the first run.

Tag tests
---------

``canary tag TAG`` names the workspace's tests in a path or matching a filter, so you can
run them later with ``canary run TAG``:

.. doc-run::
   :before_script: [{"args": "cp -R $examples ."}, {"args": "canary run ./status || true", "cwd": "examples"}]
   :script: [{"args": "canary tag -k 'not timeout' quick", "cwd": "examples"}, {"args": "canary run quick", "returns": 10, "cwd": "examples"}]

Explore interactively
---------------------

``canary tui`` opens a terminal explorer over the workspace. In it you can
browse sessions and jobs, read logs and start reruns.

See also
--------

* :doc:`/results/status`, :doc:`/results/logs` and :doc:`/results/query`.
* :doc:`/running/rerun` for rerun strategies.
* :doc:`/running/selecting` and :doc:`/results/tui`.
