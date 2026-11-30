# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The version of an uninstalled source tree comes from its ``pyproject.toml``."""

from _canary import version


def test_version_from_pyproject(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools"]\n\n[project]\nname = "x"\nversion = "26.1.2"\n'
    )
    monkeypatch.setattr(version, "_find_repo_root", lambda _: str(tmp_path))
    assert version._version_from_pyproject() == "26.1.2"


def test_version_from_pyproject_without_one(tmp_path, monkeypatch):
    monkeypatch.setattr(version, "_find_repo_root", lambda _: str(tmp_path))
    assert version._version_from_pyproject() == "0.0.0"
    (tmp_path / "pyproject.toml").write_text("[project\n")
    assert version._version_from_pyproject() == "0.0.0"
    monkeypatch.setattr(version, "_find_repo_root", lambda _: None)
    assert version._version_from_pyproject() == "0.0.0"
