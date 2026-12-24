"""build-dark-factory: the tripwire finds a builder's artifact wherever it lies in the validator's tree.

Tickets CircuitBoardGames/coleam00-skills#39 and #57. Its catch-all patterns went through `glob`, which skips every
hidden directory, and `.claude/` and `.factory/` are where plans and reports are written. The findings of an earlier
validation, which .gitignore says must never reach a branch, were on no list at all."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

TRIPWIRE = Path(__file__).resolve().parents[1] / \
    ".claude/skills/build-dark-factory/templates/runner/factory/tripwire.py"


def _trip(tree, *names):
    for name in names:
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text("text\n")
    r = subprocess.run([sys.executable, str(TRIPWIRE), str(tree)], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


@pytest.mark.parametrize("name", [
    ".claude/notes/design-plan.md", ".claude/stray-plan.md", ".claude/notes/implementation-report.md",
    ".factory/runs/a/implementation-report.md", ".factory/runs/a/sub/plan.md", ".factory/runs/a/nodes/plan.json",
    ".hidden/x-plan.md", "docs/Feature-PLAN.md", ".factory/findings/gh-pr-4.json"])
def test_an_artifact_trips_it_in_any_directory(tmp_path, name):
    rc, out = _trip(tmp_path, name)
    assert rc == 1 and f"builder artifact in the validator's tree: {name}\n" in out and "CLEAR" not in out, out


@pytest.mark.parametrize("name", [
    ".claude/plans/a.md", ".claude/reports/r.md", ".claude/code-reviews/c.md", ".factory/runs/a/plan.md",
    "docs/feature-plan.md", "implementation-report-2.md"])
def test_what_it_found_before_it_still_finds__control(tmp_path, name):
    """PASSES ON BASE: the old patterns, now matched another way."""
    rc, out = _trip(tmp_path, name)
    assert rc == 1 and name in out, out


def test_a_clean_tree_is_clear__control(tmp_path):
    """PASSES ON BASE: a project's own files, and what keeps an empty directory in git, are no artifacts."""
    rc, out = _trip(tmp_path, "docs/plan.md", "src/report.md", ".claude/skills/x/SKILL.md", ".claude/plans/.gitkeep",
                    ".factory/runs/.gitignore", ".factory/prs/1.md")
    assert rc == 0 and "TRIPWIRE_CLEAR" in out, out


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 directory")
def test_a_directory_it_cannot_read_is_not_clear(tmp_path):
    (tmp_path / "locked").mkdir()
    (tmp_path / "locked").chmod(0)
    try:
        rc, out = _trip(tmp_path)
    finally:
        (tmp_path / "locked").chmod(0o700)
    assert rc == 2 and "TRIPWIRE_ERROR" in out, out
