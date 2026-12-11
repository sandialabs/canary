# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``vvtest_util`` values and ``script_util`` helpers that a VVT test gets as it does
under vvtest: ``DEPDIRMAP``, ``RESOURCE_TOTAL_*``, ``CONFIGDIR``."""

import os

from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

SETUP = """\
#VVT: parameterize : np = 1 2
import vvtest_util as vvt
"""

OTHER = """\
import script_util as su
su.save_test_data(answer=42)
"""

USER = """\
#VVT: depends on : setup.np=1
#VVT: depends on : setup.np=2 other
import os
import vvtest_util as vvt

basenames = lambda dirs: sorted(os.path.basename(d) for d in dirs)
assert sorted(vvt.DEPDIRMAP) == ["other", "setup.np=1", "setup.np=2"], vvt.DEPDIRMAP
assert basenames(vvt.DEPDIRMAP["setup.np=1"]) == ["setup.np=1"], vvt.DEPDIRMAP
assert basenames(vvt.DEPDIRMAP["setup.np=2"]) == ["setup.np=2"], vvt.DEPDIRMAP
assert basenames(vvt.DEPDIRMAP["other"]) == ["other"], vvt.DEPDIRMAP
assert vvt.DEPDIRS == sorted(vvt.DEPDIRS) and len(vvt.DEPDIRS) == 3, vvt.DEPDIRS
assert all(len(dirs) == 1 and dirs[0] in vvt.DEPDIRS for dirs in vvt.DEPDIRMAP.values())

import script_util as su
assert su.read_test_data("other") == {"answer": 42}
"""

GLOB = """\
#VVT: depends on (expect=2) : setup.*
import os
import vvtest_util as vvt

assert list(vvt.DEPDIRMAP) == ["setup.*"], vvt.DEPDIRMAP
dirs = vvt.DEPDIRMAP["setup.*"]
assert dirs == sorted(dirs), dirs
assert [os.path.basename(d) for d in dirs] == ["setup.np=1", "setup.np=2"], dirs
"""

ANALYZE = """\
#VVT: parameterize : np = 1 2
#VVT: analyze : --analyze
import vvtest_util as vvt

if vvt.is_analyze:
    # an analyze test's children are DEPDIRS, but no pattern names them
    assert vvt.DEPDIRMAP == {}, vvt.DEPDIRMAP
    assert len(vvt.DEPDIRS) == 2, vvt.DEPDIRS
"""


def test_depdirmap_maps_each_pattern_to_the_directories_it_matched(tmp_path):
    (tmp_path / "setup.vvt").write_text(SETUP)
    (tmp_path / "other.vvt").write_text(OTHER)
    (tmp_path / "user.vvt").write_text(USER)
    (tmp_path / "glob.vvt").write_text(GLOB)
    (tmp_path / "analyzed.vvt").write_text(ANALYZE)
    with working_dir(str(tmp_path)):
        cp = CanaryCommand("run")("-w", ".", check=False)
    assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"


RESOURCES = """\
#VVT: parameterize : np = 2
import vvtest_util as vvt
assert vvt.RESOURCE_np == 2, vvt.RESOURCE_np
assert len(vvt.RESOURCE_IDS_np) == 2, vvt.RESOURCE_IDS_np
assert vvt.RESOURCE_TOTAL_np == {cpus}, vvt.RESOURCE_TOTAL_np
assert vvt.RESOURCE_ndevice == 0, vvt.RESOURCE_ndevice
assert vvt.RESOURCE_TOTAL_ndevice == {gpus}, vvt.RESOURCE_TOTAL_ndevice
"""


def test_resource_totals_are_the_pool_the_test_runs_on(tmp_path):
    (tmp_path / "a.vvt").write_text(RESOURCES.format(cpus=6, gpus=3))
    with working_dir(str(tmp_path)):
        cp = CanaryCommand("run")("-w", ".", cpus=6, gpus=3, check=False)
    assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"


def test_resource_total_of_a_type_the_pool_lacks_is_zero(tmp_path):
    (tmp_path / "a.vvt").write_text(RESOURCES.format(cpus=4, gpus=0))
    with working_dir(str(tmp_path)):
        cp = CanaryCommand("run")("-w", ".", cpus=4, check=False)
    assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"


SCRIPT_UTIL = """\
#VVT: parameterize : dt = 0.1
#VVT: enable (options="dbg")
import os
import sys
import vvtest_util as vvt
import script_util as su
import canary_vvtest

builtin = os.path.join(os.path.dirname(canary_vvtest.__file__), "third_party")
assert vvt.CONFIGDIR == [{user!r}, builtin] if {user!r} else vvt.CONFIGDIR == [builtin]
for d in vvt.CONFIGDIR:
    assert d in sys.path, (d, sys.path)
    assert d in os.environ["PATH"].split(":"), d
assert os.path.dirname(su.__file__) == os.path.join(builtin, "script_util"), su.__file__

assert su.parameter_expr("dt<0.5")
assert not su.parameter_expr("dt>0.5")
assert su.option_expr("dbg")
assert not su.option_expr("not dbg")
assert su.platform_expr(vvt.PLATFORM)
assert su.analyze_only() is False
"""


def test_script_util_is_importable_and_evaluates_with_canary(tmp_path):
    (tmp_path / "a.vvt").write_text(SCRIPT_UTIL.format(user=""))
    with working_dir(str(tmp_path)):
        cp = CanaryCommand("run")("-o", "dbg", "-w", ".", check=False)
    assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"


def test_user_config_dir_is_searched_first(tmp_path, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    (config / "user_helpers.py").write_text("VALUE = 7\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "a.vvt").write_text(
        SCRIPT_UTIL.format(user=str(config))
        + "import user_helpers\nassert user_helpers.VALUE == 7\n"
    )
    with working_dir(str(tests)):
        cp = CanaryCommand("run")(
            "-o", "dbg", "--vvtest-config", str(config), "-w", ".", check=False
        )
    assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"

    (tests / "a.vvt").write_text(
        SCRIPT_UTIL.format(user=str(config))
        + "import user_helpers\nassert user_helpers.VALUE == 7\n"
    )
    monkeypatch.setenv("VVTEST_CONFIGDIR", str(config))
    with working_dir(str(tests)):
        cp = CanaryCommand("run")("-o", "dbg", "-w", ".", check=False)
    assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"


def test_vvtest_util_is_one_literal_per_line(tmp_path):
    (tmp_path / "a.vvt").write_text("#VVT: parameterize : np = 1\nimport vvtest_util\n")
    with working_dir(str(tmp_path)):
        cp = CanaryCommand("run")("-w", ".", check=False)
        assert cp.returncode == 0, f"{cp.stdout}{cp.stderr}"
        (util,) = [
            os.path.abspath(os.path.join(root, "vvtest_util.py"))
            for root, _, files in os.walk(".")
            if "vvtest_util.py" in files
        ]
        from canary_vvtest.third_party.script_util.deputils import manual_vvtest_util_read

        values = manual_vvtest_util_read(util)
    assert values["DEPDIRMAP"] == {}
    assert values["PARAM_DICT"] == {"np": 1}
    assert values["RESOURCE_TOTAL_np"] >= 1
    assert values["exec_dir"] == os.path.dirname(os.path.abspath(util))
