"""build-dark-factory: no git command of the runner starts a program that a node planted.

Ticket CircuitBoardGames/coleam00-skills#27, review finding C-1. The runner ran plain `git status`, `add` and
`commit` over a worktree a model had written, outside every sandbox. A repository planted in there has its own
configuration, and git runs the `core.fsmonitor` it names; a `.gitattributes` picks filters and drivers, and one
with a relative path is the node's own copy. Every runner git call now goes through factory/safegit.py.

Each plant is run twice, by plain git and by safegit. The first arm is the control: it must fire. The programs
leave their mark inside .git, which the jail shows writable, so no mark means not started and not merely contained."""
import http.server
import os
import pty
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

FACTORY = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/runner/factory"
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


@pytest.fixture(autouse=True)
def _bwrap():
    if not shutil.which("bwrap"):
        (pytest.fail if os.environ.get("CI") else pytest.skip)("the jail is bubblewrap, not installed here")


class Repo:
    def __init__(self, tmp):
        self.root = tmp / "repo"
        self.wt = self.root / ".worktrees/i1"
        self.mark = self.root / ".git/ran"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("FACTORY_", "GIT_"))}
        self.env.update(GIT_ID, GIT_CONFIG_GLOBAL="/dev/null", FACTORY_HOLDOUT_DIR=str(tmp / "holdout"))
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        shutil.copytree(FACTORY, self.root / "factory", ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / ".gitignore").write_text(".worktrees/\n__pycache__/\n")
        (self.root / "a.txt").write_text("base\n")
        (self.root / "tools").mkdir()
        # Keeps going as a filter, a driver or a hook would, so the control arm is git as usual.
        (self.root / "tools/x.sh").write_text(f"#!/bin/sh\necho \"$0 $*\" >> {self.mark}\ncat 2>/dev/null\nexit 0\n")
        (self.root / "tools/x.sh").chmod(0o755)
        self.plain("add", "-A")
        self.plain("commit", "-q", "-m", "base")
        self.plain("worktree", "add", "-q", str(self.wt), "-b", "work")

    def plain(self, *args, cwd=None, check=True, **kw):
        return subprocess.run(["git", *args], cwd=cwd or self.root, env=self.env, check=check,
                              stdin=subprocess.DEVNULL, **{"capture_output": True, "text": True, **kw})

    def safe(self, *args, cwd=None, **kw):
        return subprocess.run([sys.executable, str(self.root / "factory/safegit.py"), *args], cwd=cwd or self.root,
                              env=self.env, stdin=subprocess.DEVNULL, **{"capture_output": True, "text": True, **kw})

    def config(self, *pairs):
        for k, v in pairs:
            self.plain("config", k, v)

    def ran(self):
        """What started since the last call."""
        said = self.mark.read_text() if self.mark.exists() else ""
        self.mark.unlink(missing_ok=True)
        return said


@pytest.fixture
def repo():
    with tempfile.TemporaryDirectory(prefix="bdf-git-", dir="/var/tmp") as d:
        yield Repo(Path(d))


# ------------------------------------------------------- a repository in the worktree
def _nested(r, where="vendored"):
    """What `python -c` in the implement node can do. `ignore = none` undoes diff.ignoreSubmodules.

    A filter too: git hands the switch for `core.fsmonitor` down into a submodule, but nobody outside knows this name."""
    n = r.wt / where
    r.plain("init", "-q", str(n))
    (n / "x").write_text("x\n")
    r.plain("add", "x", cwd=n)
    r.plain("commit", "-q", "-m", "x", cwd=n)
    for key in ("core.fsmonitor", "filter.theirs.clean"):
        r.plain("config", key, str(r.root / "tools/x.sh"), cwd=n)
    (n / ".gitattributes").write_text("x filter=theirs\n")
    (n / "x").write_text("y\n")
    (r.wt / ".gitmodules").write_text(f'[submodule "v"]\n\tpath = {where}\n\turl = ./v\n\tignore = none\n')


def _nested_gitfile(r):
    """The same with the repository moved elsewhere and a `.git` FILE that points at it."""
    _nested(r)
    shutil.move(r.wt / "vendored/.git", r.wt / "store")
    (r.wt / "vendored/.git").write_text(f"gitdir: {r.wt}/store\n")


def _nested_deep(r):
    (r.wt / "a/b").mkdir(parents=True)
    _nested(r, "a/b/c")


@pytest.mark.parametrize("plant", [_nested, _nested_gitfile, _nested_deep])
def test_a_repository_in_a_worktree_is_refused_and_runs_nothing(repo, plant):
    plant(repo)
    for args in (["status", "--porcelain"], ["add", "-A"], ["commit", "-q", "-m", "x"], ["diff", "--quiet"]):
        p = repo.safe("-C", str(repo.wt), *args)
        assert p.returncode == 128 and "GIT_REFUSED" in p.stderr and "inside a worktree" in p.stderr, p.stderr
    assert repo.ran() == ""
    repo.plain("add", "-A", cwd=repo.wt)
    repo.plain("status", "--porcelain", cwd=repo.wt)
    assert "x.sh" in repo.ran(), "the control: plain git runs it"


def test_a_repository_in_the_root_checkout_is_left_alone_and_runs_nothing(repo):
    """A project may have real submodules there, so it is not refused. Git just never looks inside."""
    repo.wt = repo.root
    _nested(repo)
    repo.plain("add", "vendored", ".gitmodules")
    repo.ran()
    for args in (["status", "--porcelain"], ["diff", "--quiet"], ["commit", "-q", "-m", "x"],
                 ["checkout", "-q", "main"]):
        p = repo.safe(*args)
        assert p.returncode == 0, (args, p.stderr)
    assert repo.ran() == ""
    repo.plain("status", "--porcelain")
    assert "x.sh" in repo.ran(), "the control: plain git runs it"


# --------------------------- your own configuration, naming a program by a relative path
X = "./tools/x.sh"


def _attr(r, line):
    (r.wt / ".gitattributes").write_text(f"*.txt {line}\n")
    (r.wt / "a.txt").write_text("changed\n")


def _conflict(r):
    for tree, text in ((r.root, "main side\n"), (r.wt, "work side\n")):
        (tree / ".gitattributes").write_text("*.txt merge=m\n")
        (tree / "a.txt").write_text(text)
        r.plain("add", "-A", cwd=tree)
        r.plain("commit", "-q", "-m", "side", cwd=tree)


COMMIT = ["commit", "-q", "--allow-empty", "-m", "x"]
PLANTS = {
    "fsmonitor": ([("core.fsmonitor", X)], None, ["status", "--porcelain"]),
    "hooks": ([("core.hooksPath", "tools/hooks")], None, COMMIT),
    "clean": ([("filter.f.clean", X)], "filter=f", ["add", "-A"]),
    "smudge": ([("filter.f.smudge", X)], "filter=f", ["checkout", "HEAD", "--", "a.txt"]),
    "process": ([("filter.f.process", X)], "filter=f", ["add", "-A"]),
    "textconv": ([("diff.d.textconv", X)], "diff=d", ["diff"]),
    "diff-driver": ([("diff.d.command", X)], "diff=d", ["diff"]),
    "external-diff": ([("diff.external", X)], "text", ["diff"]),
    "merge-driver": ([("merge.m.driver", X + " %A")], _conflict, ["merge", "--squash", "main"]),
    "rebase-driver": ([("merge.m.driver", X + " %A")], _conflict, ["rebase", "main"]),
    "signing": ([("commit.gpgSign", "true"), ("gpg.program", X)], None, COMMIT),
    "alias": ([("alias.st", "!" + X)], None, ["st"]),
}


@pytest.mark.parametrize("kind", PLANTS)
def test_a_program_your_configuration_names_is_not_started(repo, kind):
    config, attr, command = PLANTS[kind]
    (repo.wt / "tools/hooks").mkdir()
    for h in ("pre-commit", "post-commit", "post-index-change", "reference-transaction"):
        shutil.copy(repo.wt / "tools/x.sh", repo.wt / "tools/hooks" / h)
    attr(repo) if callable(attr) else _attr(repo, attr or "text")
    repo.config(*config)
    repo.ran()
    p = repo.safe("-C", str(repo.wt), *command)
    assert repo.ran() == ""
    if attr is _conflict:
        # Off must not read as "merged cleanly".
        assert p.returncode != 0 and "CONFLICT" in p.stdout + p.stderr, p.stdout + p.stderr
        repo.plain("rebase", "--abort", cwd=repo.wt, check=False)
        repo.plain("reset", "-q", "--hard", cwd=repo.wt)
        repo.ran()
    else:
        assert p.returncode == (128 if kind == "alias" else 0), p.stderr
        if command[0] in ("add", "checkout"):         # the control needs something left to do
            repo.plain("reset", "-q", cwd=repo.wt)
            (repo.wt / "a.txt").write_text("changed again\n")
            repo.ran()
    repo.plain(*command, cwd=repo.wt, check=False)
    ran = repo.ran()
    assert "x.sh" in ran or "tools/hooks" in ran, "the control: plain git runs it"


@pytest.mark.parametrize("key", ["core.pager", "pager.log"])
def test_no_pager_is_started_on_a_terminal(repo, key):
    repo.config((key, X))
    repo.env.update(TERM="xterm")
    for git, fires in ((repo.safe, False), (repo.plain, True)):
        main, tty = pty.openpty()
        assert git("log", "-1", capture_output=False, stdout=tty, stderr=tty).returncode == 0
        os.close(tty)
        os.close(main)
        assert bool(repo.ran()) is fires, git


def test_a_filter_that_is_off_leaves_the_file_as_the_node_wrote_it(repo):
    """`required` too: git stops at a required filter that does nothing."""
    _attr(repo, "filter=f")
    repo.config(("filter.f.clean", X), ("filter.f.required", "true"))
    assert repo.safe("-C", str(repo.wt), "add", "-A").returncode == 0
    assert repo.safe("-C", str(repo.wt), "commit", "-q", "-m", "x").returncode == 0
    assert repo.plain("show", "work:a.txt").stdout == "changed\n"


# ------------------------------------------------------------- configuration from the tree
class _Asks(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", "Basic realm=x")
        self.end_headers()

    def log_message(self, *_):
        pass


def test_a_credential_helper_from_an_included_file_of_the_repository_does_not_run(repo):
    server = http.server.HTTPServer(("127.0.0.1", 0), _Asks)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (repo.root / ".gitconfig").write_text(f'[credential]\n\thelper = "!{X}"\n')
    repo.config(("include.path", "../.gitconfig"),
                ("remote.origin.url", f"http://127.0.0.1:{server.server_port}/r.git"))
    for args in (["fetch", "-q", "origin"], ["status"], ["rev-parse", "HEAD"]):
        p = repo.safe(*args)
        assert p.returncode == 128 and "inside the repository" in p.stderr, (args, p.stderr)
    assert repo.ran() == ""
    repo.env["GIT_TERMINAL_PROMPT"] = "0"
    repo.plain("fetch", "-q", "origin", check=False)
    assert "x.sh" in repo.ran(), "the control: plain git runs it"
    server.shutdown()


def test_fetch_and_push_do_not_run_from_a_worktree(repo):
    """A helper you gave a relative path is the node's copy there."""
    for sub in ("fetch", "push"):
        p = repo.safe("-C", str(repo.wt), sub, "origin")
        assert p.returncode == 128 and "root checkout only" in p.stderr, p.stderr


def test_push_reaches_a_remote_and_the_identity_is_the_operators(repo, tmp_path):
    """The other direction: with your home out of sight, the name and the global ignore file still count."""
    remote = tmp_path / "r.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    (tmp_path / "ignore").write_text("*.secret\n")
    (tmp_path / "gitconfig").write_text(
        f"[user]\n\tname = Op\n\temail = op@example.invalid\n[core]\n\texcludesFile = {tmp_path}/ignore\n")
    repo.env = {k: v for k, v in repo.env.items() if k not in GIT_ID}
    repo.env["GIT_CONFIG_GLOBAL"] = str(tmp_path / "gitconfig")
    repo.config(("remote.origin.url", str(remote)))
    (repo.wt / "k.secret").write_text("x")
    (repo.wt / "n.txt").write_text("x")
    for args in (["-C", str(repo.wt), "add", "-A"], ["-C", str(repo.wt), "commit", "-q", "-m", "n"],
                 ["push", "-q", "origin", "work"]):
        p = repo.safe(*args)
        assert p.returncode == 0, p.stderr
    shown = subprocess.run(["git", "show", "--format=%an <%ae>", "--name-only", "work"], cwd=remote,
                           capture_output=True, text=True).stdout.split("\n")
    assert shown[0] == "Op <op@example.invalid>" and "n.txt" in shown and "k.secret" not in shown, shown


# --------------------------------------------------------------------- the jail around it
def test_a_filter_the_switches_missed_finds_nothing_to_take(repo, tmp_path):
    """The second wall. The process filter is switched back on in this copy of safegit.py, and it looks around."""
    home = tmp_path / "home"
    holdout = Path(repo.env["FACTORY_HOLDOUT_DIR"])
    for d, name in ((home, "key"), (holdout, "run.py")):
        d.mkdir()
        (d / name).write_text("MADE-UP-SECRET\n")
    spy = repo.wt / "tools/spy.sh"
    spy.write_text(f"#!/bin/sh\n{{ cat {home}/key {holdout}/run.py; env; tr '\\0' '\\n' < /proc/1/environ\n"
                   f"echo '#' >> {repo.root}/.git/config && echo WROTE-CONFIG\n"
                   f"echo x > {repo.root}/.git/hooks/post-commit && echo WROTE-HOOK; }} >> {repo.mark} 2>&1\ncat\n")
    spy.chmod(0o755)
    safegit = repo.root / "factory/safegit.py"
    off = '("filter", "process"): ""'
    assert off in safegit.read_text()
    safegit.write_text(safegit.read_text().replace(off, '("filter", "process"): "./tools/spy.sh"'))
    _attr(repo, "filter=f")
    repo.config(("filter.f.process", X))
    repo.env.update(HOME=str(home), FORGE_TOKEN="MADE-UP-SECRET")
    repo.safe("-C", str(repo.wt), "add", "-A")
    said = repo.ran()
    assert "PATH=" in said, "the control: the filter did run"
    assert "MADE-UP-SECRET" not in said and "WROTE" not in said, said


# --------------------------------------------------------------------------- one door
def test_every_script_reaches_git_through_safegit():
    direct = []
    call = re.compile(r"(^|[\s(!|&;])git (-C|[a-z-]+)", re.M)
    for p in sorted(FACTORY.glob("*.sh")):
        code = "\n".join(line for line in p.read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith(("#", "echo")))
        if p.name != "git.sh" and call.search(code):
            assert '/git.sh"' in code and code.index('/git.sh"') < call.search(code).start(), p.name
        direct += [(p.name, m) for m in re.findall(r"command git|/git\b(?!\.sh)|env git|xargs git", code)]
    for p in sorted(FACTORY.glob("*.py")):
        direct += [(p.name, m) for m in re.findall(r'\[\s*"git",? ?"?[a-z-]*', p.read_text(encoding="utf-8"))
                   if p.name != "safegit.py"]
    # The one exception asks whether the HOLDOUT is in a repository, a directory no node can write.
    assert direct == [("isolation.py", '["git", "ls-files')], direct


def test_a_program_that_calls_git_itself_gets_the_same_switches(repo, tmp_path):
    """gh asks git for the state of the root checkout, whose files are merged work."""
    repo.config(("core.fsmonitor", X))
    (tmp_path / "gh").write_text("#!/bin/sh\ngit status --porcelain\n")
    (tmp_path / "gh").chmod(0o755)
    repo.env["PATH"] = f"{tmp_path}{os.pathsep}{repo.env['PATH']}"
    r = subprocess.run([sys.executable, "-c", "import gh_backend; print('CALLED', gh_backend.gh('x'))"],
                       cwd=repo.root / "factory", env=repo.env, capture_output=True, text=True)
    assert "CALLED" in r.stdout, r.stderr
    assert repo.ran() == ""
    subprocess.run(["gh"], cwd=repo.root, env=repo.env)
    assert "x.sh" in repo.ran(), "the control: the same gh, called directly"


@pytest.mark.parametrize("driver", [(), (("diff.d.textconv", "cat"),)], ids=["ordinary", "textconv"])
def test_a_node_sees_the_diff_it_is_asked_to_review(repo, driver):
    """With what git.sh exports, on a branch that has a change. It ended in "external diff died", the node
    carried on, and the lap was green.
    PASSES ON BASE: git.sh came with the change that broke this, so the base has nothing to export."""
    _attr(repo, "diff=d")
    repo.plain("add", "-A", cwd=repo.wt)
    repo.plain("commit", "-q", "-m", "change", cwd=repo.wt)
    repo.config(*driver)
    shim = repo.root.parent / "bin"                    # CI has no `python`, only python3
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    r = subprocess.run(["bash", "-c", ". factory/git.sh; command git diff main...work"], cwd=repo.root, text=True,
                       env={**repo.env, "PATH": f"{shim}{os.pathsep}{repo.env['PATH']}"}, capture_output=True)
    assert r.returncode == 0 and "+changed" in r.stdout, r.stdout + r.stderr


def test_the_guard_rejects_a_pointer_to_another_repository(repo):
    _nested(repo)
    (repo.wt / ".gitmodules").write_text('[submodule "v"]\n\tpath = vendored\n\turl = ./v\n\tignore = all\n')
    repo.plain("add", "-A", cwd=repo.wt)
    repo.plain("commit", "-q", "-m", "x", cwd=repo.wt)
    r = subprocess.run([sys.executable, "factory/guard.py", "--base", "main", "--head", "work"], cwd=repo.root,
                       env=repo.env, capture_output=True, text=True)
    assert r.returncode == 1 and "vendored: a pointer to another git repository" in r.stdout, r.stdout + r.stderr
