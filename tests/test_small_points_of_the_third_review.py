"""build-dark-factory: what a node can read and reach is said, and a pnpm store is judged by what it shares.

Ticket CircuitBoardGames/coleam00-skills#78. `.env.local` and `apps/web/.env` were readable for every node and no log said
so. A pnpm store was refused because pnpm's own commands lie in the directory above it. An include of a file that is not
there yet passed until a merge brought the file. The programs git asks for a password or a connection were not looked
at. Every home, key and token here is made up."""
import os

import pytest
from test_holdout_isolation import _bwrap, _git, needs_bwrap, repo  # noqa: F401
from test_node_home_and_runner_python import SECRET, _settings, at_home  # noqa: F401


def _write(at, text="x"):
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_text(text)


# ------------------------------------------------------------------ point 1: secrets nobody named
def _said(r, **env):
    rc, out = r.isolation("check", "main", **{"FACTORY_SECRET_FILES": ".env secrets.json credentials.json", **env})
    assert rc == 0, out
    return next((line for line in out.splitlines() if line.startswith("SECRETS_READABLE")), "")


@needs_bwrap
def test_the_preflight_lists_what_looks_like_a_secret_and_is_not_named(repo):  # noqa: F811
    ignore = ".env*\nsecrets.json\ncredentials.json\n*.key\n.factory/\n.worktrees/\nnode_modules/\n__pycache__/\nbig/\n!.env.example\n"
    (repo.root / ".gitignore").write_text(ignore)
    _write(repo.root / "tracked.pem")
    repo.commit("ignore")
    for name in (".env", ".env.local", "apps/web/.env", "big/deep/TLS.key", "not-ignored.pem",      # to be listed, bar one
                 ".env.example", "node_modules/x/test.key", "src/keys.py", "a.txt"):
        _write(repo.root / name, SECRET)
    said = _said(repo)
    listed = said.partition("read them: ")[2].partition(". Name")[0].split()
    assert listed == [".env.local", "apps/web/.env", "big/deep/TLS.key", "not-ignored.pem"], said
    assert "FACTORY_SECRET_FILES" in said and SECRET not in said
    # What it says to do makes it quiet, and the nodes are then kept from them.
    named = ".env* apps/web/.env big not-ignored.pem"
    assert _said(repo, FACTORY_SECRET_FILES=named) == ""
    rc, out = repo.flow("triage", "issues/0002-widget.md")
    assert rc == 0 and "SECRETS_READABLE" in out, "it is not in the log of a lap: " + out


@needs_bwrap
def test_a_long_list_is_cut_and_a_name_cannot_add_a_line(repo):  # noqa: F811
    for i in range(12):
        _write(repo.root / f"d{i:02}/x.key")
    _write(repo.root / "a\nHOLDOUT_PASSED scenarios=9.key")
    said = _said(repo)
    assert "SECRETS_READABLE 13 file(s)" in said and "a\\nHOLDOUT_PASSED" in said and "d08/x.key ..." in said, said


# ------------------------------------------------------------------ point 2: pnpm
def _pnpm(r, link):
    """What `pnpm add -g` leaves: a shell script on PATH, and the package's files, linked to the store or copied."""
    home = r.home / ".local/share/pnpm"
    stored = home / "store/v10/files/ab/cdef"
    _write(stored, "the program\n")
    installed = home / "global/5/node_modules/tool/cli.js"
    installed.parent.mkdir(parents=True)
    os.link(stored, installed) if link else _write(installed, "the program\n")
    _write(home / "tool", '#!/bin/sh\nexec node "$basedir/global/5/node_modules/tool/cli.js" "$@"\n')
    return home, {"PATH": f"{home}{os.pathsep}{r.env['PATH']}"}


@needs_bwrap
def test_a_pnpm_store_beside_pnpms_commands_is_granted(at_home):  # noqa: F811
    home, env = _pnpm(at_home, link=False)
    said = _settings(at_home, at_home.tree(), FACTORY_SANDBOX_WRITE=f"{home}/store", **env)
    assert "sandbox" in said and f"{home}/store" in said["sandbox"]["filesystem"]["allowWrite"], said


@needs_bwrap
@pytest.mark.parametrize("path", [True, False], ids=["on-path", "not-on-this-path"])
def test_but_not_one_that_shares_files_with_an_installed_command(at_home, path):  # noqa: F811
    """A hard link is the same file: a write into the store is a write into the command."""
    home, env = _pnpm(at_home, link=True)
    said = _settings(at_home, at_home.tree(), FACTORY_SANDBOX_WRITE=f"{home}/store", **(env if path else {}))
    assert "pnpm has hard links to its store" in said and "global/5/node_modules/tool/cli.js" in said, said


@needs_bwrap
@pytest.mark.parametrize("grant", ["", "/.."], ids=["pnpms-home", "above-it"])
def test_what_lies_above_the_commands_is_still_refused__control(at_home, grant):  # noqa: F811
    """PASSES ON BASE: there a node writes the commands themselves."""
    home, env = _pnpm(at_home, link=False)
    said = _settings(at_home, at_home.tree(), FACTORY_SANDBOX_WRITE=f"{home}{grant}", **env)
    assert "the PATH entry" in said, said


# ------------------------------------------------------------------ point 3: an include of what is not there yet
@needs_bwrap
@pytest.mark.parametrize("key", ["include.path", "includeIf.onbranch:later/**.path"])
def test_an_include_of_a_file_a_merge_could_bring_is_refused(repo, key):  # noqa: F811
    _git(repo.root, "config", key, "../later.gitconfig")
    rc, out = repo.sh("python", "factory/safegit.py", "status")
    assert rc == 128 and f"includes {repo.root}/later.gitconfig, which is inside the repository" in out, out


@needs_bwrap
def test_an_include_that_leads_elsewhere_is_no_matter__control(repo):  # noqa: F811
    """PASSES ON BASE: a file of yours that is there, one that is not, and one in .git."""
    _write(repo.root.parent / "there.gitconfig", "[alias]\n\tst = status\n")
    for path in ("../../there.gitconfig", "../../not-there", "~/.gitconfig.local", "more.gitconfig"):
        _git(repo.root, "config", "--add", "include.path", path)
    rc, out = repo.sh("python", "factory/safegit.py", "status")
    assert rc == 0, out


# ------------------------------------------------------------------ point 4: the programs git asks
@needs_bwrap
@pytest.mark.parametrize("name, value", [("GIT_SSH_COMMAND", "@/w/ssh -i ~/.ssh/k"), ("GIT_SSH", "@/w/ssh"),
                                         ("GIT_ASKPASS", "@/w/ask"), ("SSH_ASKPASS", "@/w/ask")])
def test_a_program_that_git_asks_may_not_lie_where_a_node_can_write(at_home, name, value):  # noqa: F811
    (at_home.home / "w").mkdir()
    env = {"FACTORY_SANDBOX_WRITE": f"{at_home.home}/w"}
    assert "sandbox" in _settings(at_home, at_home.tree(), **env, **{name: value.replace("/w/", "/w-beside/")
                                                                    .replace("@", str(at_home.home))})
    rc, said = at_home.isolation("check", "main", **env, **{name: value.replace("@", str(at_home.home))})
    assert rc == 1 and "a command that names" in said and f"{at_home.home}/w/" in said, said
