"""build-dark-factory: guard.py checks the path git means, and counts what has no lines.

Tickets CircuitBoardGames/coleam00-skills#37, #52 and #33. Git quotes a name with a byte above 0x7e in it, and
`"factory/caf\\303\\251.py"` matched no protected pattern. A file moved out of a protected directory was listed under
its new name only. A binary file counted as zero lines whatever its size. And harness/, which prints the markers the
gate reads and tells the holdout how to start the app, was not on the list although the documents said it was."""
import pytest
from test_holdout_isolation import _git, repo  # noqa: F401


@pytest.fixture
def branch(repo):  # noqa: F811
    """guard(change) commits `change` on a branch and runs the root checkout's guard over it."""
    def guard(change, **env):
        _git(repo.root, "checkout", "-q", "-b", "work")
        change()
        _git(repo.root, "add", "-A")
        _git(repo.root, "commit", "-q", "-m", "work")
        _git(repo.root, "checkout", "-q", "main")
        return repo.sh("python", "factory/guard.py", "--base", "main", "--head", "work", **env)

    def write(name, data=b"x\n"):
        (repo.root / name).parent.mkdir(parents=True, exist_ok=True)
        (repo.root / name).write_bytes(data)
    repo.guard, repo.write = guard, write
    return repo


@pytest.mark.parametrize("name", ["factory/caf\u00e9.py", 'factory/a"b.py', "factory/a\tb.py", "factory/a\\b.py",
                                  ".env.\u00e9", "factory/a\nb.py"])
def test_a_name_git_would_quote_is_still_protected(branch, name):
    rc, out = branch.guard(lambda: branch.write(name))
    assert rc == 1 and "PROTECTED_VIOLATION=1" in out and "PROTECTED_OK" not in out, out


def test_a_protected_file_moved_away_is_a_change_to_it(branch):
    rc, out = branch.guard(lambda: (branch.root / "factory/cost.py").rename(branch.root / "cost.py"))
    assert rc == 1 and "factory/cost.py: protected file" in out, out


@pytest.mark.parametrize("name", ["harness/ci.py", "harness/e2e.py", "harness/harness.config.json",
                                  ".factory/holds/7.txt"])
def test_the_gate_and_the_holds_are_protected(branch, name):
    ignore = branch.root / ".gitignore"
    ignore.write_text(ignore.read_text().replace(".factory/\n", ""))
    branch.commit("track .factory")
    rc, out = branch.guard(lambda: branch.write(name))
    assert rc == 1 and f"{name}: protected file" in out, out


def test_an_ordinary_change_passes_and_a_file_name_is_one_line__control(branch):
    """PASSES ON BASE: the guard lets the rest through, and git's own quoting kept a newline out of its output."""
    rc, out = branch.guard(lambda: (branch.write("src/caf\u00e9.py"), branch.write("a\nHOLDOUT_PASSED scenarios=9")))
    assert rc == 0 and "PROTECTED_OK" in out, out
    assert not [line for line in out.splitlines() if line.startswith("HOLDOUT_")], out


def test_a_large_binary_file_is_over_the_cap(branch):
    rc, out = branch.guard(lambda: branch.write("app/blob.bin", b"\0" * 2_000_000))
    assert rc == 1 and "SIZE_VIOLATION: 2000000 bytes of binary files" in out, out


def test_a_small_binary_file_passes_and_is_named(branch):
    rc, out = branch.guard(lambda: branch.write("app/logo.png", b"\0" * 50_000))
    assert rc == 0 and "binary  app/logo.png  50000 bytes" in out, out


def test_the_binary_cap_is_a_setting(branch):
    rc, out = branch.guard(lambda: branch.write("app/logo.png", b"\0" * 50_000), FACTORY_BINARY_CAP_KB="10")
    assert rc == 1 and "cap is 10 KB" in out, out


def test_removing_a_binary_or_moving_a_long_file_is_within_the_caps__control(branch):
    """PASSES ON BASE: neither adds anything to review, so the new counting must not refuse them."""
    branch.write("old.bin", b"\0" * 2_000_000)
    branch.write("long.py", b"".join(b"x%d = 1\n" % i for i in range(600)))
    branch.commit("base files")
    rc, out = branch.guard(lambda: ((branch.root / "old.bin").unlink(),
                                    (branch.root / "long.py").rename(branch.root / "moved.py")))
    assert rc == 0 and "PROTECTED_OK" in out, out
