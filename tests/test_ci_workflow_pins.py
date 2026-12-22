"""ClaudeCode#3118 (deepsec): every action and every tool this repo's CI runs is named by a commit id, not by a tag.

`actions/checkout@v4` and `ref: v0.5.2` name tags, and a tag can be moved: the code it then points at
runs on the runner with the job's token and workspace. A 40-hex commit id cannot be moved. Each one
is the commit the tag pointed at when it was pinned (the peeled commit, for an annotated tag), with
the tag kept in a trailing comment for whoever bumps it.

The workflows are parsed, so a quoted or flow-style step is read as the runner reads it. A checkout
of another repository with no `ref:` is reported too: it follows a branch, the most movable of all.
"""
import re
from pathlib import Path

import pytest
import yaml

ROOT = next(p for p in Path(__file__).resolve().parents if (p / ".forgejo" / "workflows").is_dir())
WORKFLOWS = sorted((ROOT / ".forgejo" / "workflows").glob("*.yml"))
COMMIT = re.compile(r"[0-9a-f]{40}")


def movable(text):
    """What a workflow's text names that somebody else could repoint: (what, why) pairs."""
    bad = []
    for job in yaml.safe_load(text)["jobs"].values():
        for step in job.get("steps") or []:
            uses = step.get("uses")
            if uses is None:
                continue
            if not COMMIT.fullmatch(uses.rpartition("@")[2]):
                bad.append((uses, "an action by tag"))
            with_ = step.get("with") or {}
            if "repository" in with_ and not COMMIT.fullmatch(str(with_.get("ref", ""))):
                bad.append((with_["repository"], "a tool by tag or branch"))
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("#") and re.search(r"(uses: \S+@|ref: )[0-9a-f]{40}", s) \
                and not re.search(r"[0-9a-f]{40}\s+# \S", s):
            bad.append((s, "an id with nothing beside it"))
    return bad


def test_the_corpus_is_the_workflows_this_repo_runs__control():
    assert "python.yml" in {p.name for p in WORKFLOWS}
    steps = [s for p in WORKFLOWS for j in yaml.safe_load(p.read_text())["jobs"].values() for s in j["steps"]]
    assert len([s for s in steps if "uses" in s]) >= 3
    assert [s for s in steps if "repository" in (s.get("with") or {})], "the CI-Scope checkout is the subject"


def test_every_action_and_tool_is_named_by_a_commit():
    # One test over every workflow, not one per file: a file that was already pinned passes with or without the fix.
    assert [(p.name, *b) for p in WORKFLOWS for b in movable(p.read_text())] == []


ID = "0123456789abcdef0123456789abcdef01234567"
JOB = "on:\n  pull_request:\njobs:\n  t:\n    steps:\n"


@pytest.mark.parametrize("steps, why", [
    ("      - uses: actions/checkout@v4\n", "an action by tag"),
    (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n          ref: v0.5.2\n",
     "a tool by tag or branch"),
    (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n",
     "a tool by tag or branch"),
    (f"      - uses: actions/checkout@{ID}\n", "an id with nothing beside it"),
    (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n          ref: {ID}\n",
     "an id with nothing beside it"),
    (f"      - {{uses: 'actions/checkout@v4'}}\n", "an action by tag"),
], ids=["action-tag", "tool-tag", "tool-no-ref", "action-no-comment", "tool-no-comment", "flow-style"])
def test_the_check_reports_what_can_be_moved__control(steps, why):
    assert why in [w for _, w in movable(JOB + steps)]


def test_the_check_passes_a_workflow_pinned_throughout__control():
    pinned = (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n"
              f"          ref: {ID} # v0.5.2\n      - run: echo ok\n")
    assert movable(JOB + pinned) == []
