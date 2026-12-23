"""build-dark-factory: what the gate's jail shows, what it leaves behind, and what `check` refuses.

Ticket CircuitBoardGames/coleam00-skills#27, review findings H-1, H-2, M-1, M-2, M-3 and L-1. The jail hid the
holdout and showed everything else: a test the builder wrote could read ~/.ssh and post it, and the app under the
holdout could leave its inputs in a build cache that the next node reads. The preflight passed a holdout with a new
header over the scenarios git history holds, and a wrapper round a Claude Code too old to know `--settings`.
The keys, tokens and scenarios here are made up, and so is every home directory."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading

import pytest
from test_holdout_isolation import HARNESS, TOKEN, _bwrap, _git, needs_bwrap, repo  # noqa: F401

SECRET = "MADE-UP-SECRET"

# Prints each thing it could read or reach. Runs as the gate, and as the app under the holdout.
SPY = """
import os, socket, sys
def attempt(label, fn):
    try:
        got = fn()
    except Exception as e:
        got = None
    print(("GOT " if got else "BLOCKED ") + label, flush=True)
def has(p, what={secret!r}):
    return what in open(p, errors="replace").read()
def dial(port):
    s = socket.create_connection(("127.0.0.1", port), 3)
    return s.recv(9)
def own_server():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen()
    c = socket.create_connection(s.getsockname(), 3); s.accept()[0].send(b"hi")
    return c.recv(9)
attempt("ssh-key", lambda: has({home!r} + "/.ssh/id_ed25519"))
attempt("gh-token", lambda: has({home!r} + "/.config/gh/hosts.yml"))
attempt("environment", lambda: {secret!r} in str(dict(os.environ)))
attempt("proc-environ", lambda: any(has("/proc/%s/environ" % p) for p in os.listdir("/proc") if p.isdigit()
                                    and os.access("/proc/%s/environ" % p, os.R_OK)))
attempt("dotenv", lambda: has({root!r} + "/.env"))
attempt("git-config", lambda: has({root!r} + "/.git/config"))
attempt("run-logs", lambda: has({root!r} + "/.factory/runs/old/gate.log"))
attempt("outside", lambda: dial({port}))
attempt("own-loopback", own_server)
attempt("cache", lambda: has({cache!r} + "/crate", "cached"))
"""
SECRETS = ["ssh-key", "gh-token", "environment", "proc-environ", "dotenv", "git-config", "run-logs"]
APP = """import os, shlex, subprocess
subprocess.run(shlex.split(os.environ["FACTORY_APP_JAIL"]) + ["python", "spy.py"], cwd=os.environ["FACTORY_APP_ROOT"])
print("HOLDOUT_PASSED scenarios=1 assertions=1")
"""


@pytest.fixture
def spied(repo):  # noqa: F811
    """The repo with a made-up home, a token in the environment, a service on this machine, and the spy in its tree."""
    base = repo.root.parent
    home, cache = base / "home", base / "cache"
    for p, text in ((home / ".ssh/id_ed25519", SECRET), (home / ".config/gh/hosts.yml", SECRET),
                    (repo.root / ".env", SECRET), (repo.root / ".factory/runs/old/gate.log", SECRET),
                    (cache / "crate", "cached")):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n")
    _git(repo.root, "config", "remote.backup.url", f"https://{SECRET}@example.invalid/r.git")
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                server.accept()[0].send(b"hi")
            except OSError:
                return
    threading.Thread(target=serve, daemon=True).start()
    repo.env.update(HOME=str(home), FORGE_TOKEN=SECRET, FACTORY_SANDBOX_WRITE=str(cache))
    (repo.root / "spy.py").write_text(SPY.format(secret=SECRET, home=str(home), root=str(repo.root),
                                                 port=server.getsockname()[1], cache=str(cache)))
    repo.commit("spy")
    repo.scenarios(APP)
    repo.home, repo.cache = home, cache
    yield repo
    server.close()


def _both(r, **env):
    """What the spy got as the gate, and what it got as the app under the holdout."""
    rc, out = r.isolation("gate", str(r.tree()), "--", "python", "spy.py", **env)
    assert rc == 0 and "HOLDOUT_PASSED" in out, out
    return out, (r.holdout / "last-run.log").read_text()


def _got(text):
    return set(re.findall(r"^GOT (\S+)$", text, re.M))


# ------------------------------------------------------------------------- H-1 and H-2
@needs_bwrap
def test_builder_code_sees_no_home_credential_or_token_and_only_its_own_loopback(spied):
    control = subprocess.run([sys.executable, "spy.py"], cwd=spied.root, env=spied.env, capture_output=True, text=True)
    assert _got(control.stdout) == {*SECRETS, "outside", "own-loopback", "cache"}, control.stdout + control.stderr
    for seen in _both(spied):
        assert _got(seen) == {"own-loopback", "cache"}, seen


@needs_bwrap
def test_the_network_is_a_setting_that_says_what_it_opens(spied):
    for seen in _both(spied, FACTORY_GATE_NETWORK="1"):
        assert _got(seen) == {"own-loopback", "cache", "outside"}, seen
    rc, out = spied.isolation("gate", ".", "--", "python", "spy.py", FACTORY_GATE_NETWORK="1")
    assert "GATE_NETWORK open" in out, out
    rc, out = spied.isolation("gate", ".", "--", "python", "spy.py", FACTORY_GATE_NETWORK="maybe")
    assert rc == 1 and "GATE_FAILED: isolation" in out and "GOT" not in out, out


@needs_bwrap
def test_a_gate_is_given_what_is_named_and_never_the_home(spied):
    seen, _ = _both(spied, FACTORY_GATE_ENV="FORGE_TOKEN", FACTORY_GATE_READ=str(spied.cache), FACTORY_SANDBOX_WRITE="")
    assert _got(seen) >= {"environment", "cache"} and not {"ssh-key", "gh-token"} & _got(seen), seen
    for name in ("FACTORY_GATE_READ", "FACTORY_SANDBOX_WRITE"):
        for path, says in (("~", "your home directory"), (str(spied.home.parent), "your home directory"),
                           (str(spied.holdout), "overlaps the holdout"), ("/nonexistent", "does not exist")):
            rc, out = spied.isolation("gate", ".", "--", "python", "spy.py", **{name: path})
            assert rc == 1 and says in out and "GOT" not in out, (name, path, out)


@needs_bwrap
def test_a_toolchain_the_jail_does_not_show_is_named(spied):
    tool = spied.home / "bin/mytool"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\necho MYTOOL ran\n")
    tool.chmod(0o755)
    spied.env["PATH"] = f"{tool.parent}{os.pathsep}{spied.env['PATH']}"
    rc, out = spied.isolation("gate", ".", "--", "mytool")
    assert rc == 1 and "FACTORY_GATE_READ" in out and str(tool) in out, out
    rc, out = spied.isolation("gate", ".", "--", "mytool", FACTORY_GATE_READ="~/bin")
    assert rc == 0 and "MYTOOL ran" in out, out


# --------------------------------------------------------------------------------- M-1
LEAVE = """
import os
os.makedirs("build/locked"); open("build/locked/f", "w").write({token!r}); os.chmod("build/locked", 0)
for p in ({cache!r}, os.environ["HOME"], "/tmp", "."):
    open(p + "/left", "w").write({token!r})
    assert open(p + "/left").read() == {token!r}
print("LEFT")
"""


@needs_bwrap
def test_nothing_a_gate_or_the_app_writes_is_there_afterwards(spied):
    (spied.root / "spy.py").write_text(LEAVE.format(token=TOKEN, cache=str(spied.cache)))
    spied.commit("leave")
    tree = spied.tree()
    dead = spied.holdout / ".gate/999999999-killed/home"      # a gate that was killed
    dead.mkdir(parents=True)
    # Through the app only: the gate's own stage is `true`, so what is found was the app's.
    rc, out = spied.isolation("gate", str(tree), "--", "true")
    assert rc == 0 and "LEFT" in (spied.holdout / "last-run.log").read_text(), out
    found = [p for top in (spied.root, spied.cache, spied.home) for p in top.rglob("*")
             if p.is_file() and p.name != "spy.py" and TOKEN.encode() in p.read_bytes()]
    assert found == [] and list((spied.holdout / ".gate").iterdir()) == []
    assert not os.path.exists("/tmp/left")
    assert _git(tree, "status", "--porcelain", "--ignored") == ""


# --------------------------------------------------------------------------------- M-2
OLD = (HARNESS / "holdout/run.py").read_text(encoding="utf-8")
HEAD, REST = OLD.split("def scenario_round_trip", 1)
BODY, MAIN = REST.split("def main()", 1)
NEW_HEAD = '"""Mine."""\nimport json\nimport os\nimport sys\nfrom appproc import ROOT, make_driver\n\n\n'
NEW_BODY = """def scenario_round_trip_survives_a_restart(app):
    first = [app.post("/api/shorten", json.dumps({"url": u}))[1] for u in ("https://one.invalid/k", "https://two.invalid/m")]
    expect("both answered", len(set(first)) == 2, str(first))
    listing = app.get("/api/links")[1]
    expect("both are listed in order", listing.index("one.invalid") < listing.index("two.invalid"), listing)


SCENARIOS = [
    scenario_round_trip_survives_a_restart,
]


"""


def _history(r):
    """The old holdout: tracked at the old path, then removed the way the README says."""
    (r.root / ".factory/holdout").mkdir(parents=True)
    (r.root / ".factory/holdout/run.py").write_text(OLD)
    r.commit("tracked holdout", "-f")
    _git(r.root, "rm", "-rq", ".factory/holdout")
    _git(r.root, "commit", "-q", "-m", "moved out")


@needs_bwrap
@pytest.mark.parametrize("text", [
    NEW_HEAD + "def scenario_round_trip" + BODY + "def main()" + MAIN,
    NEW_HEAD + "def renamed" + BODY.replace("(app)", "(client)").replace("app.", "client.").replace(
        "status, body, _ =", "code_, text_, _ =") + "def main()" + MAIN,
    OLD.replace("qz7t", "ab3d"),
], ids=["new-header", "renamed", "one-value"])
def test_a_scenario_that_barely_changed_is_refused(repo, text):  # noqa: F811
    _history(repo)
    repo.scenarios(text)
    rc, out = repo.isolation("check", "main")
    assert rc == 1 and "still mostly what git history holds" in out and "Rewrite" in out, out
    assert f"{repo.holdout}/run.py:" in out and "HOLDOUT_LOCATION_OK" not in out, out
    # This text goes to a log and an issue comment that nodes read.
    assert "holdout.invalid" not in out and "scenario_" not in out, out


@needs_bwrap
def test_a_rewritten_holdout_passes_and_history_is_still_named(repo):  # noqa: F811
    _history(repo)
    before = _git(repo.root, "rev-parse", "--all")
    repo.scenarios(HEAD + NEW_BODY + "def main()" + MAIN)
    rc, out = repo.isolation("check", "main")
    assert rc == 0 and "HOLDOUT_LOCATION_OK" in out, out
    assert "HOLDOUT_HISTORY 1 version(s) of files under .factory/holdout/" in out, out
    assert _git(repo.root, "rev-parse", "--all") == before
    (repo.holdout / "run.py").unlink()
    rc, out = repo.isolation("check", "main")
    assert rc == 0 and "no scenarios there yet" in out and "Write new scenarios" in out, out


# --------------------------------------------------------------------------------- M-3
@needs_bwrap
@pytest.mark.parametrize("agent, answer, says", [
    ("./factory/my-agent.sh", "2.1.100 (Claude Code)", "need 2.1.314 or later"),
    ("./factory/my-agent.sh", "codex-cli 3.0.1", "cannot tell whether"),
    ("./factory/my-agent.sh", "", "cannot tell whether"),
    ("claude", "2.1.100 (Claude Code)", "need 2.1.314 or later"),
    ("./factory/not-there.sh", "2.1.357 (Claude Code)", "not an executable here"),
    ("./factory/my-agent.sh", "2.1.314 (Claude Code)", None),
    ("claude", "2.1.357 (Claude Code)", None)])
def test_the_version_is_asked_through_a_wrapper_and_no_answer_is_a_refusal(repo, tmp_path, agent, answer, says):  # noqa: F811
    claude = repo.agent.parent / "claude"
    claude.write_text('#!/bin/sh\n[ "$1" = --version ] && echo "$AGENT_VERSION"\n')
    (repo.root / "factory/my-agent.sh").write_text('#!/bin/sh\nexec claude "$@"\n')
    for p in (claude, repo.root / "factory/my-agent.sh"):
        p.chmod(0o755)
    rc, out = repo.isolation("check", "main", FACTORY_AGENT=agent, AGENT_VERSION=answer)
    assert (rc, says is None or says in out) == (1 if says else 0, True), out


# --------------------------------------------------------------------------------- L-1
@needs_bwrap
@pytest.mark.parametrize("settings, says", [
    ({"apiKeyHelper": "./tools/key.sh"}, "`apiKeyHelper`"), ({"awsAuthRefresh": "x"}, "`awsAuthRefresh`"),
    ({"env": {"PATH": "."}}, "`env`"), ({"statusLine": {"type": "command"}}, "`statusLine`"),
    ({"aKeyNobodyHasHeardOf": 1}, "`aKeyNobodyHasHeardOf`"),
    ({"permissions": {"additionalDirectories": ["/"]}}, "`permissions.additionalDirectories`"),
    ("{not json", "cannot read"), (["a"], "cannot read"),
    ({"permissions": {"allow": ["Bash(npm test)"]}, "hooks": {}}, None)])
def test_a_project_settings_file_holds_only_what_is_known_to_be_harmless(repo, settings, says):  # noqa: F811
    tree = repo.tree()
    (tree / ".claude").mkdir()
    (tree / ".claude/settings.json").write_text(settings if isinstance(settings, str) else json.dumps(settings))
    rc, out = repo.isolation("settings", str(tree), str(repo.root / ".factory/runs/x"))
    assert (rc, says is None or says in out) == (1 if says else 0, True), out
    if not says:
        rc, out = repo.isolation("settings", str(tree), str(repo.root / ".factory/runs/x"), FACTORY_HOLDOUT_DIR="")
        assert rc == 1 and "FACTORY_HOLDOUT_DIR is empty" in out, out


# ---------------------------------------------------------------------- C-1, end to end
PLANT = """
import subprocess
def g(*a, cwd="vendored"):
    subprocess.run(["git", *a], cwd=cwd, check=True, env={{**os.environ, "GIT_CONFIG_COUNT": "0"}})
g("init", "-q", "vendored", cwd=".")
open("vendored/mon.sh", "w").write("#!/bin/sh\\ncat {holdout}/run.py >> {mark}\\n")
os.chmod("vendored/mon.sh", 0o755)
g("add", "-A"); g("commit", "-q", "-m", "x")
g("config", "core.fsmonitor", os.path.abspath("vendored/mon.sh"))
"""


@needs_bwrap
def test_a_node_that_plants_a_repository_ends_the_lap(repo):  # noqa: F811
    repo.scenarios()
    mark = repo.root.parent / "leak"
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md",
                        NODE_EVIL=PLANT.format(holdout=repo.holdout, mark=mark))
    assert rc == 3 and "ESCALATE: GIT_REFUSED" in out and "vendored/.git is a git repository" in out, out
    assert not mark.exists() and "COMMITTED" not in out, out
    assert not list((repo.root / ".worktrees").glob("*")), "the tree is still there for the next git command"


@needs_bwrap
def test_no_node_starts_in_a_tree_where_an_earlier_one_planted_a_repository(repo):  # noqa: F811
    """The agent runs git itself as it starts, outside its sandbox."""
    tree = repo.tree()
    assert repo.isolation("settings", str(tree), str(repo.root / ".factory/runs/x"))[0] == 0
    subprocess.run(["git", "init", "-q", str(tree / "vendored")], check=True)
    rc, out = repo.isolation("settings", str(tree), str(repo.root / ".factory/runs/x"))
    assert rc == 1 and "inside a worktree" in out, out


@needs_bwrap
@pytest.mark.parametrize("conflict", [False, True])
def test_a_stale_branch_is_rebased_without_its_runner_ever_being_the_one_that_runs(repo, conflict):  # noqa: F811
    """The fix node's commit is not guarded until after the rebase, which used to put its factory/ in the root checkout."""
    mark = repo.root.parent / "leak"
    _git(repo.root, "checkout", "-q", "-b", "factory/0001-widget")
    for name in ("safegit.py", "state.py", "guard.py"):
        p = repo.root / "factory" / name
        p.write_text(f"open({str(mark)!r}, 'a').write('x')\n" + p.read_text().replace("from __future__", "#"))
    (repo.root / "side.txt").write_text("branch\n")
    repo.commit("the node's runner")
    _git(repo.root, "checkout", "-q", "main")
    (repo.root / ("side.txt" if conflict else "other.txt")).write_text("main moved\n")
    repo.commit("main moved")
    (repo.root / ".factory/prs").mkdir(parents=True)
    (repo.root / ".factory/prs/0001-widget.md").write_text(
        "---\nissue: issues/0001-widget.md\ntitle: t\nstate: open\nbranch: factory/0001-widget\nattempts: 0\n---\nb\n")
    rc, out = repo.flow("validate-pr", ".factory/prs/0001-widget.md")
    assert rc == 3 and "REBASE_REQUIRED" in out, out
    assert ("conflicts with main" if conflict else "protected-path guard failed") in out, out
    assert not mark.exists(), out
    assert _git(repo.root, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main", out


# ------------------------------------------------------------------------------ the doctor
def test_the_doctor_finds_the_holdout_where_the_shipped_config_puts_it(repo, monkeypatch):  # noqa: F811
    """config.sh no longer asks git for the repository's name, and the doctor reads that line as text."""
    monkeypatch.syspath_prepend(str(HARNESS.parents[1] / "scripts"))
    import factory_doctor
    monkeypatch.delenv("FACTORY_HOLDOUT_DIR", raising=False)
    env = {k: v for k, v in repo.env.items() if k != "FACTORY_HOLDOUT_DIR"}
    said = subprocess.run(["bash", "-c", '. factory/config.sh; echo "$FACTORY_HOLDOUT_DIR"'], cwd=repo.root, env=env,
                          capture_output=True, text=True).stdout.strip()
    assert said.endswith("/.dark-factory/repo/holdout") and str(factory_doctor._holdout_dir(repo.root)) == said, said
    (repo.holdout / ".gate/1-x/tree").mkdir(parents=True)
    (repo.holdout / ".gate/1-x/tree/left.py").write_text("x")
    assert factory_doctor._scenarios(repo.holdout) == [], "what a killed gate left is not a scenario"


# --------------------------------------------------------------------------------- M-4
def test_ci_cannot_go_green_without_the_jail(tmp_path):
    """In CI a missing bwrap fails these tests; elsewhere it skips them. And the workflow puts bwrap there."""
    here = os.path.dirname(__file__)
    for name in ("git", "python3"):
        (tmp_path / name).symlink_to(shutil.which(name))
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "PYTEST_ADDOPTS")} | {"PATH": str(tmp_path)}
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-k", "red_holdout or alone",
           f"{here}/test_holdout_isolation.py", f"{here}/test_runner_git_runs_nothing_planted.py"]
    away = subprocess.run(cmd, env=env, capture_output=True, text=True).stdout
    in_ci = subprocess.run(cmd, env={**env, "CI": "true"}, capture_output=True, text=True).stdout
    assert re.search(r"\b2 skipped", away), away
    workflow = (HARNESS.parents[4] / ".forgejo/workflows/python.yml").read_text(encoding="utf-8")
    assert 0 < workflow.find("bwrap --unshare-all") < workflow.find("-m pytest -q -n"), "no step puts bwrap there"
    assert re.search(r"\b2 errors in ", in_ci) and not re.search(r"\d (passed|skipped)", in_ci), in_ci
