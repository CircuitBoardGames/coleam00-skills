"""build-dark-factory's gate.sh holds the auto-merge of a PR built on a recorded assumption, on both backends.

Ticket CircuitBoardGames/coleam00-skills#29: run-workflow.sh records assumptions at
.factory/assumptions/$ISSUE_ID.txt, and on the GitHub backend ISSUE_ID is `issue-<n>`. gate.sh looked for
`gh:pr:<n>.txt` and then `gh-issue-<n>.txt`, found neither, and auto-merged. These run the real gate.sh in a
scratch repo with state.py, config.sh and merge.sh stubbed."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

FACTORY = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/runner/factory"

CONFIG = """
FACTORY_REQUIRED_MARKERS="SUITE_RAN"
FACTORY_E2E_FLOOR_FILE=".no-floor.json"
FACTORY_E2E_FLOOR_KEY="steps"
FACTORY_AUTONOMY="${FACTORY_AUTONOMY-3}"
factory_notify() { echo "notified: $*"; }
"""

# `get` answers like gh_backend.cmd_get / the file backend: the PR is validating and names its issue.
STATE = """
import sys
cmd, target = sys.argv[1], sys.argv[2]
if cmd == "get":
    print("state=validating")
    print("issue=" + {issue!r})
elif cmd == "comment":
    sys.stdin.read()
"""


# A transient failure: the first `get` answers, every later one fails (an API error, a rate limit).
STATE_FLAKY = """
import os, sys
cmd, target = sys.argv[1], sys.argv[2]
if cmd == "get":
    if os.path.exists(".got"):
        sys.exit(1)
    open(".got", "w").close()
    print("state=validating")
    print("issue=" + {issue!r})
elif cmd == "comment":
    sys.stdin.read()
"""


def _gate(tmp_path, pr, issue, assumption_key, state=STATE, chmod_assumption=None):
    repo = tmp_path / "repo"
    (repo / "factory").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for name in ("gate.sh", "holds.sh", "git.sh", "safegit.py", "jail.py"):
        if (FACTORY / name).exists():        # holds.sh came with coleam00-skills#69
            shutil.copy(FACTORY / name, repo / "factory" / name)
    (repo / "factory/config.sh").write_text(CONFIG, encoding="utf-8")
    (repo / "factory/state.py").write_text(state.format(issue=issue), encoding="utf-8")
    (repo / "factory/merge.sh").write_text('echo "$1" > .merged\n', encoding="utf-8")
    if assumption_key:
        (repo / ".factory/assumptions").mkdir(parents=True)
        (repo / f".factory/assumptions/{assumption_key}.txt").write_text(
            "The multiplier is 1.5; the PRD left it open.\n", encoding="utf-8")
        if chmod_assumption is not None:
            (repo / f".factory/assumptions/{assumption_key}.txt").chmod(chmod_assumption)
    (tmp_path / "gate.log").write_text("SUITE_RAN\nRUNNER_GATE_EXIT=0\n", encoding="utf-8")
    (tmp_path / "verdict.json").write_text('{"verdict": "approve", "summary": "ok"}', encoding="utf-8")
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    env = {**os.environ, "PATH": f"{shim}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run(["bash", "factory/gate.sh", pr, str(tmp_path / "gate.log"), str(tmp_path / "verdict.json"),
                        "0" * 40],
                       cwd=repo, env=env, capture_output=True, text=True, timeout=60)
    return r, (repo / ".merged").exists()


def _writer_key_on_github(n):
    """The key run-workflow.sh writes under for gh:issue:<n>, read from the script rather than restated."""
    src = (FACTORY / "run-workflow.sh").read_text(encoding="utf-8")
    assert 'cp "$RUNDIR/ASSUMPTIONS" ".factory/assumptions/$ISSUE_ID.txt"' in src
    m = re.search(r'if \[ "\$GH" -eq 1 \]; then\n\s*ISSUE_NUM="\$\{TARGET##\*:\}"\n\s*ISSUE_ID="([^"]*)"', src)
    assert m, "run-workflow.sh no longer derives ISSUE_ID where this test expects"
    return m.group(1).replace("$ISSUE_NUM", str(n))


def test_an_assumption_recorded_for_a_github_issue_holds_its_prs_merge(tmp_path):
    r, merged = _gate(tmp_path, "gh:pr:7", "gh:issue:3", _writer_key_on_github(3))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "GATE_PASS_HELD" in r.stdout and "a recorded assumption" in r.stdout, r.stdout + r.stderr
    assert not merged, "gate.sh auto-merged a PR whose issue has a recorded assumption"


def test_an_assumption_recorded_for_a_file_backend_issue_holds_its_prs_merge__control(tmp_path):
    """PASSES ON BASE: the file backend's PR record shares the issue's basename, so the primary key matched."""
    r, merged = _gate(tmp_path, ".factory/prs/0003-widget.md", "issues/0003-widget.md", "0003-widget")
    assert "GATE_PASS_HELD" in r.stdout and "a recorded assumption" in r.stdout, r.stdout + r.stderr
    assert not merged


def test_a_github_pr_with_no_assumption_still_auto_merges__control(tmp_path):
    """PASSES ON BASE: without an assumption file the gate reaches merge.sh, so the hold above is not vacuous."""
    r, merged = _gate(tmp_path, "gh:pr:7", "gh:issue:3", None)
    assert "GATE_PASS pr=gh:pr:7" in r.stdout, r.stdout + r.stderr
    assert merged


def test_a_pr_that_names_no_issue_is_held_while_an_assumption_is_on_file(tmp_path):
    """Fail closed: `get` answering `issue=` (a PR body that lost `Closes #N`) is not "no assumption"."""
    r, merged = _gate(tmp_path, "gh:pr:7", "", _writer_key_on_github(3))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "GATE_PASS_HELD" in r.stdout and "cannot be matched to this PR" in r.stdout, r.stdout + r.stderr
    assert not merged, "gate.sh auto-merged a PR with no issue while an assumption was on file"


def test_a_failed_second_lookup_does_not_lose_the_issue(tmp_path):
    """The gate reads the PR record once; a `get` that fails after the precondition must not drop the hold.

    PASSES ON BASE: the single read came with #29. The reason is matched whole because a lost issue is held as
    well, for "a recorded assumption cannot be ruled out", and that text kept this green with the read undone (#69)."""
    r, merged = _gate(tmp_path, "gh:pr:7", "gh:issue:3", _writer_key_on_github(3), state=STATE_FLAKY)
    assert "auto-merge held: a recorded assumption)" in r.stdout, r.stdout + r.stderr
    assert not merged, "gate.sh auto-merged because its second read of the PR record failed"


def test_a_github_pr_that_names_no_issue_with_no_assumptions_still_auto_merges__control(tmp_path):
    """PASSES ON BASE: the fail-closed hold above fires only when an assumption is on file."""
    r, merged = _gate(tmp_path, "gh:pr:7", "", None)
    assert "GATE_PASS pr=gh:pr:7" in r.stdout, r.stdout + r.stderr
    assert merged


@pytest.mark.parametrize("dial", ["0", "2", "", "three"])
def test_below_autonomy_3_the_gate_records_the_pass_and_does_not_merge(tmp_path, monkeypatch, dial):
    """config.sh gives merging to level 3; only orchestrator.sh asked, and the gate merged at any level."""
    monkeypatch.setenv("FACTORY_AUTONOMY", dial)
    r, merged = _gate(tmp_path, "gh:pr:7", "gh:issue:3", None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "GATE_PASS pr=gh:pr:7" in r.stdout and "merging needs 3" in r.stdout, r.stdout + r.stderr
    assert not merged, f"gate.sh merged at FACTORY_AUTONOMY={dial!r}"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_an_unreadable_assumption_blocks_the_gate_loudly(tmp_path):
    """Not a silent `set -e` death after `cat:`: a GATE_FAIL a human is told about, and no merge."""
    key = _writer_key_on_github(3)
    r, merged = _gate(tmp_path, "gh:pr:7", "gh:issue:3", key, chmod_assumption=0)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "GATE_FAIL: cannot read the recorded assumptions" in r.stderr, r.stdout + r.stderr
    assert not merged
