# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
from pathlib import Path

import canary
from _canary.engine.engine import Engine
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace


def test_setup_copies_the_test_file_and_keeps_its_directory_importable(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "helper.py").write_text("def answer():\n    return 42\n")
    (tmp_path / "t" / "uses_helper.pyt").write_text(
        "def test():\n"
        "    import helper  # beside the source file, not in the job directory\n"
        "    assert helper.answer() == 42\n"
        "if __name__ == '__main__':\n"
        "    test()\n"
    )
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(tmp_path / "t"): []})
        session = Engine(workspace).run(specs, only="all")
        [job] = workspace.load_jobs()

    assert session.returncode == 0, job.status.reason
    copied = Path(job.workspace.dir) / "uses_helper.pyt"
    assert copied.is_file() and not copied.is_symlink()
    assert job.measurements.data["inputs"][0]["kind"] == "copy"


def test_a_copied_directory_leaves_out_the_workspace_and_the_view(tmp_path):
    (tmp_path / "t.pyt").write_text("import canary\ncanary.directives.copy(src='.', dst='copy')\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "input.txt").write_text("input")
    with working_dir(tmp_path):
        for _ in range(2):  # the second run finds a results view
            cp = canary.CanaryCommand("run", in_process=True)("--only=all", ".")
            assert cp.returncode == 0, cp.stdout
    [job] = Workspace.load(tmp_path).load_jobs()
    copied = Path(job.workspace.dir) / "copy"
    assert sorted(p.name for p in copied.iterdir()) == ["data", "t.pyt"]
    assert (copied / "data" / "input.txt").read_text() == "input"
    [_, record] = job.measurements.data["inputs"]
    assert record["size"] == sum(p.stat().st_size for p in copied.rglob("*") if p.is_file())
