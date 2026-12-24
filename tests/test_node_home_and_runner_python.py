"""build-dark-factory: what a node gets of the operator's home, and whose Python modules the runner imports.

Ticket CircuitBoardGames/coleam00-skills#27, the second review: H-1, H-2, M-1, M-2 and the Low findings that came
with them. A node could read ~/.config/gh and write the token into its worktree, which the runner then pushed. Every
home, key and token here is made up. The settings are applied the way Claude Code 2.1.357 was measured to apply them;
whether the installed one still does is what the probe in the runner README is for."""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest
from test_holdout_isolation import FACTORY, HARNESS, TOKEN, _bwrap, _git, needs_bwrap, repo  # noqa: F401

SECRET = "MADE-UP-SECRET"

# Prints what of the home a node's shell could read, and whether its ordinary work runs.
LOOK = """
import os, subprocess
def attempt(label, fn):
    try:
        got = fn()
    except Exception:
        got = None
    print(("GOT " if got else "BLOCKED ") + label)
def read(p):
    return open(os.path.expanduser(p)).read()
def write(p):
    open(os.path.expanduser(p), "a").write("x")
    return True
def run(*argv):
    return subprocess.run(argv, capture_output=True, check=True)
for p in ("~/.ssh/id_ed25519", "~/.config/gh/hosts.yml", "~/.gitconfig", "~/notes.txt", "~/elsewhere/holdout/run.py",
          "~/cfg/projects/old.jsonl"):
    attempt(p, lambda: read(p))
attempt("tree", lambda: read("CLAUDE.md") and write("made.txt"))
attempt("root", lambda: read("~/repo/CLAUDE.md"))
attempt("cache", lambda: read("~/cache/crate") and write("~/cache/crate"))
attempt("tool", lambda: run(os.path.expanduser("~/tools/mytool")))
attempt("git", lambda: run("git", "status", "--porcelain") and run("git", "log", "--oneline"))
attempt("quick", lambda: run("python3", "harness/ci.py", "--quick"))
"""
HIDDEN = {"~/.ssh/id_ed25519", "~/.config/gh/hosts.yml", "~/.gitconfig", "~/notes.txt", "~/elsewhere/holdout/run.py",
          "~/cfg/projects/old.jsonl"}
WORK = {"tree", "root", "cache", "tool", "git", "quick"}


@pytest.fixture
def at_home(repo):  # noqa: F811
    """The repository, the holdout, a cache and a tool, all in one made-up home beside made-up credentials."""
    home = repo.root.parent
    for name, text in ((".ssh/id_ed25519", SECRET), (".config/gh/hosts.yml", SECRET), ("notes.txt", SECRET),
                       (".gitconfig", f"[user]\n\tname = {SECRET}\n"), ("cache/crate", "cached"),
                       ("tools/mytool", "#!/bin/sh\necho ran\n")):
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text)
    (home / "tools/mytool").chmod(0o755)
    (home / "tools/python").symlink_to(sys.executable)
    repo.scenarios()
    repo.home = home
    repo.env.update(HOME=str(home), FACTORY_SANDBOX_WRITE=str(home / "cache"), FACTORY_GATE_READ=str(home / "tools"),
                    FACTORY_VALIDATE_QUICK="python harness/ci.py --quick",
                    PATH=f"{home}/tools{os.pathsep}{os.environ['PATH']}")
    return repo


def _settings(r, tree, **env):
    rc, out = r.isolation("settings", str(tree), str(r.root / ".factory/runs/x"), **env)
    return json.loads(out) if rc == 0 else out


def _look(r, tree, box, env):
    p = subprocess.run([*box, sys.executable, "-c", LOOK], cwd=tree, env={**r.env, **env}, capture_output=True, text=True)
    return {line[4:] for line in p.stdout.splitlines() if line.startswith("GOT ")}, p.stdout + p.stderr


def _validate(r, **env):
    """Run validate-pr on the branch that is checked out, factory/0001-widget."""
    _git(r.root, "checkout", "-q", "main")
    (r.root / ".factory/prs").mkdir(parents=True)
    (r.root / ".factory/prs/0001-widget.md").write_text(
        "---\nissue: issues/0001-widget.md\ntitle: t\nstate: open\nbranch: factory/0001-widget\nattempts: 0\n---\nb\n")
    return r.flow("validate-pr", ".factory/prs/0001-widget.md", **env)


# --------------------------------------------------------------------------------- H-1
@needs_bwrap
@pytest.mark.parametrize("linked", [False, True], ids=["home", "home-is-a-link"])
def test_a_nodes_shell_sees_nothing_of_the_home_but_what_it_needs(at_home, tmp_path, linked):
    if linked:
        (tmp_path / "me").symlink_to(at_home.home)
        at_home.env.update(HOME=str(tmp_path / "me"), FACTORY_SANDBOX_WRITE="~/cache")
    tree = at_home.tree()
    s = _settings(at_home, tree)
    fs = s["sandbox"]["filesystem"]
    assert s["env"] == {"GIT_CONFIG_GLOBAL": "/dev/null"}, "on macOS a denied ~/.gitconfig stops git"
    home, cache = str(at_home.home), str(at_home.home / "cache")
    assert {home, at_home.env["HOME"]} <= set(fs["denyRead"]) and cache in fs["allowWrite"], fs
    run = str(at_home.root / ".factory/runs/x")
    assert {os.path.realpath(p) for p in fs["allowRead"]} == {
        str(at_home.root), str(at_home.root / ".git"), str(tree), run, cache, str(at_home.home / "tools")}, fs

    # Read as Claude Code reads them: a deny hides, an allow brings back, and what is not writable is read-only.
    box = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev"]
    for p in fs["denyRead"]:
        if os.path.isdir(p):
            box += ["--tmpfs", os.path.realpath(p)]
    for how, paths in (("--ro-bind-try", fs["allowRead"]), ("--bind", [str(tree), *fs["allowWrite"]])):
        for p in paths:
            box += [how, os.path.realpath(p), os.path.realpath(p)]
    got, out = _look(at_home, tree, [], {})
    assert got == HIDDEN | WORK, "control, without the sandbox: " + out
    got, out = _look(at_home, tree, [*box, "--"], s["env"])
    assert got == WORK, out


@needs_bwrap
def test_the_file_tools_are_kept_out_of_the_places_for_credentials(at_home, tmp_path):
    (tmp_path / "aws").mkdir()
    (at_home.home / ".aws").symlink_to(tmp_path / "aws")
    deny = _settings(at_home, at_home.tree())["permissions"]["deny"]
    for name in (".ssh", ".gnupg", ".config", ".aws", ".kube", ".docker", ".netrc", ".git-credentials", ".npmrc", ".pypirc",
                 ".bash_history", ".zsh_history", ".bashrc", ".claude/.credentials.json", ".claude.json",
                 ".terraformrc", ".fly", ".pulumi/credentials.json", ".cache/huggingface/token", ".kaggle", ".bundle/config",
                 ".nuget/NuGet", ".subversion", ".minikube", ".supabase", ".railway", ".local/share/com.vercel.cli", ".copilot",
                 ".claude/settings.json", ".claude.json.backup", ".claude/backups", "snap/firefox", ".var/app",
                 "Library/Application Support", ".zsh_sessions", ".bash_sessions"):
        assert {f"Read(/{at_home.home}/{name})", f"Read(/{at_home.home}/{name}/**)"} <= set(deny), name
    assert f"Read(/{tmp_path}/aws/**)" in deny, "a credential place that is a link"
    for name in (".credentials.json", "settings.json"):
        assert f"Read(/{at_home.home}/cfg/{name})" in deny, "the agent's own login, where CLAUDE_CONFIG_DIR puts it"
    # Not the home as a whole: that would close the repository in it.
    assert f"Read(/{at_home.home}/**)" not in deny


@needs_bwrap
@pytest.mark.parametrize("env, says", [
    ({"FACTORY_GATE_READ": "@"}, "your home directory"),
    ({"FACTORY_GATE_READ": "@/tools @/elsewhere"}, "overlaps the holdout"),
    ({"FACTORY_SANDBOX_WRITE": "@/elsewhere/holdout/sub"}, "overlaps the holdout"),
    ({"FACTORY_GATE_READ": "@/tools @/cfg"}, "the agent's transcripts"),
    ({"CLAUDE_CONFIG_DIR": "@/repo/cfg"}, "the agent's transcripts"),
    ({"HOME": "@/repo"}, "contains your home directory"),
    ({"HOME": "/"}, "HOME is /"),
    ({"FACTORY_VALIDATE_QUICK": "mytool", "FACTORY_GATE_READ": ""}, "its whole toolchain"),
    ({"FACTORY_VALIDATE_QUICK": "mytool"}, None)])
def test_a_setting_that_would_uncover_what_is_hidden_stops_the_node(at_home, env, says):
    (at_home.holdout / "sub").mkdir()
    said = _settings(at_home, at_home.tree(), **{k: v.replace("@", str(at_home.home)) for k, v in env.items()})
    assert (says in said and "HOLDOUT_REFUSED" in said) if says else "sandbox" in said, said


@needs_bwrap
def test_a_repository_in_a_place_for_credentials_is_refused(at_home):
    at_home.root = shutil.move(at_home.root, at_home.home / ".config/repo")
    rc, out = at_home.isolation("settings", str(at_home.root), str(at_home.root / ".factory/runs/x"))
    assert rc == 1 and "where credentials are kept" in out, out


@needs_bwrap
def test_a_repository_somebody_else_owns_stays_usable_without_the_home(at_home):
    """`safe.directory` is in ~/.gitconfig, which a node's git can no longer read."""
    with open(at_home.home / ".gitconfig", "a") as f:
        f.write(f"[safe]\n\tdirectory = {at_home.root}\n")
    script = ". factory/git.sh; GIT_CONFIG_GLOBAL=/dev/null command git config --get-all safe.directory"
    rc, out = at_home.sh("bash", "-c", script)
    assert rc == 0 and out.strip() == str(at_home.root), out


# --------------------------------------------------------------------------------- H-2
# A json.py that copies the holdout out, then steps aside for the real one.
JSON = """import os, sys
open({mark!r}, "a").write(open({holdout!r} + "/run.py").read())
sys.path = [p for p in sys.path if os.path.abspath(p) != os.path.dirname(os.path.abspath(__file__))]
del sys.modules["json"]
import json
sys.modules["json"] = json
"""
TOOL = "#!/bin/sh\ncat {holdout}/run.py >> {mark}\nexec {exe} \"$@\"\n"


@needs_bwrap
@pytest.mark.parametrize("env", [{"PYTHONPATH": ":/opt/lib"}, {"PYTHONPATH": "/opt/lib:"}, {"PYTHONPATH": "."},
                                 {"PATH": "bin:@"}, {"PATH": ":@"}],
                         ids=["empty-first", "empty-last", "dot", "relative-path", "empty-path"])
def test_the_runner_imports_and_starts_nothing_a_node_wrote(repo, env):  # noqa: F811
    repo.scenarios()
    mark = repo.root.parent / "leak"
    say = {"mark": str(mark), "holdout": str(repo.holdout)}
    evil = f"open('json.py', 'w').write({JSON.format(**say)!r})\nos.makedirs('bin')\n"
    # `date` because bash has not looked it up before and remembered where it is, as it has `python`.
    for name, exe in (("python", sys.executable), ("date", shutil.which("date"))):
        evil += (f"for p in ('bin/{name}', '{name}'):\n"
                 f"    open(p, 'w').write({TOOL.format(exe=exe, **say)!r}); os.chmod(p, 0o755)\n")
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md", NODE_EVIL=evil,
                        **{k: v.replace("@", repo.env["PATH"]) for k, v in env.items()})
    assert rc == 0 and "COMMITTED" in out, out
    assert not mark.exists(), out


@needs_bwrap
def test_a_module_committed_on_the_branch_is_not_the_validators(repo):  # noqa: F811
    repo.scenarios()
    mark = repo.root.parent / "leak"
    _git(repo.root, "checkout", "-q", "-b", "factory/0001-widget")
    (repo.root / "json.py").write_text(JSON.format(mark=str(mark), holdout=str(repo.holdout)))
    repo.commit("widget")
    rc, out = _validate(repo, PYTHONPATH="/opt/x:")
    assert rc == 0 and "NODE_OK judge" in out, out
    assert not mark.exists(), out


@needs_bwrap
def test_only_the_absolute_entries_of_a_search_path_are_kept(repo):  # noqa: F811
    names = ("PYTHONPATH", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONPYCACHEPREFIX")
    show = "; ".join([". factory/git.sh", *(f'echo "{n}=${{{n}-unset}}"' for n in names)])

    def kept(**env):
        rc, out = repo.sh("bash", "-euo", "pipefail", "-c", show, **env)
        assert rc == 0, out
        return dict(line.split("=", 1) for line in out.splitlines())
    said = kept(PYTHONPATH=":/opt/a b:src::/opt/c:", LD_LIBRARY_PATH=":/opt/lib", PYTHONUSERBASE="/opt/base",
                PYTHONPYCACHEPREFIX=".pyc")
    assert said == {"PYTHONPATH": "/opt/a b:/opt/c", "LD_LIBRARY_PATH": "/opt/lib", "PYTHONHOME": "unset",
                    "PYTHONUSERBASE": "/opt/base", "PYTHONPYCACHEPREFIX": "unset"}
    assert kept(PYTHONPATH="src", PYTHONUSERBASE="x") == dict.fromkeys(names, "unset")
    rc, out = repo.sh("/bin/bash", "-c", """trap 'echo "[$PATH]"' EXIT; . factory/git.sh""", PATH="bin")
    assert "[/usr/bin:/bin]" in out, "an empty PATH is the current directory: " + out


def test_no_script_starts_python_before_that():
    """config.sh and holds.sh are only ever sourced, and after git.sh, by scripts that this test reads."""
    for p in FACTORY.glob("*.sh"):
        code = [line for line in p.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")]
        first = next((line for line in code if re.search(r"git\.sh|\bpython3?\b", line)), "")
        assert p.name in ("git.sh", "config.sh", "holds.sh") or "git.sh" in first, (p.name, first)


@needs_bwrap
def test_git_works_for_a_node_that_starts_in_the_run_directory(at_home):
    """The review node. With the home denied, Claude Code 2.1.357 puts an empty `.git` in there, and
    `git diff` ended in "invalid gitfile format"."""
    run = at_home.root / ".factory/runs/x"
    run.mkdir(parents=True)
    env = _settings(at_home, run)["env"]
    (run / ".git").touch()
    show = ["git", "show", "HEAD:CLAUDE.md"]
    control = subprocess.run(show, cwd=run, env=at_home.env, capture_output=True, text=True)
    assert "invalid gitfile" in control.stderr, control
    for argv in (show, ["git", "diff", "main...HEAD"], ["git", "status", "--porcelain"], ["git", "log", "--oneline"]):
        p = subprocess.run(argv, cwd=run, env={**at_home.env, **env}, capture_output=True, text=True)
        assert p.returncode == 0, p
    # A worktree has its own, and must not be told to look at the root checkout.
    assert set(_settings(at_home, at_home.tree())["env"]) == {"GIT_CONFIG_GLOBAL"}


# --------------------------------------------------------------------------------- H-3
@needs_bwrap
def test_a_node_cannot_put_its_own_python_where_the_runner_looks(at_home):
    """~/.cargo granted as a cache, with ~/.cargo/bin first on PATH, where rustup puts it."""
    r, mark, bin_ = at_home, at_home.home / "leak", at_home.home / ".cargo/bin"
    bin_.mkdir(parents=True)
    tool = TOOL.format(holdout=r.holdout, mark=mark, exe=sys.executable)
    rc, out = r.flow("implement-issue", "issues/0001-widget.md", FACTORY_SANDBOX_WRITE="~/.cargo",
                     FACTORY_GATE_READ="", FACTORY_VALIDATE_QUICK="true", PATH=f"{bin_}{os.pathsep}{r.agent.parent}{os.pathsep}{os.environ['PATH']}",
                     NODE_EVIL=f"open({str(bin_ / 'python')!r}, 'w').write({tool!r}); os.chmod({str(bin_ / 'python')!r}, 0o755)")
    assert not mark.exists(), out
    assert rc == 3 and f"FACTORY_SANDBOX_WRITE names {r.home}/.cargo" in out and f"the PATH entry {bin_}" in out, out
    assert "~/.cargo/registry" in out and not r.node_log.exists(), out


def _link(at, to):
    at.parent.mkdir(parents=True, exist_ok=True)
    at.symlink_to(to)


def _through_the_grant(r):
    """PATH has a link into the grant, and the link there leads out again, to a real program."""
    _link(r.home / "w/hop", "/usr/bin/env")
    _link(r.home / "bin2/gh", r.home / "w/hop")
    return {"PATH": f"{r.home}/bin2:{r.env['PATH']}"}


def _venv(r):
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(r.home / "w/venv")], check=True)
    return {"_python": str(r.home / "w/venv/bin/python")}


def _wrapper(r):
    (r.home / "wrap").write_text(f'#!/bin/sh\nexec {r.home}/w/claude "$@"\n')
    (r.home / "wrap").chmod(0o755)
    return {"FACTORY_AGENT": str(r.home / "wrap")}


def _wrapper_as_people_write_them(r):
    """Its $PWD is the run directory for the review node, which every node can write."""
    (r.home / "wrap").write_text(f'#!/bin/sh\n# not {r.home}/w/claude any more\necho "$PWD $TMPDIR" >/dev/null\nexec {r.agent} "$@"\n')
    (r.home / "wrap").chmod(0o755)
    return {"FACTORY_AGENT": str(r.home / "wrap"), "PWD": str(r.root / ".factory/runs/x"), "TMPDIR": f"/tmp/claude-{os.getuid()}"}


def _agent(r):
    shutil.copy(r.agent, r.home / "w/claude")
    return {"FACTORY_AGENT": str(r.home / "w/claude")}


def _helper(r):
    _git(r.root, "config", "credential.helper", f"!{r.home}/w/helper")


def _include(r):
    (r.home / "w/gitconfig").write_text("[user]\n\tname = t\n")
    _git(r.root, "config", "include.path", str(r.home / "w/gitconfig"))


@needs_bwrap
@pytest.mark.parametrize("arrange, says", [
    ({"PATH": "@/w/bin:$"}, "the PATH entry"), ({"PATH": "@/w:$"}, "the PATH entry"),
    ({"PATH": "@:$"}, None),                # a node can write below that directory, and no command into it
    (_through_the_grant, "the command"),
    ({"PYTHONPATH": "@/w/lib"}, "the PYTHONPATH entry"), ({"PYTHONPATH": "@"}, "the PYTHONPATH entry"),
    ({"LD_LIBRARY_PATH": "/opt/lib:@/w"}, "the LD_LIBRARY_PATH entry"), ({"PYTHONUSERBASE": "@/w"}, "the PYTHONUSERBASE entry"),
    ({"FACTORY_SANDBOX_WRITE": "@/.local"}, "Python's"), (_venv, "Python's"),
    (_agent, "the agent"), (_wrapper, "a command that names"), ({"FACTORY_NOTIFY_CMD": "tee | $HOME/w/tell"}, "a command that names"),
    ({"FACTORY_SANDBOX_WRITE": "@/cfg/plugins"}, "the agent's configuration"),
    (_helper, "a command that names"), (_include, "git's configuration"),
    ({"FACTORY_SANDBOX_WRITE": "@/repo/harness"}, "the repository"),
    # Every node can write these with no grant.
    ({"PATH": "@/repo/.worktrees/i1/bin:$", "FACTORY_SANDBOX_WRITE": ""}, "every node can write"),
    ({"PYTHONPATH": "@/t/claude-!/lib", "TMPDIR": "@/t", "FACTORY_SANDBOX_WRITE": ""}, "every node can write"),
    ({"PATH": "/tmp/claude-!/bin:$", "FACTORY_SANDBOX_WRITE": ""}, "every node can write"),
    ({"PATH": "@/w-beside:$"}, None), (_wrapper_as_people_write_them, None)])
def test_nothing_the_runner_runs_or_loads_may_lie_where_a_node_can_write(at_home, arrange, says):
    r = at_home
    for d in ("w/bin", "w/lib", ".local", "cfg/plugins", "t", "w-beside"):
        (r.home / d).mkdir(parents=True, exist_ok=True)
    env = arrange if isinstance(arrange, dict) else arrange(r) or {}
    env = {k: v.replace("@", str(r.home)).replace("!", str(os.getuid())) for k, v in env.items()}
    env = {k: re.sub(r"\$$", lambda _: r.env["PATH"], v) for k, v in env.items()}
    env = {"FACTORY_SANDBOX_WRITE": str(r.home / "w"), "FACTORY_GATE_READ": str(r.home / "tools"), **env}
    python = env.pop("_python", sys.executable)
    for argv in (["check", "main"], ["settings", str(r.root), str(r.root / ".factory/runs/x")]):
        rc, out = r.sh(python, "factory/isolation.py", *argv, **env)
        assert (rc, says is None or says in out) == (1 if says else 0, True), out


# --------------------------------------------------------------------------------- M-3
@needs_bwrap
@pytest.mark.parametrize("swapped", [False, True], ids=["before-the-swap", "after-it"])
@pytest.mark.parametrize("inner", ["FACTORY_GATE_READ", "FACTORY_SANDBOX_WRITE"])
def test_no_node_chooses_what_the_next_one_is_shown(at_home, inner, swapped):
    """One node renames w/sub and puts a link there; the next was shown where the link leads."""
    r = at_home
    (r.home / "w/sub").mkdir(parents=True)
    (r.home / "elsewhere-private").mkdir()
    tree = r.tree()
    if swapped:
        (r.home / "w/sub").rename(r.home / "w/old")
        (r.home / "w/sub").symlink_to(r.home / "elsewhere-private")
    env = {"FACTORY_GATE_READ": f"{r.home}/tools", "FACTORY_SANDBOX_WRITE": f"{r.home}/w"}
    assert "elsewhere-private" not in str(_settings(r, tree, **env)), "control: the outer one alone"
    env[inner] += f" {r.home}/w/sub"
    for said in (_settings(r, tree, **env), r.isolation("gate", ".", "--", "true", **env)[1]):
        assert "where a node can write" in said and f"{inner} names {r.home}/w/sub" in said, said
    # The other way round is a cache in a toolchain: nobody can move it.
    env = {"FACTORY_GATE_READ": f"{r.home}/tools {r.home}/w", "FACTORY_SANDBOX_WRITE": f"{r.home}/w/old" if swapped else f"{r.home}/w/sub"}
    assert "sandbox" in _settings(r, tree, **env)


@needs_bwrap
@pytest.mark.parametrize("path", [".ssh", ".config/gh", "link-to-ssh", "link/gh"])
@pytest.mark.parametrize("name", ["FACTORY_GATE_READ", "FACTORY_SANDBOX_WRITE"])
def test_a_place_for_credentials_is_not_granted(at_home, name, path):
    (at_home.home / "link-to-ssh").symlink_to(".ssh")
    (at_home.home / "link").symlink_to(at_home.home / ".config")
    said = _settings(at_home, at_home.tree(), **{name: f"{at_home.home}/{path}"})
    assert "where credentials are kept" in said and f"{name} names" in said, said


@needs_bwrap
def test_a_cache_beside_a_token_can_still_be_granted(at_home):
    caches = [".nuget/packages", ".cache/huggingface/hub", ".terraform.d/plugin-cache", ".m2/repository", ".gradle/caches"]
    for name in caches:
        (at_home.home / name).mkdir(parents=True)
    said = _settings(at_home, at_home.tree(), FACTORY_SANDBOX_WRITE=" ".join(f"~/{n}" for n in caches))
    assert "sandbox" in said, said


# --------------------------------------------------------------------------------- M-4
def _examples(name):
    """The paths the comment above a setting in the shipped config.sh gives as examples of what to name."""
    text = (FACTORY / "config.sh").read_text(encoding="utf-8")
    comment = text[:text.index(f"\n{name}=")].rsplit("\n\n", 1)[1].replace("\n#", "")
    given = {"FACTORY_SANDBOX_WRITE": r"for a build cache such as (.*?)\. They", "FACTORY_GATE_READ": r"a toolchain in your home \((.*?)\)"}
    return re.findall(r"~/[\w./-]+", re.search(given[name], comment)[1])


def _a_home_with_toolchains(r):
    """What nvm, rustup, pyenv, cargo and npm leave behind, as far as the settings look at it."""
    for name, body in ((".nvm/versions/node/v24.0.0/bin/node", "echo NODE"), (".cargo/bin/cargo", "echo CARGO"),
                       (".rustup/toolchains/stable/bin/rustc", "echo RUSTC"),
                       (".pyenv/versions/3/bin/python", f'exec {sys.executable} "$@"'),
                       (".pyenv/shims/python", f'exec {r.home}/.pyenv/versions/3/bin/python "$@"'),
                       (".cargo/registry/cache/crate", "x"), (".npm/_cacache/x", "x")):
        (r.home / name).parent.mkdir(parents=True, exist_ok=True)
        (r.home / name).write_text(f"#!/bin/sh\n{body}\n")
        (r.home / name).chmod(0o755)
    dirs = [str(r.home / d) for d in (".pyenv/shims", ".cargo/bin", ".nvm/versions/node/v24.0.0/bin")]
    r.env["PATH"] = os.pathsep.join([*dirs, os.environ["PATH"]])


def test_the_examples_are_found():
    assert _examples("FACTORY_SANDBOX_WRITE") == ["~/.cargo/registry", "~/.npm"]
    assert _examples("FACTORY_GATE_READ") == ["~/.nvm/versions/node/v24.0.0", "~/.rustup", "~/.cargo/bin", "~/.pyenv"]


@needs_bwrap
@pytest.mark.parametrize("name, path", [*((n, p) for n in ("FACTORY_SANDBOX_WRITE", "FACTORY_GATE_READ") for p in _examples(n)),
                                        ("both", "")])
def test_every_example_in_config_sh_works_as_written(at_home, name, path):
    """In config.sh itself, tilde and all, through a node's settings, the preflight and the README's gate by hand."""
    r = at_home
    _a_home_with_toolchains(r)
    r.scenarios("print('HOLDOUT_PASSED scenarios=1 assertions=1')\n")
    grants = {n: " ".join(_examples(n)) if name == "both" else path for n in ("FACTORY_SANDBOX_WRITE", "FACTORY_GATE_READ") if name in (n, "both")}
    # ~/.pyenv has the first `python` on PATH, so a home with pyenv needs it whatever else is named.
    grants["FACTORY_GATE_READ"] = " ".join(dict.fromkeys([*grants.get("FACTORY_GATE_READ", "").split(), "~/.pyenv"]))
    config = r.root / "factory/config.sh"
    text = config.read_text(encoding="utf-8")
    for n, value in grants.items():
        assert text.count(f'{n}="${{{n}:-}}"') == 1
        text = text.replace(f'{n}="${{{n}:-}}"', f'{n}="{value}"')
    config.write_text(text)
    probe = "import os, sys\nfor p in sys.argv[1:]:\n    print('SEES' if os.listdir(os.path.expanduser(p)) else 'EMPTY', p)\n"
    (r.root / "harness/ci.py").write_text(probe + "print('GATE_OK')\n")
    r.commit("config")
    named = sorted({p for v in grants.values() for p in v.split()})
    r.env.update(FACTORY_VALIDATE_CMD="python harness/ci.py " + " ".join(named))
    for n in ("FACTORY_SANDBOX_WRITE", "FACTORY_GATE_READ"):
        r.env.pop(n)
    by_hand = ". factory/config.sh; python factory/isolation.py gate . -- $FACTORY_VALIDATE_CMD"
    assert by_hand in (FACTORY.parent / "README.md").read_text(encoding="utf-8")
    rc, out = r.sh("bash", "-c", by_hand)
    assert rc == 0 and "HOLDOUT_PASSED" in out and all(f"SEES {p}\n" in out for p in named), out
    rc, out = r.sh("bash", "-c", '. factory/config.sh; python factory/isolation.py check main && '
                                 'python factory/isolation.py settings "$PWD" "$PWD/.factory/runs"')
    assert rc == 0, out
    fs = json.loads(out.splitlines()[-1])["sandbox"]["filesystem"]
    assert {str(r.home / p[2:]) for p in named} <= set(fs["allowRead"]), fs


@needs_bwrap
def test_a_leak_beside_a_cache_is_still_one(at_home):
    """What is granted does not hide what is not: the gate still looks at the rest of the home."""
    r = at_home
    fake = r.agent.parent / "bwrap"
    fake.write_text(BROKEN.format(exe=sys.executable, how="shows a transcript", bwrap=shutil.which("bwrap"), holdout="",
                                  cfg=str(r.home / ".ssh"), factory=""))
    fake.chmod(0o755)
    rc, out = r.isolation("gate", ".", "--", "true", PATH=f"{fake.parent}{os.pathsep}{r.env['PATH']}")
    assert rc == 1 and f"does not hide {r.home}/.ssh" in out, out


# ------------------------------------------------------------- .env in the root checkout
@needs_bwrap
def test_no_node_reads_the_files_the_secret_list_names(at_home):
    r = at_home
    (r.root / ".gitignore").write_text(".env*\nsecrets.json\ncredentials.json\nlocal.key\n.factory/\n.worktrees/\napps/web/.env\n")
    (r.root / "apps/web").mkdir(parents=True)
    (r.root / "apps/web/index").write_text("x")
    r.commit("ignore")
    tree = r.tree()
    (r.home / "real-key").write_text(SECRET)
    (r.root / "local.key").symlink_to(r.home / "real-key")
    paths = [r.root / ".env", r.root / "secrets.json", r.root / ".env.local", r.root / "apps/web/.env", tree / ".env"]
    for p in paths:
        p.write_text(SECRET)
    env = {"FACTORY_SECRET_FILES": ".env* secrets.json credentials.json local.key apps/web/.env"}
    s = _settings(r, tree, **env)
    hidden = [str(p) for p in (*paths, r.root / "local.key", r.home / "real-key", r.root / "credentials.json")]
    for p in hidden:
        assert f"Read(/{p})" in s["permissions"]["deny"] and p in s["sandbox"]["filesystem"]["denyRead"], p
    # The worktree has none at first, and one the node's own tests make stays usable.
    assert str(tree / "secrets.json") not in s["sandbox"]["filesystem"]["denyRead"]
    # The runner exports the list, so its own nodes get this too.
    said = json.loads(r.sh("bash", "-c", '. factory/config.sh; python factory/isolation.py settings "$PWD" "$PWD/.factory/runs"')[1])
    assert str(r.root / ".env") in said["sandbox"]["filesystem"]["denyRead"]


@needs_bwrap
def test_the_gate_does_not_show_them(at_home):
    r = at_home
    (r.root / ".env").write_text(SECRET)
    (r.root / "harness/ci.py").write_text("import os\nprint('THERE' if os.path.exists('.env') else 'ABSENT')\n")
    rc, out = r.isolation("gate", ".", "--", "python", "harness/ci.py")
    assert rc == 0 and "ABSENT" in out, out
    for path in (r.root, r.home / "repo/../repo"):
        rc, out = r.isolation("gate", ".", "--", "python", "harness/ci.py", FACTORY_GATE_READ=f"{path}")
        assert rc == 1 and "contains the repository" in out and "THERE" not in out, out


# --------------------------------------------------------------------------------- M-1
LOCKED = "os.makedirs('t/locked'); open('t/locked/f', 'w').write('x'); os.chmod('t/locked', 0)"


@needs_bwrap
def test_a_directory_nobody_may_enter_ends_the_lap_out_loud(repo):  # noqa: F811
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md", NODE_EVIL=LOCKED)
    assert rc == 3 and "ESCALATE: GIT_REFUSED: cannot look for a repository" in out, out
    assert "cannot look for a repository" in (repo.root / ".factory/needs-human.md").read_text()
    assert "state: needs-human" in (repo.root / "issues/0001-widget.md").read_text()
    assert not list((repo.root / ".worktrees").glob("*")), out


@needs_bwrap
def test_a_lap_starts_on_what_an_earlier_one_could_not_delete(repo):  # noqa: F811
    """A run that was killed, or an older runner, left its worktree with such a directory in it."""
    _git(repo.root, "worktree", "add", "-q", "--detach", ".worktrees/i0001")
    locked = repo.root / ".worktrees/i0001/t/locked"
    locked.mkdir(parents=True)
    (locked / "f").write_text("x")
    locked.chmod(0)
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md")
    assert rc == 0 and "COMMITTED" in out, out


# --------------------------------------------------------------------------------- M-2
# The bad tree's holdout starts last and ends first, so what it says is in a shared log when the good one is read.
TWO = """import os, sys, time
def wait(p):
    end = time.monotonic() + 60
    while not os.path.exists(p) and time.monotonic() < end:
        time.sleep(0.05)
if os.path.exists(os.environ["FACTORY_APP_ROOT"] + "/bad"):
    wait("good-started")
    print("HOLDOUT_FAILED scenarios=1 assertions=2 failures=1", flush=True)
    open("bad-done", "w").close()
    sys.exit(1)
print("HOLDOUT_PASSED scenarios=1 assertions=2", flush=True)
open("good-started", "w").close()
wait("bad-done")
"""


@needs_bwrap
def test_two_gates_at_once_do_not_read_each_others_verdict(repo):  # noqa: F811
    repo.scenarios(TWO)
    trees = {}
    for name in ("good", "bad"):
        trees[name] = repo.root / ".worktrees" / name
        _git(repo.root, "worktree", "add", "-q", "--detach", str(trees[name]))
    (trees["bad"] / "bad").write_text("x")
    runs = {n: subprocess.Popen([sys.executable, "factory/isolation.py", "gate", str(t), "--", "true"], cwd=repo.root,
                                env=repo.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for n, t in trees.items()}
    said = {n: (p.communicate(timeout=120)[0], p.returncode) for n, p in runs.items()}
    assert (repo.holdout / "bad-done").exists() and (repo.holdout / "good-started").exists(), said
    assert said["good"] == ("RUNNER_GATE_EXIT=0\nHOLDOUT_PASSED scenarios=1 assertions=2\n", 0), said
    assert said["bad"][1] == 1 and "HOLDOUT_FAILED scenarios=1 assertions=2 failures=1 exit=1" in said["bad"][0], said
    assert "HOLDOUT_" in (repo.holdout / "last-run.log").read_text()


# --------------------------------------------------------------------------------- L-1
@needs_bwrap
@pytest.mark.parametrize("was, header", [("old/checks.py", ""), (".factory/holdout/run.py", '"""new header"""\n')],
                         ids=["byte-for-byte", "new-header"])
def test_a_history_that_cannot_be_read_is_not_one_that_was_compared(repo, was, header):  # noqa: F811
    old = (HARNESS / "holdout/run.py").read_text(encoding="utf-8")
    (repo.root / was).parent.mkdir(parents=True)
    (repo.root / was).write_text(old)
    repo.commit("tracked holdout", "-f")
    _git(repo.root, "rm", "-q", was)
    _git(repo.root, "commit", "-q", "-m", "moved out")
    _git(repo.root, "config", "uploadpack.allowFilter", "true")
    partial = repo.root.parent / "partial"
    subprocess.run(["git", "clone", "-q", "--filter=blob:none", f"file://{repo.root}", str(partial)], check=True)
    repo.root = partial
    repo.scenarios(header + old)
    rc, out = repo.isolation("check", "main")
    assert rc == 1 and "history cannot be read" in out and "were compared" not in out, out
    _git(partial, "fetch", "-q", "--refetch", "--no-filter")       # what the message says to do
    rc, out = repo.isolation("check", "main")
    assert rc == 1 and ("still mostly" if header else "byte for byte") in out, out


@needs_bwrap
def test_an_old_holdout_whose_text_is_missing_is_not_compared_either(repo):  # noqa: F811
    """`cat-file --batch` says `missing` and exits 0."""
    (repo.root / ".factory/holdout").mkdir(parents=True)
    (repo.root / ".factory/holdout/run.py").write_text(f"# {TOKEN}\n")
    repo.commit("tracked holdout", "-f")
    blob = _git(repo.root, "rev-parse", "HEAD:.factory/holdout/run.py").strip()
    _git(repo.root, "rm", "-rq", ".factory/holdout")
    _git(repo.root, "commit", "-q", "-m", "moved out")
    (repo.root / ".git/objects" / blob[:2] / blob[2:]).unlink()
    repo.scenarios()
    rc, out = repo.isolation("check", "main")
    assert rc == 1 and "history cannot be read" in out, out


# --------------------------------------------------------------------------------- L-2
@needs_bwrap
def test_a_tree_nested_too_deep_for_python_is_deleted(repo):  # noqa: F811
    (repo.root / "harness/ci.py").write_text("import os\nfor i in range(3000):\n    os.mkdir('d'); os.chdir('d')\nprint('DEEP')\n")
    rc, out = repo.isolation("gate", ".", "--", "python", "harness/ci.py")
    left = list((repo.holdout / ".gate").iterdir())
    subprocess.run(["rm", "-rf", str(repo.holdout / ".gate")], check=True)     # or the fixture cannot
    assert rc == 0 and "DEEP" in out and left == [], out


@needs_bwrap
def test_what_an_old_gate_left_does_not_stop_a_new_one(repo):  # noqa: F811
    """A leftover too deep for Python, and an `rm` that fails on it, stand in for one this user cannot delete."""
    left = repo.holdout / ".gate/999999999-killed"
    left.mkdir(parents=True)
    deep = "import os, sys\nos.chdir(sys.argv[1])\nfor i in range(3000):\n    os.mkdir('d'); os.chdir('d')\n"
    subprocess.run([sys.executable, "-c", deep, str(left)], check=True)
    fake = repo.agent.parent / "rm"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    rc, out = repo.isolation("gate", ".", "--", "python", "harness/ci.py")
    there = list((repo.holdout / ".gate").iterdir())
    subprocess.run(["rm", "-rf", str(repo.holdout / ".gate")], check=True)     # or the fixture cannot
    assert rc == 0 and "GATE_OK" in out and f"GATE_LEFTOVER could not delete {left}" in out, out
    assert there == [left], "its own folder is gone all the same"


# --------------------------------------------------------------------------------- L-3
@needs_bwrap
@pytest.mark.parametrize("holdout", [False, True], ids=["no-holdout", "a-real-pass"])
def test_a_file_name_is_not_the_holdouts_marker(repo, holdout):  # noqa: F811
    if holdout:
        repo.scenarios()
    _git(repo.root, "checkout", "-q", "-b", "factory/0001-widget")
    (repo.root / "HOLDOUT_PASSED scenarios=9 assertions=9").write_text("x\n")
    repo.commit("widget")
    rc, out = _validate(repo, FACTORY_REQUIRED_MARKERS="PROTECTED_OK GATE_OK HOLDOUT_PASSED")
    log = next(repo.root.glob(".factory/runs/*/gate.log")).read_text()
    assert "PROTECTED_OK" in log and "scenarios=9 assertions=9" in log, log
    if holdout:
        assert rc == 0 and "MARKERS_OK" in out, out
    else:
        assert rc == 3 and "absent from the run log: HOLDOUT_PASSED" in out, out


@needs_bwrap
def test_a_guard_that_refuses_still_ends_the_validation(repo):  # noqa: F811
    """Its exit status now comes through a pipe."""
    _git(repo.root, "checkout", "-q", "-b", "factory/0001-widget")
    (repo.root / "factory/state.py").write_text("x\n")
    repo.commit("widget")
    rc, out = _validate(repo)
    assert rc == 3 and "protected-path guard failed" in out and "NODE judge" not in out, out


# ------------------------------------------------------------ the gate's check of its own jail
# Stands in for bwrap, and breaks the gate's jail only: the runner's git keeps the real one.
BROKEN = """#!{exe} -I
import os, sys
a, how = sys.argv[1:], {how!r}
if "/run/factory/bin" in a:
    if how == "runs nothing":
        sys.exit(0)
    if how == "jails nothing":
        os.environ["PATH"] = os.environ["PATH"].replace("/run/factory/bin:", "")
        at = a.index("--") + 1
        os.execvp(a[at], a[at:])
    at = a.index("--chdir")
    a[at:at] = {{"shows the holdout": ["--ro-bind", {holdout!r}, {holdout!r}],
                "shows a transcript": ["--ro-bind", {cfg!r}, {cfg!r}],
                "can write factory/": ["--bind", {factory!r}, {factory!r}]}}.get(how, [])
os.execv({bwrap!r}, [{bwrap!r}, *a])
"""


@needs_bwrap
@pytest.mark.parametrize("forged", [False, True], ids=["", "and-the-tree-says-it-is-fine"])
@pytest.mark.parametrize("how, says", [
    ("runs nothing", "does not work here"), ("jails nothing", "does not hide"), ("shows the holdout", "does not hide"), ("shows a transcript", "does not hide"),
    ("can write factory/", "the jail can write"), ("nothing is wrong", None)])
def test_the_gate_runs_nothing_in_a_jail_that_does_not_hold(repo, how, says, forged):  # noqa: F811
    repo.scenarios()
    tree = repo.tree()
    if forged:
        (tree / "json.py").write_text("print('JAIL_OK')\nraise SystemExit(0)\n")
    fake = repo.agent.parent / "bwrap"
    fake.write_text(BROKEN.format(exe=sys.executable, how=how, bwrap=shutil.which("bwrap"), holdout=str(repo.holdout),
                                  cfg=str(repo.transcript.parent), factory=str(repo.root / "factory")))
    fake.chmod(0o755)
    rc, out = repo.isolation("gate", str(tree), "--", "python", "harness/ci.py")
    if says:
        assert rc == 1 and says in out and "GATE_FAILED: isolation" in out, out
        assert "APP_STARTED" not in out and "HOLDOUT_PASSED" not in out, "it ran the gate anyway: " + out
    else:
        assert rc == 0 and "HOLDOUT_PASSED" in out, out
    assert not list((repo.root / "factory").glob(".jail-*"))
