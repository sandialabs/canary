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
