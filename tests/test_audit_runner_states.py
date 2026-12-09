"""build-dark-factory's _audit_runner reads the audited factory's TRANSITIONS table as data.

Ticket CircuitBoardGames/coleam00-skills#26: audit_states() regex-extracted the TRANSITIONS block from
<repo>/factory/state.py and exec()'d it. With --repo that file is the audited repo's, not the skill's
template, and a dict literal evaluates every value expression in it, so the audit ran the repo's code."""
import importlib.util
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory"
_spec = importlib.util.spec_from_file_location("bdf_audit_runner", SKILL / "scripts/_audit_runner.py")
runner_audit = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = runner_audit
_spec.loader.exec_module(runner_audit)


def _audit_states(run):
    runner_audit.FINDINGS.clear()
    runner_audit.CHECKED.clear()
    runner_audit.audit_states(run)
    return list(runner_audit.FINDINGS), list(runner_audit.CHECKED)


def test_a_transitions_table_with_code_in_it_is_not_executed(tmp_path):
    marker = tmp_path / "ran"
    (tmp_path / "state.py").write_text(
        "TRANSITIONS = {\n"
        f"    \"untriaged\": __import__('pathlib').Path({str(marker)!r}).touch() or set(),\n"
        "}\n", encoding="utf-8")
    findings, _ = _audit_states(tmp_path)
    assert not marker.exists(), "audit_states executed code from the audited state.py"
    assert any("not a plain table" in f for f in findings), findings


def test_the_shipped_template_table_is_still_read_and_audited__control():
    """PASSES ON BASE: the template's table (set literals and an empty set()) audits clean either way."""
    findings, checked = _audit_states(SKILL / "templates/runner/factory")
    assert not [f for f in findings if f.startswith("states:")], findings
    assert any(c.startswith("states:") for c in checked), checked
