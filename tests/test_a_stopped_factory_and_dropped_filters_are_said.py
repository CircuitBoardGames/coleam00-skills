"""build-dark-factory: a factory that git stopped tells its operator once, and no lap commits what a filter should have changed.

Ticket CircuitBoardGames/coleam00-skills#76. When safegit.py refuses the git configuration, every tick exits 1 and wrote a
line into a file that nobody was told about. And the runner's git runs no filter: in a repository with git-crypt a new
secret would have been committed, and pushed, in plain text. git-crypt and Git LFS themselves are not run here: a filter
with their name and settings stands in for each, because it is the name and the setting that the runner looks at."""
import shutil

import pytest
from test_guard_sees_every_path import branch  # noqa: F401
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401

PR = ".factory/prs/0001-widget.md"
TOLD = ".factory/locks-runtime/told-git"


# ------------------------------------------------------------------ point 1: told, and told once
def _tick(r, **env):
    return r.sh("bash", "factory/orchestrator.sh", **{"FACTORY_NOTIFY_CMD": "cat >> told; true", **env})


def _told(r):
    return (r.root / "told").read_text().splitlines() if (r.root / "told").exists() else []


@pytest.fixture
def included(repo):  # noqa: F811
    (repo.root / "team.gitconfig").write_text("[alias]\n\tst = status\n")
    repo.commit("team config")
    repo.breaks = lambda: _git(repo.root, "config", "include.path", "../team.gitconfig")
    repo.mends = lambda: _git(repo.root, "config", "--unset", "include.path")
    repo.breaks()
    return repo


def test_a_refusal_of_git_reaches_the_operator_once(included):
    for _ in range(3):
        rc, out = _tick(included)
        assert rc == 1 and "inside the repository" in out, out
    [said] = _told(included)
    assert "nothing is dispatched: GIT_REFUSED" in said and "team.gitconfig" in said, said
    assert "team.gitconfig" in (included.root / ".factory/needs-human.md").read_text()
    included.mends()
    rc, out = _tick(included)
    assert rc == 0 and len(_told(included)) == 1, out
    included.breaks()
    _tick(included)
    assert len(_told(included)) == 2, "it came back, and nobody heard of it"


def test_another_reason_is_told_as_well(included):
    _tick(included)
    (included.root / "team.gitconfig").rename(included.root / "other.gitconfig")
    _git(included.root, "config", "include.path", "../other.gitconfig")
    _tick(included)
    assert len(_told(included)) == 2 and "other.gitconfig" in _told(included)[1], _told(included)


def test_a_notifier_that_failed_is_tried_again(included):
    rc, out = _tick(included, FACTORY_NOTIFY_CMD="false")
    assert "NOTIFY_FAILED" in out and not (included.root / TOLD).exists(), out
    _tick(included)
    assert len(_told(included)) == 1


def test_the_notice_comes_from_any_directory_and_without_python(included):
    """cron's PATH may have no `python`, and that stopped every tick with an empty line for a reason."""
    included.mends()
    bin_ = included.root.parent / "no-python"
    bin_.mkdir()
    for tool in ("cat", "mkdir", "date", "dirname", "basename", "rm"):
        (bin_ / tool).symlink_to(shutil.which(tool))
    rc, out = included.sh("/bin/bash", "-c", 'cd / && . "$1/factory/git.sh"', "x", str(included.root), PATH=str(bin_),
                          FACTORY_NOTIFY_CMD="cat >> told; true")
    assert rc == 1 and "NOTIFIED via" in out, out
    assert "is there a python on PATH?" in _told(included)[0]


def test_no_branch_brings_a_note_that_the_operator_was_told(branch):  # noqa: F811
    ignore = branch.root / ".gitignore"
    ignore.write_text(ignore.read_text().replace(".factory/\n", ""))
    branch.commit("track .factory")
    rc, out = branch.guard(lambda: branch.write(TOLD))
    assert rc == 1 and f"{TOLD}: protected file" in out, out


# ------------------------------------------------------------------ point 2: filters
SECRET = "MADE-UP-SECRET"
ADDS = f"open('new.key', 'w').write('{SECRET}\\n')\n"


def _filtered(r, name, *settings, attributes=None):
    (r.root / ".gitattributes").write_text(attributes or f"*.key filter={name} diff={name}\n")
    r.commit("attributes")
    for key, value in settings:
        _git(r.root, "config", f"filter.{name}.{key}", value)


SET_UP = (("clean", "sed s/^/ENCRYPTED/"), ("smudge", "cat"), ("required", "true"))


def _in_history(r):
    return _git(r.root, "log", "--all", "--format=", "--name-only").split()


@needs_bwrap
@pytest.mark.parametrize("name, settings, evil", [
    ("git-crypt", SET_UP, ADDS), ("lfs", SET_UP, ADDS),
    ("git-crypt", (), ADDS),                                   # a clone that nobody unlocked: git says nothing
    ("git-crypt", SET_UP, ADDS + "open('.gitattributes', 'w').write('')\n"),
], ids=["git-crypt", "lfs", "locked-clone", "a-node-takes-the-attribute-off"])
def test_a_file_that_must_be_filtered_is_not_committed_as_it_is(repo, name, settings, evil):  # noqa: F811
    _filtered(repo, name, *settings)
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md", NODE_EVIL=evil)
    assert "new.key" not in _in_history(repo), out
    assert rc == 3 and f"'new.key' ({name})" in out and "Nothing was committed" in out, out
    assert "state: needs-human" in (repo.root / "issues/0001-widget.md").read_text()
    assert not list((repo.root / ".worktrees").glob("*")), out


@needs_bwrap
def test_nor_by_a_fix(repo):  # noqa: F811
    """fix-pr pushes with no guard in between."""
    _filtered(repo, "git-crypt", *SET_UP)
    _git(repo.root, "branch", "factory/0001-widget")
    for path, text in ((PR, "---\nissue: issues/0001-widget.md\ntitle: t\nstate: failed\nbranch: factory/0001-widget\n"
                            "attempts: 0\n---\nb\n"), (".factory/findings/-factory-prs-0001-widget-md.json", "{}\n")):
        (repo.root / path).parent.mkdir(parents=True, exist_ok=True)
        (repo.root / path).write_text(text)
    rc, out = repo.flow("fix-pr", PR, NODE_EVIL=ADDS)
    assert "NODE_OK fix" in out and "new.key" not in _in_history(repo), out
    assert rc == 3 and "'new.key' (git-crypt)" in out, out


@needs_bwrap
def test_the_preflight_names_each_filter(repo):  # noqa: F811
    _filtered(repo, "lfs", *SET_UP, attributes="# *.old filter=gone\n*.psd filter=lfs -text\n[attr]lock filter=git-crypt\n"
                                              "*.ipynb filter=strip\n*.txt text\n")
    _git(repo.root, "config", "filter.strip.clean", "cat")
    _git(repo.root, "config", "filter.unused.required", "true")
    rc, out = repo.flow("triage", "issues/0002-widget.md")
    assert rc == 0 and "GIT_FILTERS_OFF lfs (required), git-crypt (not set up here), strip:" in out, out
    assert "gone" not in out and "unused" not in out, out


@needs_bwrap
def test_a_lap_beside_filtered_files_goes_on__control(repo):  # noqa: F811
    """PASSES ON BASE: a project with Git LFS whose assets no node touches, a filter that is not required, a filter that is
    set up for every repository of this user and asked for by none of this one's attributes."""
    (repo.root / "a.psd").write_text("version https://git-lfs.github.com/spec/v1\n")
    (repo.root / "gone.psd").write_text("version https://git-lfs.github.com/spec/v1\n")
    _filtered(repo, "lfs", *SET_UP, attributes="*.psd filter=lfs\n*.note filter=strip\n")
    _git(repo.root, "config", "filter.strip.clean", "cat")
    _git(repo.root, "config", "filter.unused.required", "true")
    rc, out = repo.flow("implement-issue", "issues/0001-widget.md",
                        NODE_EVIL="open('x.note', 'w').write('n')\nos.remove('gone.psd')\n")
    assert rc == 0 and {"x.note", "widget.py"} <= set(_in_history(repo)), out


def test_without_filters_nothing_is_said__control(repo):  # noqa: F811
    """PASSES ON BASE, which never said anything."""
    assert "GIT_FILTERS_OFF" not in repo.flow("triage", "issues/0002-widget.md")[1]
