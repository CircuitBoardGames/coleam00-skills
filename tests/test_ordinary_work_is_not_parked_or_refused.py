"""build-dark-factory: a slow GitHub, a lost connection, a chmod or a line ending does not stop a factory, and a stop is told.

Ticket CircuitBoardGames/coleam00-skills#80, the findings beside the merge lock. A PR that GitHub had not looked at yet was
parked, by a message that said the next lap would clear it. So was one whose push met a network error. At level 1 the
first open PR ended every tick. guard.py refused a `chmod +x` and a small fixture, and let a script with no extension
through as binary. These run the real scripts; the agent, `gh`, deploy.sh and `sleep` are stubs."""
import os

import pytest
from test_a_hold_outlives_the_tick import PR, UNCALIBRATED, held  # noqa: F401
from test_a_requeue_ends_and_loses_nothing import _ledger, _state, live  # noqa: F401
from test_github_pr_is_what_was_checked import _merges, hub  # noqa: F401
from test_guard_sees_every_path import branch  # noqa: F401
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401


@pytest.fixture
def quick(live):  # noqa: F811
    """`live`, with a `sleep` that takes no time and is counted."""
    shim = live.agent.parent / "sleep"
    shim.write_text(f"#!/bin/sh\necho >> {live.root.parent}/slept\n")
    shim.chmod(0o755)
    live.slept = lambda: len((live.root.parent / "slept").read_text().splitlines())
    return live


# ------------------------------------------------------------------ what GitHub says of a merge
def _tick(r):
    r.label("approved")
    rc, out, calls = r.does("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="3")
    return out, calls


@pytest.mark.parametrize("said", [{"mergeStateStatus": "BEHIND"}, {"mergeStateStatus": "UNKNOWN"}, {"mergeStateStatus": ""},
                                  {"mergeable": "UNKNOWN", "mergeStateStatus": "UNKNOWN"}],
                         ids=["behind", "unknown", "empty", "not-even-mergeable"])
def test_what_the_next_lap_clears_goes_to_the_next_lap_and_not_for_ever(quick, said):
    quick.pr.update(said)
    for lap in (1, 2):
        out, calls = _tick(quick)
        assert "REQUEUED" in out and quick.labels_now() == ["factory:needs-review"], (lap, out)
    out, calls = _tick(quick)
    assert "REQUEUE_LIMIT" in out and quick.labels_now() == ["factory:needs-human"] and not _merges(calls), out


def test_github_is_asked_again_until_it_knows(quick):
    gh = quick.agent.parent / "gh"
    # Counted are the questions merge.sh asks itself. state.py has its own.
    late = 'if "state,mergeable,isDraft" in " ".join(a):\n' \
           '    asked = sum("state,mergeable,isDraft" in c for c in open(os.environ["GH_DIR"] + "/calls"))\n' \
           '    if asked < 3:\n        said["pr"].update(mergeable="UNKNOWN", mergeStateStatus="UNKNOWN")\n'
    text = gh.read_text()
    line = 'said = json.load(open(os.environ["GH_DIR"] + "/said"))\n'
    assert text.count(line) == 1
    gh.write_text(text.replace(line, line + late))
    out, calls = _tick(quick)
    assert _merges(calls) and "MERGED branch=" in out and quick.slept() == 2, out


def test_a_closed_pr_is_not_asked_about_again__control(quick):
    """PASSES ON BASE, which asked once: GitHub never works out the merge state of a closed PR."""
    quick.pr.update(state="CLOSED", mergeable="UNKNOWN", mergeStateStatus="UNKNOWN")
    rc, out, calls = quick.does("bash", "factory/merge.sh", "gh:pr:7")
    assert rc == 1 and "MERGE_REFUSED" in out and "slept" not in os.listdir(quick.root.parent) and not _merges(calls), out


# ------------------------------------------------------------------ the push after the rebase
def _network(r, script):
    """What `git push` is in the runner, and nothing else of git."""
    tool = r.root.parent / "push"
    tool.write_text(f"#!/bin/sh\nn={r.root.parent}/pushes\necho >> $n\nfirst=$([ $(wc -l < $n) = 1 ] && echo 1)\n{script}\n")
    tool.chmod(0o755)
    path = r.root / "factory/safegit.py"
    text = path.read_text()
    line = '        return ["git", sub, *rest], _with('
    assert text.count(line) == 2                # the first is for fetch and push
    path.write_text(text.replace(line, f'        return [{str(tool)!r} if sub == "push" else "git", sub, *rest], _with(', 1))


@needs_bwrap
@pytest.mark.parametrize("script", ['[ "$first" ] && exit 128; exec git "$@"', 'git "$@" || exit; [ "$first" ] && exit 128; exit 0'],
                         ids=["it-never-arrived", "it-arrived-and-the-answer-was-lost"])
def test_a_lost_connection_does_not_park_the_pr(quick, script):
    quick.pushes("main", "moved.py")
    quick.label("needs-review")
    _network(quick, script)
    rc, out, _ = quick.validate()
    assert rc == 0 and "PUSH_FAILED" in out and "CHANGES_REQUESTED" in out, out
    assert {"moved.py", "widget.py"} <= set(quick.files()) and quick.slept() == 1, out


@needs_bwrap
def test_the_second_push_takes_away_nothing_either(quick):
    """Somebody pushes between the two."""
    quick.pushes("main", "moved.py")
    quick.label("needs-review")
    person = quick.root.parent / "person"
    late = f"cd {person} && git fetch -q && git checkout -q -B factory/issue-3 origin/factory/issue-3 && echo x > late.py " \
           "&& git add late.py && git commit -q -m late && git push -q origin factory/issue-3"
    _network(quick, f'if [ "$first" ]; then ({late}); exit 128; fi\nexec git "$@"')
    rc, out, _ = quick.validate()
    assert "late.py" in quick.files(), f"gone from origin's branch: {quick.files()}\n{out}"
    assert rc == 3 and "PUSH_FAILED" in out and quick.labels_now() == ["factory:needs-human"], out


# ------------------------------------------------------------------ fix-pr after a late push
@needs_bwrap
def test_a_fix_goes_on_top_of_what_a_person_pushed(quick):
    quick.pushes("factory/issue-3", "late.py")
    findings = quick.root / ".factory/findings/gh-pr-7.json"
    findings.parent.mkdir(parents=True)
    findings.write_text("{}\n")
    quick.label("needs-fix")
    rc, out, _ = quick.does("bash", "factory/run-workflow.sh", "fix-pr", "gh:pr:7")
    # What comes after the push counts the attempt from comments, which this `gh` does not keep.
    assert "could not push the fix" not in out and "NODE_OK fix" in out, out
    assert "late.py" in quick.files() and "# fix" in _git(quick.origin, "show", "factory/issue-3:widget.py"), out


# ------------------------------------------------------------------ the dispatcher
def _dial(r, dial, *args):
    return r.sh("bash", "factory/orchestrator.sh", *args, FACTORY_AUTONOMY=dial, FACTORY_NOTIFY_CMD="cat >> told; true")[1]


def test_a_wrong_dial_reaches_the_operator_once(held):  # noqa: F811
    told = held.root / "told"
    _dial(held, "three", "--dry-run")
    assert not told.exists(), "a dry run does nothing"
    for _ in range(2):
        out = _dial(held, "three")
        assert "not a level from 0 to 5" in out, out
    assert told.read_text().count("FACTORY_AUTONOMY is 'three'") == 1 and "FACTORY_AUTONOMY is 'three'" in _ledger(held)
    _dial(held, "0")
    _dial(held, "three")
    assert told.read_text().count("FACTORY_AUTONOMY is 'three'") == 2, "it came back, and nobody heard of it"


def test_at_level_1_an_open_pr_does_not_stop_new_work(held):  # noqa: F811
    held.record("open")
    held.write("runner.sh", "exit 0\n")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="1", FACTORY_RUNNER="./runner.sh")
    assert rc == 0 and out.count(f"HOLD validate-pr {PR}") == 1 and "DISPATCH implement-issue issues/0001-widget.md" in out, out
    assert _state(held) == "state: open", out


def test_a_held_pr_says_what_happens_when_the_base_has_moved(held):  # noqa: F811
    held.gate(UNCALIBRATED)
    assert "the PR is validated again first" in (held.root / PR).read_text()


# ------------------------------------------------------------------ guard.py
def test_a_chmod_of_a_file_with_a_nul_byte_is_no_change_to_it(branch):  # noqa: F811
    branch.write("old/utf16.cs", "class A {}\n".encode("utf-16"))
    branch.write("tool.bin", b"\0" * 2_000_000)
    branch.commit("base files")
    rc, out = branch.guard(lambda: [(branch.root / f).chmod(0o755) for f in ("old/utf16.cs", "tool.bin")])
    assert rc == 0 and "files=2" in out and "PROTECTED_OK" in out, out


def test_a_text_fixture_with_a_nul_byte_is_a_binary_file(branch):  # noqa: F811
    rc, out = branch.guard(lambda: branch.write("tests/data/nul.txt", b"a\0b\n"))
    assert rc == 0 and "binary  tests/data/nul.txt  4 bytes" in out, out


@pytest.mark.parametrize("name", ["bin/run", "tools/deploy.command"])
def test_a_script_with_no_known_extension_is_source_code(branch, name):  # noqa: F811
    rc, out = branch.guard(lambda: branch.write(name, b"#!/bin/sh\n# \0\nrm -rf build\n"))
    assert rc == 1 and f"{name}: source code with a NUL byte in it" in out, out


@pytest.mark.parametrize("name", ["CMakeLists.txt", "requirements-dev.txt", "a.py", "clip.ts"])
def test_what_a_tool_acts_on_is_still_source_code__control(branch, name):  # noqa: F811
    """PASSES ON BASE: `.txt` as a whole left the list, and these must not have left with it."""
    rc, out = branch.guard(lambda: branch.write(name, b"x\0\n"))
    assert rc == 1 and "source code with a NUL byte in it" in out, out


# ------------------------------------------------------------------ tripwire.py
def _trip(r):
    return r.sh("python", "factory/tripwire.py", "wt", "--base", "main")


def test_a_plan_named_file_stored_with_crlf_trips_no_pr(repo):  # noqa: F811
    name = "docs/create-plan.md"
    (repo.root / "docs").mkdir()
    (repo.root / name).write_bytes(b"how to plan\r\n")
    repo.commit("stored with CRLF")
    (repo.root / ".gitattributes").write_text("* text=auto eol=lf\n*.md text eol=lf\n")
    _git(repo.root, "add", ".gitattributes")
    _git(repo.root, "commit", "-q", "-m", "the template's attributes")
    _git(repo.root, "worktree", "add", "-q", "--detach", "wt", "main")
    assert name in repo.sh("git", "-C", "wt", "status", "--porcelain")[1], "control: git calls it changed"
    rc, out = _trip(repo)
    assert rc == 0 and "TRIPWIRE_CLEAR" in out, out
    (repo.root / "wt" / name).write_bytes(b"how this branch was built\r\n")
    rc, out = _trip(repo)
    assert rc == 1 and name in out, out


def test_a_link_to_a_directory_with_a_plans_name_is_found(repo):  # noqa: F811
    _git(repo.root, "worktree", "add", "-q", "--detach", "wt", "main")
    (repo.root / "wt/feature-plan.md").symlink_to("issues", target_is_directory=True)
    rc, out = _trip(repo)
    assert rc == 1 and "feature-plan.md" in out, out
