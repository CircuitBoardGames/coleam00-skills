"""build-dark-factory's _test_audit_runner breaks a copy of the skill once per audit and requires a finding.

Ticket CircuitBoardGames/coleam00-skills#49: its root was a path on one Windows machine, so everywhere else it
stopped before the first case and none of the audits was tested. Running it here keeps it running."""
import shutil
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory"


def _run(skill: Path):
    return subprocess.run([sys.executable, str(skill / "scripts/_test_audit_runner.py")],
                          capture_output=True, text=True, errors="replace", timeout=600)


def test_every_audit_case_fires_on_the_shipped_skill():
    out = _run(SKILL)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "  MISSED=0  of " in out.stdout and "FIRED=0 " not in out.stdout, out.stdout


def test_a_wrong_root_is_an_error_that_names_it(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(SKILL / "scripts/_test_audit_runner.py", tmp_path / "scripts")
    out = _run(tmp_path)
    assert out.returncode == 2 and f"skill at {tmp_path.resolve()}" in out.stderr, out.stdout + out.stderr


def test_a_dead_audit_is_missed_even_when_another_one_has_a_finding(tmp_path):
    """The jargon case looked for words that only the always-printed `ok` line has, so any finding at all
    counted as its own."""
    skill = tmp_path / "skill"
    shutil.copytree(SKILL, skill, ignore=shutil.ignore_patterns("__pycache__"))
    audit = skill / "scripts/_audit_runner.py"
    text = audit.read_text(encoding="utf-8")
    assert text.count("if term in low:") == 1
    audit.write_text(text.replace("if term in low:", "if False:"), encoding="utf-8")
    with (skill / "SKILL.md").open("a", encoding="utf-8") as f:
        f.write("\nThis takes about three days.\n")
    out = _run(skill)
    assert out.returncode == 1 and "MISSED jargon back in a question" in out.stdout, out.stdout + out.stderr
