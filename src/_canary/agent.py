# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Install Canary's skills and agent guidance into a repository: ``canary install-skills``."""

import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from .util.query_data import iter_skill_objects
from .util.query_data import skill_to_markdown

BEGIN = "<!-- BEGIN CANARY GUIDANCE -->"
END = "<!-- END CANARY GUIDANCE -->"

CORE_SKILLS = (
    "canary-test-authoring",
    "canary-dev-testpaths",
    "canary-run-debug",
    "canary-workflows-results",
    "canary-extension-development",
)

_TEMPLATE_TOKEN_RE = re.compile(r"@@[A-Z0-9_]+@@")


@dataclass(frozen=True)
class Layout:
    guidance: Path
    skills: Path
    title: str


LAYOUTS: dict[str, Layout] = {
    "claude": Layout(Path("CLAUDE.md"), Path(".claude/skills"), "Canary Guidance for Claude Code"),
    "opencode": Layout(Path("AGENTS.md"), Path(".opencode/skills"), "Canary Guidance"),
    "generic": Layout(Path("AGENTS.md"), Path(".agents/skills"), "Canary Guidance"),
}

#: The layouts ``canary install-skills`` writes.
TARGETS = tuple(LAYOUTS)


def install_skills(targets: list[str], root: Path = Path(".")) -> list[Path]:
    """Write each target's skill files and refresh the Canary block in its guidance file.

    Returns the paths written, relative to *root*.
    """
    skills = curated_skills()
    written: list[Path] = []
    for target in dict.fromkeys(targets):
        layout = LAYOUTS[target]
        for skill in skills:
            path = layout.skills / skill["name"] / "SKILL.md"
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(skill_to_markdown(skill), encoding="utf-8")
            written.append(path)
    for guidance in dict.fromkeys(LAYOUTS[target].guidance for target in targets):
        refresh_guidance(root / guidance, render_guidance(guidance, root))
        written.append(guidance)
    return written


def curated_skills() -> list[dict[str, Any]]:
    from .app.learn import build_skills_tree

    return [
        skill for _, skill in sorted(iter_skill_objects(build_skills_tree()), key=lambda x: x[0])
    ]


def render_guidance(guidance: Path, root: Path = Path(".")) -> str:
    """Render the fenced Canary block for *guidance* (``CLAUDE.md`` or ``AGENTS.md``).

    An ``AGENTS.md`` block names every Canary skills directory present under *root*, so
    installing the ``opencode`` and ``generic`` layouts one after the other keeps both.
    """
    layouts = [layout for layout in LAYOUTS.values() if layout.guidance == guidance]
    dirs = [layout.skills for layout in layouts if (root / layout.skills / CORE_SKILLS[0]).is_dir()]
    dirs = dirs or [layouts[0].skills]
    where = " and ".join(f"`{d}/`" for d in dirs)
    location = f"Canary skills are installed under {where}, one `<skill-name>/SKILL.md` each."
    if guidance.name == "AGENTS.md":
        location += " When a task matches a skill below, read its `SKILL.md` before starting."
    text = render_template(
        "guidance.md.in",
        {
            "TITLE": layouts[0].title,
            "SKILLS_LOCATION": location,
            "CORE_BOOTSTRAP_SKILLS": "\n".join(f"- `{name}`" for name in CORE_SKILLS),
            "SKILL_MAP": "\n".join(
                f"- `{s['name']}`: {s['description']}" for s in curated_skills()
            ),
        },
    )
    return f"{BEGIN}\n{text}{END}\n"


def refresh_guidance(path: Path, block: str) -> None:
    """Replace the Canary block in *path*, append it if absent, or create the file."""
    if not path.exists():
        path.write_text(block, encoding="utf-8")
        return
    existing = path.read_text(encoding="utf-8")
    start = existing.find(BEGIN)
    end = existing.find(END, start + 1) if start != -1 else -1
    if start != -1 and end != -1:
        block_end = end + len(END)
        while block_end < len(existing) and existing[block_end] in " \t":
            block_end += 1
        if block_end < len(existing) and existing[block_end] == "\n":
            block_end += 1
        updated = existing[:start] + block + existing[block_end:]
    else:
        separator = "" if existing.endswith("\n") or not existing else "\n"
        updated = f"{existing}{separator}\n{block}" if existing else block
    path.write_text(updated, encoding="utf-8")


def render_template(name: str, replacements: dict[str, str]) -> str:
    template = resources.files("canary.data").joinpath("agent", name).read_text(encoding="utf-8")
    for key, value in replacements.items():
        template = template.replace(f"@@{key}@@", value)
    if remaining := sorted(set(_TEMPLATE_TOKEN_RE.findall(template))):
        raise ValueError(f"Unresolved agent template token(s) in {name}: {', '.join(remaining)}")
    return template if template.endswith("\n") else template + "\n"
