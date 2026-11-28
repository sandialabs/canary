# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tests for canary_dist.conductor — pure functions only."""

import pytest

from canary_dist.app import DistOptions
from canary_dist.app import DistRunOptions
from canary_dist.conductor import export_splitter

# ---------------------------------------------------------------------------
# export_splitter
# ---------------------------------------------------------------------------


def test_export_splitter_single_var():
    result = export_splitter("MY_VAR")
    assert result == {"MY_VAR": "==YES=="}


def test_export_splitter_var_equals_value():
    result = export_splitter("MY_VAR=hello")
    assert result == {"MY_VAR": "hello"}


def test_export_splitter_all():
    result = export_splitter("ALL")
    assert result == {"ALL": "==YES=="}


def test_export_splitter_all_clears_previous():
    # Once ALL is seen, earlier entries are cleared
    result = export_splitter("FOO,ALL")
    assert result == {"ALL": "==YES=="}
    assert "FOO" not in result


def test_export_splitter_all_stops_after():
    # ALL breaks immediately; later tokens are ignored
    result = export_splitter("ALL,BAR")
    assert result == {"ALL": "==YES=="}


def test_export_splitter_multiple_vars():
    result = export_splitter("A,B=1,C")
    assert result == {"A": "==YES==", "B": "1", "C": "==YES=="}


def test_export_splitter_empty_string():
    result = export_splitter("")
    assert result == {}


def test_export_splitter_whitespace_trimmed():
    result = export_splitter("  A  ,  B=2  ")
    assert result == {"A": "==YES==", "B": "2"}


def test_export_splitter_value_with_equals():
    # partition('=') → only first '=' splits
    result = export_splitter("URL=http://host:8080/path")
    assert result == {"URL": "http://host:8080/path"}


# ---------------------------------------------------------------------------
# DistOptions checks
# ---------------------------------------------------------------------------


def test_validate_raises_when_no_server(monkeypatch):
    monkeypatch.delenv("CANARY_DIST_SERVER_URL", raising=False)
    with pytest.raises(ValueError, match="missing required argument"):
        DistOptions().server_url()


def test_validate_passes_with_server_url():
    assert DistOptions(dist_server_url="http://host:1234").server_url() == "http://host:1234"


def test_validate_raises_count_and_duration_mutually_exclusive():
    with pytest.raises(ValueError, match="mutually exclusive"):
        DistOptions(dist_server_url="http://h", dist_batch_count=5, dist_batch_duration=120)


def test_validate_raises_count_zero():
    with pytest.raises(ValueError, match="must be > 0"):
        DistOptions(dist_server_url="http://h", dist_batch_count=0, dist_batch_duration=None)


def test_validate_raises_count_negative():
    with pytest.raises(ValueError, match="must be > 0"):
        DistOptions(dist_server_url="http://h", dist_batch_count=-1, dist_batch_duration=None)


def test_validate_raises_duration_zero():
    with pytest.raises(ValueError, match="must be > 0"):
        DistOptions(dist_server_url="http://h", dist_batch_count=None, dist_batch_duration=0.0)


def test_validate_passes_count_only():
    DistOptions(dist_server_url="http://h", dist_batch_count=3, dist_batch_duration=None)


def test_validate_passes_duration_only():
    DistOptions(dist_server_url="http://h", dist_batch_count=None, dist_batch_duration=60.0)


def test_dist_run_parses_to_dist_run_options():
    from _canary.api.work import parser
    from _canary.app.options import from_namespace

    argv = ["dist", "run", "--server-url", "http://h", "--tags", "a, b", "--tags", "c"]
    argv += ["--batch-duration", "2m", "-E", "SPAM=eggs", "-k", "fast", "tests"]
    options = from_namespace(DistRunOptions, parser().parse_args(argv))
    assert options.dist_server_url == "http://h"
    assert options.dist_tags == ["a", "b", "c"]
    assert options.dist_batch_duration == 120.0
    assert options.dist_export == {"SPAM": "eggs"}
    assert (options.keywords, options.pathspec) == (["fast"], ["tests"])
