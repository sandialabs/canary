# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import os
import tarfile
from pathlib import Path

import pytest

import _canary.workspace.workspace as _workspace_module
from _canary.app.add import open_workspace
from _canary.cli.archive import Archive
from _canary.cli.rm import RemoveWorkspace
from _canary.config import config as config_mod
from _canary.util import layout
from _canary.util.filesystem import working_dir
from _canary.workspace.view import ResultsView
from _canary.workspace.view import ViewSettings
from _canary.workspace.workspace import NotAWorkspaceError
from _canary.workspace.workspace import Workspace
from _canary.workspace.workspace import WorkspaceExistsError
from _canary.workspace.workspace import set_workspace_dir


def _make_archivable_job(
    ws: Workspace, session: str, relpath: str, *, status: str, input_name: str = "input.inp"
):
    from _canary.core.execspace import ExecutionSpace
    from _canary.core.job import Job
    from _canary.core.jobspec import JobSpec

    session_dir = ws.sessions_dir / session
    job_dir = session_dir / relpath
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "execute.log").write_text(f"log for {relpath}\n")
    (job_dir / "testcase.lock").write_text("{}\n")
    input_path = job_dir / input_name
    input_path.write_text(f"input for {relpath}\n")

    spec_root = ws.root.parent / "specroot"
    spec_root.mkdir(exist_ok=True)
    spec_file = spec_root / f"{Path(relpath).name}.vvt"
    spec_file.write_text(f"spec for {relpath}\n")

    spec = JobSpec(file_root=spec_root, file_path=Path(spec_file.name), family=Path(relpath).name)
    spec.exec_path = Path(relpath)
    spec.view_path = Path(relpath)
    space = ExecutionSpace(root=session_dir, path=Path(relpath), session=session)
    job = Job(spec=spec, workspace=space, dependencies=[])
    job.set_status(outcome=status)
    job.measurements.add_measurement(
        "inputs",
        [
            {
                "source": f"/original/{input_name}",
                "dest": input_name,
                "kind": "link",
                "exists_now": True,
                "size": input_path.stat().st_size,
                "sha256": None,
            }
        ],
    )
    return job, input_path


@pytest.fixture
def chdir_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def reset_workspace_override():
    """Ensure the workspace override (global and ``CANARY_DIR``) is cleared between tests.

    ``set_workspace_dir()`` exports ``CANARY_DIR``, so restore the environment
    too or the override would leak into later tests.
    """
    saved = os.environ.pop("CANARY_DIR", None)
    _workspace_module._override_workspace_dir = None
    yield
    _workspace_module._override_workspace_dir = None
    os.environ.pop("CANARY_DIR", None)
    if saved is not None:
        os.environ["CANARY_DIR"] = saved


def test_create_and_load_workspace(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()

    ws = Workspace.create(root)
    assert (ws.root / "WORKSPACE.TAG").exists()
    assert (ws.root / "VERSION").exists()
    assert ws.sessions_dir.exists()
    assert ws.cache_dir.exists()
    assert ws.tmp_dir.exists()
    assert ws.logs_dir.exists()
    assert (ws.root / "var/lib/workspace.sqlite3").exists()

    ws2 = Workspace.load(root)
    assert ws2.root == ws.root
    assert ws2.sessions_dir == ws.sessions_dir


def test_create_twice_raises(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    Workspace.create(root)
    with pytest.raises(WorkspaceExistsError):
        Workspace.create(root)


def test_canaries_that_start_together_share_the_workspace_one_creates(chdir_tmp, monkeypatch):
    write_config_file = config_mod.write_config_file

    def create_another_first(*args):
        monkeypatch.setattr(config_mod, "write_config_file", write_config_file)
        Workspace.create(chdir_tmp)
        write_config_file(*args)

    monkeypatch.setattr(config_mod, "write_config_file", create_another_first)
    assert open_workspace(str(chdir_tmp)).root == chdir_tmp / ".canary"
    assert os.listdir(chdir_tmp) == [".canary"]


def test_find_anchor_none(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    assert Workspace.find_anchor(root) is None


def test_find_anchor_when_in_child_dir(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    Workspace.create(root)

    child = root / "a" / "b"
    child.mkdir(parents=True)

    assert Workspace.find_anchor(child) == root


def test_find_anchor_when_start_is_canary_dir(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    assert Workspace.find_anchor(ws.root) == root  # passing ".canary" dir


def test_find_anchor_ignores_untagged_canary_dir(chdir_tmp):
    root = chdir_tmp / "proj"
    child = root / "a" / "b"
    (root / ".canary").mkdir(parents=True)
    child.mkdir(parents=True)

    assert Workspace.find_anchor(child) is None
    assert Workspace.find_anchor(root / ".canary") is None


def test_find_workspace_returns_path(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    assert Workspace.find_workspace(root) == ws.root


def test_load_raises_when_not_workspace(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    with pytest.raises(NotAWorkspaceError):
        Workspace.load(root)


def test_remove_no_workspace_returns_none(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    assert Workspace.remove(root) is None


def test_remove_workspace_without_view(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    removed = Workspace.remove(root)
    assert removed == ws.root
    assert not ws.root.exists()


def test_relative_to_view_none_when_no_view(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    assert ws.relative_to_view(root / "anything") is None


def test_is_session_dir(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    some_session = ws.sessions_dir / "abc"
    some_session.mkdir(parents=True)
    assert ws.is_session_dir(some_session) is True
    assert ws.is_session_dir(root / "not_sessions") is False


def test_info_contains_expected_fields(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    info = ws.info()
    assert "root" in info
    assert "session_count" in info
    assert "latest_session" in info
    assert "tags" in info
    assert info["spec_count"] == 0
    assert info["test_roots"] == []
    assert "version" in info
    assert "workspace_version" in info
    assert info["root"] == str(ws.root)


def test_session_lock_records_root_at_creation(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)
    session_dir = ws.sessions_dir / "s1"
    session_dir.mkdir(parents=True)

    from _canary.workspace.session import Session

    session = Session(name="s1", jobs=[], prefix=session_dir)
    data = session.to_lock_data()

    assert data["root_at_creation"] == str(root)


# ---------------------------------------------------------------------------
# --canary-dir / CANARY_DIR / set_workspace_dir
# ---------------------------------------------------------------------------


def test_set_workspace_dir_loads_from_explicit_path(tmp_path):
    """set_workspace_dir() lets Workspace.load() find a workspace not on cwd path."""
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    # Working directory has no workspace.
    other = tmp_path / "other"
    other.mkdir()

    set_workspace_dir(ws.root)
    ws2 = Workspace.load()  # no start= arg, cwd is irrelevant
    assert ws2.root == ws.root


def test_set_workspace_dir_rejects_non_workspace(tmp_path):
    """set_workspace_dir() raises NotAWorkspaceError for a plain directory."""
    plain = tmp_path / "notaworkspace"
    plain.mkdir()
    with pytest.raises(NotAWorkspaceError):
        set_workspace_dir(plain)


def test_set_workspace_dir_override_supersedes_cwd(tmp_path, monkeypatch):
    """Override takes precedence even when a different workspace exists on the cwd path."""
    proj_a = tmp_path / "proj_a"
    proj_a.mkdir()
    ws_a = Workspace.create(proj_a)

    proj_b = tmp_path / "proj_b"
    proj_b.mkdir()
    ws_b = Workspace.create(proj_b)

    # Stand inside proj_a so cwd discovery would find ws_a.
    monkeypatch.chdir(proj_a)

    set_workspace_dir(ws_b.root)
    ws = Workspace.load()
    assert ws.root == ws_b.root


def test_canary_dir_env_var(tmp_path, monkeypatch):
    """CANARY_DIR env var is honoured by CanaryMain.__enter__ → set_workspace_dir."""
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    monkeypatch.setenv("CANARY_DIR", str(ws.root))

    from _canary.main import CanaryMain

    with CanaryMain([]):
        ws2 = Workspace.load()
        assert ws2.root == ws.root


def test_canary_dir_cli_flag(tmp_path, monkeypatch):
    """--canary-dir CLI flag is pre-parsed and calls set_workspace_dir."""
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)

    from _canary.main import CanaryMain

    with CanaryMain(["--canary-dir", str(ws.root)]):
        ws2 = Workspace.load()
        assert ws2.root == ws.root


def test_set_workspace_dir_exports_env(tmp_path):
    """set_workspace_dir() exports the resolved absolute root as CANARY_DIR."""
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)
    set_workspace_dir(proj)
    assert os.environ["CANARY_DIR"] == str(ws.root)


def test_workspace_override_from_config_snapshot(tmp_path, monkeypatch):
    """A child with no global/env override resolves canary_dir from the config snapshot.

    Forkserver workers and test subprocesses only receive the parent's config
    snapshot; the CLI value may be relative to the parent's invocation dir.
    """
    import canary

    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)
    relocated = proj / "canary.session"
    ws.root.rename(relocated)

    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    with canary.config.override():
        canary.config.bootstrap["canary_dir"] = "project/canary.session"
        monkeypatch.setattr(canary.config, "invocation_dir", str(tmp_path))
        ws2 = Workspace.load()
    assert ws2.root == relocated


RELOCATED_PYT = """\
import sys
import canary

def test():
    job = canary.get_job()
    assert job is not None and job.name == "probe"
    return 0

if __name__ == "__main__":
    sys.exit(test())
"""


def test_canary_dir_propagates_to_child_jobs(tmp_path):
    """Regression: --canary-dir must reach job subprocesses run by pool workers.

    The workspace is relocated so upward ``.canary`` discovery from the job's
    exec dir cannot find it; the job only succeeds if the override propagates.
    """
    from _canary.testing import CanaryCommand

    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "probe.pyt").write_text(RELOCATED_PYT)
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)
    ws.root.rename(proj / "canary.session")

    env = {k: v for k, v in os.environ.items() if k != "CANARY_DIR"}
    run = CanaryCommand("run")
    run.add_default_args("--canary-dir", "project/canary.session")
    with working_dir(str(tmp_path)):
        cp = run("tests", env=env, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr


def test_canary_dir_flag_eq_form(tmp_path, monkeypatch):
    """--canary-dir=<path> (equals form) is also accepted."""
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)

    from _canary.main import CanaryMain

    with CanaryMain([f"--canary-dir={ws.root}"]):
        ws2 = Workspace.load()
        assert ws2.root == ws.root


def test_set_workspace_dir_supports_relocated_workspace_dir(tmp_path):
    """Explicit workspace overrides must keep the exact workspace root path.

    This covers relocated workspaces whose directory name is not `.canary`,
    for example a copied snapshot named `canary.session`.
    """
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    moved = tmp_path / "canary.session"
    ws.root.rename(moved)

    set_workspace_dir(moved)
    ws2 = Workspace.load()

    assert ws2.root == moved
    assert ws2.sessions_dir == moved / "sessions"


def _finished_session(ws: Workspace, name: str, finished_on: str | None) -> None:
    from _canary.core import jobjournal
    from _canary.core import jobrecords

    (ws.sessions_dir / name).mkdir(parents=True)
    phase = "running" if finished_on is None else "finished"
    state = dict(phase=phase, started_on=None, finished_on=finished_on, returncode=0, error=None)
    records = [
        jobrecords.session_created(name, parent=None, root=str(ws.root.parent)),
        jobrecords.session_state(name, authority=jobrecords.OBSERVER, **state),
    ]
    jobjournal.append(jobjournal.writer(ws.journal_dir), records)


def test_latest_session_is_the_one_that_finished_last(tmp_path):
    ws = Workspace.create(tmp_path)
    assert ws.latest_session() is None
    _finished_session(ws, "b-started-later", "2026-01-01T10:10:00")
    _finished_session(ws, "a-started-first", "2026-01-01T10:30:00")
    _finished_session(ws, "c-still-running", None)
    (ws.sessions_dir / "d-bad-lock").mkdir()
    (ws.sessions_dir / "d-bad-lock" / "session.lock").write_text("{not json")
    assert ws.latest_session() == "a-started-first"


def test_set_workspace_dir_accepts_anchor_dir(tmp_path):
    """Explicit workspace overrides may point at the anchor, not just the root."""
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    set_workspace_dir(proj)
    ws2 = Workspace.load()

    assert ws2.root == ws.root


# ---------------------------------------------------------------------------
# cache/view stale-root fix
# ---------------------------------------------------------------------------


def test_latest_view_root_is_recomputed_from_live_workspace(tmp_path):
    """latest_view() returns a ResultsView with root=workspace.root.parent
    even when the cache/view file was written with a different (stale) root."""
    from _canary.workspace.view import ResultsView
    from _canary.workspace.view import ViewSettings

    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    settings = ViewSettings()
    # Write a view with a deliberately wrong root.
    stale_root = tmp_path / "stale_location"
    stale_view = ResultsView(root=stale_root, settings=settings)
    ws.register_view(stale_view)

    # latest_view() must correct the root to the live anchor, ignoring the cache.
    loaded = ws.latest_view()
    assert loaded is not None
    assert loaded.root == ws.root.parent
    assert loaded.settings.name == settings.name


def test_results_view_serialize_omits_root(tmp_path):
    """ResultsView.__serialize__ must not include 'root' (it is recomputed at load)."""
    from _canary.util import json_helper as json
    from _canary.workspace.view import ResultsView
    from _canary.workspace.view import ViewSettings

    view = ResultsView(root=tmp_path, settings=ViewSettings())
    blob = json.dumps(view)
    import json as stdlib_json

    d = stdlib_json.loads(blob)
    assert "root" not in d, "root must not be persisted in the serialized view"


def test_view_settings_deserialize_ignores_unknown_keys():
    """ViewSettings.__deserialize__ must tolerate keys written by other canary
    versions (e.g. a legacy 'reports' field) instead of raising a TypeError."""
    from _canary.util import json_helper as json
    from _canary.workspace.view import ViewSettings

    blob = json.dumps(
        {
            "name": "TestResults",
            "when": "always",
            "only": "all",
            "mode": "symlink",
            # A field this version of ViewSettings does not know about.
            "reports": ["html", "json"],
            "__type__": "_canary.view::ViewSettings",
        }
    )
    settings = json.loads(blob)
    assert isinstance(settings, ViewSettings)
    assert settings.name == "TestResults"
    assert settings.when == "live"  # "always" is read as "live"
    assert settings.only == "all"
    assert settings.mode == "symlink"
    assert not hasattr(settings, "reports")


def test_latest_view_survives_unknown_view_settings_key(tmp_path):
    """A view cache carrying an unknown ViewSettings key (written by a different
    canary version) must still load via Workspace.latest_view()."""
    import json as stdlib_json

    from _canary.workspace.view import ResultsView
    from _canary.workspace.view import ViewSettings

    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    # Write a normal view cache, then inject an unknown key into the persisted
    # ViewSettings payload to emulate a cache from an incompatible version.
    ws.register_view(ResultsView(root=proj.parent, settings=ViewSettings()))
    cache = ws.root / "var/lib/view.json"
    raw = stdlib_json.loads(cache.read_text())
    raw["settings"]["reports"] = ["html", "json"]
    cache.write_text(stdlib_json.dumps(raw, indent=2))

    loaded = ws.latest_view()
    assert loaded is not None
    assert isinstance(loaded.settings, ViewSettings)
    assert loaded.settings.name == "TestResults"


def test_latest_view_ignores_corrupt_cache_file(tmp_path):
    proj = tmp_path / "project"
    proj.mkdir()
    ws = Workspace.create(proj)

    cache = ws.cache_dir / "view"
    cache.write_text("{not json")

    assert ws.latest_view() is None


def test_create_workspace_renames_temp_dir_atomically(tmp_path, monkeypatch):
    proj = tmp_path / "project"
    proj.mkdir()

    calls: list[tuple[Path, Path]] = []
    original_replace = os.replace

    def tracking_replace(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        calls.append((Path(src), Path(dst)))
        original_replace(src, dst)

    monkeypatch.setattr(os, "replace", tracking_replace)

    ws = Workspace.create(proj)

    assert calls, "expected workspace creation to end with os.replace"
    assert ".canary.tmp-" in calls[-1][0].name
    assert calls[-1][1] == ws.root


# --------------------------------------------------------------------------- #
# Portable plugin persistence in .canary/config.json (host/container mounts)   #
# --------------------------------------------------------------------------- #


def _create_with_plugins(anchor, plugins):
    """Create a workspace at *anchor* with config_mods carrying *plugins*."""

    from _canary import config

    with config.override():
        config._config.bootstrap = {"config_mods": {"plugins": list(plugins)}}
        return Workspace.create(anchor)


def test_create_persists_plugin_path_relative_to_anchor(tmp_path):
    """A path-like plugin under the workspace tree is persisted RELATIVE to the
    anchor so the workspace is portable across absolute mount points."""
    proj = tmp_path / "run17"
    (proj / "analysis").mkdir(parents=True)
    (proj / "analysis" / "reverify.py").write_text("X = 1\n")

    # Pass the plugin as an ABSOLUTE path, as a host shell would.
    _create_with_plugins(proj, [str(proj / "analysis" / "reverify.py")])

    cfg = json.loads((proj / ".canary" / "etc/config.json").read_text())
    assert cfg["canary"]["plugins"] == [{"name": "reverify", "path": "analysis"}]


def test_create_keeps_module_name_plugin_verbatim(tmp_path):
    proj = tmp_path / "run17"
    proj.mkdir()
    _create_with_plugins(proj, ["mypkg.hooks"])

    cfg = json.loads((proj / ".canary" / "etc/config.json").read_text())
    assert cfg["canary"]["plugins"] == [{"name": "mypkg.hooks"}]


def test_create_persists_directory_plugin_as_name_plus_parent_path(tmp_path):
    proj = tmp_path / "run17"
    pkg = proj / "plugins" / "myplug"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("VALUE = 1\n")

    _create_with_plugins(proj, [str(pkg)])

    cfg = json.loads((proj / ".canary" / "etc/config.json").read_text())
    assert cfg["canary"]["plugins"] == [{"name": "myplug", "path": "plugins"}]


def test_create_does_not_persist_session_plugins(tmp_path):

    from _canary import config

    proj = tmp_path / "run17"
    proj.mkdir()

    with config.override():
        config._config.bootstrap = {"config_mods": {"debug": True}, "plugins": ["mypkg.hooks"]}
        Workspace.create(proj)

    cfg = json.loads((proj / ".canary" / "etc/config.json").read_text())
    assert cfg["canary"] == {"debug": True}


def test_persisted_relative_plugin_loads_after_tree_moved(tmp_path):
    """Emulate the /gpfs (host) vs /projects (container) mount mismatch: create a
    workspace under one prefix, move the whole tree to another, and confirm the
    persisted relative plugin still loads via Config.load()."""
    import argparse

    from _canary import config

    host = tmp_path / "gpfs" / "run17"
    (host / "analysis").mkdir(parents=True)
    (host / "analysis" / "hookmod.py").write_text(
        "import canary\n\n@canary.hookimpl\ndef canary_addoption(parser):\n    pass\n"
    )
    _create_with_plugins(host, [str(host / "analysis" / "hookmod.py")])

    # Relocate the entire tree to a different absolute prefix.
    container = tmp_path / "projects" / "run17"
    container.parent.mkdir(parents=True)
    host.rename(container)

    with config.override(), working_dir(container):
        config._config.options = argparse.Namespace()
        config._config.load()
        assert config._config.pluginmanager.get_plugin("hookmod") is not None


def test_stale_persisted_plugin_warns_and_does_not_crash(tmp_path, monkeypatch):
    """A stale/unresolvable plugin in .canary/config.json must degrade to a
    warning rather than raising and bricking every command in the workspace."""
    import argparse

    import _canary.config.config as _cfgmod
    from _canary import config

    proj = tmp_path / "run17"
    proj.mkdir()
    _create_with_plugins(proj, [])
    # Inject plugins that cannot possibly load (missing file + bogus module).
    (proj / ".canary" / "etc/config.json").write_text(
        json.dumps(
            {
                "canary": {
                    "plugins": [
                        {"name": "missing", "path": "analysis"},
                        {"name": "totally.bogus.module"},
                    ]
                }
            }
        )
    )

    warnings: list[str] = []
    monkeypatch.setattr(_cfgmod.logger, "warning", lambda msg, *a, **k: warnings.append(str(msg)))

    with config.override(), working_dir(proj):
        config._config.options = argparse.Namespace()
        # Must NOT raise even though every persisted plugin fails to load.
        config._config.load()

    joined = "\n".join(warnings)
    assert "analysis/missing" in joined
    assert "totally.bogus.module" in joined


# --- destructive operations never act on an ancestor workspace -------------


def test_remove_does_not_search_upward(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)
    sub = root / "sub" / "dir"
    sub.mkdir(parents=True)

    assert Workspace.remove(sub) is None
    assert ws.root.exists(), "ancestor workspace must not be removed"


def test_remove_nonexistent_path_does_not_remove_ancestor(chdir_tmp):
    ws = Workspace.create(chdir_tmp)
    assert Workspace.remove(chdir_tmp / "typo_dir") is None
    assert ws.root.exists()


def test_remove_accepts_dot_canary_dir(chdir_tmp):
    root = chdir_tmp / "proj"
    root.mkdir()
    ws = Workspace.create(root)
    assert Workspace.remove(ws.root) == ws.root
    assert not ws.root.exists()


def test_remove_ignores_untagged_canary_dir(chdir_tmp):
    root = chdir_tmp / "proj"
    (root / ".canary").mkdir(parents=True)
    (root / ".canary" / "keep.txt").write_text("user data")
    assert Workspace.remove(root) is None
    assert (root / ".canary" / "keep.txt").exists()


def test_remove_outside_cwd(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    ws = Workspace.create(elsewhere)
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    # Previously raised ValueError from Path.relative_to(cwd)
    assert Workspace.remove(elsewhere) == ws.root
    assert not ws.root.exists()


def test_create_force_in_subdir_keeps_ancestor(chdir_tmp):
    parent = Workspace.create(chdir_tmp)
    sub = chdir_tmp / "sub"
    sub.mkdir()
    child = Workspace.create(sub, force=True)
    assert parent.root.exists()
    assert child.root.exists()
    # and force really does replace the workspace at exactly that path
    marker = child.root / "marker"
    marker.write_text("x")
    Workspace.create(sub, force=True)
    assert not marker.exists()
    assert parent.root.exists()


def test_run_wipe_refuses_enclosing_workspace(chdir_tmp):
    from _canary.app.run import wipe_workspace

    parent = Workspace.create(chdir_tmp)
    sub = chdir_tmp / "sub"
    sub.mkdir()
    with pytest.raises(ValueError, match="will not be wiped"):
        wipe_workspace(str(sub))
    assert parent.root.exists()


def test_run_wipe_replaces_a_workspace_of_another_layout(chdir_tmp):
    import canary
    from _canary import app

    (chdir_tmp / "ok.pyt").write_text("def test():\n    pass\n")
    old = Workspace.create(chdir_tmp)
    (old.root / "VERSION").write_text("1.0.0")
    with canary.config.override():
        app.run(app.RunOptions(pathspec=["."], wipe=True))
    assert (old.root / "VERSION").read_text() == ".".join(map(str, layout.VERSION))


def test_run_wipe_recreates_workspace_at_path(chdir_tmp):
    from _canary.app.run import wipe_workspace

    ws = Workspace.create(chdir_tmp)
    marker = ws.root / "marker"
    marker.write_text("x")
    new = wipe_workspace(str(chdir_tmp))
    assert new.root == ws.root
    assert not marker.exists()


def test_run_wipe_detaches_untagged_workspace_occupant(chdir_tmp, monkeypatch):
    from _canary.app.run import wipe_workspace

    canary_dir = chdir_tmp / ".canary"
    (canary_dir / "sessions").mkdir(parents=True)
    (canary_dir / "var/log").mkdir(parents=True)
    (canary_dir / "sessions" / "keep.txt").write_text("partial delete")
    detached: list[Path] = []

    def fake_async_rmtree(path):
        detached.append(Path(path))

    monkeypatch.setattr(_workspace_module, "async_rmtree", fake_async_rmtree)

    new = wipe_workspace(str(chdir_tmp))

    assert new.root == canary_dir
    assert (new.root / "WORKSPACE.TAG").exists()
    assert any(path.name.startswith(".canary.") for path in detached)


def test_run_wipe_detaches_owned_view(chdir_tmp, monkeypatch):
    from _canary.app.run import wipe_workspace

    ws = Workspace.create(chdir_tmp)
    view = ResultsView(root=chdir_tmp, settings=ViewSettings(name="TestResults"))
    view.make()
    view.save_manifest(view.load_manifest())
    ws.register_view(view)
    (view.dir / "marker.txt").write_text("old view")
    detached: list[Path] = []

    def fake_async_rmtree(path):
        detached.append(Path(path))

    monkeypatch.setattr(_workspace_module, "async_rmtree", fake_async_rmtree)

    new = wipe_workspace(str(chdir_tmp))

    assert new.root == ws.root
    assert not (chdir_tmp / "TestResults").exists()
    assert any(path.name.startswith(".canary.view.TestResults.") for path in detached)


def test_rm_cleans_stale_tombstones(chdir_tmp, monkeypatch):
    import argparse

    stale_workspace = chdir_tmp / ".canary.111.222"
    stale_workspace.mkdir()
    (stale_workspace / "ghost.txt").write_text("x")
    stale_view = chdir_tmp / ".canary.view.TestResults.111.222"
    stale_view.mkdir()
    (stale_view / "ghost.txt").write_text("y")
    ws = Workspace.create(chdir_tmp)

    removed_paths: list[Path] = []

    def fake_async_rmtree(path):
        path = Path(path)
        removed_paths.append(path)
        import shutil

        shutil.rmtree(path)

    monkeypatch.setattr(_workspace_module, "async_rmtree", fake_async_rmtree)

    rc = RemoveWorkspace().execute(
        argparse.Namespace(target=str(chdir_tmp), flagged=None, hard=False, undo=False, force=False)
    )

    assert rc == 0
    assert not ws.root.exists()
    assert not stale_workspace.exists()
    assert not stale_view.exists()
    assert any(path.name.startswith(".canary.") for path in removed_paths)


def test_rm_command_rejects_missing_path(chdir_tmp):
    import argparse

    ws = Workspace.create(chdir_tmp)
    rc = RemoveWorkspace().execute(
        argparse.Namespace(
            target=str(chdir_tmp / "nope"), flagged=None, hard=False, undo=False, force=False
        )
    )
    assert rc == 3
    assert ws.root.exists()


def test_archive_workspace_dereferences_symlinks(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    target = ws.root / "var/log" / "target.txt"
    target.write_text("payload")
    link = ws.root / "var/log" / "link.txt"
    link.symlink_to(target.name)

    archive = tmp_path / "workspace.tar.gz"
    ws.archive(archive)

    with tarfile.open(archive, "r:gz") as tf:
        member = tf.getmember(f"{ws.root.name}/var/log/link.txt")
        assert member.isfile()
        assert not member.issym()
        extracted = tf.extractfile(member)
        assert extracted is not None
        assert extracted.read() == b"payload"


def test_archive_workspace_rejects_destination_inside_workspace(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    with pytest.raises(ValueError, match="outside the workspace tree"):
        ws.archive(ws.root / "workspace.tar.gz")


def test_archive_command_defaults_to_workspace_name_tar_gz(tmp_path):
    import argparse

    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    with working_dir(root):
        rc = Archive().execute(argparse.Namespace(dest=None))

    assert rc == 0
    archive = root / f"{ws.root.name}.tar.gz"
    assert archive.exists()

    with tarfile.open(archive, "r:gz") as tf:
        assert tf.getmember(f"{ws.root.name}/WORKSPACE.TAG").isfile()


def test_archive_workspace_only_failed_filters_job_directories(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    failed_job, _failed_input = _make_archivable_job(ws, "s1", "suite/failed_case", status="FAILED")
    passed_job, _passed_input = _make_archivable_job(
        ws, "s1", "suite/passed_case", status="SUCCESS"
    )

    monkeypatch.setattr(ws, "load_jobs", lambda ids=None: [failed_job, passed_job])

    archive = tmp_path / "workspace-failed.tar.gz"
    ws.archive(archive, only="failed")

    with tarfile.open(archive, "r:gz") as tf:
        names = set(tf.getnames())

    assert f"{ws.root.name}/sessions/s1/suite/failed_case/execute.log" in names
    assert f"{ws.root.name}/sessions/s1/suite/passed_case/execute.log" not in names
    assert f"{ws.root.name}/sessions/s1/suite/passed_case/testcase.lock" in names


def test_archive_workspace_exclude_skips_matching_files_but_keeps_inputs_and_locks(
    tmp_path, monkeypatch
):
    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)

    job, input_path = _make_archivable_job(
        ws, "s1", "suite/case", status="FAILED", input_name="driver.con"
    )
    extra = job.workspace.dir / "mesh.exo"
    extra.write_text("exo\n")
    skipped = job.workspace.dir / "debug.tmp"
    skipped.write_text("tmp\n")

    monkeypatch.setattr(ws, "load_jobs", lambda ids=None: [job])

    archive = tmp_path / "workspace-exclude.tar.gz"
    ws.archive(archive, exclude=["*.tmp", "*.con", "*.exo*"])

    with tarfile.open(archive, "r:gz") as tf:
        names = set(tf.getnames())

    assert f"{ws.root.name}/sessions/s1/suite/case/debug.tmp" not in names
    assert f"{ws.root.name}/sessions/s1/suite/case/mesh.exo" not in names
    assert f"{ws.root.name}/sessions/s1/suite/case/{input_path.name}" in names
    assert f"{ws.root.name}/sessions/s1/suite/case/testcase.lock" in names


def test_archive_command_passes_only_and_exclude(tmp_path, monkeypatch):
    import argparse

    root = tmp_path / "proj"
    root.mkdir()
    ws = Workspace.create(root)
    called = {}

    monkeypatch.setattr("_canary.workspace.workspace.Workspace.load", lambda: ws)

    def fake_archive(dest, *, only="all", exclude=None):
        called["dest"] = dest
        called["only"] = only
        called["exclude"] = exclude
        dest.write_text("archive\n")
        return dest

    monkeypatch.setattr(ws, "archive", fake_archive)

    archive = tmp_path / "filtered.tar.gz"
    rc = Archive().execute(argparse.Namespace(dest=str(archive), only="failed", exclude=["*.exo*"]))

    assert rc == 0
    assert called == {"dest": archive, "only": "failed", "exclude": ["*.exo*"]}


@pytest.mark.parametrize(
    "version, advice",
    [("1.0.0", "an earlier"), (f"{layout.VERSION[0] + 1}.0.0", "a later"), (None, "an earlier")],
)
def test_a_workspace_of_another_layout_is_refused_but_can_be_removed(tmp_path, version, advice):
    from _canary.util import layout

    proj = tmp_path / "project"
    proj.mkdir()
    Workspace.create(path=proj)
    if version is None:
        (proj / ".canary" / "VERSION").unlink()
    else:
        (proj / ".canary" / "VERSION").write_text(version)
    with pytest.raises(layout.IncompatibleWorkspaceError, match=f"use {advice} canary"):
        Workspace.load(proj)
    assert Workspace.remove(proj) is not None
    assert not (proj / ".canary").exists()


def test_run_from_a_subdirectory_says_it_uses_the_enclosing_workspace(chdir_tmp):
    import logging

    import canary
    from _canary import app

    # On the module's logger, not the root: a run clears the root's handlers, and a
    # handler capsys gives it outlives the test and breaks later ones.
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    _workspace_module.logger.addHandler(handler)

    def notices() -> list[str]:
        return [r.getMessage() for r in records if "canary workspace at" in r.getMessage()]

    try:
        sub = chdir_tmp / "a" / "b"
        (sub / "c").mkdir(parents=True)
        (sub / "c" / "ok.pyt").write_text("def test():\n    pass\n")
        parent = Workspace.create(chdir_tmp)
        with canary.config.override():
            app.run(app.RunOptions(pathspec=["a/b/c"]))

        records.clear()
        os.chdir(sub)
        with canary.config.override():
            app.run(app.RunOptions(pathspec=["c"], only="all"))
        assert any(f"Using[/] canary workspace at {chdir_tmp} " in m for m in notices())
        assert Workspace.workspace_at(sub) is None
        assert len([d for d in (parent.root / "sessions").iterdir() if d.is_dir()]) == 2

        records.clear()
        os.chdir(chdir_tmp)
        with canary.config.override():
            app.run(app.RunOptions(pathspec=["a/b/c"], only="all"))
        assert not any("Using" in m for m in notices())
    finally:
        _workspace_module.logger.removeHandler(handler)
