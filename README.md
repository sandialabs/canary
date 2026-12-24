# canary

[![PyPI](https://img.shields.io/pypi/v/canary-wm)](https://pypi.org/project/canary-wm/)
[![Docs](https://readthedocs.org/projects/canary-wm/badge/?version=latest)](https://canary-wm.readthedocs.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/sandialabs/canary/blob/main/LICENSE)

**Run tests, simulations and analysis on a laptop or a cluster, and keep every
result where you, or an AI agent, can query it.**

Write a job as an ordinary script. `canary` works out what depends on what and which
CPUs, GPUs and nodes each job needs, runs them side by side or through Slurm,
Flux or PBS, and saves their status, output, measurements and provenance.

```console
python3 -m pip install canary-wm
```

Documentation: https://canary-wm.readthedocs.io

## Try it

Save this as `quadrature.pyt`. It is one job file that runs three times, once for each `n`:

```python
import math

import canary
import canary_pyt

canary_pyt.directives.parameterize("n", [10, 20, 40])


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
$ canary query -j quadrature.n=10 measurements.error
0.008248407907974542
```

On a cluster, the same file runs in batches with `canary hpc run --backend slurm quadrature.pyt`.

## What people use it for

- **Regression testing** of large simulation codes: thousands of tests packed onto
  the resources there are, failures grouped by cause, and results sent to CDash or GitLab.
  It runs existing CTest and [vvtest](https://github.com/sandialabs/vvtest) suites as they are.
- **Parameter studies and multistage simulations**: mesh, solve, post-process and
  compare, each a job that waits for the ones it needs.
- **Work driven by AI agents**: the agent writes and runs the jobs, and reads
  results as JSON instead of scraping logs. `canary install-skills` teaches it how.
  See [Working with coding agents](https://canary-wm.readthedocs.io/en/latest/automation/agents.html).

## What it does

Point `canary` at a directory and it will:

1. **Discover** test and job definitions by walking the filesystem.
2. **Generate** concrete jobs from those definitions, expanding parameterized
   tests into the full set of cases.
3. **Resolve** dependencies into an execution graph and match each job against
   the resources it asks for (CPUs, GPUs, nodes).
4. **Schedule and run** the graph with hierarchical parallelism, so independent
   work runs concurrently and dependent work waits only for what it needs.
5. **Record** everything to a queryable results database and render reports.

## Why people use it

**It understands HPC.** `canary` models CPUs, GPUs, and nodes as real resources
and packs work onto them accordingly. It can run directly, or submit and manage
batches through Slurm, Flux, and PBS, or fan work out across a distributed pool
of machines.

**Jobs are just Python.** A `.pyt` file is a Python script with a few directives.
You have the entire Python ecosystem for setup, checking, and analysis, and there is
no bespoke DSL to learn.

**Results stick around and answer questions.** Every run is written to a
persistent workspace and database. You can ask things like "what failed in the
last session," "which jobs ran longer than a minute," or pipe the JSON to your own tools:

```console
canary status --group
canary status --json --outcome all | jq '.[] | select(.timings.running > 60) | .name'
canary query -j JOB status
```

**It fits your toolchain.** Built-in integrations cover CMake/CTest, CDash, and
GitLab CI, so `canary` slots into existing build and continuous-integration
setups instead of replacing them.

**It is extensible.** `canary` is built on [pluggy](https://pluggy.readthedocs.io).
Discovery, generation, scheduling, execution, reporting, and even the
job-definition format are all plugin points. The bundled schedulers and
integrations are themselves plugins and double as worked examples.

## A quick tour

```console
canary run ./tests                 # discover and run everything under ./tests
canary run -k fast ./tests         # only tests tagged "fast"
canary status                      # summarize the most recent run
canary log -j <job-id>             # show a job's output
canary hpc run --backend slurm ./tests   # submit as Slurm batches
canary fetch examples && canary run ./examples   # grab the bundled examples
```

See the [user's guide](https://canary-wm.readthedocs.io/en/latest/) for the
full command reference, the directive catalog, resource configuration, and the
plugin API.

## Heritage

`canary` grows out of [vvtest](https://github.com/sandialabs/vvtest), the test
harness that Sandia teams have relied on for years to test large scientific
codes. vvtest proved out the ideas that matter most: tests are ordinary
scripts, a passing test is one that exits `0`, and a test harness has to
understand real HPC resources instead of pretending every machine is a single
box.

`canary` keeps those ideas and rebuilds around them. It reads vvtest's `.vvt`
files directly, so existing test suites keep working, and it adds a native
Python test format (`.pyt`), a plugin system, a persistent results database,
and first class support for batch schedulers. If you are coming from vvtest, the
mental model is the same and your tests come along with you.

## Requirements

Python 3.11 or newer, on Linux or macOS.

## Install

Latest release from PyPI:

```console
python3 -m pip install canary-wm
```

Latest development version from git:

```console
python3 -m pip install "canary-wm@git+https://github.com/sandialabs/canary"
```

Note that the development branch may depend on unreleased versions of its own
dependencies. For reproducible installs, use a published release.

## Developing

Install in editable mode with the development extras:

```console
git clone git@github.com:sandialabs/canary
cd canary
python3 -m pip install --editable .[dev]
```

Before committing, run the internal checks:

```console
canary pre-commit
```

`canary pre-commit` adds any missing license headers, formats and lints the tree,
type-checks, runs bandit, runs Semgrep, runs Vulture, runs Deptry, runs Codespell, runs the test suite, and, if everything passes,
stamps `src/_canary/version.py` with today's date-based version (`YY.M.D`).

For documentation changes, run the same docs build that CI uses:

```console
bin/check-docs
```

To preview the eventual strict gate, run:

```console
bin/check-docs-strict
```

### Cutting a release

`main` always depends on `hpc-connect` from git, because `canary` and
`hpc-connect` are developed together. A PyPI release instead pins a published
`hpc-connect` version. `bin/release` prepares a release without touching `main`:

```console
bin/release --hpc-connect 26.9.11
```

It creates a throwaway `releases/<date>` branch, stamps the date-based version,
pins `hpc-connect==<version>`, then validates by running the tests, building the
wheel, installing it into a fresh virtual environment, and running the fetched
examples. On success it commits on the branch and tags `release/<date>`, leaving
`main` untouched. Review, then publish:

```console
git push origin releases/<date> release/<date>
```

Pushing the `release/*` tag triggers the GitHub workflow that uploads to PyPI.

## Citing

If you use `canary` in published work, please cite it: see [CITATION.cff](https://github.com/sandialabs/canary/blob/main/CITATION.cff), or
"Cite this repository" on GitHub.

## License

`canary` is distributed under the terms of the MIT license. See `LICENSE` and
`COPYRIGHT` for details.

SPDX-License-Identifier: MIT

SCR#:3170.0
