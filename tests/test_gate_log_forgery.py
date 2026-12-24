"""build-dark-factory: text the code under test prints does not stand in for a check that ran.

Ticket CircuitBoardGames/coleam00-skills#34: gate.sh looked for its markers anywhere in the gate log and took the
last value of a count. The log also holds the guard's list of the branch's file names and what the app prints, so
`E2E_PASSED steps=999` on the way out beat the harness's own count, and a gate that printed its markers and then
exited non-zero was green."""
import pytest
from test_a_hold_outlives_the_tick import held  # noqa: F401
from test_holdout_isolation import _bwrap, needs_bwrap, repo  # noqa: F401

E2E = "SUITE_RAN\nE2E_PASSED steps=2\n"
MUTATIONS = "SUITE_RAN\nMUTATIONS_TOTAL=4\nMUTATIONS_CAUGHT=1\n"


@pytest.mark.parametrize("log, says", [
    ("  ok     SUITE_RAN.txt\n", "required marker(s) absent from the run log: SUITE_RAN"),
    (E2E + "E2E_PASSED steps=999\n", "more than one value for 'E2E_PASSED steps': 2 999"),
    (E2E + "the app: E2E_PASSED steps=999\n", "asserted only 2 of 5 steps"),
    (MUTATIONS + "MUTATIONS_CAUGHT=4\n", "more than one value for 'MUTATIONS_CAUGHT': 1 4"),
    (MUTATIONS + "MUTATIONS_TOTAL=1\n", "more than one value for 'MUTATIONS_TOTAL': 1 4")],
    ids=["file-name", "later-count", "count-in-a-line", "caught", "total"])
def test_a_marker_the_app_printed_does_not_pass_the_gate(held, log, says):  # noqa: F811
    held.write(".factory/locks/floor.json", '{"e2e_steps_asserted": 5}')
    rc, out = held.gate(log)
    assert rc == 1 and "GATE_FAIL" in out and says in out, out
    assert not held.merged(), out


@pytest.mark.parametrize("log", [
    "  SUITE_RAN\nE2E_PASSED steps=5\n", "SUITE_RAN\nE2E_PASSED steps=5\nE2E_PASSED steps=5\n",
    "SUITE_RAN\nE2E_PASSED steps=11\nMUTATIONS_TOTAL=4\nMUTATIONS_CAUGHT=4\n"])
def test_an_honest_log_still_passes__control(held, log):  # noqa: F811
    """PASSES ON BASE: an indented marker, a count printed twice and a full log were fine and stay fine."""
    held.write(".factory/locks/floor.json", '{"e2e_steps_asserted": 5}')
    rc, out = held.gate(log)
    assert rc == 0 and held.merged(), out


def _isolated(r, code):
    r.scenarios()
    (r.root / "harness/ci.py").write_text(code)
    return r.isolation("gate", ".", "--", "python", "harness/ci.py")


@needs_bwrap
def test_a_gate_that_exits_red_without_naming_a_step_is_red_in_the_log(repo):  # noqa: F811
    rc, out = _isolated(repo, "print('APP_STARTED\\nE2E_PASSED steps=9\\nGATE_OK')\nraise SystemExit(3)\n")
    assert rc == 3 and "exited 3 and named no step\nGATE_FAILED: exit_status\n" in out, out


@needs_bwrap
def test_a_step_the_gate_named_is_the_one_reported__control(repo):  # noqa: F811
    """PASSES ON BASE: gate.sh reports the last GATE_FAILED, so the exit status must not be added after a name."""
    rc, out = _isolated(repo, "print('GATE_FAILED: unit')\nraise SystemExit(1)\n")
    assert rc == 1 and out.count("GATE_FAILED") == 1, out


@needs_bwrap
def test_the_guards_marker_is_not_the_harnesss_to_print(repo):  # noqa: F811
    rc, out = _isolated(repo, "print('PROTECTED_OK')\nprint('GATE_OK')\n")
    assert rc == 0 and "GATE_OK" in out and "PROTECTED_OK" not in out, out


@needs_bwrap
def test_the_holdouts_marker_starts_a_line_whatever_was_printed_before_it(repo):  # noqa: F811
    rc, out = _isolated(repo, "print('GATE_OK', end='')\n")
    assert rc == 0 and "GATE_OK\nRUNNER_GATE_EXIT=0\nHOLDOUT_PASSED scenarios=1 assertions=2\n" in out, out
