# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path

import pytest

import canary
from _canary.engine.engine import Engine
from _canary.util.filesystem import working_dir
from _canary.workspace.view import ResultsView
from _canary.workspace.view import ViewManifest
from _canary.workspace.view import ViewManifestEntry
from _canary.workspace.view import ViewSettings
from _canary.workspace.workspace import Workspace


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_workspace_run_creates_owned_view(tmp_path):
    root = tmp_path / "view-owned"
    root.mkdir()

    write(
        root / "a.pyt",
        """\
import sys

def test():
    pass

if __name__ == "__main__":
    sys.exit(test())
""",
    )

    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).collect({str(root): []})
        session = Engine(workspace).run(specs, only="all")

        assert session.returncode == 0

        view = root / "TestResults"
        assert view.exists()
        assert (view / ".canary-view.json").exists()
        assert (view / "a").exists()


def test_rebuild_owned_view_smoke(tmp_path):
    root = tmp_path / "view-rebuild"
    root.mkdir()

    write(
        root / "a.pyt",
        """\
import sys

def test():
    pass

if __name__ == "__main__":
    sys.exit(test())
""",
    )

    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).collect({str(root): []})
        session = Engine(workspace).run(specs, only="all")

        assert session.returncode == 0

        view = root / "TestResults"
        assert view.exists()
        assert (view / ".canary-view.json").exists()
        assert (view / "a").exists()

        workspace.rebuild_view(
            view_t=ViewSettings(when="always", only="all", mode="symlink", name="TestResults")
        )

        assert view.exists()
        assert (view / ".canary-view.json").exists()
        assert (view / "a").exists()


def test_rebuild_view_refuses_non_owning_directory(tmp_path):
    root = tmp_path / "view-non-owned"
    root.mkdir()

    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)

        view = root / "TestResults"
        view.mkdir()
        (view / "user-file.txt").write_text("do not delete")

        with pytest.raises(ValueError, match="non-owning directory"):
            workspace.rebuild_view(
                view_t=ViewSettings(when="always", only="all", mode="symlink", name="TestResults")
            )

        assert (view / "user-file.txt").exists()


def test_rebuild_view_does_not_remove_non_owned_tmp_backup(tmp_path):
    root = tmp_path / "view-backup-guard"
    root.mkdir()

    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)

        view = root / "TestResults"
        view.mkdir()
        (view / ".canary-view.json").write_text("{}")

        bak = root / "TestResults.tmp"
        bak.mkdir()
        marker = bak / "user-file.txt"
        marker.write_text("keep")

        workspace.rebuild_view(
            view_t=ViewSettings(when="always", only="all", mode="symlink", name="TestResults")
        )

        assert marker.exists()


def test_sync_tolerates_missing_manifest_target(tmp_path):
    root = tmp_path / "view-missing-target"
    root.mkdir()

    write(
        root / "a.pyt",
        """\
import sys

def test():
    pass

if __name__ == "__main__":
    sys.exit(test())
""",
    )

    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
        specs = Engine(workspace).collect({str(root): []})
        session = Engine(workspace).run(specs, only="all")

        assert session.returncode == 0
        job = session.jobs[0]

        view = ResultsView(root=root.parent, settings=ViewSettings(name="TestResults"))
        manifest = ViewManifest(
            settings=view.settings.__serialize__(),
            entries={
                job.id: ViewManifestEntry(
                    job_id=job.id,
                    view_path=str(job.view_path),
                    source=str(job.workspace.dir),
                    session=job.workspace.session or "unknown",
                    outcome=job.status.outcome.name,
                    updated="2026-10-08T00:00:00+00:00",
                )
            },
        )

        view.make(exist_ok=True)
        view.save_manifest(manifest)

        missing_dest = view.dir / job.view_path
        missing_dest.unlink(missing_ok=True)

        changed = view.sync(job)

        assert changed is True
        assert (view.dir / job.view_path).exists()
