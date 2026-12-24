"""build-dark-factory: the low findings that the reviews of #76, #77, #78 and #80 left open.

Ticket CircuitBoardGames/coleam00-skills#91. A merge that was killed while it wrote its files parked its own PR. merge.sh
by hand did not know config.sh's wait and size caps. A PR whose merge state GitHub did not say was validated twice more.
A startup file named a cache by way of a variable, and the cache was granted; so was one that shares a file with a plain
command. A node that added a git filter and a file for it had both pushed by fix-pr. Every home and key is made up."""
import os
import re
import subprocess

import pytest
from test_a_hold_outlives_the_tick import PR, held  # noqa: F401
from test_a_requeue_ends_and_loses_nothing import live  # noqa: F401
from test_fixes_hold_where_the_review_broke_them import _tick, _told
from test_github_pr_is_what_was_checked import _merges, hub  # noqa: F401
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401
from test_node_home_and_runner_python import _settings, at_home  # noqa: F401
from test_one_merge_at_a_time import _state, holder  # noqa: F401
from test_ordinary_work_is_not_parked_or_refused import quick  # noqa: F401
from test_small_points_of_the_third_review import _write


# ------------------------------------------------------------------ what a killed merge wrote and did not stage
def _branch_has(r, name):
    """The branch changes app.py, which main has, and brings `name`."""
    r.write("app.py", "x = 1\n")
    r.commit("app")
    _git(r.root, "checkout", "-q", "factory/0003-widget")
    _git(r.root, "merge", "-q", "--no-edit", "main")
    r.write("app.py", "x = 2\n")
    r.write(name, "y = 1\n")
    r.commit("change")
    _git(r.root, "checkout", "-q", "main")
    r.record("passed")


@pytest.mark.parametrize("left, text, advice", [("new.py", "y = 1\n", "git clean -f"), ("n\u00e9w.py", "y =", "git clean -f"),
                                                ("app.py", "x = 2\n", "git restore")], ids=["new", "half-written", "changed"])
def test_files_that_a_killed_merge_wrote_park_no_pr(held, left, text, advice):  # noqa: F811
    _branch_has(held, left if left != "app.py" else "new.py")
    held.write(left, text)
    for _ in range(2):
        out = _tick(held)
        assert "in this checkout already" in out and _state(held) == "state: passed" and _told(held) == 1, out
    assert f"{advice} -- <" in out, out
    subprocess.run([*advice.split(), "--", left], cwd=held.root, check=True)
    out = _tick(held)
    assert _state(held) == "state: merged" and (held.root / "app.py").read_text() == "x = 2\n", out
    assert not list((held.root / ".factory/locks-runtime").glob("told-merge-files*")), "the next time nobody would hear of it"


def test_a_file_with_other_changes_still_parks_the_pr__control(held):  # noqa: F811
    """PASSES ON BASE: that is no trace of a merge, and only a human knows what it is."""
    _branch_has(held, "new.py")
    held.write("app.py", "x = 3\n")
    out = _tick(held)
    assert "uncommitted changes" in out and _state(held) == "state: needs-human", out
