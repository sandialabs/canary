# canary

[![PyPI](https://img.shields.io/pypi/v/canary-wm)](https://pypi.org/project/canary-wm/)
[![Docs](https://readthedocs.org/projects/canary-wm/badge/?version=latest)](https://canary-wm.readthedocs.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/sandialabs/canary/blob/main/LICENSE)

**A workspace for long-running computational studies.** Agents come and go. The questions,
jobs, measurements and conclusions stay.

![A question splits into epics, jobs and measurements, which come back together as an answer](https://raw.githubusercontent.com/sandialabs/canary/main/docs/source/static/workspace-short.gif)

An *epic* is a question and the jobs that bear on it, or smaller epics under it. A person
or an AI agent opens one, runs its jobs on a laptop or a cluster, and writes down what they
showed. The next one to open the workspace starts from there. The study above is invented; the
commands are real. [The whole animation](https://canary-wm.readthedocs.io/en/latest/) is in the
documentation.

```console
python3 -m pip install canary-wm
```

## Three scripts, nine jobs

The bundled `refinement` example makes a mesh, solves on it at four resolutions, and checks the order
of convergence:

```console
$ canary fetch examples && cd examples
$ canary find -g ./refinement
└── convergence
    ├── poisson.n=8
    │   └── mesh.n=8
    ├── poisson.n=16
    │   └── mesh.n=16
    ├── poisson.n=32
    │   └── mesh.n=32
    └── poisson.n=64
        └── mesh.n=64
$ canary run ./refinement
$ canary query convergence measurements.fem1d.order_l2
1.9997754848651372
```

Linear elements should converge at second order, and they do. The number stays in the workspace
with the version of the code that produced it.

## The same files on a cluster

```console
$ canary hpc run --backend slurm --batch-spec atomic ./refinement
```

Thousands of short jobs should not wait in the queue thousands of times. `canary` packs them into
batches, submits the batches to Slurm, Flux or PBS, and runs the jobs of a batch side by side on the
CPUs and GPUs it was given. With `atomic`, jobs that depend on each other share a batch and wait once.

## Ask a question

```console
$ canary epic create 'Does the error fall at second order?'
e-5ec2e08
$ canary epic add e-5ec2e08 convergence poisson.n=32 poisson.n=64
$ canary annotate e-5ec2e08 'Yes: 2.00 in L2 between n=32 and n=64'
$ canary epic show e-5ec2e08
Does the error fall at second order? (e-5ec2e08)
3/3  3 success

KIND  MEMBER                  RUN  STATUS
job   convergence (0cb8c08)   yes  success
job   poisson.n=32 (ceb43d0)  yes  success
job   poisson.n=64 (0237267)  yes  success

2027-01-02 09:09:33  ann  Yes: 2.00 in L2 between n=32 and n=64
```

These jobs had already run. An epic can also come first, and
`canary epic jobs e-5ec2e08 | canary run --only not_pass -` runs the jobs in it that have not passed.

`canary install-skills` teaches a coding agent to work this way, and every result is available as JSON.
See [Epics](https://canary-wm.readthedocs.io/en/latest/concepts/epics.html) and
[Working with coding agents](https://canary-wm.readthedocs.io/en/latest/automation/agents.html).

## Write a job

A job is an ordinary script that passes if it exits `0`. Save this one as `quadrature.pyt`. It runs three
times, once for each `n`:

```python
import math

import canary

canary.directives.parameterize("n", [10, 20, 40])


def test():
    n = canary.get_instance().parameters.n
    h = math.pi / n
    integral = h * sum(math.sin((i + 0.5) * h) for i in range(n))
    error = abs(integral - 2.0)
    with canary.get_instance().open() as job:
        job.add_measurement("error", error)
    if error > 1e-2:
        raise canary.TestDiffed(f"error {error:.1e} is too large")


if __name__ == "__main__":
    test()
```

Run it, then ask about the results:

```console
$ canary run quadrature.pyt
$ canary status --outcome all
$ canary query quadrature.n=10 measurements.error
0.008248407907974542
```

## Regression testing

`canary` began as a test runner for large simulation codes and still is one. It runs existing CTest and
[vvtest](https://github.com/sandialabs/vvtest) suites as they are, groups failures by cause with
`canary status --group`, and reports to CDash, GitLab, JUnit, HTML and Markdown.

## Requirements

Python 3.11 or newer, on Linux or macOS. To work on `canary` itself, see
[CONTRIBUTING.md](https://github.com/sandialabs/canary/blob/main/CONTRIBUTING.md).

## Citing

If you use `canary` in published work, please cite it: see [CITATION.cff](https://github.com/sandialabs/canary/blob/main/CITATION.cff), or
"Cite this repository" on GitHub.

## License

`canary` is distributed under the terms of the MIT license. See `LICENSE` and
`COPYRIGHT` for details.

SPDX-License-Identifier: MIT

SCR#:3170.0
