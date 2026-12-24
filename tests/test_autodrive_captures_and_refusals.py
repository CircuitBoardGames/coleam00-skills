"""drive-screen's autodrive.py: where it puts a prompt's screenshot by default, and the long spellings its refuse list
must know. No screen is touched and no command is run."""
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/skills/drive-screen/scripts"


@pytest.fixture
def drive(monkeypatch, tmp_path):
    """autodrive.py from a copy, so a capture beside the script lands in tmp_path and not in this repo."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("autodrive.py", "session_watch.py"):
        shutil.copy(SCRIPTS / name, scripts)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "session_watch", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    spec = importlib.util.spec_from_file_location("autodrive_copy", scripts / "autodrive.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("session_watch", None)


def shoot(drive, monkeypatch, session, *flags):
    """One run that meets an open, quiet turn. Returns the exit code and the file the capture was asked for."""
    shots = []

    def screenctl(*args):
        shots.append(Path(args[args.index("--out") + 1]))
        shots[-1].write_bytes(b"png")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(drive, "screenctl", screenctl)
    monkeypatch.setattr(drive.sw, "latest", lambda repo: Path(f"/transcripts/{session}.jsonl"))
    monkeypatch.setattr(drive.sw, "records", lambda path: [])
    monkeypatch.setattr(drive.sw, "turn_ends", lambda recs: [])
    monkeypatch.setattr(drive.sw, "turn_in_flight", lambda recs: True)
    monkeypatch.setattr(drive.sw, "pending_tool_details", lambda recs: [])
    monkeypatch.setattr(sys, "argv", ["autodrive.py", "--id", "1", "--repo", "r", "--idle", "0", *flags])
    return drive.main(), shots[0]


def test_a_capture_goes_to_a_private_folder_outside_the_repo(drive, monkeypatch, tmp_path):
    code, shot = shoot(drive, monkeypatch, "aaaa")
    assert code == 3 and shot.exists()
    assert shot.parent == tmp_path / "home/.screenctl/prompts"
    assert stat.S_IMODE(shot.parent.stat().st_mode) == 0o700


def test_two_sessions_do_not_share_a_capture(drive, monkeypatch):
    assert shoot(drive, monkeypatch, "aaaa")[1] != shoot(drive, monkeypatch, "bbbb")[1]


def test_an_old_capture_is_removed_and_a_recent_one_kept(drive, monkeypatch):
    old = shoot(drive, monkeypatch, "aaaa")[1]
    recent = shoot(drive, monkeypatch, "bbbb")[1]
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    shoot(drive, monkeypatch, "cccc")
    assert recent.exists() and not old.exists()


def test_shot_dir_is_used_as_given__control(drive, monkeypatch, tmp_path):
    assert shoot(drive, monkeypatch, "aaaa", "--shot-dir", str(tmp_path / "audit"))[1] == tmp_path / "audit/prompt-01.png"


@pytest.mark.parametrize("command", [
    "rm --recursive /data", "rm --force secrets.txt", "rm --verbose --recursive x", "rm --no-preserve-root /",
    "doas visudo", "pkexec visudo",
])
def test_long_options_and_other_sudos_are_refused(drive, command):
    assert drive.refuses("Bash", command)


@pytest.mark.parametrize("command", [
    "rm a.txt", "rm --interactive a.txt", "docker run --rm --read-only alpine ls", "npm test",
])
def test_ordinary_commands_are_not_refused__control(drive, command):
    assert drive.refuses("Bash", command) is None


@pytest.mark.parametrize("command", [
    "rm --interactive=never --recursive x", "rm --recurs /data", "rm /data --recursive", "rm /data -rf",
])
def test_a_forced_delete_is_refused_wherever_its_option_stands(drive, command):
    assert drive.refuses("Bash", command)


@pytest.mark.parametrize("command", ["docker run --rm alpine tail -f log", "rm a.txt && tail -f log"])
def test_another_commands_option_is_not_rms__control(drive, command):
    assert drive.refuses("Bash", command) is None


def test_a_long_run_of_rm_does_not_stall_the_refuse_list(drive):
    """Four times the text may take about four times the CPU time, not sixteen.
    PASSES ON BASE: main's shorter pattern is quick; that of fec1caf017 was not."""
    def seconds(repeats):
        started = time.process_time()
        assert drive.refuses("Bash", "rm " * repeats) is None
        return time.process_time() - started

    small = min(seconds(1500) for _ in range(3))
    large = min(seconds(6000) for _ in range(3))
    assert large < 8 * small + 0.05, (small, large)
