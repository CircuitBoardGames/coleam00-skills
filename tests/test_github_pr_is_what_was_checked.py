"""build-dark-factory: on the GitHub backend, what a PR says about itself moves no issue, no counter and no merge.

Tickets CircuitBoardGames/coleam00-skills#35, #36, #55 and #69. The issue of a PR was the first `fixes #N` in its body, which a
model or a stranger writes: that issue was marked done, and the hold recorded for the real one was not found. The
fix-attempt cap counted a marker anybody can post. A fork's PR was checked by its branch NAME, on origin's branch of
that name. And the merge commit named gates that merge.sh had not run. These run the real state.py, merge.sh and
run-workflow.sh against a bare repository on disk and a `gh` that answers from a file and records its calls."""
import json
import os
import subprocess

import pytest
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401

MARKER = "<!-- factory:fix-attempt -->"
GH = """#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
with open(os.environ["GH_DIR"] + "/calls", "a") as f:
    f.write(json.dumps(a) + "\\n")
said = json.load(open(os.environ["GH_DIR"] + "/said"))
if a[:2] == ["pr", "view"]:
    print(json.dumps(said["pr"]))
elif a[:2] == ["issue", "view"]:
    print(json.dumps({"number": int(a[2]), "title": "t", "body": "b", "state": "OPEN", "stateReason": None,
                      "createdAt": "2026-01-01", "author": {"login": "x"}, "labels": [{"name": "factory:in-progress"}]}))
elif a[:2] == ["pr", "list"]:
    print(json.dumps([said["pr"]]))
elif a[:2] == ["repo", "view"]:
    print('{"nameWithOwner": "o/r"}')
elif a[1:2] == ["comment"]:
    open(os.environ["GH_DIR"] + "/body", "w").write(sys.stdin.read())
    print("https://example.invalid/o/r/pull/7#issuecomment-1")
elif a[0] == "api":
    print(json.dumps({"body": open(os.environ["GH_DIR"] + "/body").read()}))
elif a[1:2] == ["list"]:
    print("[]")
"""


@pytest.fixture
def hub(repo):  # noqa: F811
    """origin with main and one branch that is a PR. `hub.pr` is what GitHub says about it."""
    d = repo.root.parent / "gh"
    d.mkdir()
    gh = repo.agent.parent / "gh"
    gh.write_text(GH)
    gh.chmod(0o755)
    remote = repo.root.parent / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    _git(repo.root, "remote", "add", "origin", str(remote))
    _git(repo.root, "push", "-q", "origin", "main")
    repo.env.update(GH_DIR=str(d))
    del repo.env["FACTORY_BACKEND"]

    def push(name):
        _git(repo.root, "checkout", "-q", "-b", name)
        (repo.root / "widget.py").write_text("x = 1\n")
        repo.commit("widget")
        _git(repo.root, "push", "-q", "origin", name)
        _git(repo.root, "checkout", "-q", "main")
        sha = _git(repo.root, "rev-parse", name).strip()
        repo.pr.update(headRefName=name, headRefOid=sha)
        (repo.root / ".factory/validated").mkdir(parents=True, exist_ok=True)
        (repo.root / ".factory/validated/gh-pr-7.txt").write_text(sha + "\n")

    def ask(*argv, **env):
        (d / "said").write_text(json.dumps({"pr": repo.pr}))
        (d / "calls").write_text("")
        rc, out = repo.sh(*argv, **env)
        return rc, out, [json.loads(line) for line in (d / "calls").read_text().splitlines()]

    repo.pr = {"number": 7, "title": "widget", "body": "Also fixes #12.\n\n---\nCloses #3", "state": "OPEN",
               "labels": [{"name": "factory:approved"}], "baseRefName": "main", "mergedAt": None, "isDraft": False,
               "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "isCrossRepository": False, "comments": [],
               "url": "u"}
    repo.push, repo.ask = push, ask
    repo.merge = lambda: ask("bash", "factory/merge.sh", "gh:pr:7")
    return repo


def _merges(calls):
    return [c for c in calls if c[:2] == ["pr", "merge"]]


def _touched(calls):
    return {c[2] for c in calls if c[0] == "issue" and c[1] in ("edit", "close", "reopen")}


def test_the_issue_marked_done_is_the_one_the_branch_was_cut_for(hub):
    hub.push("factory/issue-3")
    rc, out, calls = hub.merge()
    assert rc == 0 and _merges(calls), out
    assert _touched(calls) == {"3"}, calls


def test_an_assumption_holds_a_pr_whose_body_names_another_issue_first(hub):
    hub.push("factory/issue-3")
    (hub.root / ".factory/assumptions").mkdir(parents=True)
    (hub.root / ".factory/assumptions/issue-3.txt").write_text("The multiplier is 1.5.\n")
    rc, out, calls = hub.merge()
    assert rc == 1 and "held for a recorded assumption" in out and not _merges(calls), out


def test_a_pr_the_factory_did_not_open_changes_no_issues_state(hub):
    hub.push("feature")
    rc, out, calls = hub.merge()
    assert rc == 0 and _merges(calls) and "ISSUE_NOT_MARKED" in out and "gh:issue:12" in out, out
    assert _touched(calls) == set(), calls


@pytest.mark.parametrize("said, says", [({"isCrossRepository": True}, "comes from a fork"),
                                        ({"headRefOid": "0" * 40}, "but what was checked is")])
def test_only_the_commit_that_was_checked_is_merged(hub, said, says):
    hub.push("factory/issue-3")
    hub.pr.update(said)
    rc, out, calls = hub.merge()
    assert rc == 1 and "MERGE_REFUSED" in out and says in out and not _merges(calls), out


def test_the_merge_commit_says_what_was_checked_again_and_what_was_not(hub):
    hub.push("factory/issue-3")
    rc, out, calls = hub.merge()
    [merge] = _merges(calls)
    body = merge[merge.index("--body") + 1]
    assert "green on re-check" not in body and "Not run again: the tests" in body and "Issue: gh:issue:3" in body, body
    assert merge[merge.index("--match-head-commit") + 1] == hub.pr["headRefOid"], merge


@needs_bwrap
def test_a_forks_pr_is_escalated_and_parks_no_issue(hub):
    hub.push("factory/issue-3")
    hub.pr.update(isCrossRepository=True, labels=[])
    rc, out, calls = hub.ask("bash", "factory/run-workflow.sh", "validate-pr", "gh:pr:7")
    assert rc == 3 and "ESCALATE: this PR comes from a fork" in out, out
    assert _touched(calls) == set() and not hub.node_log.exists(), calls


# ------------------------------------------------------------------ the fix-attempt cap
def _comments(*who_and_body):
    return [{"author": {"login": "x"}, "viewerDidAuthor": own, "body": body} for own, body in who_and_body]


def test_only_the_factorys_own_attempts_count(hub):
    hub.push("factory/issue-3")
    hub.pr.update(labels=[{"name": "factory:needs-fix"}], comments=_comments(
        (False, MARKER), (False, MARKER + "\nlooks right"), (True, "> " + MARKER + "\nwhat is this?"),
        (True, MARKER + "\nfix attempt recorded")))
    rc, out, _ = hub.ask("python", "factory/state.py", "get", "gh:pr:7")
    assert rc == 0 and "attempts=1\n" in out, out
    rc, out, _ = hub.ask("python", "factory/state.py", "next")
    assert rc == 0 and out.startswith("fix-pr\tgh:pr:7"), out


@pytest.mark.parametrize("comments", [
    _comments((True, MARKER), (True, MARKER)), [{"body": MARKER}, {"body": MARKER}]], ids=["ours", "gh-does-not-say"])
def test_the_cap_is_still_reached__control(hub, comments):
    """PASSES ON BASE: two attempts end the loop, also with a `gh` too old to say who wrote a comment."""
    hub.push("factory/issue-3")
    hub.pr.update(labels=[{"name": "factory:needs-fix"}], comments=comments)
    rc, out, _ = hub.ask("python", "factory/state.py", "next")
    assert rc == 0 and out.startswith("escalate\tgh:pr:7"), out


def test_an_attempt_that_does_not_count_is_an_error(hub):
    """`gh` signed in as somebody else: the cap would never be reached, so the runner has to hear it."""
    hub.push("factory/issue-3")
    hub.pr["comments"] = _comments((False, MARKER))
    rc, out, _ = hub.ask("python", "factory/state.py", "bump-attempt", "gh:pr:7")
    assert rc == 4 and "is not counted" in out, out


# ------------------------------------------------------------------------------ init-labels.sh
LABELS_GH = """#!/bin/sh
case "$1 $2" in
  "label list") cat "$GH_DIR/labels" ;;
  "label create") exit "${CREATE_RC:-0}" ;;
esac
"""


@pytest.fixture
def labels(hub):
    (hub.agent.parent / "gh").write_text(LABELS_GH)
    script = (hub.root / "factory/init-labels.sh").read_text()
    names = [line.split("|")[0] for line in script.splitlines() if line.startswith(("factory:", "priority:"))]
    (hub.root.parent / "gh/labels").write_text("\n".join(names) + "\n")
    hub.labels = lambda *args, **env: hub.sh("bash", "factory/init-labels.sh", *args, **env)
    return hub


def test_a_label_check_that_could_not_look_says_so(labels):
    """Ticket #53: an import error in gh_backend.py read as "no label is missing"."""
    (labels.root / "factory/gh_backend.py").write_text("import nothing_by_this_name\n")
    rc, out = labels.labels("--check")
    assert rc == 2 and "LABEL_TABLE_UNCHECKED" in out and "nothing_by_this_name" in out, out
    rc, out = labels.labels()
    assert rc == 0 and "LABEL_TABLE_UNCHECKED" in out and "LABELS_OK" in out, out


def test_labels_that_could_not_be_created_are_not_ok(labels):
    (labels.root.parent / "gh/labels").write_text("")
    rc, out = labels.labels(CREATE_RC="1")
    assert rc == 1 and "LABELS_FAILED=" in out and "LABELS_OK" not in out, out


def test_a_complete_label_table_checks_clean__control(labels):
    """PASSES ON BASE: the check that now reports a failure is quiet when there is none."""
    rc, out = labels.labels("--check")
    assert rc == 0 and "LABELS_OK all present" in out and "UNCHECKED" not in out, out
    assert os.path.exists(labels.root / "factory/gh_backend.py")
