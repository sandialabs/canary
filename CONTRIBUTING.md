# Contributing to Canary

Report bugs and ask questions in [GitHub issues](https://github.com/sandialabs/canary/issues).

To make a change, work from a clone with the development extras installed:

```console
git clone git@github.com:sandialabs/canary
cd canary
python3 -m pip install --editable .[dev]
```

Run `canary pre-commit` before you open a pull request against `main`. If you changed the
documentation, run `bin/check-docs` too.

[Contributing to Canary](https://canary-wm.readthedocs.io/en/latest/developer/contributing.html)
in the manual says what a bug report needs and what the checks do.

## Cutting a release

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
