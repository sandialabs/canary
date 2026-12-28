# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path

import pytest

from _canary.core.jobspec import ANCHOR_MARKERS
from _canary.core.jobspec import Artifact
from _canary.core.jobspec import Asset
from _canary.core.jobspec import BaselineCopyAction
from _canary.core.jobspec import BaselineScriptAction
from _canary.core.jobspec import JobSpec
from _canary.core.jobspec import Mask
from _canary.core.jobspec import SpecDependency
from _canary.core.jobspec import short_id
from _canary.util import json_helper as json


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "suite").mkdir()
    (root / "suite" / "test_x.py").write_text("# test file")
    return root


def test_mask_invariants():
    with pytest.raises(TypeError):
        Mask(True, None)
    with pytest.raises(TypeError):
        Mask(False, "because")

    assert bool(Mask.masked("r")) is True
    assert bool(Mask.unmasked()) is False


def test_asset_roundtrip_json():
    a = Asset(src=Path("a/b.txt"), dst="b.txt", action="copy")
    s = json.dumps(a)
    out = json.loads(s)
    assert out == a
    assert isinstance(out.src, Path)


def test_baseline_copy_roundtrip_json():
    b = BaselineCopyAction(src=Path("out/new.txt"), dst="gold/new.txt")
    out = json.loads(json.dumps(b))
    assert out == b
    assert out.kind == "copy"
    assert isinstance(out.src, Path)


def test_baseline_script_roundtrip_json():
    b = BaselineScriptAction(script=["python", "do_rebaseline.py", "--x"])
    out = json.loads(json.dumps(b))
    assert out == b
    assert out.kind == "script"


def test_baseline_script_requires_nonempty():
    with pytest.raises(TypeError):
        BaselineScriptAction(script=[])


def test_artifact_active():
    from _canary.core.status import Status

    a_always = Artifact("*.txt", when="always")
    a_never = Artifact("*.txt", when="never")
    assert a_always.active(Status.SUCCESS()) is True
    assert a_never.active(Status.FAILED()) is False


def test_jobspec_post_init_sets_family(repo: Path):
    spec = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), id="a" * 64)
    assert spec.family == "test_x"


def test_jobspec_file_property(repo: Path):
    spec = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), id="a" * 64)
    assert spec.file == repo / "suite" / "test_x.py"


def test_jobspec_name_fullname_with_parameters(repo: Path):
    spec = JobSpec(
        file_root=repo,
        file_path=Path("suite/test_x.py"),
        id="a" * 64,
        family="t",
        parameters={"b": 2, "a": 1},
    )
    assert spec.name == "t.a=1.b=2"
    assert spec.fullname.endswith("suite/t.a=1.b=2")


def test_jobspec_exec_path_and_view_path_defaults(repo: Path):
    spec = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), id="a" * 64, family="t")
    assert spec.exec_path.as_posix().endswith("suite/t")
    assert spec.view_path == spec.exec_path


def test_jobspec_serialization_roundtrip_includes_mask_and_baseline(repo: Path):
    spec = JobSpec(
        file_root=repo,
        file_path=Path("suite/test_x.py"),
        id="a" * 64,
        mask=Mask.masked("reason"),
        baseline=[BaselineCopyAction(src=Path("out/a"), dst="gold/a")],
        assets=[Asset(src=Path("in.dat"), dst="in.dat", action="link")],
    )
    out = json.loads(json.dumps(spec))
    assert isinstance(out, JobSpec)
    assert out.id == spec.id
    assert out.file_root == spec.file_root
    assert out.file_path == spec.file_path
    assert out.mask == spec.mask
    assert out.baseline == spec.baseline
    assert out.assets == spec.assets


def test_specdependency_roundtrip_json(repo: Path):
    # SpecDependency serializes only the spec ID stub to keep DB blobs compact.
    # _reconstruct_specs re-wires the full JobSpec pointer after loading from the DB.
    upstream = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), id="b" * 64)
    dep = SpecDependency(spec=upstream, when="on_success")
    raw = json.dumps(dep)
    out = json.loads(raw)
    # The serialized blob must contain only the id stub, not the full spec.
    assert out.when == dep.when
    assert out.spec == {"id": "b" * 64}


def test_specdependency_serialize_is_compact(repo: Path):
    # Serialized form must be the id-only stub — no nested spec fields.
    upstream = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), id="b" * 64)
    dep = SpecDependency(spec=upstream, when="on_success")
    serialized = dep.__serialize__()
    assert serialized == {"spec": {"id": "b" * 64}, "when": "on_success"}
    assert "file_root" not in serialized["spec"]
    assert "file_path" not in serialized["spec"]


def test_build_spec_id_is_lowercase_hex(repo: Path):
    from _canary.core.jobspec import build_spec_id
    from _canary.core.jobspec import validate_spec_id

    id = build_spec_id("fam", repo / "suite" / "test_x.py", a=1, b=2)
    assert len(id) == 64
    assert all(c in "0123456789abcdef" for c in id)
    # Must satisfy the id regex used throughout the db/lock layer.
    assert validate_spec_id(id) == id


def test_spec_ids_do_not_change_in_2027(tmp_path):
    """The stability promise: if this fails, stored IDs and workspaces no longer match."""
    from _canary.core.jobspec import build_spec_id

    (tmp_path / ".git").mkdir()
    file = tmp_path / "suite" / "test_x.py"
    file.parent.mkdir()
    file.touch()
    plain = build_spec_id("fam", file)
    parameterized = build_spec_id("fam", file, a=1, b=2.5, c="x", d=True, e=(1, 0.1))
    assert plain == "0c7110d235104ac45dc1ed81ed18de59117d67bd60805f26926ebacbbe15c9f8"
    assert parameterized == "4b64b751bccf822d8b112a6248f0b6b094105a9e8ab90c287c7378337436f5bc"


def test_build_spec_id_stable_across_file_content_changes(tmp_path):
    from _canary.core.jobspec import _GlobalSpecCache
    from _canary.core.jobspec import build_spec_id

    root = tmp_path / "repo"
    (root / "suite").mkdir(parents=True)
    f = root / "suite" / "t.pyt"

    f.write_text("# version 1\nprint(1)\n")
    _GlobalSpecCache.clear()
    id1 = build_spec_id("t", f, a=1)
    content1 = _GlobalSpecCache.content_hash(f)

    # An incidental edit (comment) must NOT change the id...
    f.write_text("# version 2 (edited comment)\nprint(1)\n")
    _GlobalSpecCache.clear()
    id2 = build_spec_id("t", f, a=1)
    content2 = _GlobalSpecCache.content_hash(f)

    assert id1 == id2
    # ...but the content hash reflects the edit.
    assert content1 != content2


def test_build_spec_id_distinguishes_family_and_parameters(repo: Path):
    from _canary.core.jobspec import build_spec_id

    f = repo / "suite" / "test_x.py"
    base = build_spec_id("fam", f, a=1, b=2)
    assert build_spec_id("fam", f, a=1, b=3) != base  # parameter change
    assert build_spec_id("other", f, a=1, b=2) != base  # family change


@pytest.mark.parametrize("marker", ANCHOR_MARKERS)
def test_build_spec_id_anchors_at_marker(tmp_path, marker):
    """Each anchor marker roots the path in the ID, so moving the tree keeps the ID."""
    from _canary.core.jobspec import _GlobalSpecCache
    from _canary.core.jobspec import build_spec_id

    ids = []
    for where in ("here", "there"):
        root = tmp_path / where / "workflow"
        (root / "suite").mkdir(parents=True)
        (root / marker).mkdir()
        f = root / "suite" / "test_x.py"
        f.write_text("# test")
        _GlobalSpecCache.clear()
        ids.append(build_spec_id("fam", f))
    assert ids[0] == ids[1]

    # Without a marker the anchor falls back to "/", so the moved file's ID changes.
    for where in ("here", "there"):
        (tmp_path / where / "workflow" / marker).rmdir()
    _GlobalSpecCache.clear()
    assert build_spec_id("fam", tmp_path / "here/workflow/suite/test_x.py") != build_spec_id(
        "fam", tmp_path / "there/workflow/suite/test_x.py"
    )


def test_build_spec_id_without_a_checkout_anchors_at_the_workspace(tmp_path):
    """A tree with no checkout is anchored at the workspace around it: the same workspace
    reached by two paths (a bind mount, a symlinked parent) gives its files the same IDs."""
    from _canary.core.jobspec import _GlobalSpecCache
    from _canary.core.jobspec import build_spec_id

    workspace = tmp_path / "host" / "project"
    (workspace / ".canary").mkdir(parents=True)
    (workspace / ".canary" / "WORKSPACE.TAG").write_text("")
    (workspace / "Inputs").mkdir()
    (workspace / "Inputs" / "build.pyt").write_text("# test")
    (tmp_path / "container").mkdir()
    (tmp_path / "container" / "projects").symlink_to(workspace)
    _GlobalSpecCache.clear()
    here = build_spec_id("build", workspace / "Inputs" / "build.pyt")
    _GlobalSpecCache.clear()
    there = build_spec_id("build", tmp_path / "container" / "projects" / "Inputs" / "build.pyt")
    assert here == there

    # a directory named .canary that is not a workspace is no anchor
    (workspace / ".canary" / "WORKSPACE.TAG").unlink()
    _GlobalSpecCache.clear()
    here = build_spec_id("build", workspace / "Inputs" / "build.pyt")
    _GlobalSpecCache.clear()
    there = build_spec_id("build", tmp_path / "container" / "projects" / "Inputs" / "build.pyt")
    assert here != there


def test_build_spec_id_anchors_at_outermost_marker(tmp_path, monkeypatch):
    """A checkout nested in another anchors at the outer one."""
    from _canary.core.jobspec import _GlobalSpecCache

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / ".git").mkdir()
    inner = tmp_path / "vendor" / "lib"
    inner.mkdir(parents=True)
    (inner / ".hg").mkdir()
    f = inner / "test_x.py"
    f.write_text("# test")
    _GlobalSpecCache.clear()
    assert _GlobalSpecCache._compute_repo_root(f) == tmp_path


def test_build_spec_id_nested_checkouts_with_same_relative_path_differ(tmp_path, monkeypatch):
    """A ``repo`` workspace whose nested project holds an overlay at the outer project's path."""
    from _canary.core.jobspec import _GlobalSpecCache
    from _canary.core.jobspec import build_spec_id

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = tmp_path / "tests"
    (ws / ".repo").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "nested" / ".git").mkdir(parents=True)
    outer = ws / "suite" / "test_x.py"
    overlay = ws / "nested" / "suite" / "test_x.py"
    for f in (outer, overlay):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("# test")
    _GlobalSpecCache.clear()
    assert build_spec_id("fam", outer) != build_spec_id("fam", overlay)


def test_build_spec_id_outer_anchor_stops_below_home(tmp_path, monkeypatch):
    """A checkout of ``$HOME`` itself (dotfiles) does not anchor checkouts inside it."""
    from _canary.core.jobspec import _GlobalSpecCache

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    (home / ".git").mkdir(parents=True)
    repo = home / "src" / "proj"
    (repo / ".git").mkdir(parents=True)
    f = repo / "test_x.py"
    f.write_text("# test")
    bare = home / "scratch" / "test_y.py"
    bare.parent.mkdir()
    bare.write_text("# test")
    _GlobalSpecCache.clear()
    assert _GlobalSpecCache._compute_repo_root(f) == repo
    # With no checkout below $HOME, the nearest anchor is still used, even $HOME itself.
    assert _GlobalSpecCache._compute_repo_root(bare) == home


def test_build_spec_id_outer_anchor_stops_at_mount_point(tmp_path, monkeypatch):
    from _canary.core.jobspec import _GlobalSpecCache

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / ".git").mkdir()
    mnt = tmp_path / "mnt"
    (mnt / ".git").mkdir(parents=True)
    f = mnt / "test_x.py"
    f.write_text("# test")
    real_is_mount = _GlobalSpecCache._is_mount
    monkeypatch.setattr(
        _GlobalSpecCache, "_is_mount", classmethod(lambda cls, d: d == mnt or real_is_mount(d))
    )
    _GlobalSpecCache.clear()
    assert _GlobalSpecCache._compute_repo_root(f) == mnt


def test_spec_cache_is_mount_agrees_with_ismount(tmp_path):
    import os

    from _canary.core.jobspec import _GlobalSpecCache

    (tmp_path / "d").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "d", target_is_directory=True)
    _GlobalSpecCache.clear()
    dirs = [Path("/"), Path("/proc"), Path("/dev"), tmp_path, tmp_path / "d", tmp_path / "link"]
    for d in dirs + [tmp_path / "missing"]:
        assert _GlobalSpecCache._is_mount(d) == os.path.ismount(d), d


def test_jobspec_options_change_id_only_when_non_empty(repo: Path):
    def spec(**kw):
        return JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), **kw)

    assert spec().id == spec(options=None).id == spec(options=[]).id
    assert spec(options=["dbg"]).id != spec().id
    # order and duplicates do not matter
    assert spec(options=["b", "a", "a"]).id == spec(options=["a", "b"]).id
    assert spec(options=["b", "a"]).options == ["a", "b"]


def test_jobspec_options_do_not_collide_with_parameter_named_options(repo: Path):
    a = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), options=["dbg"])
    b = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), parameters={"options": "dbg"})
    assert a.id != b.id


def test_jobspec_ir_options_carry_through_finalize(repo: Path):
    from _canary.core.jobspec_ir import JobSpecIR

    ir = JobSpecIR(file_root=repo, file_path=Path("suite/test_x.py"), options=["dbg"])
    plain = JobSpecIR(file_root=repo, file_path=Path("suite/test_x.py"))
    assert ir.id != plain.id
    spec = ir.finalize(lookup={})
    assert spec.id == ir.id
    assert spec.options == ["dbg"]
    # a JobSpec built directly from the same inputs agrees with the IR
    direct = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), options=["dbg"])
    assert direct.id == ir.id


def test_jobspec_options_roundtrip_and_legacy_blob(repo: Path):
    spec = JobSpec(file_root=repo, file_path=Path("suite/test_x.py"), options=["dbg"])
    out = json.loads(json.dumps(spec))
    assert out.options == ["dbg"]
    assert out.id == spec.id

    legacy = spec.__serialize__()
    legacy.pop("options")
    old = JobSpec.__deserialize__(dict(legacy))
    assert old.options is None
    assert old.id == spec.id  # stored IDs are never recomputed


def test_a_short_id_keeps_a_batch_ids_backend():
    digest = "3f2a91c" + "0" * 57
    assert short_id(digest) == "3f2a91c"
    assert short_id(f"slurm-{digest}") == "slurm-3f2a91c"
    assert short_id(f"flux.sh-{digest}") == "flux.sh-3f2a91c"
    # Not <name>-<sha256>: an old batch's uuid, or a spec's own id.
    assert short_id("585cc3b1-5497-4cc5-aa3e-d62bb71fa615") == "585cc3b"
    assert short_id("my-test") == "my-test"


def test_rich_display_name_shows_brackets_as_written(tmp_path):
    from rich.text import Text

    spec = JobSpec(
        file_root=tmp_path,
        file_path=Path("[dir]/t.pyt"),
        id="c" * 64,
        family="t[x]",
        parameters={"grid": "[1,2]"},
    )
    shown = Text.from_markup(spec.display_name(style="rich", resolve=True)).plain
    assert shown == "[dir]/t[x].grid=[1,2]"
