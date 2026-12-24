"""build-dark-factory: a PR that goes back to the validator comes out again, with every commit, on both backends.

What the second review of the #32-#39 and #51-#57 fixes found. `--exclude` never reached the GitHub backend, so a level
2 tick with one passed PR ran until something killed it. A requeue had no limit and told nobody. The rebase before a
validation started from the local branch and force-pushed over what a person had pushed. The record of the validated
commit was written before anything was validated. A running lap was parked for want of another workflow's lock. These
run the real scripts; only the agent, `gh` and deploy.sh are stubs."""
import os
import subprocess

import pytest
from test_a_hold_outlives_the_tick import PR, held  # noqa: F401
from test_github_pr_is_what_was_checked import GH, _merges, hub  # noqa: F401
from test_guard_sees_every_path import branch  # noqa: F401
from test_holdout_isolation import AGENT, _bwrap, _git, needs_bwrap, repo  # noqa: F401

RECORD = ".factory/validated/0003-widget.txt"
GREEN = "SUITE_RAN\n"
APPROVE = AGENT.replace("request_changes", "approve")

# As GH, but labels stay changed, `gh issue list` has work in it, and GH_FAIL names a call that exits 4, which is what
# `gh` does when it is not signed in.
HUB = GH.replace('said = json.load(open(os.environ["GH_DIR"] + "/said"))', """
if os.environ.get("GH_FAIL") and os.environ["GH_FAIL"] in " ".join(a):
    sys.exit(4)
said = json.load(open(os.environ["GH_DIR"] + "/said"))
if a[:2] == ["pr", "edit"]:
    names = {l["name"] for l in said["pr"]["labels"]}
    for flag, name in zip(a[3::2], a[4::2]):
        (names.add if flag == "--add-label" else names.discard)(name)
    said["pr"]["labels"] = [{"name": n} for n in sorted(names)]
    json.dump(said, open(os.environ["GH_DIR"] + "/said", "w"))
if a[:2] == ["issue", "list"] and "--label" not in a:
    print(json.dumps([{"number": 5, "title": "t", "body": "b", "state": "OPEN", "labels":
                       [{"name": "factory:accepted"}, {"name": "priority:high"}]}]))
    sys.exit()
""")


def _state(r, pr=PR):
    return next(line for line in (r.root / pr).read_text().splitlines() if line.startswith("state:"))


def _ledger(r):
    path = r.root / ".factory/needs-human.md"
    return path.read_text() if path.exists() else ""


@pytest.fixture
def live(hub):  # noqa: F811
    """`hub` with labels that change, a PR for factory/issue-3, and a person with a clone of their own."""
    import json
    (hub.agent.parent / "gh").write_text(HUB)
    (hub.root / "factory/deploy.sh").write_text('echo "DEPLOY_STUB"\n')
    hub.commit("deploy stub")
    _git(hub.root, "push", "-q", "origin", "main")
    hub.push("factory/issue-3")
    origin, person = hub.root.parent / "origin.git", hub.root.parent / "person"
    subprocess.run(["git", "clone", "-q", str(origin), str(person)], check=True)
    hub.env.update(FACTORY_REQUIRED_MARKERS="GATE_OK")

    def pushes(name, file, *flags):
        _git(person, "fetch", "-q", "origin")
        _git(person, "checkout", "-q", "-B", name, f"origin/{name}")
        (person / file).write_text("late = 1\n")
        _git(person, "add", file)
        _git(person, "commit", "-q", *(flags or ("-m", file)))
        _git(person, "push", "-q", *(["--force"] if flags else []), "origin", name)

    def ask(*argv, **env):
        hub.pr["headRefOid"] = _git(origin, "rev-parse", "factory/issue-3").strip()
        rc, out, calls = hub.ask(*argv, **env)
        hub.pr = json.loads((hub.root.parent / "gh/said").read_text())["pr"]
        return rc, out, calls
    hub.pushes, hub.does, hub.origin = pushes, ask, origin
    hub.label = lambda name: hub.pr.update(labels=[{"name": f"factory:{name}"}])
    hub.labels_now = lambda: [label["name"] for label in hub.pr["labels"]]
    hub.files = lambda: _git(origin, "ls-tree", "--name-only", "factory/issue-3").split()
    hub.validate = lambda **env: ask("bash", "factory/run-workflow.sh", "validate-pr", "gh:pr:7", **env)
    return hub


# ------------------------------------------------------------------ R1: the tick ends
def test_on_github_a_passed_pr_at_level_2_does_not_keep_the_tick_running(live):
    (live.root / "runner.sh").write_text("exit 0\n")
    rc, out, calls = live.does("timeout", "60", "bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="2",
                               FACTORY_RUNNER="./runner.sh")
    assert rc == 0 and out.count("HOLD merge gh:pr:7") == 1, out[-3000:]
    assert "DISPATCH implement-issue gh:issue:5" in out and not _merges(calls), out


def test_a_target_the_exclusion_cannot_name_ends_the_tick(held):  # noqa: F811
    held.record("passed", pr=".factory/prs/0003,widget.md")
    rc, out = held.sh("timeout", "60", "bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="2")
    assert rc == 0 and out.count("HOLD merge") == 1 and "named it again although it is excluded" in out, out[-3000:]


# ------------------------------------------------------------------ R2: the requeue ends
def _move_main(r, name="moved.py"):
    (r.root / name).write_text("x = 1\n")
    _git(r.root, "add", name)
    _git(r.root, "commit", "-q", "-m", name)


def test_two_requeues_in_a_row_and_the_third_reaches_a_human(held):  # noqa: F811
    _move_main(held)
    for lap in (1, 2):
        held.record("passed")
        out = held.tick()
        assert "REQUEUED" in out and _state(held) == "state: open" and not _ledger(held), (lap, out)
    held.record("passed")
    out = held.tick()
    assert "REQUEUE_LIMIT" in out and "MERGE_FAILED" in out and "NOT NOTIFIED" in out, out
    assert _state(held) == "state: needs-human" and PR in _ledger(held) and not held.merged(), out
    held.record("passed")                       # the human sent it back, so the count starts again
    out = held.tick()
    assert "REQUEUED" in out and _state(held) == "state: open", out


def test_each_further_slot_allows_one_more_requeue(held):  # noqa: F811
    """With four, three other PRs can merge first, and each of them moves the base branch."""
    _move_main(held)
    for lap in range(5):
        held.record("passed")
        rc, out = held.sh("bash", "factory/merge.sh", PR, FACTORY_MAX_PARALLEL="4")
        assert "REQUEUED" in out and _state(held) == "state: open", (lap, out)
    held.record("passed")
    rc, out = held.sh("bash", "factory/merge.sh", PR, FACTORY_MAX_PARALLEL="4")
    assert "REQUEUE_LIMIT" in out, out


@pytest.mark.parametrize("between", ["failed", "rejected", "needs-human", "merged"])
def test_an_old_count_does_not_park_a_pr_that_got_another_result__control(held, between):  # noqa: F811
    """PASSES ON BASE, which counts nothing: it is the limit above that must not reach further than a row."""
    _move_main(held)
    for _ in range(2):
        held.record("passed")
        held.tick()
    held.record({"merged": "passed", "needs-human": "open"}.get(between, "validating"))
    rc, out = held.sh("python", "factory/state.py", "set", PR, f"state={between}")
    assert rc == 0, out
    held.record("passed")
    out = held.tick()
    assert "REQUEUED" in out and _state(held) == "state: open", out


def test_on_github_the_third_requeue_in_a_row_reaches_a_human_as_well(live):
    live.pushes("main", "moved.py")
    for lap in (1, 2):
        live.label("approved")
        rc, out, _ = live.does("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="3")
        assert "REQUEUED" in out and live.labels_now() == ["factory:needs-review"], (lap, out)
    live.label("approved")
    rc, out, _ = live.does("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="3")
    assert "REQUEUE_LIMIT" in out and live.labels_now() == ["factory:needs-human"], out
    assert "gh:pr:7" in _ledger(live), out


@needs_bwrap
def test_a_push_refused_after_the_rebase_escalates_before_the_judge_is_paid(live):
    live.pushes("main", "moved.py")
    _git(live.origin, "config", "receive.denyNonFastForwards", "true")
    live.label("needs-review")
    rc, out, _ = live.validate()
    assert rc == 3 and "ESCALATE" in out and "origin refused the push" in out, out
    assert live.labels_now() == ["factory:needs-human"] and "gh:pr:7" in _ledger(live), out
    assert not live.node_log.exists(), "the judge ran on commits that can never merge"


# ------------------------------------------------------------------ R3: nobody's commit is lost
@needs_bwrap
def test_a_commit_pushed_late_survives_the_rebase_and_is_what_merges(live):
    live.agent.write_text(APPROVE)
    live.pushes("factory/issue-3", "late.py")
    live.pushes("main", "moved.py")
    live.label("needs-review")
    rc, out, calls = live.validate(FACTORY_AUTONOMY="2")
    assert rc == 0 and "REBASED" in out and "GATE_PASS" in out, out
    assert {"late.py", "moved.py", "widget.py"} <= set(live.files()), f"gone from origin's branch: {live.files()}\n{out}"
    rc, out, calls = live.does("bash", "factory/merge.sh", "gh:pr:7")
    [merge] = _merges(calls)
    assert merge[merge.index("--match-head-commit") + 1] == _git(live.origin, "rev-parse", "factory/issue-3").strip()


@needs_bwrap
def test_what_a_person_changed_inside_a_merge_commit_survives(live):
    live.pushes("main", "moved.py")
    person = live.root.parent / "person"
    _git(person, "fetch", "-q", "origin")
    _git(person, "checkout", "-q", "-B", "factory/issue-3", "origin/factory/issue-3")
    _git(person, "merge", "-q", "--no-commit", "--no-ff", "origin/main")
    (person / "by_person.py").write_text("mine = 1\n")
    _git(person, "add", "by_person.py")
    _git(person, "commit", "-q", "-m", "merge main, with an edit")
    _git(person, "push", "-q", "origin", "factory/issue-3")
    live.pushes("main", "moved_again.py")
    live.label("needs-review")
    rc, out, _ = live.validate()
    assert rc == 0 and "git merge" in out and "CHANGES_REQUESTED" in out, out
    assert {"by_person.py", "moved.py", "moved_again.py", "widget.py"} <= set(live.files()), live.files()


@needs_bwrap
def test_a_commit_pushed_during_the_rebase_survives_it(live):
    """The push is refused when origin is no longer at the commit the rebase began with, whatever was fetched since."""
    live.pushes("main", "moved.py")
    script = live.root / "factory/run-workflow.sh"
    late = f"{live.root.parent}/late.sh"
    person = live.root.parent / "person"
    script.write_text(script.read_text().replace('      if git -C "$WT" $UPDATE "$BASE"',
                                                 f'      bash {late}\n      if git -C "$WT" $UPDATE "$BASE"', 1))
    assert late in script.read_text()
    with open(late, "w") as f:
        f.write(f"cd {person} && command git fetch -q && command git checkout -q -B factory/issue-3 "
                "origin/factory/issue-3 && echo x > late.py && command git add late.py && command git commit -q -m late "
                f"&& command git push -q origin factory/issue-3 && cd {live.root} && command git fetch -q origin\n")
    live.label("needs-review")
    rc, out, _ = live.validate()
    assert "late.py" in live.files(), f"gone from origin's branch: {live.files()}\n{out}"
    assert rc == 3 and live.labels_now() == ["factory:needs-human"], out


@needs_bwrap
def test_a_branch_that_a_person_rewrote_is_validated_as_it_is_now(live):
    """Not as it was fetched last: that lap was wasted, and with a rebase in it the push is refused."""
    live.pushes("factory/issue-3", "late.py", "--amend", "-m", "rewritten")
    live.pushes("main", "moved.py")
    live.label("needs-review")
    rc, out, _ = live.validate()
    assert rc == 0 and "CHANGES_REQUESTED" in out and "late.py" in live.files(), out
    assert "LOCAL_BRANCH_MOVED factory/issue-3" in out, out


# ------------------------------------------------------------------ R4: the record means approved
@needs_bwrap
def test_a_validation_that_starts_and_does_not_finish_validates_nothing(held):  # noqa: F811
    held.record("passed")
    _git(held.root, "checkout", "-q", "factory/0003-widget")
    (held.root / "late.py").write_text("late = 1\n")
    held.commit("late")
    _git(held.root, "checkout", "-q", "main")
    rc, out = held.flow("validate-pr", PR)      # by hand, on a PR at `passed`: it cannot claim it
    assert rc == 3 and "cannot claim a PR" in out and not held.node_log.exists(), out
    text = (held.root / PR).read_text()
    (held.root / PR).write_text(text.replace("state: needs-human", "state: passed"))
    out = held.tick()
    assert not held.merged(), f"merged a commit nothing had judged:\n{out}"
    assert "what was validated is not recorded" in out and _state(held) == "state: open", out


def _recorded_after(r, verdict, dial):
    """The commit the gate judged, and what it wrote down of it."""
    sha = _git(r.root, "rev-parse", "factory/0003-widget").strip()
    r.record("validating")
    r.write("g.log", GREEN + "RUNNER_GATE_EXIT=0\n")
    r.write("v.json", '{"verdict": "%s", "summary": "s"}' % verdict)
    rc, out = r.sh("bash", "factory/gate.sh", PR, "g.log", "v.json", sha, FACTORY_AUTONOMY=dial)
    assert rc == 0, out
    return sha + "\n", (r.root / RECORD).read_text() if (r.root / RECORD).exists() else None


def test_the_gate_records_the_commit_when_it_approves(held):  # noqa: F811
    sha, said = _recorded_after(held, "approve", "2")
    assert said == sha


@pytest.mark.parametrize("verdict", ["request_changes", "reject"])
def test_the_gate_records_nothing_when_it_does_not_approve__control(held, verdict):  # noqa: F811
    """PASSES ON BASE: the old gate recorded nothing at all."""
    assert _recorded_after(held, verdict, "3")[1] is None


def test_a_gate_that_is_not_told_the_commit_passes_nothing(held):  # noqa: F811
    held.record("validating")
    held.write("g.log", GREEN + "RUNNER_GATE_EXIT=0\n")
    held.write("v.json", '{"verdict": "approve"}')
    rc, out = held.sh("bash", "factory/gate.sh", PR, "g.log", "v.json")
    assert rc == 1 and "not told which commit it judged" in out and _state(held) == "state: needs-human", out


@needs_bwrap
def test_a_whole_validation_that_approves_merges__control(held):  # noqa: F811
    """PASSES ON BASE: the runner hands the gate the commit it judged, also after a rebase."""
    held.agent.write_text(APPROVE)
    _move_main(held)
    held.record("open")
    rc, out = held.flow("validate-pr", PR, FACTORY_REQUIRED_MARKERS="GATE_OK")
    assert rc == 0 and "REBASED" in out and held.merged() and _state(held) == "state: merged", out


# ------------------------------------------------------------------ R5: the lock of the right workflow
def _hold_lock(r, name):
    r.write(f".factory/locks-runtime/{name}.lock", f"{os.getpid()} now\n")


def _in_progress(r):
    issue = "---\ntitle: widget\nstate: {}\npriority: high\n---\n\nb\n"
    r.write("issues/0001-widget.md", issue.format("in-progress"))
    r.write("issues/0002-widget.md", issue.format("deferred"))
    r.record("passed")


def test_a_running_lap_is_not_parked_while_a_passed_pr_waits(held):  # noqa: F811
    _in_progress(held)
    _hold_lock(held, "implement-issue-issues-0001-widget-md")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="2", FACTORY_MAX_PARALLEL="2")
    assert _state(held, "issues/0001-widget.md") == "state: in-progress" and not _ledger(held), out
    assert "IN_FLIGHT issues/0001-widget.md" in out, out


def test_a_running_validation_is_not_parked_for_a_name_with_issues_in_it(held):  # noqa: F811
    pr = ".factory/prs/0004-issues-page.md"
    _in_progress(held)
    held.record("open")
    held.record("validating", pr=pr)
    held.record("merged")
    held.write("issues/0001-widget.md", "---\ntitle: w\nstate: done\npriority: high\n---\n\nb\n")
    _hold_lock(held, "validate-pr--factory-prs-0004-issues-page-md")
    rc, out = held.sh("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="2", FACTORY_MAX_PARALLEL="2")
    assert _state(held, pr) == "state: validating" and not _ledger(held), out


@pytest.mark.parametrize("dry", [True, False])
def test_a_lap_that_died_is_still_reported__control(held, dry):  # noqa: F811
    """PASSES ON BASE: with no lock the issue is parked, by a tick and not by a dry run."""
    _in_progress(held)
    rc, out = held.sh("bash", "factory/orchestrator.sh", *(["--dry-run"] if dry else []), FACTORY_AUTONOMY="2")
    assert "STALLED issues/0001-widget.md" in out, out
    assert _state(held, "issues/0001-widget.md") == ("state: in-progress" if dry else "state: needs-human"), out
    assert bool(_ledger(held)) is not dry, out


# ------------------------------------------------------------------ R6: source code a judge cannot see
LONG = b"/* \0 */\n" + b"f();\n" * 5000


@pytest.mark.parametrize("name", ["app/big.js", "app/big.JS", "app/caf\u00e9.py"])
def test_a_nul_byte_does_not_hide_source_code(branch, name):  # noqa: F811
    rc, out = branch.guard(lambda: branch.write(name, LONG))
    assert rc == 1 and "source code with a NUL byte in it" in out and "PROTECTED_OK" not in out, out


def test_a_binary_file_cannot_become_source_code_by_a_move(branch):  # noqa: F811
    branch.write("app/blob.bin", LONG)
    branch.commit("blob")
    rc, out = branch.guard(lambda: (branch.root / "app/blob.bin").rename(branch.root / "app/big.js"))
    assert rc == 1 and "source code with a NUL byte in it" in out, out


def test_a_change_that_takes_the_nul_byte_out_is_not_shown_either(branch):  # noqa: F811
    branch.write("app/big.js", b"/* \0 */\n")
    branch.commit("it was there before")
    rc, out = branch.guard(lambda: branch.write("app/big.js", LONG.replace(b"\0", b"")))
    assert rc == 1 and "source code with a NUL byte in it" in out, out


def test_what_a_human_called_binary_and_what_is_only_moved_or_deleted_passes__control(branch):  # noqa: F811
    """PASSES ON BASE: only a NUL byte that comes in or is changed is refused."""
    branch.write(".gitattributes", b"*.min.js binary\n")
    branch.write("old/utf16.cs", "class A {}\n".encode("utf-16"))
    branch.write("gone.sql", b"\0x\n")
    branch.commit("base files")

    def change():
        branch.write("app/lib.min.js", b"f();\n" * 1000)
        branch.write("app/logo.png", b"\x89PNG\0" * 100)
        (branch.root / "old/utf16.cs").rename(branch.root / "utf16.cs")
        (branch.root / "gone.sql").unlink()
    rc, out = branch.guard(change)
    assert rc == 0 and "PROTECTED_OK" in out, out


# ------------------------------------------------------------------ L1: an exit status that means one thing
def test_a_gh_that_is_not_signed_in_is_not_a_requeue(live):
    live.label("approved")
    rc, out, calls = live.does("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="3",
                               GH_FAIL="--json state,mergeable,isDraft")
    assert "REQUEUED" not in out and "cannot read PR #7" in out and "MERGE_FAILED" in out, out
    assert live.labels_now() == ["factory:needs-human"] and "gh:pr:7" in _ledger(live) and not _merges(calls), out


# ------------------------------------------------------------------ L2: the gate reads the dial as the tick does
@pytest.mark.parametrize("dial", ["10", "03", "6"])
def test_the_gate_merges_at_no_dial_the_orchestrator_refuses(held, dial):  # noqa: F811
    held.env.update(FACTORY_AUTONOMY=dial)
    rc, out = held.gate(GREEN)
    assert rc == 0 and "waits for a human" in out and not held.merged() and _state(held) == "state: passed", out


# ------------------------------------------------------------------ L3: the same file with other line endings
def test_the_base_branchs_own_file_is_no_artifact_in_any_checkout(repo):  # noqa: F811
    name, link = ".claude/commands/create-plan.md", "docs/link-plan.md"
    for path in (name, link):
        (repo.root / path).parent.mkdir(parents=True, exist_ok=True)
    (repo.root / name).write_text("how to plan\n")
    (repo.root / link).symlink_to("../MISSION.md")
    _git(repo.root, "add", "-f", name, link)
    _git(repo.root, "commit", "-q", "-m", "command")
    _git(repo.root, "config", "core.autocrlf", "true")
    _git(repo.root, "worktree", "add", "-q", "--detach", "wt", "main")
    assert (repo.root / "wt" / name).read_bytes() == b"how to plan\r\n"

    def trip():
        return repo.sh("python", "factory/tripwire.py", "wt", "--base", "main")
    rc, out = trip()
    assert rc == 0 and "TRIPWIRE_CLEAR" in out, out
    (repo.root / "wt" / name).write_text("how this branch was built\n")
    rc, out = trip()
    assert rc == 1 and name in out and link not in out, out
    _git(repo.root / "wt", "commit", "-q", "-a", "-m", "and committed")
    rc, out = trip()
    assert rc == 1 and name in out and link not in out, out
