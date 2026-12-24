"""hooks/stop_tests_must_pass.py: files the suite itself writes are not tests, a deleted test is also seen on the stop
that follows a block, and no turn is blocked for ever."""
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/stop_tests_must_pass.py"
# Red while code.txt says "bug" or a test says "fail". A red run leaves a file under tests/, a green one removes it,
# and every run rewrites a report there. While code.txt says "broken" it ends before it writes anything.
SUITE = """import pathlib, sys
tests = pathlib.Path("tests")
if "broken" in pathlib.Path("code.txt").read_text():
    sys.exit(1)
red = "bug" in pathlib.Path("code.txt").read_text() or any("fail" in p.read_text() for p in tests.glob("test_*.py"))
left = tests / "tmp_out.txt"
left.write_text("x") if red else left.unlink(missing_ok=True)
(tests / "report.xml").write_text("red" if red else "green")
pathlib.Path("runs").open("a").write("x")
sys.exit(red)
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "suite.py").write_text(SUITE)
    (root / "code.txt").write_text("bug")
    (root / "tests/test_foo.py").write_text("ok")
    (root / "tests/data.json").write_text("1")
    return root


@pytest.fixture
def stop(monkeypatch, tmp_path, project):
    spec = importlib.util.spec_from_file_location("stop_tests_must_pass_ends", HOOK)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    hook.TEST_COMMAND = f'"{sys.executable}" suite.py'

    def run(again=False):
        """One stop. `again`: Claude Code says a stop hook has already blocked this turn."""
        payload = {"cwd": str(project), "session_id": "s", "stop_hook_active": again}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        with pytest.raises(SystemExit) as end:
            hook.main()
        return end.value.code

    run.hook = hook
    return run


def test_files_the_suite_writes_and_removes_do_not_block_a_green_stop(stop, project):
    (project / "tests/report.xml").write_text("old")
    assert stop() == 2
    assert (project / "tests/tmp_out.txt").exists()
    (project / "code.txt").write_text("fixed")
    assert stop() == 0
    assert not (project / "tests/tmp_out.txt").exists()


def test_a_test_deleted_after_the_block_is_seen_on_the_next_stop_of_the_turn(stop, project, capsys):
    assert stop() == 2
    (project / "tests/test_foo.py").unlink()
    assert stop(again=True) == 2
    assert "tests/test_foo.py (missing)" in capsys.readouterr().err
    assert (project / "runs").read_text() == "x"  # the suite did not run again


def test_the_turn_ends_at_the_third_stop_and_the_user_is_told(stop, project, capsys):
    assert stop() == 2
    (project / "tests/test_foo.py").unlink()
    assert stop(again=True) == 2
    capsys.readouterr()
    (project / "tests/data.json").unlink()  # one more change does not buy one more block
    for _ in range(3):
        assert stop(again=True) == 0
        assert "tests/test_foo.py (missing)" in json.loads(capsys.readouterr().out)["systemMessage"]


def test_a_block_that_cannot_be_remembered_is_not_made(stop, project, monkeypatch):
    """Without the note every later stop would block again."""
    assert stop() == 2
    (project / "tests/test_foo.py").unlink()
    assert stop(again=True) == 2  # it does block when the note can be saved
    assert stop() == 2  # a new turn, red: the note is cleared

    def full(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(stop.hook, "_save_snapshot", full)
    assert stop(again=True) == 0


def test_the_next_turn_looks_again(stop, project):
    assert stop() == 2
    (project / "tests/test_foo.py").unlink()
    assert [stop(again=True), stop(again=True)] == [2, 0]
    assert stop() == 2  # still red
    (project / "tests/data.json").unlink()  # the user was told of the first one only
    assert [stop(again=True), stop(again=True)] == [2, 0]


def test_a_second_stop_with_the_tests_untouched_ends_the_turn__control(stop, project, capsys):
    assert stop() == 2
    capsys.readouterr()
    assert stop(again=True) == 0
    assert capsys.readouterr().out == ""


def test_changed_test_data_still_blocks_a_green_stop__control(stop, project):
    assert stop() == 2
    (project / "code.txt").write_text("fixed")
    (project / "tests/data.json").write_text("2")
    assert stop() == 2


def test_a_report_of_an_earlier_run_does_not_block_a_green_stop(stop, project):
    """The red run ends at an import, so the report it would have rewritten is the old one."""
    (project / "tests/report.xml").write_text("old")
    (project / "code.txt").write_text("broken")
    assert stop() == 2
    (project / "code.txt").write_text("fixed")
    assert [stop(), stop()] == [0, 0]


def test_a_file_that_a_later_red_run_wrote_does_not_block_either(stop, project):
    """PASSES ON BASE: main does not notice a missing file; fec1caf017 blocked."""
    (project / "tests/tmp_out.txt").write_text("old")
    (project / "code.txt").write_text("broken")
    assert stop() == 2
    (project / "code.txt").write_text("bug")
    assert stop() == 2
    (project / "tests/tmp_out.txt").unlink()  # say, by a run of the agent's own
    (project / "code.txt").write_text("fixed")
    assert stop() == 0


def test_a_change_the_user_was_told_of_does_not_block_every_later_turn(stop, project):
    """They may have asked for it. The turn that makes it is blocked, and they are told; the next ones are not."""
    assert stop() == 2
    (project / "tests/test_foo.py").write_text("changed as asked")
    (project / "code.txt").write_text("fixed")
    assert [stop(), stop(again=True)] == [2, 0]
    assert [stop(), stop()] == [0, 0]


def test_one_more_change_after_that_blocks_again__control(stop, project):
    assert stop() == 2
    (project / "tests/test_foo.py").write_text("changed as asked")
    (project / "code.txt").write_text("fixed")
    assert [stop(), stop(again=True)] == [2, 0]
    (project / "tests/test_foo.py").write_text("and once more")
    assert stop() == 2


def test_a_suite_that_rewrites_a_test_does_not_get_a_green_stop__control(stop, project):
    assert stop() == 2
    (project / "suite.py").write_text('import pathlib; pathlib.Path("tests/test_foo.py").write_text("easy")')
    assert stop() == 2


def test_a_test_dated_in_the_future_is_watched_too(stop, project):
    """A clock that is ahead, as on some mounts, does not make it a file of the suite's.
    PASSES ON BASE: main blocks here for the report that the suite rewrites; fec1caf017 did not block."""
    later = time.time() + 3600
    os.utime(project / "tests/test_foo.py", (later, later))
    assert stop() == 2
    (project / "tests/test_foo.py").unlink()
    (project / "code.txt").write_text("fixed")
    assert stop() == 2
