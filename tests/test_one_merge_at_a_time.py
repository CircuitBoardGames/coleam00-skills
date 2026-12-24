"""build-dark-factory: two merges at once are one after the other, and neither carries the other's files.

Ticket CircuitBoardGames/coleam00-skills#80. merge.sh took no lock. Two of them in the same second shared the index of the
root checkout: one was refused and its PR parked, and its file was on main all the same, inside the other PR's commit.
Two of the same PR counted one requeue twice. These run the real merge.sh, state.py, guard.py and orchestrator.sh; a
line put into the copy of a script holds a merge at the point where it matters until the test lets it go."""
import os
import signal
import subprocess
import sys
import time

import pytest
from test_a_hold_outlives_the_tick import PR, held  # noqa: F401
from test_github_pr_is_what_was_checked import _merges, hub  # noqa: F401
from test_holdout_isolation import _git, repo  # noqa: F401

OTHER = ".factory/prs/0004-gadget.md"
HOLD_LOCK = """import fcntl, sys, time
f = open(sys.argv[1], "a")
fcntl.flock(f, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(120)
"""
# Holds the script that has it until `go` is there; 20 s, so that nothing outlives a test that fails.
PAUSE = 'touch "at-$$"; for _ in $(seq 200); do if [ -e go ]; then break; fi; sleep 0.1; done\n'
BEFORE_THE_COMMIT_IS_COMPARED = 'HEAD_SHA="$(git rev-parse "$HEAD_REF^{commit}")"\n'


def _state(r, pr=PR):
    return next(line for line in (r.root / pr).read_text().splitlines() if line.startswith("state:"))


def _wait(what, seconds=15):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.05)


def _pause_before(r, line):
    """And the branch gets that commit too: merge.sh sends one that is behind main back before it comes to the pause."""
    path = r.root / "factory/merge.sh"
    text = path.read_text()
    assert text.count(line) == 1, line
    path.write_text(text.replace(line, PAUSE + line))
    r.commit("pause")
    _git(r.root, "checkout", "-q", "factory/0003-widget")
    _git(r.root, "merge", "-q", "--no-edit", "main")
    _git(r.root, "checkout", "-q", "main")


def _start(r, pr):
    out = open(r.root.parent / f"out-{time.monotonic_ns()}", "w")
    p = subprocess.Popen(["bash", "factory/merge.sh", pr], cwd=r.root, env=r.env, stdin=subprocess.DEVNULL,
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True)

    def said():
        with open(out.name) as f:
            return f.read()
    p.said = said
    return p


def _paused(r):
    return len(list(r.root.glob("at-*")))


def _two(r, pr, other):
    """Starts the second while the first is held, and lets both go once it is held as well or waits for the lock."""
    first = _start(r, pr)
    _wait(lambda: _paused(r) == 1)
    second = _start(r, other)
    _wait(lambda: _paused(r) == 2 or "MERGE_WAITING" in second.said() or second.poll() is not None)
    both_in = _paused(r) == 2
    (r.root / "go").touch()
    rcs = first.wait(60), second.wait(60)
    return rcs, both_in, first.said() + "\n--- the second:\n" + second.said()


@pytest.fixture
def holder(held):  # noqa: F811
    """Another process that has the lock, for as long as the test wants."""
    path = held.root / ".git/factory-merge.lock"
    p = subprocess.Popen([sys.executable, "-c", HOLD_LOCK, str(path)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline() == "held\n"
    path.write_text("4711\n")
    yield p
    p.kill()
    p.wait()


def test_two_merges_at_once_put_each_file_in_its_own_commit(held):  # noqa: F811
    _pause_before(held, '  git commit -q -m "${TITLE:-factory: $ISSUE}\n')
    _git(held.root, "checkout", "-q", "-b", "factory/0004-gadget")
    (held.root / "gadget.py").write_text("x = 1\n")
    held.commit("gadget")
    _git(held.root, "checkout", "-q", "main")
    held.record("passed")
    held.record("passed", issue="issues/0004-gadget.md", branch="factory/0004-gadget", pr=OTHER)
    before = _git(held.root, "rev-parse", "main").strip()
    rcs, both_in, said = _two(held, PR, OTHER)
    merged = _git(held.root, "log", "--format=", "--name-only", f"{before}..main").split()
    assert merged == ["widget.py"], (merged, said)
    assert rcs == (0, 75) and _state(held) == "state: merged" and _state(held, OTHER) == "state: open", said


def test_two_merges_of_one_pr_count_one_requeue(held):  # noqa: F811
    _pause_before(held, BEFORE_THE_COMMIT_IS_COMPARED)
    held.record("passed")
    held.validated("0" * 40)
    rcs, both_in, said = _two(held, PR, PR)
    assert not both_in, said
    assert (held.root / ".factory/validated/0003-widget.requeues").read_text() == "1\n", said
    assert rcs == (75, 75) and _state(held) == "state: open", said


def test_a_pr_that_another_merge_has_merged_is_not_parked(held):  # noqa: F811
    held.record("passed")
    rc, out = held.sh("bash", "factory/merge.sh", PR)
    assert rc == 0 and held.merged(), out
    rc, out = held.sh("bash", "factory/merge.sh", PR)
    assert rc == 0 and "MERGE_ALREADY_DONE" in out and _state(held) == "state: merged", out


@pytest.mark.parametrize("state", ["open", "validating", "failed"])
def test_a_pr_that_is_in_the_queue_stays_there(held, state):  # noqa: F811
    held.record(state)
    rc, out = held.sh("bash", "factory/merge.sh", PR)
    assert rc == 75 and f"state is '{state}'" in out and not held.merged(), out


@pytest.mark.parametrize("inherited", ["", "4711"], ids=["plain", "a-parents-variable"])
def test_a_merge_that_hangs_is_reported_and_not_waited_for_for_ever(held, holder, inherited):  # noqa: F811
    held.record("passed")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_MERGE_WAIT_SECONDS="1", MERGE_LOCKED_BY=inherited,
                      FACTORY_NOTIFY_CMD="cat > told; true")
    assert "another merge (pid 4711) has held" in out and not held.merged(), out
    assert _state(held) == "state: passed" and "nothing is merged: another merge" in (held.root / "told").read_text(), out


def test_the_wait_is_a_setting_that_config_sh_exports(held, holder):  # noqa: F811
    config = held.root / "factory/config.sh"
    text = config.read_text()
    line = 'FACTORY_MERGE_WAIT_SECONDS="${FACTORY_MERGE_WAIT_SECONDS:-600}"'
    assert line in text
    config.write_text(text.replace(line, 'FACTORY_MERGE_WAIT_SECONDS="1"'))
    held.record("passed")
    assert "has held" in held.tick() and not held.merged()


def test_the_lock_of_a_merge_that_was_killed_is_gone_with_it(held):  # noqa: F811
    _pause_before(held, BEFORE_THE_COMMIT_IS_COMPARED)
    held.record("passed")
    first = _start(held, PR)
    _wait(lambda: _paused(held) == 1)
    assert (held.root / ".git/factory-merge.lock").read_text() == f"{first.pid}\n", first.said()
    os.killpg(first.pid, signal.SIGKILL)
    first.wait()
    (held.root / "go").touch()
    rc, out = held.sh("bash", "factory/merge.sh", PR, FACTORY_MERGE_WAIT_SECONDS="0")
    assert rc == 0 and held.merged() and "MERGE_WAITING" not in out, out


def test_what_a_killed_merge_left_staged_is_in_no_other_commit(held):  # noqa: F811
    held.record("passed")
    (held.root / "gadget.py").write_text("of a PR that may not merge\n")
    _git(held.root, "add", "gadget.py")
    out = held.tick()
    assert "there are staged changes" in out and "    gadget.py" in out and not held.merged(), out
    assert _state(held) == "state: passed", "it is the checkout that is in the way, and not this PR: " + out
    _git(held.root, "restore", "--source=HEAD", "--staged", "--worktree", "--", "gadget.py")      # what the message says
    out = held.tick()
    assert held.merged() and "gadget.py" not in _git(held.root, "ls-tree", "--name-only", "main"), out


def test_what_gh_leaves_running_does_not_keep_the_lock(hub):  # noqa: F811
    """git's credential cache, which `gh` starts through git, lives on for a quarter of an hour."""
    gh = hub.agent.parent / "gh"
    leaves = 'if a[:2] == ["pr", "merge"]:\n    import subprocess\n' \
             '    print("LEFT", subprocess.Popen(["sleep", "60"], close_fds=False, stdout=2).pid)\n'
    gh.write_text(gh.read_text().replace("said = json.load", leaves + "said = json.load", 1))
    hub.push("factory/issue-3")
    # Its stderr goes nowhere, or the test would wait for the `sleep` that holds it.
    merge = ("bash", "-c", "bash factory/merge.sh gh:pr:7 2>/dev/null")
    left = []
    try:
        for _ in range(2):
            rc, out, calls = hub.ask(*merge, FACTORY_MERGE_WAIT_SECONDS="0")
            assert _merges(calls), out
            left.append(int(out.split("LEFT ")[1].split()[0]))
            os.kill(left[-1], 0)
        assert (hub.root / ".git/factory-merge.lock").exists(), out
    finally:
        for pid in left:
            os.kill(pid, signal.SIGKILL)
