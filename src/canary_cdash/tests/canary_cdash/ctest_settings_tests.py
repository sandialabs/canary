# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import calendar
import os
import shutil
import subprocess
import sys
import xml.dom.minidom as xdom
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from canary_cdash import CDash
from canary_cdash import ctest_settings
from canary_cdash.xmlreporter import CDashXMLReporter

# As CMake 3.28 writes it, cut down
CONFIG = """\
# This file is configured by CMake automatically as DartConfiguration.tcl
SourceDirectory: /src
Site: vm
BuildName: Linux-c++
LabelsForSubprojects: alpha;beta
# Submission information
SubmitURL: https://cdash.example.org/cdash/submit.php?project=My+Proj
SubmitInactivityTimeout:
"""

TAGGED = calendar.timegm((2026, 12, 22, 18, 30, 0))


@pytest.fixture(autouse=True)
def no_cdash_environment(monkeypatch):
    monkeypatch.delenv("CDASH_URL", raising=False)
    monkeypatch.delenv("CDASH_PROJECT", raising=False)


def make_build(path: Path, config: str = CONFIG, tag: str | None = None) -> Path:
    (path / "sub").mkdir(parents=True)
    (path / "CMakeCache.txt").touch()
    (path / "DartConfiguration.tcl").write_text(config)
    if tag is not None:
        (path / "Testing").mkdir()
        (path / "Testing/TAG").write_text(tag)
    return path


def job(directory: Path) -> SimpleNamespace:
    return SimpleNamespace(file=directory / "CTestTestfile.cmake")


def reporter(*jobs: SimpleNamespace, start: float = TAGGED + 60) -> Any:
    return SimpleNamespace(data=SimpleNamespace(jobs=list(jobs), start=start))


def create_args(**kwds) -> argparse.Namespace:
    defaults = dict.fromkeys(("site", "buildname", "track", "buildstamp", "subproject_labels"))
    return argparse.Namespace(**{**defaults, **kwds})


def test_read_settings(tmp_path):
    build = make_build(tmp_path / "build")
    (settings,) = ctest_settings.find_settings([job(build), job(build / "sub")], started=TAGGED)
    assert settings.file == build / "DartConfiguration.tcl"
    assert (settings.site, settings.buildname) == ("vm", "Linux-c++")
    assert (settings.url, settings.project) == ("https://cdash.example.org/cdash", "My Proj")
    assert settings.subproject_labels == ("alpha", "beta")
    assert settings.buildstamp is None


def test_only_ctest_jobs_are_looked_up(tmp_path):
    build = make_build(tmp_path / "build")
    jobs = [SimpleNamespace(file=build / "a.pyt")]
    assert ctest_settings.find_settings(jobs, started=TAGGED) == []


def test_search_stops_at_the_top_of_the_build_tree(tmp_path):
    outer = make_build(tmp_path / "outer")
    inner = outer / "inner"
    inner.mkdir()
    (inner / "CMakeCache.txt").touch()
    assert ctest_settings.find_config(inner) is None
    assert ctest_settings.find_config(outer / "sub") == outer / "DartConfiguration.tcl"


@pytest.mark.parametrize(
    "submit_url,expected",
    [
        ("http://h/submit.php?project=P", ("http://h", "P")),
        ("https://h:8080/a/b/submit.php?project=P%20Q", ("https://h:8080/a/b", "P Q")),
        ("https://user:secret@h/submit.php?project=P", (None, "P")),
        ("https://h/upload?project=P", (None, "P")),
        ("", (None, None)),
    ],
)
def test_split_submit_url(submit_url, expected):
    assert ctest_settings.split_submit_url(submit_url) == expected


@pytest.mark.parametrize(
    "tag,after,expected",
    [
        ("20261222-1830\nExperimental\nExperimental\n", 60, "20261222-1830-Experimental"),
        ("20261222-1830\nMy-Group\nNightly\n", 60, "20261222-1830-My-Group"),
        ("20261222-1830\nNightly\nNightly\n", 23 * 3600, "20261222-1830-Nightly"),
        ("20261222-1830\nExperimental\nExperimental\n", 25 * 3600, None),  # an earlier day's
        ("20261222-1830\nExperimental\nExperimental\n", -60, None),  # began after the tests
        ("20261222-1830\n", 60, None),
        ("garbage\nExperimental\n", 60, None),
        ("", 60, None),
    ],
)
def test_buildstamp(tmp_path, tag, after, expected):
    build = make_build(tmp_path / "build", tag=tag)
    assert ctest_settings.read_buildstamp(build, started=TAGGED + after) == expected


def test_site_and_build_come_from_the_dashboard_run(tmp_path):
    """ctest_start scripts set CTEST_SITE and CTEST_BUILD_NAME, which only reach the XML."""
    build = make_build(tmp_path / "build", tag="20261222-1830\nNightly\nNightly\n")
    results = build / "Testing/20261222-1830"
    results.mkdir()
    (results / "Configure.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Site BuildName="script-build" BuildStamp="20261222-1830-Nightly" Name="script-site">'
        "<Configure/></Site>\n"
    )
    settings = ctest_settings.read_settings(build / "DartConfiguration.tcl", started=TAGGED)
    assert (settings.site, settings.buildname) == ("script-site", "script-build")
    old = ctest_settings.read_settings(build / "DartConfiguration.tcl", started=TAGGED + 10**6)
    assert (old.site, old.buildname, old.buildstamp) == ("vm", "Linux-c++", None)


def test_create_takes_the_ctest_identity(tmp_path):
    build = make_build(tmp_path / "build", tag="20261222-1830\nNightly\nNightly\n")
    args = create_args(subproject_labels=["mine"])
    CDash.use_ctest_identity(args, reporter(job(build)))
    assert (args.site, args.buildname) == ("vm", "Linux-c++")
    assert args.buildstamp == "20261222-1830-Nightly"
    assert args.subproject_labels == ["alpha", "beta", "mine"]


def test_create_options_win(tmp_path):
    build = make_build(tmp_path / "build", tag="20261222-1830\nNightly\nNightly\n")
    args = create_args(site="s", buildname="b", track="Mine")
    CDash.use_ctest_identity(args, reporter(job(build)))
    assert (args.site, args.buildname, args.track) == ("s", "b", "Mine")
    assert args.buildstamp is None  # exclusive with track


def test_create_does_not_choose_between_builds(tmp_path):
    a = make_build(tmp_path / "a")
    b = make_build(tmp_path / "b", config=CONFIG.replace("Linux-c++", "Linux-clang"))
    args = create_args()
    CDash.use_ctest_identity(args, reporter(job(a), job(b)))
    assert (args.site, args.buildname, args.buildstamp) == (None, None, None)


def test_post_server_precedence(tmp_path, monkeypatch):
    found = reporter(job(make_build(tmp_path / "build")))
    args = argparse.Namespace(cdash_url=None, cdash_project=None)
    assert CDash.find_server(args, found) == ("https://cdash.example.org/cdash", "My Proj")
    monkeypatch.setenv("CDASH_URL", "https://env")
    assert CDash.find_server(args, found) == ("https://env", "My Proj")
    args.cdash_url = "https://option"
    assert CDash.find_server(args, found) == ("https://option", "My Proj")


def test_post_without_a_server_names_what_is_missing(tmp_path):
    build = make_build(tmp_path / "build", config="Site: vm\nSubmitURL: http://\n")
    args = argparse.Namespace(cdash_url="https://option", cdash_project=None)
    with pytest.raises(ValueError, match=r"give --project \(looked in .*DartConfiguration.tcl"):
        CDash.find_server(args, reporter(job(build)))


@pytest.mark.parametrize("stamp", ["20261222-1830-Nightly", "20261222-1830-My-Group"])
def test_valid_buildstamp(stamp):
    assert CDashXMLReporter.validate_buildstamp(None, stamp) == stamp  # type: ignore


@pytest.mark.parametrize("stamp", ["20261222-1830", "20261222-Nightly", "x-y-z"])
def test_invalid_buildstamp(stamp):
    with pytest.raises(ValueError, match="expected build stamp"):
        CDashXMLReporter.validate_buildstamp(None, stamp)  # type: ignore


@pytest.mark.skipif(
    shutil.which("cmake") is None or shutil.which("ctest") is None or shutil.which("make") is None,
    reason="needs cmake, ctest, and make",
)
def test_report_joins_the_ctest_dashboard_run(tmp_path):
    source, build, work = tmp_path / "src", tmp_path / "build", tmp_path / "work"
    source.mkdir()
    work.mkdir()
    (source / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(Demo NONE)\n"
        "include(CTest)\n"
        "add_test(NAME hello COMMAND ${CMAKE_COMMAND} -E echo hello)\n"
    )
    (source / "CTestConfig.cmake").write_text(
        'set(CTEST_SUBMIT_URL "https://cdash.example.org/submit.php?project=Demo")\n'
    )
    script = tmp_path / "dashboard.cmake"
    script.write_text(
        "set(CTEST_SITE script-site)\n"
        "set(CTEST_BUILD_NAME script-build)\n"
        f'set(CTEST_SOURCE_DIRECTORY "{source.as_posix()}")\n'
        f'set(CTEST_BINARY_DIRECTORY "{build.as_posix()}")\n'
        'set(CTEST_CMAKE_GENERATOR "Unix Makefiles")\n'
        "ctest_start(Experimental)\n"
        "ctest_configure()\n"
    )
    build.mkdir()
    subprocess.run(["ctest", "-S", str(script)], check=True, cwd=tmp_path)
    for args in (["run", str(build)], ["cdash", "create", "-d", str(work / "xml")]):
        subprocess.run([sys.executable, "-m", "canary", *args], check=True, cwd=work)
    site = xdom.parse(str(work / "xml/Test-0.xml")).documentElement
    assert site is not None
    tag, group = (build / "Testing/TAG").read_text().split()[:2]
    assert site.getAttribute("Name") == "script-site"
    assert site.getAttribute("BuildName") == "script-build"
    assert site.getAttribute("BuildStamp") == f"{tag}-{group}"
    assert os.path.exists(build / "DartConfiguration.tcl")
