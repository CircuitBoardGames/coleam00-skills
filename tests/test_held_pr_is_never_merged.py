"""build-dark-factory: a PR held for a recorded assumption is not merged by the next orchestrator tick.

Ticket CircuitBoardGames/coleam00-skills#29, the route the first fix left open: gate.sh holds the merge and
records the PR as `passed`, and `state.py next` answers `merge` for every `passed` PR, so at
FACTORY_AUTONOMY>=3 the orchestrator ran merge.sh on it one tick later. merge.sh never looked at the
assumption. These run the real orchestrator.sh, state.py (file backend), merge.sh and guard.py at
FACTORY_AUTONOMY=3 on a scratch repo whose PR branch really merges; only deploy.sh is stubbed."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/runner/factory"
PR = ".factory/prs/0003-widget.md"
ISSUE = "issues/0003-widget.md"
BRANCH = "factory/0003-widget"

GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ID}).stdout.strip()


def _factory(tmp_path, issue=ISSUE, assumption=None):
    repo = tmp_path / "repo"
    (repo / "factory").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for name in ("orchestrator.sh", "merge.sh", "holds.sh", "state.py", "gh_backend.py", "guard.py", "config.sh",
                 "git.sh", "safegit.py", "jail.py"):
        if (FACTORY / name).exists():        # holds.sh came with coleam00-skills#69
            shutil.copy(FACTORY / name, repo / "factory" / name)
    (repo / "factory/deploy.sh").write_text('echo "DEPLOY_STUB"\n', encoding="utf-8")
    (repo / "issues").mkdir()
    (repo / ISSUE).write_text("---\ntitle: widget\nstate: in-progress\npriority: high\n---\n\nbody\n",
                              encoding="utf-8")
    (repo / ".factory/prs").mkdir(parents=True)
    (repo / PR).write_text(f"---\nid: 0003-widget\nissue: {issue}\ntitle: widget\nstate: passed\n"
                           f"branch: {BRANCH}\n---\n\nbody\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".factory/assumptions/\n.factory/locks-runtime/\n*.log\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", BRANCH)
    (repo / "src").mkdir()
    (repo / "src/widget.py").write_text("MULTIPLIER = 1.5\n", encoding="utf-8")
    _git(repo, "add", "src/widget.py")
    _git(repo, "commit", "-q", "-m", "widget")
    _git(repo, "checkout", "-q", "main")
    (repo / ".factory/validated").mkdir()
    (repo / ".factory/validated/0003-widget.txt").write_text(_git(repo, "rev-parse", BRANCH) + "\n", encoding="utf-8")
    if assumption:
        (repo / ".factory/assumptions").mkdir(parents=True)
        (repo / f".factory/assumptions/{assumption}.txt").write_text(
            "The multiplier is 1.5; the PRD left it open.\n", encoding="utf-8")
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    env.update(GIT_ID, PATH=f"{shim}{os.pathsep}{os.environ['PATH']}", FACTORY_AUTONOMY="3",
               FACTORY_BACKEND="files")
    r = subprocess.run(["bash", "factory/orchestrator.sh"], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=120)
    merged = (repo / "src/widget.py").exists()
    pr_state = next(l for l in (repo / PR).read_text(encoding="utf-8").splitlines() if l.startswith("state:"))
    return r.stdout + r.stderr, merged, pr_state


def test_a_pr_held_for_a_recorded_assumption_is_not_merged_by_the_next_tick(tmp_path):
    out, merged, pr_state = _factory(tmp_path, assumption="0003-widget")
    assert f"MERGE {PR}" in out, out            # the tick did reach the merge route
    assert not merged, f"the orchestrator merged a PR held for a recorded assumption:\n{out}"
    assert "MERGE_REFUSED" in out and "recorded assumption" in out, out
    assert pr_state != "state: merged", out


def test_a_pr_with_an_empty_issue_field_is_not_merged_while_assumptions_are_on_file(tmp_path):
    """Fail closed: with no issue to key the lookup on, an assumption on file cannot be ruled out."""
    out, merged, _ = _factory(tmp_path, issue="", assumption="0007-other")
    assert f"MERGE {PR}" in out, out
    assert not merged, f"merge.sh merged a PR whose issue is unknown while assumptions are on file:\n{out}"
    assert "MERGE_REFUSED" in out, out


def test_a_passed_pr_with_no_assumption_still_merges__control(tmp_path):
    """PASSES ON BASE: the harness reaches a real squash merge, so the refusals above are not vacuous."""
    out, merged, pr_state = _factory(tmp_path)
    assert "MERGED branch=factory/0003-widget -> main" in out, out
    assert merged, out
    assert pr_state == "state: merged", out
