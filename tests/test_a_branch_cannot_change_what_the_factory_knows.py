"""build-dark-factory: nothing in a branch is the factory's own state, and no branch stops the queue for the others.

Ticket CircuitBoardGames/coleam00-skills#95. On the file backend the PR records and the issues are files of the
checkout, and a merged branch could bring or change them: a PR that nobody opened, an issue that nobody accepted. The
same goes for the stop button, the holds as a link to nowhere, the worktrees and the builds. And the judge read the
issue in the branch's own tree, not the one that was filed."""
import shutil

import pytest
from test_a_hold_outlives_the_tick import PR, held  # noqa: F401
from test_holdout_isolation import AGENT, CI, _bwrap, _git, needs_bwrap, repo  # noqa: F401
from test_one_merge_at_a_time import _state

pytestmark = needs_bwrap


def _guard(r, change, **env):
    """What the root checkout's guard says of a branch that commits `change`, ignored files and all."""
    _git(r.root, "checkout", "-q", "-b", "work")
    change()
    r.commit("work", "-f")
    _git(r.root, "checkout", "-q", "main")
    return r.sh("python", "factory/guard.py", "--base", "main", "--head", "work", **env)


def _put(r, name, text="x\n"):
    (r.root / name).parent.mkdir(parents=True, exist_ok=True)
    (r.root / name).write_text(text)


@pytest.mark.parametrize("name", [
    ".factory/prs/0009-made-up.md", ".factory/prs/*", ".Factory/prs/0009-made-up.md", ".factory/STOP", ".factory/needs-human.md",
    ".factory/findings/gh-pr-4.json", ".factory/.gitignore", "issues/0009-made-up.md", "issues/0001-widget.md",
    "issues/0009.md/x", "i\u017fsues/0009-made-up.md", ".worktrees/i1/x", "builds/CURRENT", "factory-triage-issues-0002-widget-md.log"])
def test_a_branch_does_not_bring_the_factorys_own_state(repo, name):  # noqa: F811
    rc, out = _guard(repo, lambda: _put(repo, name))
    shown = name.encode("unicode_escape").decode()
    assert rc == 1 and f"  {shown}: the factory's own state" in out, out


@pytest.mark.parametrize("name", [".factory", ".factory/holds", ".factory/validated", ".factory/runs", ".factory/decisions.md",
                                  ".worktrees", "builds", "issues"])
def test_a_link_in_place_of_a_directory_of_the_factory_is_refused(repo, name):  # noqa: F811
    """With .factory/holds a link to nowhere, no hold is found, and every held PR merges."""
    def link():
        shutil.rmtree(repo.root / name, ignore_errors=True)
        (repo.root / name).parent.mkdir(exist_ok=True)
        (repo.root / name).symlink_to("nowhere")
    rc, out = _guard(repo, link)
    assert rc == 1 and f"  {name}: the factory's own state" in out, out


@pytest.mark.parametrize("setting", ["FACTORY_STOP_FILE", "FACTORY_E2E_FLOOR_FILE"])
@pytest.mark.parametrize("name", ["ops/HALT", "ops/HALT/x"])
def test_a_file_that_a_setting_names_is_the_factorys_too(repo, setting, name):  # noqa: F811
    """With a directory in its place, `touch ops/HALT` succeeds and stops nothing."""
    rc, out = _guard(repo, lambda: _put(repo, name), **{setting: "ops/HALT"})
    assert rc == 1 and f"  {name}: the factory's own state" in out, out


DECISIONS = "# Open decisions\n\n## Open\n\n- **D1** - a price?\n\n## Answered\n\n- **D0** - 1.5\n"


@pytest.mark.parametrize("was, now", [
    (DECISIONS, DECISIONS + "- **D1** - 99\n"), (DECISIONS, DECISIONS.replace("1.5", "2")), (DECISIONS, "# Open decisions\n"),
    (None, DECISIONS),
    # An answer that does not stand below `Answered`, and a question that is another one when you answer it.
    (DECISIONS, DECISIONS.replace("price?\n", "price?\n  - **Answer:** 99\n")),
    (DECISIONS, DECISIONS.replace("price?\n", "price?\n  - Decided: 2026-01-01 by the owner\n")),
    (DECISIONS, DECISIONS.replace("price?\n", "price?\n- **D2** - a rate? **Answer:** 5\n")),
    (DECISIONS, DECISIONS + "\n## Decided\n\n- **D1** - 99\n"),
    (DECISIONS, DECISIONS.replace("\n## Answered", "\nAnswered\n--------\n- **D1** - 99\n\n## Answered")),
    (DECISIONS, DECISIONS.replace("a price?", "a colour?")), (DECISIONS, DECISIONS.replace("- **D1** - a price?\n", ""))],
    ids=["answers", "changes", "drops", "brings", "answers-in-place", "decides-in-place", "answers-its-own", "new-section",
         "underlined", "another-question", "drops-a-question"])
def test_a_branch_answers_no_decision(repo, was, now):  # noqa: F811
    if was:
        _put(repo, ".factory/decisions.md", was)
        repo.commit("decisions", "-f")
    rc, out = _guard(repo, lambda: _put(repo, ".factory/decisions.md", now))
    assert rc == 1 and "  .factory/decisions.md: the factory's own state" in out, out


TITLED = DECISIONS.replace("# Open", "# Open and answered", 1)


@pytest.mark.parametrize("was, now", [
    (DECISIONS, DECISIONS.replace("\n## Answered", "- **D2** - a rate?\n  - **Recommended:** 5\n\n## Answered")),
    (DECISIONS, DECISIONS.replace("\n## Answered", "\n### D2 - who is answered first?\n\nBlocks: #4\n\n## Answered")),
    (TITLED, TITLED.replace("?\n", "?\n- **D2** - a rate?\n")),
    (None, DECISIONS.split("- **D0**")[0])], ids=["entry", "headed", "title", "new-file"])
def test_a_branch_may_write_down_an_open_decision__control(repo, was, now):  # noqa: F811
    """PASSES ON BASE: FACTORY_RULES.md 7.4 tells the nodes to, so the factory itself writes this into a branch."""
    if was:
        _put(repo, ".factory/decisions.md", was)
        repo.commit("decisions", "-f")
    rc, out = _guard(repo, lambda: _put(repo, ".factory/decisions.md", now))
    assert rc == 0 and "PROTECTED_OK" in out, out


@pytest.mark.parametrize("name, env", [
    ("issues/views.md", {"FACTORY_BACKEND": "github"}), ("issues/0001/screen.txt", {}), ("issues/0001/notes.md", {}),
    ("factory-tests/out/app.log", {}), ("src/issues/list.md", {}),
    ("docs/factory.log.md", {}), ("src/builds/x.py", {}), (".factory/runs/.gitkeep", {})])
def test_ordinary_files_with_such_names_pass__control(repo, name, env):  # noqa: F811
    """PASSES ON BASE: on GitHub the issues are not files, and `issues` is a directory like any other. What stands in
    `.factory/runs/` is for tripwire.py to refuse, and it lets a .gitkeep pass."""
    rc, out = _guard(repo, lambda: _put(repo, name), **env)
    assert rc == 0 and "PROTECTED_OK" in out, out


def test_records_that_are_in_git_already_refuse_no_pr__control(repo):  # noqa: F811
    """PASSES ON BASE: the branch has them from main, and the runner writes to them in the root checkout."""
    record = "---\nissue: issues/0001-widget.md\ntitle: t\nstate: {}\nbranch: work\n---\nb\n"
    _put(repo, PR, record.format("open"))
    repo.commit("records", "-f")
    rc, out = _guard(repo, lambda: _put(repo, "app.py"))
    assert rc == 0 and "PROTECTED_OK" in out, out
    _put(repo, PR, record.format("validating"))
    _put(repo, "issues/0001-widget.md", "---\ntitle: widget\nstate: in-progress\n---\n")
    rc, out = repo.sh("python", "factory/guard.py", "--base", "main")
    assert rc == 0 and f"ok     {PR}" in out, out


# ------------------------------------------------------------------ what becomes of such a PR
def _open(r, name="0001-widget", bring=None, text="x\n"):
    """An open PR of the file backend: a branch with one new file and, if asked, `bring`."""
    _git(r.root, "checkout", "-q", "-b", f"factory/{name}")
    _put(r, "widget.py")
    if bring:
        _put(r, bring, text)
    r.commit("widget", "-f")
    _git(r.root, "checkout", "-q", "main")
    _put(r, f".factory/prs/{name}.md", f"---\nissue: issues/{name}.md\ntitle: t\nstate: open\nbranch: factory/{name}\nattempts: 0\n---\nb\n")
    return f".factory/prs/{name}.md"


@pytest.mark.parametrize("brings", [".factory/prs/0009-made-up.md", "issues/0009-made-up.md"])
def test_a_pr_that_brings_a_record_goes_to_a_human_who_is_told_the_file(repo, brings):  # noqa: F811
    pr = _open(repo, bring=brings, text="---\ntitle: t\nstate: accepted\npriority: critical\nattempts: no number\n---\nb\n")
    rc, out = repo.flow("validate-pr", pr)
    assert rc == 3 and _state(repo, pr) == "state: needs-human", out
    told = (repo.root / ".factory/needs-human.md").read_text()
    assert f"{brings}: the factory's own state" in told.splitlines()[0], told
    rc, out = repo.sh("python", "factory/state.py", "next")
    assert (rc, out) == (0, "triage\tissues/0002-widget.md\n"), out


def test_a_passed_pr_that_brings_a_record_is_not_merged(held):  # noqa: F811
    """One that was validated before guard.py knew."""
    _git(held.root, "checkout", "-q", "factory/0003-widget")
    _put(held, ".factory/prs/0009-made-up.md")
    held.commit("record", "-f")
    _git(held.root, "checkout", "-q", "main")
    held.record("passed")
    out = held.tick()
    assert "0009-made-up.md: the factory's own state" in out and _state(held) == "state: needs-human" and not held.merged(), out


def test_a_file_name_calls_nobody(repo):  # noqa: F811
    """The reason goes into a comment on GitHub, from your account."""
    pr = _open(repo, bring=".factory/prs/@octocat <b>.md")
    rc, out = repo.flow("validate-pr", pr)
    told = (repo.root / ".factory/needs-human.md").read_text()
    assert rc == 3 and ".factory/prs/?octocat ?b>.md: the factory's own state" in told and "@octocat" not in told, told


@pytest.mark.parametrize("workflow, state", [("validate-pr", "open"), ("fix-pr", "failed")])
def test_a_record_may_name_its_issue_without_the_directory__control(repo, workflow, state):  # noqa: F811
    """PASSES ON BASE: a record written by hand, as merge.sh takes it too."""
    pr = _open(repo)
    _put(repo, pr, (repo.root / pr).read_text().replace("issues/0001-widget.md", "0001-widget").replace("state: open", f"state: {state}"))
    _put(repo, ".factory/findings/-factory-prs-0001-widget-md.json", "{}\n")
    rc, out = repo.flow(workflow, pr)
    assert rc == 0, out


# ------------------------------------------------------------------ the issue as it was filed
@pytest.mark.parametrize("workflow, node, state", [("validate-pr", "judge", "open"), ("fix-pr", "fix", "failed")])
def test_a_node_reads_the_issue_that_was_filed_and_not_the_branchs_copy(repo, workflow, node, state):  # noqa: F811
    (repo.root / f"factory/prompts/{node}.md").write_text(f"NODE {node} {{{{rundir}}}} {{{{issue}}}}")
    repo.commit("prompt")
    repo.agent.write_text(AGENT.replace("if name in (", "open(rundir + '/seen', 'w').write(open(root).read())\nif name in (", 1))
    pr = _open(repo)
    _put(repo, pr, (repo.root / pr).read_text().replace("state: open", f"state: {state}"))
    _put(repo, ".factory/findings/-factory-prs-0001-widget-md.json", "{}\n")
    _put(repo, "issues/0001-widget.md", "---\ntitle: widget\nstate: in-progress\n---\n\nAS IT WAS FILED\n")
    rc, out = repo.flow(workflow, pr)
    seen = [p.read_text() for p in (repo.root / ".factory/runs").glob("*/seen")]
    assert rc == 0 and len(seen) == 1 and "AS IT WAS FILED" in seen[0], (out, seen)


# ------------------------------------------------------------------ the record that a node writes
@pytest.mark.parametrize("was, wrote", [("state: open", "state: passed"), ("title: t", "title: \\udcff")],
                         ids=["state", "not-utf8"])
def test_a_record_that_the_runner_refuses_does_not_get_into_the_queue(repo, was, wrote):  # noqa: F811
    """It stayed in .factory/prs/. The next tick took it, or, when it could not be read, ended there, and so did all the others."""
    repo.agent.write_text(AGENT.replace(was, wrote).replace('/pr.md", "w"', '/pr.md", "w", errors="surrogateescape"'))
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md")
    assert rc == 3 and "ESCALATE: " in out and "the PR record at .factory/prs/0001-widget.md" in out, out
    assert repo.sh("python", "factory/state.py", "next") == (0, "triage\tissues/0002-widget.md\n")


def test_a_record_that_an_earlier_lap_left_is_not_this_laps__control(repo):  # noqa: F811
    """PASSES ON BASE: a refused one stays beside the queue, and a review node that writes none must not get it in."""
    _put(repo, ".factory/prs/0001-widget.md.new", "---\nissue: issues/0001-widget.md\ntitle: old\nstate: open\nbranch: b\n---\nb\n")
    repo.agent.write_text(AGENT.replace('/pr.md"', '/elsewhere.md"'))
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md")
    assert rc == 3 and "the review node wrote no PR record" in out, out
    assert not (repo.root / ".factory/prs/0001-widget.md").exists(), out


# ------------------------------------------------------------------ what the pre-flight of every later lap asks
def _ignores(r, change, **bring):
    """An open PR whose .gitignore is `change` of main's."""
    pr = _open(r, **bring)
    _git(r.root, "checkout", "-q", "factory/0001-widget")
    text = (r.root / ".gitignore").read_text()
    (r.root / ".gitignore").write_text(change(text))
    _git(r.root, "commit", "-q", "-a", "-m", "ignore")
    _git(r.root, "checkout", "-q", "main")
    return pr


def test_a_branch_that_stops_ignoring_a_secret_goes_to_a_human(repo):  # noqa: F811
    """Merged, it ended every later lap of every issue at the pre-flight."""
    pr = _ignores(repo, lambda text: text.replace(".env\n", ""))
    rc, out = repo.flow("validate-pr", pr)
    assert rc == 3 and _state(repo, pr) == "state: needs-human" and "with this branch .env is no longer git-ignored" in out, out
    assert not repo.node_log.exists() and not list((repo.root / ".worktrees").glob("*")), out


@pytest.mark.parametrize("lines", ["*\n", "*\n!.gitignore\n", "/*\n"], ids=["star", "all-but-itself", "at-the-top"])
def test_a_branch_that_ignores_every_new_file_goes_to_a_human(repo, lines):  # noqa: F811
    """Merged, every later lap that only added files ended with `no file changes at all`."""
    pr = _ignores(repo, lambda text: text + lines)
    rc, out = repo.flow("validate-pr", pr)
    assert rc == 3 and _state(repo, pr) == "state: needs-human" and "git ignores every new file" in out, out
    assert not repo.node_log.exists() and not list((repo.root / ".worktrees").glob("*")), out


def test_a_tracked_file_with_the_name_that_is_asked_about_hides_nothing(repo):  # noqa: F811
    """git calls no tracked file ignored, so with `new-app.py` beside `app.py` a branch passed with its `*`."""
    _put(repo, "app.py")
    repo.commit("app")
    rc, out = repo.flow("validate-pr", _ignores(repo, lambda text: text + "*\n", bring="new-app.py"))
    assert rc == 3 and "git ignores every new file" in out, out


def test_a_gitignore_further_down_that_ignores_the_rest_goes_to_a_human(repo):  # noqa: F811
    _put(repo, "src/app.py")
    _put(repo, ".gitignore", (repo.root / ".gitignore").read_text() + "/*\n!/src/\n")
    repo.commit("only src", "-f")
    rc, out = repo.flow("validate-pr", _open(repo, bring="src/.gitignore", text="*\n"))
    assert rc == 3 and "git ignores every new file" in out, out


@pytest.mark.parametrize("lines", ["dist/\n", "*.py\n", "*\n!*/\n!*.py\n", "/*\n!/harness/\n"],
                         ids=["one-more", "a-kind", "all-but-a-kind", "all-but-a-directory"])
def test_a_branch_that_ignores_some_more_files_is_validated__control(repo, lines):  # noqa: F811
    """PASSES ON BASE: a .gitignore is an ordinary file as long as the secrets stay in it."""
    rc, out = repo.flow("validate-pr", _ignores(repo, lambda text: text + lines))
    assert rc == 0 and "CHANGES_REQUESTED" in out, out


@pytest.mark.parametrize("behind", [False, True], ids=["up-to-date", "your-checkout-is-behind"])
def test_a_gitignore_that_names_each_file_of_the_project_may_change__control(repo, behind):  # noqa: F811
    """PASSES ON BASE: main ignores every other new file already, and that is no doing of this branch."""
    older = (repo.root / ".gitignore").read_text()
    _put(repo, ".gitignore", "*\n!app.py\n")
    _put(repo, "harness/ci.py", "import os\nprint('WIDGET', os.path.exists('widget.py'))\n" + CI)
    repo.commit("ignore", "-f")
    pr = _ignores(repo, lambda text: text + "!widget.py\n")
    if behind:
        _put(repo, ".gitignore", older)
    rc, out = repo.flow("validate-pr", pr)
    assert rc == 0 and "CHANGES_REQUESTED" in out, out
    (log,) = (repo.root / ".factory/runs").glob("*/gate.log")
    assert "WIDGET True" in log.read_text(), "what was checked is main and not the branch"


def test_a_line_that_only_your_own_gitignore_has_parks_no_pr__control(repo):  # noqa: F811
    """PASSES ON BASE: not committed yet, so no branch has it, and this one changed nothing that decides it."""
    pr = _open(repo)
    _put(repo, ".gitignore", (repo.root / ".gitignore").read_text() + ".npmrc\n")
    rc, out = repo.flow("validate-pr", pr, FACTORY_SECRET_FILES=".env .npmrc")
    assert rc == 0 and "CHANGES_REQUESTED" in out, out


def test_a_gitignore_that_decides_nothing_parks_no_pr_for_such_a_line(repo):  # noqa: F811
    pr = _open(repo, bring="docs/.gitignore", text="out/\n")
    _put(repo, ".gitignore", (repo.root / ".gitignore").read_text() + ".npmrc\n")
    rc, out = repo.flow("validate-pr", pr, FACTORY_SECRET_FILES=".env .npmrc")
    assert rc == 0 and "CHANGES_REQUESTED" in out, out


def test_a_gitignore_beside_the_secret_that_lets_it_through_goes_to_a_human__control(repo):  # noqa: F811
    """PASSES ON BASE: every .gitignore was looked at there, and now the top one and those above a secret."""
    _put(repo, ".gitignore", (repo.root / ".gitignore").read_text() + "key.txt\n")
    repo.commit("ignore")
    pr = _open(repo, bring="config/deep/.gitignore", text="!key.txt\n")
    rc, out = repo.flow("validate-pr", pr, FACTORY_SECRET_FILES=".env config/deep/key.txt")
    assert rc == 3 and "config/deep/key.txt is no longer git-ignored" in out, out


# ------------------------------------------------------------------ what a lap does not commit
@pytest.mark.parametrize("workflow", ["implement-issue", "fix-pr"])
def test_a_new_file_that_is_git_ignored_is_named_in_the_log(repo, workflow):  # noqa: F811
    """The commit had the rest, and nobody was told why the gate was red."""
    _put(repo, ".gitignore", (repo.root / ".gitignore").read_text() + "*.png\n")
    repo.commit("ignore")
    target = "issues/0001-widget.md"
    if workflow == "fix-pr":
        target = _open(repo)
        _put(repo, target, (repo.root / target).read_text().replace("state: open", "state: failed"))
        _put(repo, ".factory/findings/-factory-prs-0001-widget-md.json", "{}\n")
    rc, out = repo.flow(workflow, target, NODE_EVIL="open('logo.png', 'w').write('x')")
    assert rc == 0 and out.count("NOT_COMMITTED git-ignored: logo.png") == 1, out


@pytest.mark.parametrize("secret, brings", [(".npmrc", ".npmrc"), ("config/key.txt", "config"), ("{root}/.npmrc", ".npmrc")],
                         ids=["the-file", "a-link-above-it", "absolute"])
def test_a_branch_that_tracks_a_secret_or_moves_its_directory_goes_to_a_human(repo, secret, brings):  # noqa: F811
    """The .gitignore is as it was, and the pre-flight after the merge refuses all the same."""
    _put(repo, ".gitignore", (repo.root / ".gitignore").read_text() + ".npmrc\nconfig/key.txt\n")
    repo.commit("ignore")
    pr = _open(repo)
    _git(repo.root, "checkout", "-q", "factory/0001-widget")
    if brings == "config":
        (repo.root / brings).symlink_to("elsewhere")
    else:
        _put(repo, brings)
    _git(repo.root, "add", "-f", brings)
    _git(repo.root, "commit", "-q", "-m", "secret")
    _git(repo.root, "checkout", "-q", "main")
    secret = secret.format(root=repo.root)
    rc, out = repo.flow("validate-pr", pr, FACTORY_SECRET_FILES=f".env {secret}")
    assert rc == 3 and _state(repo, pr) == "state: needs-human" and "is no longer git-ignored" in out, out
