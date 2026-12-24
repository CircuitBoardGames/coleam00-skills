"""build-dark-factory: what the review of the fixes for tickets #76, #77, #78 and #80 found.

Tickets CircuitBoardGames/coleam00-skills#76, #77, #78 and #80. A pnpm store of its own was refused, which is what the
refusal told people to use. A NUL byte hid a changed requirements file from the judge. At level 1 nothing limited the
open PRs. A link in ~/.local/bin, or a path written `${XDG_CACHE_HOME:-$HOME/.cache}/x`, led a node to what the next
shell runs. A merge that waited too long, or met staged files, parked PRs that nothing was wrong with. Every home, key
and token here is made up."""
import os
import signal
import subprocess
import sys

import pytest
from test_a_hold_outlives_the_tick import CLEAN, PR, held  # noqa: F401
from test_a_requeue_ends_and_loses_nothing import live  # noqa: F401
from test_github_pr_is_what_was_checked import hub  # noqa: F401
from test_guard_sees_every_path import branch  # noqa: F401
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401
from test_node_home_and_runner_python import _settings, at_home  # noqa: F401
from test_one_merge_at_a_time import (BEFORE_THE_COMMIT_IS_COMPARED, HOLD_LOCK, _pause_before, _paused, _state, _wait,  # noqa: F401
                                      holder)
from test_small_points_of_the_third_review import _pnpm, _write


# ------------------------------------------------------------------ a cache that shares files with what is installed
@needs_bwrap
def test_a_pnpm_store_of_its_own_is_granted_beside_a_linked_command(at_home):  # noqa: F811
    """PASSES ON BASE: main grants it too; 8e0af94, earlier on this branch, refused it."""
    r = at_home
    _, env = _pnpm(r, link=True)
    store = r.home / "factory-store"
    _write(store / "v10/files/ab/cdef", "the program\n")
    os.link(store / "v10/files/ab/cdef", r.home / "a-project-of-yours")      # links of its own are no matter
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE=str(store), **env)
    assert "sandbox" in said and str(store) in said["sandbox"]["filesystem"]["allowWrite"], said


@needs_bwrap
def test_a_uv_cache_that_holds_the_runners_own_modules_is_refused(at_home):  # noqa: F811
    """uv makes hard links from its cache into a virtual environment; here one is made by hand."""
    r = at_home
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(r.home / "venv")], check=True)
    [site] = (r.home / "venv/lib").glob("python3*/site-packages")
    _write(r.home / ".cache/uv/archive-v0/x/startup.pth", "")
    _write(r.home / "own-uv/archive-v0/x/startup.pth", "")
    os.link(r.home / ".cache/uv/archive-v0/x/startup.pth", site / "startup.pth")
    tree = r.tree()

    def ask(grant):
        return r.sh(str(r.home / "venv/bin/python"), "factory/isolation.py", "settings", str(tree),
                    str(r.root / ".factory/runs/x"), FACTORY_SANDBOX_WRITE=grant)
    rc, out = ask("~/own-uv")
    assert rc == 0, "control: " + out
    rc, out = ask("~/.cache/uv")
    assert rc == 1 and f"{site}/startup.pth, by a hard link" in out and "UV_CACHE_DIR" in out, out


@needs_bwrap
def test_an_agent_that_is_a_file_of_the_cache_is_refused(at_home):  # noqa: F811
    r = at_home
    (r.home / "w").mkdir()
    os.link(r.agent, r.home / "w/cli.js")
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/w")
    assert f"a file in it is also {r.agent}" in said, said


# ------------------------------------------------------------------ what your other shells run
@needs_bwrap
def test_a_command_that_is_a_link_into_the_grant_is_found_with_a_short_path(at_home):  # noqa: F811
    r = at_home
    tool = r.home / ".local/share/uv/python/x/bin/python"
    _write(tool, "#!/bin/sh\n")
    (r.home / ".local/bin").mkdir(parents=True)
    (r.home / ".local/bin/python").symlink_to(tool)
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/.local/share/uv")
    assert f"the command {r.home}/.local/bin/python" in said, said


P10K = 'source "${XDG_CACHE_HOME:-$HOME/.cache}/p10k-instant-prompt-${(%):-%n}.zsh"\n'


@needs_bwrap
@pytest.mark.parametrize("grant, line", [(".cache", P10K), (".cache/zsh", ". ${XDG_CACHE_HOME:-~/.cache}/zsh/init.zsh\n"),
                                         ("w", "export PATH=${MORE:=/opt/x:${HOME}/w/cmd}:$PATH\n"),
                                         (".cache/zsh", 'source "$HOME"/.cache/zsh/init.zsh\n'),
                                         (".cache/zsh", '. "${XDG_CACHE_HOME:-"$HOME/.cache"}/zsh/init.zsh"\n')],
                         ids=["powerlevel10k", "below-the-default", "in-a-default", "quoted-home", "quoted-default"])
def test_a_path_behind_a_default_is_read(at_home, grant, line):  # noqa: F811
    """`in-a-default` PASSES ON BASE."""
    r = at_home
    (r.home / grant).mkdir(parents=True)
    _write(r.home / ".zshrc", line)
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE=f"~/{grant}")
    assert f"what {r.home}/.zshrc names, {r.home}/{grant}/" in said, said


@needs_bwrap
def test_a_cache_beside_such_a_path_is_still_granted__control(at_home):  # noqa: F811
    """PASSES ON BASE."""
    r = at_home
    (r.home / ".cache/pre-commit").mkdir(parents=True)
    _write(r.home / ".zshrc", P10K)
    assert "sandbox" in _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/.cache/pre-commit")


@needs_bwrap
def test_a_quoted_home_is_not_read_as_the_home_itself(at_home):  # noqa: F811
    """PASSES ON BASE: main follows no links; at 43d5791 every link in the home was `a command`."""
    r = at_home
    (r.home / "disk/npm").mkdir(parents=True)
    (r.home / ".npm").symlink_to(r.home / "disk/npm")
    _write(r.home / ".bashrc", 'export PATH="$HOME"/bin:$PATH\n')
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/.npm")
    assert "sandbox" in said, said


@needs_bwrap
@pytest.mark.parametrize("command", ['"$HOME"/w/tell', "python3 -c 'run(\"@/w/tell\",\"-q\")'"], ids=["shell", "program"])
def test_the_quotes_in_a_command_of_yours_hide_no_path(at_home, command):  # noqa: F811
    """`program` PASSES ON BASE: there the quotes stand between two paths."""
    r = at_home
    (r.home / "w").mkdir()
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/w", FACTORY_NOTIFY_CMD=command.replace("@", str(r.home)))
    assert f"a command that names {r.home}/w/tell" in said, said


@needs_bwrap
def test_a_nul_byte_in_a_startup_file_ends_no_check(at_home):  # noqa: F811
    r, tree = at_home, at_home.tree()
    _write(r.home / ".bashrc", "export PATH=$HOME/w/cmd\0:$PATH\n")
    (r.home / "w").mkdir()
    assert "sandbox" in _settings(r, tree)
    said = _settings(r, tree, FACTORY_SANDBOX_WRITE="~/w")
    assert f"{r.home}/w/cmd" in said and "Traceback" not in said, said


@needs_bwrap
def test_a_cache_nested_very_deep_ends_the_gate_with_its_line(at_home):  # noqa: F811
    r = at_home
    here = os.getcwd()
    try:
        os.chdir(r.home / "cache")
        for _ in range(1100):
            os.mkdir("d")
            os.chdir("d")
        os.chdir(here)
        rc, out = r.isolation("gate", ".", "--", "python", "harness/ci.py")
    finally:
        os.chdir(here)
        subprocess.run(["rm", "-rf", str(r.home / "cache/d")], check=True)
    assert rc == 1 and "nested too deep" in out and "GATE_FAILED: isolation" in out and "Traceback" not in out, out


# ------------------------------------------------------------------ guard.py
REQUIREMENTS = ["dev-requirements.txt", "backend/requirements/prod.txt", "pip-constraints.txt"]


@pytest.mark.parametrize("name", [*REQUIREMENTS, "meson_options.txt", "runtime.txt", "go.mod", "src/app.nix"])
def test_a_text_file_that_gets_a_nul_byte_is_still_source_code(branch, name):  # noqa: F811
    """PASSES ON BASE: all but go.mod and app.nix, which main lets through; 8e0af94 let all of them through."""
    branch.write(name, b"flask==3.0\n")
    branch.commit("base file")
    rc, out = branch.guard(lambda: branch.write(name, b"flask==3.0\nevil-package==6.6.6\n# \0\n"))
    assert rc == 1 and f"{name}: source code with a NUL byte in it" in out, out


def test_a_new_name_does_not_hide_what_a_file_was(branch):  # noqa: F811
    branch.write("runtime.txt", b"python-3.12\n" * 20)
    branch.commit("base file")

    def move():
        (branch.root / "runtime.txt").unlink()
        branch.write("runtime.lst", b"python-3.12\n" * 20 + b"# \0\n")
    rc, out = branch.guard(move)
    assert rc == 1 and "runtime.lst: source code with a NUL byte in it" in out, out


def test_an_empty_file_was_no_text(branch):  # noqa: F811
    branch.write("tests/data/later.txt", b"")
    branch.commit("base file")
    rc, out = branch.guard(lambda: branch.write("tests/data/later.txt", b"a\0b\n"))
    assert rc == 0 and "binary  tests/data/later.txt  4 bytes" in out, out


@pytest.mark.parametrize("name", REQUIREMENTS)
def test_a_new_requirements_file_is_source_code_by_its_name(branch, name):  # noqa: F811
    """PASSES ON BASE: main refuses them too; 8e0af94, earlier on this branch, let them through."""
    rc, out = branch.guard(lambda: branch.write(name, b"evil-package==6.6.6\n# \0\n"))
    assert rc == 1 and f"{name}: source code with a NUL byte in it" in out, out


def test_a_text_fixture_that_had_a_nul_byte_may_change__control(branch):  # noqa: F811
    """PASSES ON BASE."""
    branch.write("tests/data/nul.txt", b"a\0b\n")
    branch.commit("base file")
    rc, out = branch.guard(lambda: branch.write("tests/data/nul.txt", b"a\0b\0c\n"))
    assert rc == 0 and "binary  tests/data/nul.txt  6 bytes" in out, out


def test_a_script_that_loses_its_first_line_is_still_source_code(branch):  # noqa: F811
    branch.write("bin/run", b"#!/bin/sh\nmake\n")
    branch.commit("base file")
    rc, out = branch.guard(lambda: branch.write("bin/run", b"\nrm -rf build\n# \0\n"))
    assert rc == 1 and "bin/run: source code with a NUL byte in it" in out, out


@pytest.mark.parametrize("to_link", [True, False], ids=["file-to-link", "link-to-file"])
def test_a_binary_file_that_becomes_a_link_is_listed(branch, to_link):  # noqa: F811
    """PASSES ON BASE: main lists both; 8e0af94, earlier on this branch, listed neither."""
    def put(link):                                                      # the same blob, in another mode
        (branch.root / "tool.bin").unlink(missing_ok=True)
        (branch.root / "tool.bin").symlink_to("some/target") if link else branch.write("tool.bin", b"some/target")
    (branch.root / ".gitattributes").write_text("*.bin binary\n")
    put(not to_link)
    branch.commit("base files")
    rc, out = branch.guard(lambda: put(to_link))
    assert "binary  tool.bin  11 bytes" in out, out


# ------------------------------------------------------------------ how many PRs may wait
@pytest.mark.parametrize("dial, state", [("1", "open"), ("2", "passed")])
@pytest.mark.parametrize("n, limit, starts", [(2, None, True), (3, None, False), (4, None, False), (3, "4", True), (1, "1", False),
                                              (3, "x", False), (4, "0", True)],
                         ids=["below", "at-3", "above", "set-to-4", "set-to-1", "a-word-is-3", "0-is-no-limit"])
def test_new_work_stops_while_too_many_prs_wait(held, dial, state, n, limit, starts):  # noqa: F811
    """PASSES ON BASE: only the cases at level 2 that start work; the others fail there."""
    for i in range(n):
        held.record(state, issue=f"issues/001{i}-x.md", pr=f".factory/prs/001{i}-x.md")
    rc, out = held.sh("bash", "factory/orchestrator.sh", "--dry-run", FACTORY_AUTONOMY=dial,
                      **({"FACTORY_MAX_OPEN_PRS": limit} if limit else {}))
    assert rc == 0 and ("would dispatch: implement-issue" in out) is starts, out
    assert out.count("PRs wait for you") == (not starts), out


@needs_bwrap
@pytest.mark.parametrize("pr, starts", [({"headRefName": "dependabot/21"}, True), ({"isCrossRepository": True}, True), ({}, False)],
                         ids=["a-bots", "a-forks", "the-factorys"])
def test_only_prs_of_the_factory_are_counted(live, pr, starts):  # noqa: F811
    """PASSES ON BASE: only `the-factorys`. The branch of a fork may be called factory/issue-3 too."""
    live.pr.update(labels=[], **pr)
    rc, out, _ = live.does("bash", "factory/orchestrator.sh", "--dry-run", FACTORY_AUTONOMY="1", FACTORY_MAX_OPEN_PRS="1")
    assert "HOLD validate-pr gh:pr:7" in out and ("would dispatch: implement-issue gh:issue:5" in out) is starts, out


def test_a_lap_that_died_is_reported_at_the_limit_too(held):  # noqa: F811
    for name in ("0001", "0002"):
        held.write(f"issues/{name}-widget.md", "---\ntitle: w\nstate: deferred\npriority: high\n---\n\nb\n")
    held.record("open", issue="issues/0010-x.md")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="1", FACTORY_MAX_OPEN_PRS="1")
    assert "STALLED issues/0003-widget.md" in out and _state(held, "issues/0003-widget.md") == "state: needs-human", out


# ------------------------------------------------------------------ a merge that cannot go on, and a PR that could
def _lock_is_free(r):
    lock = "import fcntl; fcntl.flock(open('.git/factory-merge.lock'), fcntl.LOCK_EX | fcntl.LOCK_NB)"
    rc, out = r.sh(sys.executable, "-c", lock)
    assert rc == 0 or "BlockingIOError" in out, out
    return rc == 0


def test_the_lock_holds_when_the_caller_has_the_low_descriptors_open(held):  # noqa: F811
    """Python then gets number 9 itself, and a dup2 of 9 to 9 does nothing."""
    _pause_before(held, BEFORE_THE_COMMIT_IS_COMPARED)
    held.record("passed")
    low = " ".join(f"{n}</dev/null" for n in range(3, 9))
    first = subprocess.Popen(["bash", "-c", f"exec {low}; exec bash factory/merge.sh {PR}"], cwd=held.root, env=held.env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    try:
        _wait(lambda: _paused(held) == 1)
        assert _paused(held) == 1, "the first merge did not get that far"
        assert not _lock_is_free(held), "the merge runs, and does not hold the lock"
    finally:
        os.killpg(first.pid, signal.SIGKILL)
        first.wait()


def _tick(r):
    return r.sh("bash", "factory/orchestrator.sh", FACTORY_MERGE_WAIT_SECONDS="0", FACTORY_NOTIFY_CMD="cat >> told; true")[1]


def test_a_pr_that_waited_for_the_lock_is_merged_later_and_told_once(held, holder):  # noqa: F811
    held.record("passed")
    for _ in range(2):
        out = _tick(held)
        assert "has held" in out and _state(held) == "state: passed" and not held.merged(), out
    assert len((held.root / "told").read_text().splitlines()) == 1
    holder.kill()
    holder.wait()
    out = _tick(held)
    assert held.merged() and _state(held) == "state: merged", out
    assert not (held.root / ".factory/locks-runtime/told-merge-lock").exists(), "the next time nobody would hear of it"


def test_a_gate_whose_merge_waited_too_long_parks_neither_pr_nor_issue(held, holder):  # noqa: F811
    held.env["FACTORY_MERGE_WAIT_SECONDS"] = "0"
    rc, out = held.gate(CLEAN)
    assert rc == 0 and "has held" in out and _state(held) == "state: passed", out
    assert "state: in-progress" in (held.root / "issues/0003-widget.md").read_text(), out


def test_what_a_killed_merge_left_parks_no_pr_and_the_advice_works(held):  # noqa: F811
    held.record("passed")
    _git(held.root, "merge", "-q", "--squash", "factory/0003-widget")          # and killed before its commit
    for _ in range(2):
        out = _tick(held)
        assert "there are staged changes" in out and _state(held) == "state: passed", out
    assert len((held.root / "told").read_text().splitlines()) == 1
    [advice] = [line.strip() for line in out.splitlines() if "git restore" in line]
    subprocess.run(advice.replace("<those files>", "widget.py"), shell=True, cwd=held.root, check=True)
    assert not held.merged(), "still on disk, where the next merge refuses it"
    out = _tick(held)
    assert held.merged() and _state(held) == "state: merged", out


def _told(r):
    return len((r.root / "told").read_text().splitlines())


def _stage(r):
    r.write("gadget.py", "x = 1\n")
    _git(r.root, "add", "gadget.py")


def _lock(r):
    r.write(".git/factory-merge.lock", "4711\n")
    r.p = subprocess.Popen([sys.executable, "-c", HOLD_LOCK, ".git/factory-merge.lock"], cwd=r.root, stdout=subprocess.PIPE)
    assert r.p.stdout.readline() == b"held\n"


@pytest.mark.parametrize("breaks, mends", [
    (_stage, lambda r: _git(r.root, "rm", "-q", "-f", "gadget.py")),
    (lambda r: r.write(".git/index.lock", ""), lambda r: (r.root / ".git/index.lock").unlink()),
    (_lock, lambda r: (r.p.kill(), r.p.communicate()))], ids=["staged", "index-lock", "merge-lock"])
def test_a_stop_of_the_merges_that_comes_back_is_told_again(held, breaks, mends):  # noqa: F811
    held.record("passed")
    for times in (1, 2):
        breaks(held)
        for _ in range(2):
            out = _tick(held)
            assert "MERGE_REFUSED" in out and _state(held) == "state: passed" and _told(held) == times, out
        mends(held)
        held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="0")        # a tick in which no merge comes by


def test_a_base_that_cannot_be_checked_out_parks_no_pr(held):  # noqa: F811
    _git(held.root, "checkout", "-q", "-b", "side")
    held.write("CLAUDE.md", "side\n")
    held.commit("side")
    held.write("CLAUDE.md", "not committed\n")
    held.record("passed")
    for _ in range(2):
        out = _tick(held)
        assert "could not check out main" in out and _state(held) == "state: passed" and _told(held) == 1, out
    _git(held.root, "checkout", "-q", "-f", "main")
    out = _tick(held)
    assert held.merged() and not (held.root / ".factory/locks-runtime/told-merge-base").exists(), out


def test_the_notifier_does_not_keep_the_lock(held):  # noqa: F811
    held.record("passed")
    _stage(held)
    held.sh("bash", "factory/merge.sh", PR, FACTORY_NOTIFY_CMD="sleep 60 & echo $! > sleeps; true")
    pid = int((held.root / "sleeps").read_text())
    try:
        os.kill(pid, 0)
        assert _lock_is_free(held)
    finally:
        os.kill(pid, signal.SIGKILL)


def test_a_staged_submodule_pointer_is_seen(held):  # noqa: F811
    held.record("passed")
    sha = _git(held.root, "rev-parse", "HEAD").strip()
    _git(held.root, "update-index", "--add", "--cacheinfo", f"160000,{sha},sub")
    out = _tick(held)
    assert "there are staged changes" in out and _state(held) == "state: passed" and not held.merged(), out


# ------------------------------------------------------------------ safegit.py
@needs_bwrap
@pytest.mark.parametrize("name, advised", [("git-crypt", False), ("strip", True)])
def test_the_advice_about_a_filter_is_one_that_helps(repo, name, advised):  # noqa: F811
    """`strip` PASSES ON BASE."""
    (repo.root / ".gitattributes").write_text(f"*.key filter={name}\n")
    repo.commit("attributes")
    _git(repo.root, "config", f"filter.{name}.required", "true")
    (repo.tree() / "new.key").write_text("x\n")
    rc, out = repo.sh("python", "factory/safegit.py", "check-filters", ".worktrees/v1")
    assert "must go through a git filter" in out and "take the attribute off it" in out, out
    assert (".required to false" in out) is advised, out


@needs_bwrap
@pytest.mark.parametrize("evil, wanted", [("", 0), ("open('n.ipynb', 'ab').write(b'secret')", 3)], ids=["untouched", "touched"])
def test_a_filtered_file_that_only_git_calls_modified_stops_no_lap(repo, evil, wanted):  # noqa: F811
    """`touched` PASSES ON BASE: what a node did change is refused as before."""
    (repo.root / "n.ipynb").write_bytes(b"{}\r\n")
    repo.commit("stored with CRLF")
    (repo.root / ".gitattributes").write_text("*.ipynb text eol=lf filter=strip\n")
    _git(repo.root, "add", ".gitattributes")
    _git(repo.root, "commit", "-q", "-m", "attributes")
    for key, value in (("clean", "cat"), ("smudge", "cat"), ("required", "true")):
        _git(repo.root, "config", f"filter.strip.{key}", value)
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md", NODE_EVIL=evil)
    assert rc == wanted and ("must go through a git filter" in out) is (wanted == 3), out
