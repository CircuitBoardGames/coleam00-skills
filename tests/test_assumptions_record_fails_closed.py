"""build-dark-factory: run-workflow.sh stops the build when it cannot record the plan's assumptions.

Ticket CircuitBoardGames/coleam00-skills#29: `.factory/assumptions/<issue>.txt` is the only thing gate.sh
and merge.sh hold a merge on. The writer copied it with `2>/dev/null || true` and then logged that the merge
would be held, so a failed copy let the PR auto-merge under a log that said otherwise. These run the real
run-workflow.sh implement-issue on the file backend with a stub agent whose plan node records an assumption."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/runner/factory"
ISSUE = "issues/0003-widget.md"
RECORD = ".factory/assumptions/0003-widget.txt"

GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

# The agent: prints a result, and the plan node writes ASSUMPTIONS into the run directory its prompt names.
# No node edits a file, so the lap ends at the empty-diff escalation after the assumptions block.
AGENT = """#!/usr/bin/env python3
import sys
if sys.argv[1:] == ["--version"]:
    sys.exit(print("2.1.357 (Claude Code)"))
prompt = sys.argv[sys.argv.index("-p") + 1]
if prompt.startswith("NODE plan "):
    rundir = prompt.split()[2]
    open(rundir + "/ASSUMPTIONS", "w").write("The multiplier is 1.5; the PRD left it open.\\n")
print('{"type": "result", "subtype": "success", "is_error": false, "result": "ok"}')
"""


def _run(tmp_path, block_record=False):
    repo = tmp_path / "repo"
    (repo / "factory/prompts").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for name in ("run-workflow.sh", "config.sh", "state.py", "gh_backend.py", "node_failure.py",
                 "isolation.py", "git.sh", "safegit.py", "jail.py"):
        shutil.copy(FACTORY / name, repo / "factory" / name)
    for node in ("prime", "plan", "implement"):
        (repo / f"factory/prompts/{node}.md").write_text(f"NODE {node} {{{{rundir}}}}\n", encoding="utf-8")
    (repo / "issues").mkdir()
    (repo / ISSUE).write_text("---\ntitle: widget\nstate: accepted\npriority: high\n---\n\nbody\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env\nsecrets.json\ncredentials.json\n.factory/\n.worktrees/\n",
                                     encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, env={**os.environ, **GIT_ID})
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True, env={**os.environ, **GIT_ID})
    if block_record:
        # The copy's destination cannot be written: a symlink into a directory that does not exist.
        (repo / ".factory/assumptions").mkdir(parents=True)
        (repo / RECORD).symlink_to(tmp_path / "gone" / "0003-widget.txt")
    shim = tmp_path / "bin"
    shim.mkdir()
    (tmp_path / "home").mkdir()
    (shim / "python").symlink_to(sys.executable)
    agent = shim / "agent"
    agent.write_text(AGENT, encoding="utf-8")
    agent.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    # A home of its own: CI's temp dir lies in the runner's home, where a node's shell would not see the shim.
    env.update(GIT_ID, HOME=str(tmp_path / "home"), PATH=f"{shim}{os.pathsep}{os.environ['PATH']}", FACTORY_BACKEND="files",
               FACTORY_AGENT=str(agent), FACTORY_LOCK_HELD=str(tmp_path / "held.lock"))
    r = subprocess.run(["bash", "factory/run-workflow.sh", "implement-issue", ISSUE], cwd=repo, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    return r, repo


def test_a_failed_assumptions_record_stops_the_build_and_does_not_claim_a_hold(tmp_path):
    r, repo = _run(tmp_path, block_record=True)
    out = r.stdout + r.stderr
    assert "NODE_OK plan" in out, out
    assert "the MERGE will be held" not in out, f"the runner claimed a hold it never recorded:\n{out}"
    assert "ESCALATE: could not record the plan's assumptions" in out, out
    assert r.returncode == 3, out


def test_a_recorded_assumption_is_on_file_and_logged__control(tmp_path):
    """PASSES ON BASE: the stub plan node's assumption reaches the writer, so the test above is not vacuous."""
    r, repo = _run(tmp_path)
    out = r.stdout + r.stderr
    assert "the MERGE will be held" in out, out
    assert (repo / RECORD).read_text(encoding="utf-8").startswith("The multiplier is 1.5"), out
