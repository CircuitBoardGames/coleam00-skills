"""hooks/stop_tests_must_pass.py: a change to a test that the user was told of does not block the red turns after it,
and a test that the suite rewrites in the first red run is watched, but no other output. All fail on cdf332e but for
those named __control, and those that say PASSES ON BASE, which fail on dc21f10."""
import importlib.util
import io
import json
import sys
import tempfile
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/stop_tests_must_pass.py"
# Red while code.txt says "bug". Every run writes the files named in rewrites.txt again, with the same bytes.
SUITE = """import pathlib, sys
for name in pathlib.Path("rewrites.txt").read_text().split():
    path = pathlib.Path(name)
    if path.exists():
        path.write_bytes(path.read_bytes())
sys.exit("bug" in pathlib.Path("code.txt").read_text())
"""


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "pkg").mkdir()
    for name, text in {"suite.py": SUITE, "code.txt": "bug", "rewrites.txt": "", "tests/test_foo.py": "a",
                       "tests/test_bar.py": "b", "tests/data.json": "1", "pkg/foo_test.go": "c",
                       "pkg/foo_spec.rb": "d"}.items():
        (root / name).write_text(text)
    return root


@pytest.fixture
def stop(monkeypatch, tmp_path, project):
    spec = importlib.util.spec_from_file_location("stop_tests_must_pass_reported", HOOK)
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
    return run


def test_a_change_the_user_was_told_of_does_not_block_later_red_turns(stop, project, capsys):
    assert stop() == 2
    (project / "tests/test_foo.py").write_text("changed as asked")
    assert [stop(again=True), stop(again=True)] == [2, 0]
    for _ in range(2):  # two more turns, both red
        assert stop() == 2
        capsys.readouterr()
        assert stop(again=True) == 0
        assert capsys.readouterr() == ("", "")


def test_a_new_change_blocks_alone_and_the_reported_one_is_not_named(stop, project, capsys):
    """The agent is not told to undo a change that the user may have asked for."""
    assert stop() == 2
    (project / "tests/test_foo.py").write_text("changed as asked")
    assert [stop(again=True), stop(again=True), stop()] == [2, 0, 2]
    (project / "tests/test_bar.py").unlink()
    capsys.readouterr()
    assert stop(again=True) == 2
    told = capsys.readouterr().err
    assert "test_bar.py (missing)" in told and "test_foo.py" not in told


def test_a_reported_test_that_changes_again_blocks_a_red_turn__control(stop, project):
    assert stop() == 2
    (project / "tests/test_foo.py").write_text("changed as asked")
    assert [stop(again=True), stop(again=True), stop()] == [2, 0, 2]
    (project / "tests/test_foo.py").write_text("and once more")
    assert [stop(again=True), stop(again=True)] == [2, 0]


@pytest.mark.parametrize("name", ["tests/test_foo.py", "pkg/foo_test.go", "pkg/foo_spec.rb"])
def test_a_test_that_the_first_red_run_rewrites_is_watched(stop, project, name):
    (project / "rewrites.txt").write_text(name)
    assert stop() == 2
    (project / name).unlink()
    (project / "code.txt").write_text("fixed")
    assert stop() == 2


@pytest.mark.parametrize("name", ["tests/test_foo.py", "pkg/foo_test.go", "pkg/foo_spec.rb"])
def test_a_rewritten_test_with_the_same_bytes_does_not_block_a_green_stop__control(stop, project, name):
    (project / "rewrites.txt").write_text(name)
    assert stop() == 2
    (project / "code.txt").write_text("fixed")
    assert stop() == 0


def test_a_data_file_that_the_first_red_run_rewrites_stays_the_suites__control(stop, project):
    (project / "rewrites.txt").write_text("tests/data.json")
    assert stop() == 2
    (project / "tests/data.json").unlink()
    (project / "code.txt").write_text("fixed")
    assert stop() == 0


@pytest.mark.parametrize("name", ["cypress/videos/login.spec.js.mp4", "tests/foo.test.js.snap"])
def test_output_named_after_a_test_does_not_block_a_turn(stop, project, name):
    """PASSES ON BASE: main watches nothing that the first red run wrote; dc21f10 blocked every later turn."""
    (project / name).parent.mkdir(parents=True, exist_ok=True)
    write = f"import pathlib, time\npathlib.Path({name!r}).write_text(str(time.time_ns()))\n"
    (project / "suite.py").write_text(write + SUITE)
    assert [stop(), stop(again=True)] == [2, 0]
    assert [stop(), stop(again=True)] == [2, 0]
    (project / "code.txt").write_text("fixed")
    assert stop() == 0


def test_output_that_was_there_before_the_first_red_run_does_not_block_either(stop, project):
    """The first run ends before it writes its video, so the snapshot holds the old one."""
    (project / "a.spec.js.mp4").write_text("old")
    assert stop() == 2
    (project / "suite.py").write_text("import pathlib\npathlib.Path('a.spec.js.mp4').write_text('new video')")
    assert stop() == 0


@pytest.mark.parametrize("restored_after_the_red_stop", [False, True])
def test_a_test_that_is_deleted_again_after_it_was_restored_blocks(stop, project, restored_after_the_red_stop):
    """PASSES ON BASE: main blocks for a told change as well; dc21f10 let the second deletion pass unseen."""
    test = project / "tests/test_foo.py"
    assert stop() == 2
    test.unlink()
    assert [stop(again=True), stop(again=True)] == [2, 0]
    if restored_after_the_red_stop:
        assert stop() == 2
    test.write_text("a")
    if not restored_after_the_red_stop:
        assert stop() == 2
    assert stop(again=True) == 0
    test.unlink()
    assert [stop(), stop(again=True)] == [2, 2]
