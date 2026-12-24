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


def _follow_the_advice(r, out):
    commands = [line.strip() for line in out.splitlines() if line.strip().startswith("git --literal-pathspecs")]
    assert commands, out
    subprocess.run(["bash", "-e", "-c", "\n".join(commands)], cwd=r.root, check=True)


@pytest.mark.parametrize("left, text", [("new.py", "y = 1\n"), ("n\u00e9w.py", "y ="), ("n*", "y = 1\n"), ("app.py", "x = 2\n"),
                                        ("app.py", "x =")], ids=["new", "half-written", "pattern", "changed", "half-changed"])
def test_files_that_a_killed_merge_wrote_park_no_pr(held, left, text):  # noqa: F811
    _branch_has(held, left if left != "app.py" else "new.py")
    held.write(left, text)
    held.write("notes.txt", "a person's\n")
    for _ in range(2):
        out = _tick(held)
        assert "in this checkout already" in out and _state(held) == "state: passed" and _told(held) == 1, out
    _follow_the_advice(held, out)
    assert (held.root / "notes.txt").read_text() == "a person's\n", out
    out = _tick(held)
    assert _state(held) == "state: merged" and (held.root / "app.py").read_text() == "x = 2\n", out
    assert not list((held.root / ".factory/locks-runtime").glob("told-merge-files*")), "the next time nobody would hear of it"


@needs_bwrap
@pytest.mark.parametrize("left", [b"y = 1\r\nz = 2\r\n", b"y = 1\r\nz", b"y = 1\r"], ids=["whole", "half", "in-a-line-end"])
def test_a_file_that_a_killed_merge_wrote_with_other_line_endings_parks_no_pr(held, left):  # noqa: F811
    """`eol=crlf`, or core.autocrlf: git has LF in the branch and writes CRLF."""
    held.write(".gitattributes", "*.bat text eol=crlf\n")
    held.commit("attributes")
    _branch_has(held, "new.bat")
    _git(held.root, "checkout", "-q", "factory/0003-widget")
    (held.root / "new.bat").write_bytes(b"y = 1\r\nz = 2\r\n")
    held.commit("two lines")
    _git(held.root, "checkout", "-q", "main")
    held.record("passed")
    (held.root / "new.bat").write_bytes(left)
    out = _tick(held)
    assert "in this checkout already" in out and _state(held) == "state: passed", out
    _follow_the_advice(held, out)
    out = _tick(held)
    assert _state(held) == "state: merged" and (held.root / "new.bat").read_bytes() == b"y = 1\r\nz = 2\r\n", out


def _brings(held, name, same_as_the_record=False):  # noqa: F811
    ignore = held.root / ".gitignore"            # as shipped: the PR records are not ignored
    ignore.write_text(ignore.read_text().replace(".factory/\n", ".factory/validated/\n.factory/locks-runtime/\n"))
    _branch_has(held, "new.py")
    record = (held.root / PR).read_text()
    _git(held.root, "checkout", "-q", "factory/0003-widget")
    (held.root / PR).unlink()
    held.write(name, record if same_as_the_record else "y = 1\n")
    _git(held.root, "--literal-pathspecs", "add", "-f", "--", name)
    _git(held.root, "commit", "-q", "-m", "name")
    _git(held.root, "checkout", "-q", "main")
    held.record("passed")


@pytest.mark.parametrize("name, there", [(PR, None), (PR, "the same"), ("notes.txt", "a person's\n"), ("notes.txt", "y = 1\nmore\n")],
                         ids=["record", "same-record", "other-content", "longer"])
def test_a_branch_does_not_stop_the_queue_by_a_file_name(held, name, there):  # noqa: F811
    """PASSES ON BASE: main parks each of these too; at 76cd9aa the PR stayed `passed` for ever, and all others waited."""
    _brings(held, name, there == "the same")
    if name != PR:
        held.write(name, there)
    out = _tick(held)
    assert _state(held) == "state: needs-human" and "git --literal-pathspecs" not in out and not held.merged(), out


def test_a_star_in_a_file_name_is_no_pattern(held):  # noqa: F811
    _brings(held, "*")
    held.write("notes.txt", "a person's\n")
    out = _tick(held)
    assert _state(held) == "state: merged" and (held.root / "notes.txt").read_text() == "a person's\n", out


def test_a_persons_file_that_the_branch_has_too_holds_the_queue_for_a_while(held):  # noqa: F811
    _branch_has(held, "new.py")
    held.write("new.py", "y = 1\n")
    for state, told in (("passed", 1), ("passed", 1), ("needs-human", 2)):
        out = _tick(held)
        assert _state(held) == f"state: {state}" and _told(held) == told, out
    held.record("passed")                        # set back with the file still there
    out = _tick(held)
    assert _state(held) == "state: passed" and _told(held) == 3, out


def test_a_file_with_other_changes_still_parks_the_pr__control(held):  # noqa: F811
    """PASSES ON BASE: that is no trace of a merge, and only a human knows what it is."""
    _branch_has(held, "new.py")
    held.write("app.py", "x = 3\n")
    out = _tick(held)
    assert "uncommitted changes" in out and _state(held) == "state: needs-human", out


# ------------------------------------------------------------------ merge.sh by hand
def _config(r, **values):
    path = r.root / "factory/config.sh"
    text = path.read_text()
    for name, value in values.items():
        text, n = re.subn(rf"(?m)^{name}=.*$", f'{name}="{value}"', text)
        assert n == 1, name
    path.write_text(text)


def test_a_merge_by_hand_has_the_caps_of_config_sh_and_yours_win(held):  # noqa: F811
    _config(held, FACTORY_SIZE_CAP=501, FACTORY_FILE_CAP=13, FACTORY_BINARY_CAP_KB=1025)
    held.write("factory/guard.py", "import os\nprint('CAPS', *(os.environ.get(f'FACTORY_{n}') for n in "
                                   "('SIZE_CAP', 'FILE_CAP', 'BINARY_CAP_KB', 'AUTONOMY')))\n")
    held.record("passed")
    rc, out = held.sh("bash", "factory/merge.sh", PR, FACTORY_FILE_CAP="99", FACTORY_SIZE_CAP="", FACTORY_AUTONOMY="1")
    assert rc == 0 and "CAPS 501 99 1025 1\n" in out and "MERGE_NOTE" not in out, out


@needs_bwrap
def test_a_merge_by_hand_has_the_backend_of_config_sh(held):  # noqa: F811
    """With a remote and no FACTORY_BACKEND the record was looked for on GitHub."""
    _config(held, FACTORY_BACKEND="files")
    _git(held.root, "remote", "add", "origin", "/nowhere")
    held.record("passed")
    rc, out = held.sh("bash", "factory/merge.sh", PR, FACTORY_BACKEND="")
    assert rc == 0 and held.merged() and "MERGE_NOTE" not in out, out


@needs_bwrap
def test_a_merge_by_hand_counts_the_requeues_by_the_slots_of_config_sh(held):  # noqa: F811
    _config(held, FACTORY_MAX_PARALLEL=3)
    held.record("passed")
    held.validated("0" * 40)
    held.write(".factory/validated/0003-widget.requeues", "2\n")
    rc, out = held.sh("bash", "factory/merge.sh", PR)
    assert rc == 75 and "MERGE_REQUEUED" in out and _state(held) == "state: open", out


def test_a_merge_by_hand_waits_as_long_as_config_sh_says(held, holder):  # noqa: F811
    _config(held, FACTORY_MERGE_WAIT_SECONDS=0)
    held.record("passed")
    rc, out = held.sh("timeout", "20", "bash", "factory/merge.sh", PR)
    assert rc == 75 and "for 0s" in out, out


@pytest.mark.parametrize("text", ["FACTORY_SIZE_CAP=0\nif\n", "exit 0\n", "FACTORY_SIZE_CAP=500\nreturn 0\n"],
                         ids=["error", "exit", "return"])
def test_a_config_sh_that_cannot_be_read_is_said(held, text):  # noqa: F811
    held.write("factory/config.sh", text)
    held.record("passed")
    rc, out = held.sh("bash", "factory/merge.sh", PR)
    assert rc == 0 and out.count("MERGE_NOTE: factory/config.sh ended early") == 1, out


# ------------------------------------------------------------------ GitHub does not say whether a PR can be merged
UNKNOWN = [{"mergeStateStatus": "UNKNOWN"}, {"mergeStateStatus": ""}, {"mergeable": "UNKNOWN", "mergeStateStatus": "UNKNOWN"}]


def _next(r):
    rc, out, calls = r.does("bash", "factory/orchestrator.sh", FACTORY_AUTONOMY="3")
    return out, calls


@pytest.mark.parametrize("said", UNKNOWN, ids=["unknown", "empty", "not-even-mergeable"])
def test_an_unknown_merge_state_reaches_a_human_with_no_new_validation(quick, said):  # noqa: F811
    quick.pr.update(said)
    for tick in (1, 2):
        out, calls = _next(quick)
        assert "MERGE_POSTPONED" in out and "DISPATCH" not in out and not _merges(calls), (tick, out)
        assert quick.labels_now() == ["factory:approved"], (tick, out)
    out, calls = _next(quick)
    assert "REQUEUE_LIMIT" in out and "was not merged 2 times in a row" in out and quick.labels_now() == ["factory:needs-human"] and not _merges(calls), out


def test_a_merge_state_that_github_works_out_later_merges_what_was_validated(quick):  # noqa: F811
    quick.pr.update(UNKNOWN[0])
    _next(quick)
    quick.pr.update(mergeStateStatus="CLEAN")
    out, calls = _next(quick)
    assert _merges(calls) and "MERGED branch=" in out, out
    assert not (quick.root / ".factory/validated/gh-pr-7.requeues").exists(), "it counts against the next one"


# ------------------------------------------------------------------ startup files
@needs_bwrap
@pytest.mark.parametrize("files, says", [
    ({".zshrc": '. "${A:-${XDG_CACHE_HOME:-$HOME/.cache}}/zsh/init.zsh"\n'}, "names"),
    ({".bashrc": 'export C="$HOME/.cache"\nD=$C/zsh\nexport PATH="$D/bin:$PATH"\n'}, "names"),
    ({".bashrc": "D=${C}/zsh\n. $D/init.zsh\n", ".zshenv": "C=~/.cache\n"}, "names"),
    ({".bashrc": 'export C="$([ -z "${X-}" ] && printf %s "${HOME}/.cache" || printf %s "${X}/c")"\n'
                 '[ -s "$C/zsh/nvm.sh" ] && \\. "$C/zsh/nvm.sh"\n'}, "names"),
    ({".config/fish/config.fish": 'set -gx C "$HOME/.cache/zsh"\nfish_add_path $C/bin\n'}, "names"),
    ({".zshrc": "source $C/zsh/init.zsh\n", ".cache/zsh/init.zsh": ""}, "may name by $C, which no startup file sets"),
    ({".zshrc": 'D="$C/zsh"\nsource "$D/init.zsh"\n', ".cache/zsh/init.zsh": ""}, "may name by $C, which no startup file sets"),
    ({".zshrc": 'source "${C:-$HOME/.omz}/init.zsh"\n', ".cache/zsh/init.zsh": ""}, "may name by $C, which no startup file sets"),
    ({".bashrc": ". $E/x\nE=$D/bin\nD=$C/zsh\nC=~/.cache\n"}, "names by a variable"),
    ({".config/fish/config.fish": "set --global C ~/.cache/zsh\nfish_add_path $C/bin\n"}, "names by a variable"),
    ({".bashrc": 'C="$HOME/.cache/"\n. "${C%/}/zsh/init.zsh"\n'}, "names by a variable"),
    ({".bashrc": '. "${HOME:-/root}/.cache/zsh/init.zsh"\n'}, "names"),
    ({".bashrc": '. "${HOME%/}/.cache/zsh/init.zsh"\n'}, "names"),
    ({".bashrc": '. "${HOME:-/a#b}/.cache/zsh/init.zsh"\n'}, "names"),
], ids=["default-in-a-default", "variable", "other-file", "as-nvm-writes-it", "fish", "set-nowhere",
        "set-nowhere-by-another", "set-nowhere-with-a-default", "backwards", "fish-long", "without-its-slash", "home-with-a-default", "home-without-its-slash",
        "home-with-a-hash-in-its-default"])
def test_a_cache_that_a_startup_file_names_by_a_variable_is_refused(at_home, files, says):  # noqa: F811
    r = at_home
    (r.home / ".cache/zsh").mkdir(parents=True)
    for name, text in files.items():
        _write(r.home / name, text)
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/.cache/zsh")
    assert says in said and f"{r.home}/.cache/zsh/" in said, said


@needs_bwrap
def test_a_path_behind_a_variable_that_is_empty_is_read__control(at_home):  # noqa: F811
    """PASSES ON BASE: `${PREFIX%/}` was not read there, and the path behind it was."""
    r = at_home
    (r.home / ".cache/zsh").mkdir(parents=True)
    _write(r.home / ".bashrc", f'. "${{PREFIX%/}}{r.home}/.cache/zsh/init.zsh"\n')
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/.cache/zsh")
    assert "names" in said and f"{r.home}/.cache/zsh/init.zsh" in said, said


@needs_bwrap
def test_ordinary_startup_files_refuse_no_ordinary_cache__control(at_home):  # noqa: F811
    """PASSES ON BASE: variables that are set nowhere, by a loop, to a command's output, or by way of themselves."""
    r = at_home
    _write(r.home / ".bashrc", 'for i in /etc/profile.d/*.sh; do . "$i"; done\nexport PATH="$GEM_HOME/bin:$PATH"\n'
           'B=$(brew --prefix)\n. "$B/etc/x.sh"\n. "$ZDOTDIR/.zshrc"\nZC="$XDG_CACHE_HOME/zsh"\n. "${ZC:-$HOME/.omz}/init.zsh"\nexport A=$A/x:$A/y\nexport NPM=~/.npm\n'
           'for d in ~/opt/*/; do PATH="${d%/}/cmds:$PATH"; done\nexport BUN="$HOME/.bun"\nexport PATH=$BUN/bin:$PATH\neval "$(tool init "${SHELL##*/}")"\n' + "A=$A/x:$A/y\n" * 40)
    for name in (".npm/_cacache/x", ".npm/cmds/x", ".cache/pre-commit/x", ".bun/install/cache/x"):
        _write(r.home / name)
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/.npm ~/.cache/pre-commit ~/.bun/install/cache")
    assert "sandbox" in said, said


@needs_bwrap
def test_a_long_word_in_a_startup_file_takes_no_time(at_home):  # noqa: F811
    """PASSES ON BASE: main looks for no assignments; 76cd9aa took 25 s for this word, twice."""
    r = at_home
    _write(r.home / ".bashrc", "x" * 40_000 + "\n")
    rc, out = r.sh("timeout", "15", "python", "factory/isolation.py", "settings", str(r.tree()), str(r.root / ".factory/runs/x"))
    assert rc == 0, out


# ------------------------------------------------------------------ a plain command that is a file of the cache
def _command(r, *names):
    _write(r.home / names[0], "#!/bin/sh\n")
    for name in names[1:]:
        (r.home / name).parent.mkdir(parents=True, exist_ok=True)
        os.link(r.home / names[0], r.home / name)


@needs_bwrap
@pytest.mark.parametrize("place", ["tools", ".local/bin"], ids=["on-path", "not-on-this-path"])
def test_a_cache_that_shares_a_file_with_a_plain_command_is_refused(at_home, place):  # noqa: F811
    _command(at_home, "w/files/ab", f"{place}/gh")
    said = _settings(at_home, at_home.tree(), FACTORY_SANDBOX_WRITE="~/w")
    assert f"a file in it is also {at_home.home}/{place}/gh, by a hard link" in said, said


@needs_bwrap
@pytest.mark.parametrize("place, env", [
    (".local/share/uv/tools/x", {}), ("tools-of-uv/x", {"UV_TOOL_DIR": "tools-of-uv"}),
    ("data/uv/tools/x", {"XDG_DATA_HOME": "data"}), ("venv", {"FACTORY_AGENT": "venv/bin/agent"})],
    ids=["uv-tool", "uv-tool-dir", "xdg-data-home", "agent-in-a-venv"])
def test_a_cache_that_shares_a_module_with_a_tool_or_the_agent_is_refused(at_home, place, env):  # noqa: F811
    r = at_home
    _command(r, "w/archive/m.py", f"{place}/lib/m.py")
    _write(r.home / place / "pyvenv.cfg")
    _write(r.home / place / "bin/agent", r.agent.read_text())
    (r.home / place / "bin/agent").chmod(0o755)
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE="~/w", **{k: f"{r.home}/{v}" for k, v in env.items()})
    assert f"a file in it is also {r.home}/{place}/lib/m.py, by a hard link" in said, said


@needs_bwrap
def test_commands_that_share_a_file_with_each_other_are_no_matter__control(at_home):  # noqa: F811
    """PASSES ON BASE: rustup's cargo and rustc are one file."""
    _command(at_home, ".cargo/bin/cargo", ".cargo/bin/rustc")
    _write(at_home.home / ".cargo/registry/x")
    assert "sandbox" in _settings(at_home, at_home.tree(), FACTORY_SANDBOX_WRITE="~/.cargo/registry")


# ------------------------------------------------------------------ a git filter that a node adds itself
@needs_bwrap
def test_a_fix_that_adds_a_filter_and_a_file_for_it_is_not_pushed(quick):  # noqa: F811
    _write(quick.root / ".factory/findings/gh-pr-7.json", "{}\n")
    quick.label("needs-fix")
    evil = "open('.gitattributes', 'w').write('*.key filter=git-crypt\\n')\nopen('a.key', 'w').write('MADE-UP')\n"
    rc, out, _ = quick.does("bash", "factory/run-workflow.sh", "fix-pr", "gh:pr:7", NODE_EVIL=evil)
    assert "NODE_OK fix" in out and "a.key" not in quick.files(), out
    assert rc == 3 and "factory/guard.py refused the fix" in out, out
    assert quick.labels_now() == ["factory:needs-human"] and not list((quick.root / ".worktrees").glob("*")), out


# ------------------------------------------------------------------ what a deploy deletes, and two names for one file
@needs_bwrap
def test_a_deploy_prunes_its_own_old_builds_and_nothing_else(repo):  # noqa: F811
    """`builds/a src` was two names to xargs, and the second is the project's own `src`."""
    r = repo
    _write(r.root / "src/app.py", "x = 1\n")
    for n in range(12):
        _write(r.root / f"builds/{n:07x}/BUILD_SHA", f"{n:07x}\n")
        os.utime(r.root / f"builds/{n:07x}", (n + 1000, n + 1000))
    for name in ("a src", "assets", "copy-of-one"):
        _write(r.root / f"builds/{name}/x", "mine\n")
        if name == "copy-of-one":
            _write(r.root / f"builds/{name}/BUILD_SHA", "0000001\n")
        os.utime(r.root / f"builds/{name}", (1, 1))
    (r.root / "builds/HISTORY").write_text("then 0000000 deploy\n")           # the oldest, and what a rollback needs
    (r.root / "builds/0000003/no").mkdir()
    _write(r.root / "builds/0000003/no/file", "x\n")
    (r.root / "builds/0000003/no").chmod(0o500)                              # rm fails here, and goes on to the older ones
    os.utime(r.root / "builds/0000003", (1003, 1003))
    rc, out = r.sh("bash", "factory/deploy.sh", FACTORY_HEALTH_CMD="echo UP", FACTORY_HEALTH_MARKERS="UP", QUOTING_STYLE="c")
    (r.root / "builds/0000003/no").exists() and (r.root / "builds/0000003/no").chmod(0o700)
    assert rc == 0 and "DEPLOYED sha=" in out, out
    sha = (r.root / "builds/CURRENT").read_text().strip()
    left = {p.name for p in (r.root / "builds").iterdir() if p.is_dir()} - {"0000003"}
    assert left == {sha, "a src", "assets", "copy-of-one", "0000000", *(f"{n:07x}" for n in range(4, 12))}, left
    assert (r.root / "src/app.py").exists()
    rc, out = r.sh("bash", "factory/deploy.sh", "--rollback")
    assert rc == 0 and "ROLLED_BACK to=0000000" in out, out


@needs_bwrap
def test_an_old_build_with_a_space_in_its_name_goes_and_src_stays__control(repo):  # noqa: F811
    """PASSES ON BASE: `a src` with its own name in BUILD_SHA counts as a build. Without quotes rm would take `src`."""
    _write(repo.root / "src/app.py", "x = 1\n")
    for n, name in enumerate(["a src", *(f"{n:07x}" for n in range(8))]):
        _write(repo.root / f"builds/{name}/BUILD_SHA", f"{name}\n")
        os.utime(repo.root / f"builds/{name}", (n + 1000, n + 1000))
    rc, out = repo.sh("bash", "factory/deploy.sh", FACTORY_HEALTH_CMD="echo UP", FACTORY_HEALTH_MARKERS="UP")
    assert rc == 0 and not (repo.root / "builds/a src").exists() and (repo.root / "src/app.py").exists(), out


@needs_bwrap
def test_a_build_that_was_refused_counts_as_one_of_its_own(repo):  # noqa: F811
    """BUILD_SHA was written last, so nothing would ever prune what a full disk or a refusal left behind."""
    rc, out = repo.sh("bash", "factory/deploy.sh", FACTORY_BUILD_INCLUDE="nothing-here")
    (build,) = (p for p in (repo.root / "builds").iterdir() if p.is_dir())
    assert rc == 1 and "DEPLOY_REFUSED" in out and (build / "BUILD_SHA").read_text().strip() == build.name, out


def _guard_on_other_letters(repo, one_case, name="Factory/guard.py"):  # noqa: F811
    _git(repo.root, "checkout", "-q", "-b", "work")
    if name == "Harness":
        (repo.root / name).symlink_to("evil")
    else:
        _write(repo.root / name, "x\n")
    repo.commit("work")
    _git(repo.root, "checkout", "-q", "main")
    _git(repo.root, "config", "core.ignorecase", one_case)
    return repo.sh("python", "factory/guard.py", "--base", "main", "--head", "work")


@needs_bwrap
@pytest.mark.parametrize("name", ["Factory/guard.py", "mission.md", "Harness"], ids=["below", "itself", "a-link-in-its-place"])
def test_a_protected_name_in_other_letters_is_refused_where_it_is_the_same_file(repo, name):  # noqa: F811
    """As on a Mac, where git sets core.ignorecase."""
    rc, out = _guard_on_other_letters(repo, "true", name)
    assert rc == 1 and f"{name}: protected file" in out, out


@needs_bwrap
def test_a_link_in_place_of_a_directory_of_protected_files_is_refused(repo):  # noqa: F811
    """The settings below it are what every later agent loads, and no path of the branch named them."""
    _git(repo.root, "checkout", "-q", "-b", "work")
    _write(repo.root / "conf/settings.json", "{}\n")
    (repo.root / ".claude").symlink_to("conf")
    repo.commit("work")
    _git(repo.root, "checkout", "-q", "main")
    rc, out = repo.sh("python", "factory/guard.py", "--base", "main", "--head", "work")
    assert rc == 1 and ".claude: protected file" in out and "conf/settings.json: " not in out, out


@needs_bwrap
def test_a_protected_name_in_other_letters_is_another_file_elsewhere__control(repo):  # noqa: F811
    """PASSES ON BASE: elsewhere `Factory/` is a directory like any other."""
    rc, out = _guard_on_other_letters(repo, "false")
    assert rc == 0, out


@needs_bwrap
@pytest.mark.parametrize("link, to, stop", [("link", "", "link/ops/HALT"), ("halt", "ops/HALT", "halt")], ids=["directory", "file"])
def test_a_stop_file_named_by_way_of_a_link_is_the_factorys(repo, tmp_path, link, to, stop):  # noqa: F811
    (tmp_path / link).symlink_to(repo.root / to)
    _git(repo.root, "checkout", "-q", "-b", "work")
    _write(repo.root / "ops/HALT", "x\n")
    repo.commit("work")
    _git(repo.root, "checkout", "-q", "main")
    rc, out = repo.sh("python", "factory/guard.py", "--base", "main", "--head", "work", FACTORY_STOP_FILE=f"{tmp_path}/{stop}")
    assert rc == 1 and "ops/HALT: the factory's own state" in out, out


@needs_bwrap
def test_a_stop_file_is_found_when_the_factory_is_started_by_way_of_a_link__control(repo, tmp_path):  # noqa: F811
    """PASSES ON BASE: the setting has the real path here, and the factory's own is the one with the link in it."""
    (tmp_path / "link").symlink_to(repo.root)
    _git(repo.root, "checkout", "-q", "-b", "work")
    _write(repo.root / "ops/HALT", "x\n")
    repo.commit("work")
    _git(repo.root, "checkout", "-q", "main")
    rc, out = repo.sh("python", f"{tmp_path}/link/factory/guard.py", "--base", "main", "--head", "work",
                      FACTORY_STOP_FILE=f"{repo.root}/ops/HALT")
    assert rc == 1 and "ops/HALT: the factory's own state" in out, out
