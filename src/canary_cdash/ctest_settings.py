# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The CDash settings a CTest build directory already holds.

``include(CTest)`` writes ``DartConfiguration.tcl`` to the build directory when CMake
configures the project: the site, the build name, and the URL to submit to, which carries the
project.  A dashboard run (``ctest -D``, ``ctest_start``) writes its time and group to
``Testing/TAG`` and its results to ``Testing/<time>/*.xml``.
"""

import calendar
import dataclasses
import os
import time
import xml.dom.minidom as xdom
from pathlib import Path
from typing import Any
from typing import Iterable
from urllib.parse import parse_qs
from urllib.parse import urlsplit
from urllib.parse import urlunsplit
from xml.parsers.expat import ExpatError

CONFIG_FILE = "DartConfiguration.tcl"
TEST_FILE = "CTestTestfile.cmake"

#: A dashboard run is joined only by tests that started within this many seconds of it, so
#: that a TAG left by an earlier day's run does not claim them.  A Nightly run is stamped
#: with the nightly start time, up to a day before it began.
MAX_TAG_AGE = 24 * 60 * 60


@dataclasses.dataclass(frozen=True)
class CTestSettings:
    """What one build directory says about where, and as what, to submit."""

    file: Path
    site: str | None = None
    buildname: str | None = None
    #: ``<time>-<group>`` of the dashboard run the tests belong to, if there is one
    buildstamp: str | None = None
    #: The server's base URL, without ``/submit.php``
    url: str | None = None
    project: str | None = None
    subproject_labels: tuple[str, ...] = ()


def find_settings(jobs: Iterable[Any], *, started: float) -> list[CTestSettings]:
    """The settings of each build directory the CTest tests among *jobs* came from.

    *started* is when the first of the tests started, in seconds since the epoch.
    """
    directories = {Path(job.file).parent for job in jobs if Path(job.file).name == TEST_FILE}
    files = {file for d in directories if (file := find_config(d)) is not None}
    return [read_settings(file, started=started) for file in sorted(files)]


def find_config(directory: Path) -> Path | None:
    """The ``DartConfiguration.tcl`` that applies to *directory*: the nearest one at or above
    it, looking no higher than the top of the build tree (where ``CMakeCache.txt`` is)."""
    for d in (directory, *directory.parents):
        if (file := d / CONFIG_FILE).is_file():
            return file
        if (d / "CMakeCache.txt").exists():
            break
    return None


def read_settings(file: Path, *, started: float) -> CTestSettings:
    config = parse_config(file.read_text(encoding="utf-8", errors="replace"))
    url, project = split_submit_url(config.get("SubmitURL", ""))
    site, buildname = config.get("Site"), config.get("BuildName")
    buildstamp = read_buildstamp(file.parent, started=started)
    if buildstamp is not None:
        # A dashboard script sets the site and build name for its own run only: they are in
        # the files it wrote, and DartConfiguration.tcl keeps the ones CMake configured.
        site, buildname = submitted_as(file.parent, buildstamp) or (site, buildname)
    return CTestSettings(
        file=file,
        site=site or None,
        buildname=buildname or None,
        buildstamp=buildstamp,
        url=url,
        project=project,
        subproject_labels=tuple(
            label for label in config.get("LabelsForSubprojects", "").split(";") if label
        ),
    )


def parse_config(text: str) -> dict[str, str]:
    """The ``Name: value`` lines of a ``DartConfiguration.tcl``."""
    config: dict[str, str] = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        name, sep, value = line.partition(":")
        if sep:
            config[name.strip()] = value.strip()
    return config


def split_submit_url(submit_url: str) -> tuple[str | None, str | None]:
    """Split ``https://HOST/submit.php?project=NAME`` into the server's base URL and project.

    A URL that is not a CDash ``submit.php`` gives no base URL, and neither does one with a
    user or password in it: Canary logs and prints the base URL.
    """
    parts = urlsplit(submit_url)
    project = parse_qs(parts.query).get("project", [None])[0]
    path, sep, _ = parts.path.rpartition("/submit.php")
    if not sep or not parts.scheme or not parts.netloc or "@" in parts.netloc:
        return None, project
    return urlunsplit((parts.scheme, parts.netloc, path, "", "")), project


def read_buildstamp(build_dir: Path, *, started: float) -> str | None:
    """The build stamp of the dashboard run in *build_dir* that tests started at *started*
    belong to, or None if there is none."""
    try:
        lines = (build_dir / "Testing" / "TAG").read_text(encoding="utf-8").splitlines()
        tag, group = lines[0].strip(), lines[1].strip()
        tagged = calendar.timegm(time.strptime(tag, "%Y%m%d-%H%M"))  # CTest writes UTC
    except (OSError, IndexError, ValueError):
        return None
    if not group or not 0 <= started - tagged <= MAX_TAG_AGE:
        return None
    return f"{tag}-{group}"


def submitted_as(build_dir: Path, buildstamp: str) -> tuple[str, str] | None:
    """The site and build name in the files CTest wrote for the run *buildstamp*."""
    tag = "-".join(buildstamp.split("-", 2)[:2])
    for name in ("Configure.xml", "Build.xml", "Test.xml"):
        file = build_dir / "Testing" / tag / name
        try:
            with open(file, "rb") as fh:
                root = xdom.parse(fh).documentElement
        except (OSError, ExpatError):
            continue
        if root is None or root.tagName != "Site":
            continue
        if root.getAttribute("BuildStamp") == buildstamp:
            site, buildname = root.getAttribute("Name"), root.getAttribute("BuildName")
            if site and buildname:
                return site, buildname
    return None


def agreed(settings: list[CTestSettings], *fields: str) -> dict[str, Any] | None:
    """The values of *fields* if every one of *settings* has the same, otherwise None."""
    values = {tuple(getattr(s, field) for field in fields) for s in settings}
    if len(values) != 1:
        return None
    return dict(zip(fields, values.pop()))


def describe(settings: list[CTestSettings]) -> str:
    """The files *settings* were read from, for a message."""
    return ", ".join(os.fspath(s.file) for s in settings)
