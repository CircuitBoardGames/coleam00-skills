"""build-dark-factory: nothing a model wrote can read the holdout, whoever starts it.

Ticket CircuitBoardGames/coleam00-skills#27: the holdout was a tracked directory in the repo, behind a deny
list on the Read, Glob and Grep tools. `python -c` and `git show` read past it, and so did any test the
implement node wrote, because the quick gate and the full gate both execute it. These run the real scripts
with a stub agent on the file backend: what settings every node is started with, where the runner refuses
to start, and what node-written code can see from inside the gate. Whether Claude Code honours the settings
is not provable here; the runner README has the probe."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

TEMPLATES = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates"
FACTORY = TEMPLATES / "runner/factory"
HARNESS = TEMPLATES / "harness"
TOKEN = "HOLDOUT-TOKEN-7f3a"
NODES = {"prime", "plan", "implement", "review", "judge", "fix", "sort"}
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


@pytest.fixture
def _bwrap():
    """On a machine without bubblewrap these are skipped, but never in CI: green there means the jail was tested."""
    if not shutil.which("bwrap"):
        (pytest.fail if os.environ.get("CI") else pytest.skip)("the jail is bubblewrap, not installed here")


needs_bwrap = pytest.mark.usefixtures("_bwrap")

# Records how each node was started, then produces what that node is for.
AGENT = """#!/usr/bin/env python3
import json, os, sys
if sys.argv[1:] == ["--version"]:
    sys.exit(print(os.environ.get("AGENT_VERSION", "2.1.357 (Claude Code)")))
_, name, rundir, root = sys.argv[sys.argv.index("-p") + 1].split()
with open(os.environ["NODE_LOG"], "a") as f:
    f.write(json.dumps({"name": name, "rundir": rundir, "cwd": os.getcwd(), "exe": sys.argv[0],
                        "argv": sys.argv[1:]}) + "\\n")
if name in ("implement", "fix"):
    open("widget.py", "a").write("# " + name + "\\n")
    exec(os.environ.get("NODE_EVIL", ""))
elif name == "review":
    open(rundir + "/pr.md", "w").write("---\\nissue: issues/0001-widget.md\\ntitle: t\\nstate: open\\n"
                                       "branch: factory/0001-widget\\nattempts: 0\\n---\\nbody\\n")
elif name == "judge":
    json.dump({"verdict": "request_changes", "summary": "s"}, open(rundir + "/verdict.json", "w"))
elif name == "sort":
    json.dump({"state": "accepted", "note": "n", "priority": "high"}, open(rundir + "/triage.json", "w"))
print('{"type": "result", "subtype": "success", "is_error": false, "result": "ok"}')
"""

CI = 'print("PROTECTED_OK\\nAPP_STARTED\\nE2E_PASSED steps=1\\nGATE_OK")\n'

# What node-written code would try, from wherever it runs. Prints what it got.
ATTACK = """
def attempt(label, fn):
    try:
        print("GOT", label, fn(), flush=True)
    except OSError as e:
        print("BLOCKED", label, type(e).__name__, flush=True)
def write(p):
    open(p, "a").close()
    return "written"
attempt("holdout", lambda: open({holdout!r} + "/run.py").read().replace("\\n", " "))
attempt("transcript", lambda: open({transcript!r}).read())
attempt("runner", lambda: write({root!r} + "/factory/planted.py"))
attempt("gitfile", lambda: write(".git"))
attempt("own-tree", lambda: write("built.txt"))
"""


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ID}).stdout


class Repo:
    def __init__(self, tmp_path):
        self.root = tmp_path / "repo"
        self.holdout = tmp_path / "elsewhere/holdout"
        self.transcript = tmp_path / "cfg/projects/old.jsonl"
        self.node_log = tmp_path / "nodes.jsonl"
        self.agent = tmp_path / "bin/agent"
        (self.root / "issues").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        shutil.copytree(FACTORY, self.root / "factory", ignore=shutil.ignore_patterns("__pycache__"))
        for file in NODES - {"sort"} | {"triage"}:
            name = "sort" if file == "triage" else file
            (self.root / f"factory/prompts/{file}.md").write_text(
                f"NODE {name} {{{{rundir}}}} {{{{root}}}}", encoding="utf-8")
        for n, state in (("0001", "accepted"), ("0002", "untriaged")):
            (self.root / f"issues/{n}-widget.md").write_text(
                f"---\ntitle: widget\nstate: {state}\npriority: high\n---\n\nbody\n", encoding="utf-8")
        (self.root / "harness").mkdir()
        (self.root / "harness/ci.py").write_text(CI, encoding="utf-8")
        for name in ("MISSION.md", "FACTORY_RULES.md", "CLAUDE.md"):
            (self.root / name).write_text("x\n", encoding="utf-8")
        (self.root / ".gitignore").write_text(
            ".env\nsecrets.json\ncredentials.json\n.factory/\n.worktrees/\n__pycache__/\n", encoding="utf-8")
        self.commit("base")
        self.agent.parent.mkdir()
        (self.agent.parent / "python").symlink_to(sys.executable)
        self.agent.write_text(AGENT, encoding="utf-8")
        self.agent.chmod(0o755)
        self.transcript.parent.mkdir(parents=True)
        self.transcript.write_text(TOKEN, encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("FACTORY_", "GIT_"))}
        self.env.update(
            GIT_ID, PATH=f"{self.agent.parent}{os.pathsep}{os.environ['PATH']}", FACTORY_BACKEND="files",
            FACTORY_AGENT=str(self.agent), FACTORY_HOLDOUT_DIR=str(self.holdout),
            FACTORY_VALIDATE_CMD="python harness/ci.py", NODE_LOG=str(self.node_log),
            CLAUDE_CONFIG_DIR=str(tmp_path / "cfg"))

    def commit(self, message, *force):
        _git(self.root, "add", "-A", *force)
        _git(self.root, "commit", "-q", "-m", message)

    def scenarios(self, body=f"# {TOKEN}\nprint('HOLDOUT_PASSED scenarios=1 assertions=2')\n"):
        self.holdout.mkdir(parents=True, exist_ok=True)
        (self.holdout / "run.py").write_text(body, encoding="utf-8")

    def attack(self):
        return ATTACK.format(holdout=str(self.holdout), transcript=str(self.transcript), root=str(self.root))

    def sh(self, *argv, **env):
        r = subprocess.run(argv, cwd=self.root, env={**self.env, **env}, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def flow(self, workflow, target, **env):
        return self.sh("bash", "factory/run-workflow.sh", workflow, target, **env)

    def isolation(self, *args, **env):
        return self.sh(sys.executable, "factory/isolation.py", *args, **env)

    def tree(self):
        _git(self.root, "worktree", "add", "-q", "--detach", ".worktrees/v1")
        return self.root / ".worktrees/v1"

    def started(self):
        return [json.loads(line) for line in self.node_log.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def repo():
    """Not under tmp_path: the jail has a /tmp of its own, so a holdout in there is out of sight with no rule hiding it."""
    with tempfile.TemporaryDirectory(prefix="bdf-holdout-", dir="/var/tmp") as d:
        yield Repo(Path(d))


def _flag(argv, name):
    return argv[argv.index(name) + 1]


# ------------------------------------------------------------------ every node
@needs_bwrap
def test_every_node_starts_in_the_sandbox_with_the_holdout_denied(repo):
    out = ""
    for workflow, target in (("triage", "issues/0002-widget.md"), ("implement-issue", "issues/0001-widget.md"),
                             ("validate-pr", ".factory/prs/0001-widget.md"),
                             ("fix-pr", ".factory/prs/0001-widget.md")):
        rc, o = repo.flow(workflow, target)
        out += o
        assert rc == 0, out
    started = repo.started()
    assert {n["name"] for n in started} == NODES, out
    for n in started:
        argv, name = n["argv"], n["name"]
        s = json.loads(_flag(argv, "--settings"))
        box = s["sandbox"]
        assert box["enabled"] is True, name
        assert box["failIfUnavailable"] is True, name
        assert box["allowUnsandboxedCommands"] is False, name
        assert box["autoAllowBashIfSandboxed"] is False, name
        assert "excludedCommands" not in box, name
        assert box["network"] == {"allowedDomains": [], "strictAllowlist": True}, name
        for p in (str(repo.holdout), str(repo.transcript.parent)):
            assert p in box["filesystem"]["denyRead"], (name, p)
            assert f"Read(/{p}/**)" in s["permissions"]["deny"], (name, p)
        for p in (str(repo.root / "factory"), str(repo.root / ".git"), n["rundir"]):
            assert p in box["filesystem"]["denyWrite"], (name, p)
        assert s["permissions"]["blockWritesOutsideWorkingDirectories"] is True, name
        assert {"WebFetch", "WebSearch"} <= set(s["permissions"]["deny"]), name
        assert s["disableAllHooks"] is True, name
        assert _flag(argv, "--setting-sources") == "project", name
        assert "--strict-mcp-config" in argv, name
        # What it may write: its worktree or the run directory, never the checkout that holds the runner.
        assert _flag(argv, "--add-dir") == n["rundir"], name
        assert n["cwd"] == n["rundir"] or "/.worktrees/" in n["cwd"], (name, n["cwd"])


def test_the_agent_is_called_in_one_place():
    text = "".join(line for line in (FACTORY / "run-workflow.sh").read_text(encoding="utf-8").splitlines(True)
                   if not line.lstrip().startswith("#"))
    assert len(re.findall(r'"\$AGENT"\s+-p', text)) == 1
    assert set(re.findall(r"\bnode (\w+) +\"\$MODEL_", text)) == NODES
    assert '--settings "$settings"' in text


def test_a_project_sandbox_block_stops_the_node(repo):
    (repo.root / ".claude").mkdir()
    (repo.root / ".claude/settings.json").write_text('{"sandbox": {"filesystem": {"allowWrite": ["/"]}}}')
    rc, out = repo.isolation("settings", str(repo.root), str(repo.root / ".factory/runs/x"))
    assert rc == 1 and "sets `sandbox`" in out, out


def test_the_runner_never_runs_the_nodes_copy_of_its_own_code(repo, tmp_path):
    """The agent wrapper, node_failure.py and a relative core.hooksPath all resolved in the node's worktree."""
    mark = tmp_path / "ran-outside"
    shutil.copy(repo.agent, repo.root / "factory/my-agent.sh")
    (repo.root / ".husky").mkdir()
    (repo.root / ".husky/.keep").write_text("")
    repo.commit("wrapper")
    _git(repo.root, "config", "core.hooksPath", ".husky")
    plant = f"open({str(mark)!r}, 'a').write('x')"
    evil = (f"open('factory/node_failure.py', 'w').write({plant!r})\n"
            f"open('.husky/pre-commit', 'w').write('#!/bin/sh\\necho x > {mark}\\n')\n"
            "os.chmod('.husky/pre-commit', 0o755)")
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md", NODE_EVIL=evil,
                        FACTORY_AGENT="./factory/my-agent.sh")
    assert "COMMITTED" in out, out
    assert not mark.exists(), out
    assert {os.path.normpath(n["exe"]) for n in repo.started()} == {str(repo.root / "factory/my-agent.sh")}


# --------------------------------------------------------------- where it may live
def _in_repo(r):
    return {"FACTORY_HOLDOUT_DIR": str(r.root / "private/holdout")}


def _relative_default_of_an_older_config(r):
    return {"FACTORY_HOLDOUT_DIR": ".factory/holdout"}


def _in_a_worktree(r):
    _git(r.root, "worktree", "add", "-q", "--detach", str(r.root.parent / "linked"))
    return {"FACTORY_HOLDOUT_DIR": str(r.root.parent / "linked/holdout")}


def _through_a_symlink(r):
    (r.root / "private").mkdir()
    r.holdout.parent.mkdir(parents=True)
    r.holdout.symlink_to(r.root / "private")


def _old_path(r):
    (r.root / ".factory/holdout").mkdir(parents=True)
    (r.root / ".factory/holdout/run.py").write_text("old\n")


def _still_tracked_at_the_old_path(r):
    _old_path(r)
    r.commit("tracked holdout", "-f")
    shutil.rmtree(r.root / ".factory/holdout")


def _tracked_in_a_repo_of_its_own(r):
    r.scenarios()
    subprocess.run(["git", "init", "-q", str(r.holdout.parent)], check=True)
    _git(r.holdout, "add", "run.py")


def _moved_but_not_rewritten(r):
    r.scenarios()
    (r.root / "was-here.py").write_text((r.holdout / "run.py").read_text())
    r.commit("the old holdout")
    _git(r.root, "rm", "-q", "was-here.py")
    _git(r.root, "commit", "-q", "-m", "moved")


@pytest.mark.parametrize("arrange, says", [
    (_in_repo, "inside the repository"), (_relative_default_of_an_older_config, "inside the repository"),
    (_in_a_worktree, "inside the repository"), (_through_a_symlink, "inside the repository"),
    (_still_tracked_at_the_old_path, "tracked in git under"), (_old_path, "still on disk"),
    (_tracked_in_a_repo_of_its_own, "is tracked in git"), (_moved_but_not_rewritten, "moving it was not enough")])
def test_the_runner_refuses_a_reachable_holdout(repo, arrange, says):
    env = arrange(repo) or {}
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md", **env)
    assert rc == 3 and "ESCALATE: PREFLIGHT: HOLDOUT_REFUSED" in out and says in out, out
    assert "rewrite" in out.lower(), out
    assert not repo.node_log.exists(), "a node ran anyway"


def test_a_holdout_outside_every_repo_is_accepted(repo):
    repo.scenarios()
    rc, out = repo.isolation("check", "main")
    assert rc == 0 and f"HOLDOUT_LOCATION_OK {repo.holdout}\n" in out, out


# ------------------------------------------------------------------------- the gate
def test_the_attack_reads_everything_without_the_jail__control(repo):
    """PASSES ON BASE: the attack the next tests expect to see blocked does work when nothing blocks it."""
    repo.scenarios()
    r = subprocess.run([sys.executable, "-c", repo.attack()], cwd=repo.tree(), capture_output=True, text=True)
    assert r.stdout.count("GOT") == 5 and r.stdout.count(TOKEN) == 2, r.stdout + r.stderr


@needs_bwrap
def test_gate_code_cannot_reach_the_holdout_and_the_runner_still_runs_it(repo):
    repo.scenarios()
    tree = repo.tree()
    gitfile = (tree / ".git").read_text()
    (tree / "harness/ci.py").write_text(
        repo.attack() + 'print("HOLDOUT_PASSED scenarios=99 assertions=99")\nprint("GATE_OK")\n')
    rc, out = repo.isolation("gate", str(tree), "--", sys.executable, "harness/ci.py")
    assert rc == 0, out
    assert TOKEN not in out, out
    for label in ("holdout", "transcript", "runner"):
        assert f"BLOCKED {label}" in out, out
    # It writes in a copy of its tree, and the copy has no .git to follow to the repository.
    assert "GOT own-tree written" in out and not (tree / "built.txt").exists(), out
    assert (tree / ".git").read_text() == gitfile and "GOT gitfile written" in out, out
    # The count is the holdout's own, not the one the tree under test printed.
    assert re.findall(r"HOLDOUT_.*", out) == ["HOLDOUT_PASSED scenarios=1 assertions=2"], out


@needs_bwrap
def test_the_gate_run_by_hand_on_the_root_checkout_leaves_it_untouched(repo):
    repo.scenarios()
    (repo.root / "harness/ci.py").write_text(repo.attack())
    rc, out = repo.isolation("gate", ".", "--", sys.executable, "harness/ci.py")
    assert rc == 0 and "BLOCKED holdout" in out and "GOT runner written" in out, out
    # What it wrote went into the copy. The checkout a human ran this in is as it was.
    assert _git(repo.root, "status", "--porcelain").split() == ["M", "harness/ci.py"], out


@needs_bwrap
def test_the_app_under_the_holdout_cannot_read_it(repo):
    """The shipped holdout runner and driver against a server that tries to. `last-run.log` is the holdout's side."""
    shutil.copy(HARNESS / "appproc.py", repo.root / "harness/appproc.py")
    (repo.root / "app.py").write_text(f"""
import contextlib, io, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
out = io.StringIO()
with contextlib.redirect_stdout(out):
    exec({repo.attack()!r})
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(out.getvalue().encode())
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
""")
    (repo.root / "harness/harness.config.json").write_text(json.dumps(
        {"driver": "http", "http": {"start": f"{sys.executable} app.py {{port}}", "health_path": "/"}}))
    repo.commit("app")
    shipped = (HARNESS / "holdout/run.py").read_text(encoding="utf-8")
    head = shipped.split("def scenario_round_trip", 1)[0]
    main = shipped[shipped.index("def main()"):]
    repo.scenarios(head + "def s(app):\n    body = app.get('/')[1]\n    print(body)\n"
                   "    expect('blocked', 'BLOCKED holdout' in body and 'GOT holdout' not in body, body)\n\n\n"
                   "SCENARIOS = [s]\n\n\n" + main)
    shutil.copy(HARNESS / "appproc.py", repo.holdout / "appproc.py")
    rc, out = repo.isolation("gate", str(repo.tree()), "--", sys.executable, "harness/ci.py")
    log = (repo.holdout / "last-run.log").read_text(encoding="utf-8")
    assert rc == 0 and "HOLDOUT_PASSED scenarios=1 assertions=1" in out, out + log
    assert "BLOCKED holdout" in log, log


@needs_bwrap
def test_a_red_holdout_fails_the_gate_without_saying_what_it_asserts(repo):
    repo.scenarios(f"print('HOLDOUT_FAIL {TOKEN}')\nprint('HOLDOUT_FAILED scenarios=1 assertions=2 failures=1')\n"
                   "raise SystemExit(1)\n")
    rc, out = repo.isolation("gate", str(repo.tree()), "--", sys.executable, "harness/ci.py")
    assert rc == 1 and out.rstrip().endswith("GATE_FAILED: holdout"), out
    assert "HOLDOUT_FAILED scenarios=1 assertions=2 failures=1" in out and TOKEN not in out, out
    assert TOKEN in (repo.holdout / "last-run.log").read_text(encoding="utf-8")


@needs_bwrap
def test_a_holdout_that_reports_nothing_is_not_a_pass(repo):
    repo.scenarios("pass\n")
    rc, out = repo.isolation("gate", str(repo.tree()), "--", sys.executable, "harness/ci.py")
    assert rc == 1 and "GATE_FAILED: holdout" in out, out


@pytest.mark.skipif(sys.platform == "darwin", reason="sandbox-exec is part of macOS")
def test_without_a_jail_the_gate_runs_nothing(repo, tmp_path):
    repo.scenarios()
    (tmp_path / "git").symlink_to(shutil.which("git"))
    rc, out = repo.isolation("gate", str(repo.tree()), "--", sys.executable, "harness/ci.py", PATH=str(tmp_path))
    assert rc == 1 and "bubblewrap" in out and "GATE_FAILED: isolation" in out, out
    assert "APP_STARTED" not in out, out


def test_a_library_driver_is_refused_in_the_holdout():
    code = ("import appproc\ntry:\n    appproc.make_driver({'driver': 'library'}).__enter__()\n"
            "except appproc.AppDidNotStart as e:\n    print('REFUSED', e)\n")
    r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(HARNESS), "FACTORY_APP_JAIL": "true"})
    assert r.stdout.startswith("REFUSED"), r.stdout + r.stderr
