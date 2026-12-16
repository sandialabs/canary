# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary status``'s failure summary: its text is shown as text, its hints aligned."""

from _canary.testing import CanaryCommand

FAILING = """\
import sys
def test():
    print("[red]not a style[/red]")
    raise SystemExit("[bold]boom[/bold] in [x]")
if __name__ == "__main__":
    sys.exit(test())
"""


def test_the_failure_summary_shows_names_and_reasons_as_text_with_aligned_hints(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "f.pyt").write_text(FAILING)
    CanaryCommand("run")(".", check=False, capture_output=True, text=True)
    cp = CanaryCommand("status")("--group", check=False, capture_output=True, text=True)
    out = cp.stdout + cp.stderr
    summary = out[out.index("Failure summary") :].splitlines()
    assert "[FAILED:1] f" in summary[1], summary  # text, not markup
    hints = [line for line in summary if line.startswith("  T")]
    assert [h.split(":")[0].strip() for h in hints] == [
        "Triage first",
        "To view a job's output",
        "To rerun failures",
    ]
    columns = {line.index("canary") for line in hints}
    assert len(columns) == 1, hints
