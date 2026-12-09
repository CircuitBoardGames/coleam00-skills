"""build-dark-factory: no runner node is granted an interpreter, and no builder-side node a git history read.

Ticket CircuitBoardGames/coleam00-skills#27: the implement node held `Bash(python -c:*)`. An interpreter is
arbitrary code, so it read the holdout past HOLDOUT_DENY (which denies only Read/Glob/Grep) and made the
rest of the allowlist moot, on a node that acts on untrusted issue text. `Bash(git log:*)` on the prime
node did the same by another route: `git log -p` prints the tracked holdout, and prime's report is what
the plan and the builder read. These check the allowlists the runner passes to the agent."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/runner/factory"
ISSUE = "issues/0003-widget.md"
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

SHELLS = {"python", "python3", "py", "node", "bash", "sh", "zsh", "dash", "perl", "ruby", "env", "deno",
          "bun", "pwsh", "powershell", "awk", "xargs", "eval", "exec"}
# git commands whose arguments can name any blob in history, the tracked holdout included.
PRINTS_HISTORY = ("git show", "git log", "git diff", "git grep", "git cat-file", "git archive", "git blame")
BUILDER_SIDE = {"prime", "plan", "implement", "fix"}

# Records each node's --allowedTools, keyed by the node name the stub prompt starts with. No node edits
# a file, so the lap ends at the empty-diff escalation right after implement.
AGENT = """#!/usr/bin/env python3
import os, sys
prompt = sys.argv[sys.argv.index("-p") + 1]
tools = sys.argv[sys.argv.index("--allowedTools") + 1]
open(os.environ["ALLOWLIST_LOG"], "a").write(prompt.split()[1] + "\\t" + tools + "\\n")
print('{"type": "result", "subtype": "success", "is_error": false, "result": "ok"}')
"""


def violations(name, tools):
    out = []
    for t in (t.strip() for t in tools.split(",")):
        m = re.fullmatch(r"Bash\((.*)\)", t)
        if t == "Bash" or (m and m.group(1).strip() in ("", "*", ":*")):
            out.append(f"{name}: {t} is an unrestricted shell")
            continue
        if not m:
            continue
        cmd = m.group(1).strip()
        prefix = cmd.endswith("*")
        cmd = cmd.rstrip("*").rstrip(":").strip()
        if prefix and cmd.split()[0] in SHELLS:
            out.append(f"{name}: {t} is an interpreter with arbitrary arguments")
        if prefix and name in BUILDER_SIDE and cmd.startswith(PRINTS_HISTORY):
            out.append(f"{name}: {t} prints the holdout from git history on a builder-side node")
    return out


def test_no_node_in_the_runner_holds_an_interpreter_or_a_builder_history_read():
    text = (FACTORY / "run-workflow.sh").read_text(encoding="utf-8")
    nodes = re.findall(r'\bnode\s+(\w+)\s+"\$MODEL_\w+"\s+"[^"]*"\s*\\\n\s*"([^"]*)"', text)
    assert {n for n, _ in nodes} == {"prime", "plan", "implement", "review", "judge", "fix", "sort"}, nodes
    assert [v for n, t in nodes for v in violations(n, t)] == []


def test_the_build_nodes_receive_no_interpreter_and_implement_keeps_the_quick_gate(tmp_path):
    repo = tmp_path / "repo"
    (repo / "factory/prompts").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    for name in ("run-workflow.sh", "config.sh", "state.py", "gh_backend.py", "node_failure.py"):
        shutil.copy(FACTORY / name, repo / "factory" / name)
    for node in ("prime", "plan", "implement"):
        (repo / f"factory/prompts/{node}.md").write_text(f"NODE {node} {{{{rundir}}}}\n", encoding="utf-8")
    (repo / "issues").mkdir()
    (repo / ISSUE).write_text("---\ntitle: widget\nstate: accepted\npriority: high\n---\n\nbody\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env\nsecrets.json\ncredentials.json\n.factory/\n.worktrees/\n",
                                     encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, env={**os.environ, **GIT_ID})
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True, env={**os.environ, **GIT_ID})
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    agent = shim / "agent"
    agent.write_text(AGENT, encoding="utf-8")
    agent.chmod(0o755)
    log = tmp_path / "allowlists.tsv"
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    env.update(GIT_ID, PATH=f"{shim}{os.pathsep}{os.environ['PATH']}", FACTORY_BACKEND="files",
               FACTORY_AGENT=str(agent), FACTORY_LOCK_HELD=str(tmp_path / "held.lock"),
               FACTORY_VALIDATE_QUICK="python harness/ci.py --quick", ALLOWLIST_LOG=str(log))
    r = subprocess.run(["bash", "factory/run-workflow.sh", "implement-issue", ISSUE], cwd=repo, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    out = r.stdout + r.stderr
    got = dict(line.split("\t", 1) for line in log.read_text(encoding="utf-8").splitlines())
    assert set(got) == {"prime", "plan", "implement"}, out
    assert [v for n, t in got.items() for v in violations(n, t)] == []
    assert "Bash(python harness/ci.py --quick)" in got["implement"].split(","), got["implement"]
