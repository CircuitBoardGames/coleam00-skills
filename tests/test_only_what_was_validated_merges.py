"""build-dark-factory: what the review of the #32-#39 and #51-#57 fixes found, each a way to an unattended merge.

A gate that exited non-zero was green when the app printed `GATE_FAILED: ` with no name. One NUL byte in the gate log
hid every value from grep. A commit pushed after the verdict merged. A dial that is not a number merged on the next
tick. These run the real scripts on the file backend; only deploy.sh, and the agent, are stubs."""
import sys

import pytest
from test_a_hold_outlives_the_tick import PR, held  # noqa: F401
from test_github_pr_is_what_was_checked import _merges, hub  # noqa: F401
from test_guard_sees_every_path import branch  # noqa: F401
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401

GREEN = "SUITE_RAN\nE2E_PASSED steps=5\n"


@needs_bwrap
@pytest.mark.parametrize("last", ["GATE_FAILED: ", "RUNNER_GATE_EXIT=0", "RUNNER_GATE_\\0EXIT=0", "x\\0"])
def test_the_tree_cannot_hide_or_forge_how_the_gate_ended(repo, last):  # noqa: F811
    repo.scenarios()
    (repo.root / "harness/ci.py").write_text(f"print('GATE_OK\\n{last}')\nraise SystemExit(3)\n")
    rc, out = repo.isolation("gate", ".", "--", "python", "harness/ci.py")
    said = [line for line in out.splitlines() if line.startswith("RUNNER_GATE_EXIT")]
    assert rc == 3 and said == ["RUNNER_GATE_EXIT=3"] and "\0" not in out, out


@pytest.mark.parametrize("end", ["GATE_FAILED: \nRUNNER_GATE_EXIT=1\n", "", "RUNNER_GATE_EXIT=0\nRUNNER_GATE_EXIT=1\n"],
                         ids=["unnamed-failure", "no-status", "two-statuses"])
def test_the_gate_requires_the_runners_word_that_its_command_ended_well(held, end):  # noqa: F811
    rc, out = held.gate(GREEN, exit_line=end)
    assert rc == 1 and "the gate's command did not end well" in out and not held.merged(), out


def test_a_nul_byte_in_the_log_hides_no_failure(held):  # noqa: F811
    rc, out = held.gate(GREEN + "\0\nGATE_FAILED: unit\n")
    assert rc == 1 and "stopped at the 'unit' step" in out and not held.merged(), out


def test_a_nul_byte_in_the_log_hides_no_hold(held):  # noqa: F811
    rc, out = held.gate(GREEN + "\0\nBALANCE_UNCALIBRATED=1\n")
    assert "GATE_PASS_HELD" in out and not held.merged(), out


def _push_more(r):
    _git(r.root, "checkout", "-q", "factory/0003-widget")
    (r.root / "late.py").write_text("late = 1\n")
    r.commit("late")
    _git(r.root, "checkout", "-q", "main")


def _state(r):
    return next(line for line in (r.root / PR).read_text().splitlines() if line.startswith("state:"))


def test_a_commit_pushed_after_the_verdict_goes_back_to_the_validator(held):  # noqa: F811
    held.record("passed")
    _push_more(held)
    out = held.tick()
    assert "what was validated is" in out and "REQUEUED" in out and not held.merged(), out
    assert _state(held) == "state: open", out


def test_a_commit_pushed_while_the_judge_ran_is_not_merged_by_the_gate(held):  # noqa: F811
    before = _git(held.root, "rev-parse", "factory/0003-widget").strip()
    _push_more(held)
    held.record("validating")
    held.write(".factory/runs/t/gate.log", GREEN + "RUNNER_GATE_EXIT=0\n")
    held.write(".factory/runs/t/verdict.json", '{"verdict": "approve", "summary": "ok"}')
    rc, out = held.sh("bash", "factory/gate.sh", PR, ".factory/runs/t/gate.log", ".factory/runs/t/verdict.json",
                      before)
    assert rc == 0 and "back in the queue" in out and not held.merged() and _state(held) == "state: open", out


def test_a_pr_with_no_record_of_a_validation_is_not_merged(held):  # noqa: F811
    held.record("passed")
    (held.root / ".factory/validated/0003-widget.txt").unlink()
    out = held.tick()
    assert "not recorded" in out and not held.merged() and _state(held) == "state: open", out


def test_on_github_only_the_validated_commit_is_merged(hub):  # noqa: F811
    hub.push("factory/issue-3")
    (hub.root / ".factory/validated/gh-pr-7.txt").write_text("0" * 40 + "\n")
    rc, out, calls = hub.merge()
    assert rc != 0 and "what was validated is 000" in out and not _merges(calls), out


@pytest.mark.parametrize("dial", ["off", "2.5", "three", "-1", "10"])
def test_a_dial_that_is_not_a_level_does_nothing(held, dial):  # noqa: F811
    held.record("passed")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY=dial)
    assert rc == 1 and "not a level from 0 to 5" in out and not held.merged(), out


def test_a_passed_pr_that_waits_for_a_human_does_not_stop_the_queue(held):  # noqa: F811
    held.record("passed")
    held.write("runner.sh", "exit 0\n")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="2", FACTORY_RUNNER="./runner.sh")
    assert rc == 0 and f"HOLD merge {PR}" in out and "DISPATCH implement-issue issues/0001-widget.md" in out, out
    assert not held.merged() and _state(held) == "state: passed", out


def test_a_human_is_told_when_a_passed_pr_waits_for_them(held):  # noqa: F811
    held.env.update(FACTORY_AUTONOMY="2")
    rc, out = held.gate(GREEN)
    assert rc == 0 and not held.merged() and "PASS, waiting for you" in (held.root / PR).read_text(), out


def test_a_plan_named_file_that_the_base_branch_has_is_no_artifact(repo):  # noqa: F811
    name = ".claude/commands/create-plan.md"
    (repo.root / name).parent.mkdir(parents=True, exist_ok=True)
    (repo.root / name).write_text("how to plan\n")
    _git(repo.root, "add", "-f", name)
    _git(repo.root, "commit", "-q", "-m", "command")
    _git(repo.root, "worktree", "add", "-q", "--detach", "wt", "main")

    def trip():
        return repo.sh(sys.executable, "factory/tripwire.py", "wt", "--base", "main")
    rc, out = trip()
    assert rc == 0 and "TRIPWIRE_CLEAR" in out, out
    (repo.root / "wt" / name).write_text("how this branch was built\n")
    assert trip()[0] == 1, "a file the branch changed counted as the base's"
    (repo.root / "wt" / name).write_text("how to plan\n")
    (repo.root / "wt/docs").mkdir(exist_ok=True)
    (repo.root / "wt/docs/x-plan.md").write_text("plan\n")
    rc, out = trip()
    assert rc == 1 and "docs/x-plan.md" in out and name not in out, out


@pytest.mark.parametrize("name", [".gitattributes", "src/.gitattributes"])
def test_a_branch_cannot_say_which_files_are_binary(branch, name):  # noqa: F811
    rc, out = branch.guard(lambda: branch.write(name, b"*.py binary\n"))
    assert rc == 1 and f"{name}: protected file" in out, out


def test_moving_a_large_binary_file_is_not_adding_one__control(branch):  # noqa: F811
    """PASSES ON BASE: it had no cap on binary files."""
    branch.write("app/blob.bin", b"\0" * 2_000_000)
    branch.commit("blob")
    rc, out = branch.guard(lambda: (branch.root / "app/blob.bin").rename(branch.root / "app/moved.bin"))
    assert rc == 0 and "PROTECTED_OK" in out, out
