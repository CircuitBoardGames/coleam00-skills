"""build-dark-factory: a PR whose merge the gate held stays unmerged until a human lets it go.

Ticket CircuitBoardGames/coleam00-skills#69, left by the fix of #29. A hold for an uncalibrated threshold was a line
in the gate's output and nothing else, so the next orchestrator tick merged the PR. A hold for an assumption was
looked up by the PR record's `issue` field, which a model writes: `3` or `#3` for `0003-widget` found nothing and
merged. These run the real gate.sh, orchestrator.sh, merge.sh, state.py and guard.py on the file backend, on a branch
that really merges; only deploy.sh is a stub."""
import pytest
from test_holdout_isolation import AGENT, _bwrap, _git, needs_bwrap, repo  # noqa: F401

PR = ".factory/prs/0003-widget.md"
HOLD = ".factory/holds/0003-widget.txt"
ASSUMPTION = ".factory/assumptions/0003-widget.txt"
CLEAN = "SUITE_RAN\n"
UNCALIBRATED = CLEAN + "BALANCE_UNCALIBRATED=1\n"


@pytest.fixture
def held(repo):  # noqa: F811
    """A branch with one new file, its issue, and what the tests do with them."""
    (repo.root / "factory/deploy.sh").write_text('echo "DEPLOY_STUB"\n')
    (repo.root / "issues/0003-widget.md").write_text("---\ntitle: widget\nstate: in-progress\npriority: high\n---\n\nb\n")
    repo.commit("issue")
    _git(repo.root, "checkout", "-q", "-b", "factory/0003-widget")
    (repo.root / "widget.py").write_text("MULTIPLIER = 1.5\n")
    repo.commit("widget")
    _git(repo.root, "checkout", "-q", "main")
    repo.env.update(FACTORY_AUTONOMY="3", FACTORY_REQUIRED_MARKERS="SUITE_RAN")

    def write(rel, text):
        (repo.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo.root / rel).write_text(text)

    def record(state, issue="issues/0003-widget.md", branch="factory/0003-widget", pr=PR):
        write(pr, f"---\nissue: {issue}\ntitle: widget\nstate: {state}\nbranch: {branch}\nattempts: 0\n---\n\nb\n")
        if state == "passed":
            validated(branch=branch, pr=pr)

    def validated(sha=None, branch="factory/0003-widget", pr=PR):
        sha = sha or _git(repo.root, "rev-parse", branch).strip()
        write(f".factory/validated/{pr.split('/')[-1][:-3]}.txt", sha + "\n")

    def gate(log, exit_line="RUNNER_GATE_EXIT=0\n"):
        record("validating")
        write(".factory/runs/t/gate.log", log + exit_line)
        write(".factory/runs/t/verdict.json", '{"verdict": "approve", "summary": "ok"}')
        return repo.sh("bash", "factory/gate.sh", PR, ".factory/runs/t/gate.log", ".factory/runs/t/verdict.json",
                       _git(repo.root, "rev-parse", "factory/0003-widget").strip())

    repo.write, repo.record, repo.gate, repo.validated = write, record, gate, validated
    repo.tick = lambda: repo.sh("bash", "factory/orchestrator.sh")[1]
    repo.merged = lambda: (repo.root / "widget.py").exists()
    return repo


def test_a_hold_for_an_uncalibrated_threshold_outlives_the_tick(held):
    rc, out = held.gate(UNCALIBRATED)
    assert rc == 0 and "GATE_PASS_HELD" in out and not held.merged(), out
    out = held.tick()
    assert f"MERGE {PR}" in out, out                  # the tick did reach the merge
    assert not held.merged(), f"the next tick merged a held PR:\n{out}"
    assert "MERGE_REFUSED: held by the gate: uncalibrated locks" in out and f"rm {HOLD}" in out, out


def test_a_clean_gate_merges__control(held):
    """PASSES ON BASE: with nothing to hold, the same gate merges the same branch."""
    rc, out = held.gate(CLEAN)
    assert rc == 0 and held.merged(), out


def test_the_factory_merges_once_a_human_has_deleted_the_hold(held):
    held.gate(UNCALIBRATED)
    (held.root / HOLD).unlink()
    out = held.tick()
    assert held.merged() and "DEPLOY_STUB" in out, out


def test_a_later_validation_with_nothing_to_hold_lifts_the_hold(held):
    held.write(HOLD, "uncalibrated locks\n")
    rc, out = held.gate(CLEAN)
    assert rc == 0 and held.merged() and not (held.root / HOLD).exists(), out


def test_a_hold_that_cannot_be_written_blocks_the_gate(held):
    held.write(".factory/holds", "not a directory\n")
    rc, out = held.gate(UNCALIBRATED)
    assert rc == 1 and "GATE_FAIL: the merge is held (uncalibrated locks)" in out, out
    assert "state: needs-human" in (held.root / PR).read_text(), "left where the next tick merges it"


@pytest.mark.parametrize("issue", ["0003", "3", "#3", "issues/other.md"])
def test_an_assumption_holds_whatever_the_record_calls_its_issue(held, issue):
    held.write(ASSUMPTION, "The multiplier is 1.5; the PRD left it open.\n")
    held.record("passed", issue=issue)
    out = held.tick()
    assert f"MERGE {PR}" in out and not held.merged(), out
    assert "held for a recorded assumption" in out and f"rm {ASSUMPTION}" in out, out


def test_an_assumption_is_found_by_the_branch_alone(held):
    held.write(ASSUMPTION, "The multiplier is 1.5.\n")
    held.record("passed", issue="#3", pr=".factory/prs/renamed.md")
    out = held.tick()
    assert "MERGE .factory/prs/renamed.md" in out and not held.merged(), out


def test_a_record_with_no_name_that_can_be_found_is_held_by_any_assumption(held):
    _git(held.root, "branch", "-m", "factory/0003-widget", "mine")
    held.write(ASSUMPTION, "The multiplier is 1.5.\n")
    held.record("passed", issue="#3", branch="mine", pr=".factory/prs/renamed.md")
    out = held.tick()
    assert "MERGE .factory/prs/renamed.md" in out and not held.merged(), out
    assert "cannot be ruled out" in out and f"rm {ASSUMPTION}" in out, out


def test_a_file_that_keeps_the_directory_is_not_an_assumption(held):
    held.write(".factory/assumptions/.gitkeep", "")
    held.record("passed", issue="")
    out = held.tick()
    assert held.merged(), out


def test_another_issues_assumption_does_not_hold_this_pr__control(held):
    """PASSES ON BASE: the wider lookup still looks for this PR's assumptions and nobody else's."""
    held.write(".factory/assumptions/0007-other.txt", "x\n")
    held.record("passed")
    out = held.tick()
    assert held.merged(), out


@needs_bwrap
@pytest.mark.parametrize("wrote, says", [
    ("state: passed", "says 'state: passed'"), ("state: merged", "says 'state: merged'")])
def test_the_node_that_writes_the_record_cannot_say_it_was_validated(repo, wrote, says):  # noqa: F811
    repo.agent.write_text(AGENT.replace("state: open", wrote))
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md")
    assert rc == 3 and "ESCALATE: the PR record at" in out and says in out, out


@needs_bwrap
def test_the_runner_writes_the_issue_and_the_branch_into_the_record(repo):  # noqa: F811
    repo.agent.write_text(AGENT.replace("issue: issues/0001-widget.md", "issue: issues/0002-widget.md")
                          .replace("branch: factory/0001-widget", "branch: main"))
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md")
    said = (repo.root / ".factory/prs/0001-widget.md").read_text()
    assert rc == 0 and "issue: issues/0001-widget.md\n" in said and "branch: factory/0001-widget\n" in said, out + said
