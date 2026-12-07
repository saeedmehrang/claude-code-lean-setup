"""Keep the always-loaded context small.

CLAUDE.md is sent with every turn of every session, so it is capped; detail
belongs in `.claude/rules/*.md`, which load only for matching paths. Run in a
project that adopted this blueprint, it checks the project's own CLAUDE.md;
in the blueprint itself, it checks the template.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLAUDE_MD = ROOT / "CLAUDE.md" if (ROOT / "CLAUDE.md").exists() else ROOT / "templates" / "CLAUDE.md"
RULES = sorted((ROOT / ".claude" / "rules").glob("*.md"))

ROOT_CAP = 16 * 1024
NESTED_CAP = 8 * 1024


def test_root_claude_md_is_under_its_cap() -> None:
    size = len(CLAUDE_MD.read_bytes())
    assert size <= ROOT_CAP, f"{CLAUDE_MD} is {size} B; move detail to .claude/rules/"


def _paths(rule: Path) -> list[str]:
    text = rule.read_text()
    if not text.startswith("---\n"):
        return []
    front = text.split("---\n", 2)[1]
    return re.findall(r'^\s*-\s*"?([^"\n]+)"?\s*$', front.split("paths:", 1)[1], re.M) if "paths:" in front else []


@pytest.mark.parametrize("rule", RULES, ids=lambda p: p.name)
def test_every_rule_file_is_path_scoped(rule: Path) -> None:
    """A rule file without `paths:` loads at launch and undoes the saving."""
    assert _paths(rule), f"{rule.name} has no paths: globs"


def test_every_file_the_read_table_names_exists() -> None:
    text = CLAUDE_MD.read_text()
    named = re.findall(r"\|\s*`(\.claude/rules/[^`]+\.md)`\s*\|", text)
    for rel in named:
        assert (ROOT / rel).exists(), f"CLAUDE.md names a missing file: {rel}"


def test_nested_claude_md_files_stay_small() -> None:
    for path in ROOT.rglob("CLAUDE.md"):
        if path == CLAUDE_MD or ".git" in path.parts or "templates" in path.parts:
            continue
        assert len(path.read_bytes()) <= NESTED_CAP, path
