"""build-dark-factory: a dispatched run's lock names the runner's PID, so the liveness reaper leaves it alone.

Ticket CircuitBoardGames/coleam00-skills#30: orchestrator.sh wrote its own `$$` into the lock, backgrounded
run-workflow.sh and exited within the tick. The runner trusted FACTORY_LOCK_HELD and never rewrote it, so the
lock named a dead PID while the lap was still running, and the next tick past FACTORY_LOCK_GRACE_MINUTES
reaped it. These run the real orchestrator.sh and run-workflow.sh in a scratch repo; state.py is stubbed and
its `body` call parks the runner until the test releases it."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

FACTORY = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/runner/factory"
TARGET = "issues/0001-widget.md"
LOCK = ".factory/locks-runtime/implement-issue-issues-0001-widget-md.lock"

# `body` is the runner's first state.py call after the lock block: it reports the runner's PID (its parent)
# and holds the lap open until `.release` exists.
STATE = """
import os, sys, time
cmd = sys.argv[1]
if cmd == "next":
    print("idle\\t-" if "--exclude" in sys.argv else "implement-issue\\t%s" % {target!r})
elif cmd == "body":
    open(".blocked", "w").write(str(os.getppid()))
    deadline = time.time() + 60
    while not os.path.exists(".release") and time.time() < deadline:
        time.sleep(0.05)
    sys.exit(1)
"""


@pytest.fixture
def factory(tmp_path):
    repo = tmp_path / "repo"
    (repo / "factory").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for name in ("orchestrator.sh", "run-workflow.sh", "config.sh"):
        shutil.copy(FACTORY / name, repo / "factory" / name)
    (repo / ".gitignore").write_text(".env\nsecrets.json\ncredentials.json\n", encoding="utf-8")
    (repo / "factory/state.py").write_text(STATE.format(target=TARGET), encoding="utf-8")
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_")}
    env.update(PATH=f"{shim}{os.pathsep}{os.environ['PATH']}", FACTORY_AUTONOMY="1")

    def tick():
        r = subprocess.run(["bash", "factory/orchestrator.sh"], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        return r.stdout + r.stderr

    yield repo, tick
    # Let every parked runner finish, so none outlives the test.
    (repo / ".release").touch()
    deadline = time.time() + 30
    while list((repo / ".factory/locks-runtime").glob("*.lock")) and time.time() < deadline:
        time.sleep(0.1)


def _await_runner(repo, seconds=20):
    """Wait until the dispatched runner is parked in `body`, past its lock block."""
    blocked = repo / ".blocked"
    deadline = time.time() + seconds
    while not blocked.exists() and time.time() < deadline:
        time.sleep(0.05)
    logs = "".join(p.read_text(encoding="utf-8") for p in repo.glob("factory-*.log"))
    assert blocked.exists(), f"the runner never reached state.py body:\n{logs}"
    time.sleep(0.2)          # the write that created it has finished


def _lock_pid(repo):
    return int((repo / LOCK).read_text(encoding="utf-8").split()[0])


def _backdate(path, minutes):
    old = time.time() - minutes * 60
    os.utime(path, (old, old))


def test_a_dispatched_lock_names_the_running_runner(factory):
    repo, tick = factory
    out = tick()
    assert "DISPATCH implement-issue" in out, out
    _await_runner(repo)
    runner = int((repo / ".blocked").read_text())
    pid = _lock_pid(repo)
    assert pid == runner, f"the lock names PID {pid}, the running runner is {runner}"


def test_a_running_lap_past_the_grace_window_is_not_reaped(factory):
    repo, tick = factory
    tick()
    _await_runner(repo)
    _backdate(repo / LOCK, 10)       # past FACTORY_LOCK_GRACE_MINUTES (5), well inside the stale cap (180)
    out = tick()
    assert "LOCK_REAPED" not in out, out
    assert (repo / LOCK).exists()
    assert "at capacity (1/1)" in out, out


def test_a_lock_whose_process_is_gone_is_still_reaped__control(factory):
    """PASSES ON BASE: the liveness reaper is live in this harness, so the test above is not vacuous."""
    repo, tick = factory
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    (repo / LOCK).parent.mkdir(parents=True)
    (repo / LOCK).write_text(f"{gone.pid} 2020-01-01T00:00:00Z\n", encoding="utf-8")
    _backdate(repo / LOCK, 10)
    out = tick()
    assert f"LOCK_REAPED {Path(LOCK).name} - its process ({gone.pid}) is gone" in out, out
