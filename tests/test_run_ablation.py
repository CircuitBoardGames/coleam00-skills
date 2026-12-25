"""The fork's changes to ablate-ai-layer's runner: --no-hooks, --hooks-only and --variant-patch, and results kept out of
`git status` through the repo-local exclude file instead of an edit to `.gitignore`."""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/skills/ablate-ai-layer/scripts"
sys.path.insert(0, str(SCRIPTS))
import run_ablation as ra  # noqa: E402


@pytest.fixture
def claude_on_path(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/claude" if name == "claude" else None)


def test_no_hooks_hands_claude_a_settings_flag_that_disables_every_hook(claude_on_path):
    cmd, shell = ra.build_command(None, None, no_hooks=True)
    assert not shell
    i = cmd.index("--settings")
    assert json.loads(cmd[i + 1]) == {"disableAllHooks": True, "crossSessionInbound": "refuse"}


def test_hooks_stay_on_by_default__control(claude_on_path):
    """Upstream's default, which the fork keeps: without --no-hooks nothing disables hooks."""
    cmd, _ = ra.build_command(None, None)
    settings = json.loads(cmd[cmd.index("--settings") + 1])
    assert "disableAllHooks" not in settings and "--setting-sources" not in cmd


def test_every_claude_arm_refuses_peer_messages(claude_on_path):
    """Measured on 2.1.280 (hub#1614): a peer message reached `claude -p` with disableAllHooks on,
    and once replaced the run's final result; with this key, 0 of 2 got through."""
    for kw in ({}, {"no_hooks": True}):
        cmd, _ = ra.build_command(None, None, **kw)
        assert cmd.count("--settings") == 1
        assert json.loads(cmd[cmd.index("--settings") + 1])["crossSessionInbound"] == "refuse"


def test_a_custom_runner_is_passed_through_untouched():
    """--no-hooks is a Claude Code flag, so a --runner command is left alone."""
    assert ra.build_command(None, "my-agent --stdin", no_hooks=True) == ("my-agent --stdin", True)


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("node_modules/\n")
    return root


def test_results_inside_the_repo_are_excluded_without_touching_gitignore(tmp_path):
    root = _repo(tmp_path)
    out = root / ".ablation" / "20260924-000000"
    out.mkdir(parents=True)
    (out / "results.json").write_text("{}")
    assert ra.exclude_results(root, out) == "/.ablation/"
    assert (root / ".gitignore").read_text() == "node_modules/\n"
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root,
                            capture_output=True, text=True, check=True).stdout
    assert ".ablation" not in status and ".gitignore" in status  # .gitignore is untracked, not edited


def test_excluding_twice_writes_the_pattern_once(tmp_path):
    root = _repo(tmp_path)
    out = root / ".ablation" / "a"
    out.mkdir(parents=True)
    ra.exclude_results(root, out)
    assert ra.exclude_results(root, out) is None
    exclude = (root / ".git/info/exclude").read_text().splitlines()
    assert exclude.count("/.ablation/") == 1


def test_results_outside_the_repo_write_nothing(tmp_path):
    root = _repo(tmp_path)
    before = (root / ".git/info/exclude").read_text()
    assert ra.exclude_results(root, tmp_path / "elsewhere") is None
    assert (root / ".git/info/exclude").read_text() == before


def test_a_linked_worktree_excludes_through_the_common_git_dir(tmp_path):
    root = _repo(tmp_path)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "--allow-empty", "-m", "init"],
                   check=True, env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                                    "PATH": "/usr/bin:/bin"})
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    out = wt / ".ablation" / "a"
    out.mkdir(parents=True)
    assert ra.exclude_results(wt, out) == "/.ablation/"
    assert "/.ablation/" in (root / ".git/info/exclude").read_text().splitlines()


def test_allowed_tools_reach_claude_as_one_variadic_flag(claude_on_path):
    cmd, _ = ra.build_command("m", None, allowed_tools=["Bash(python3 -m pytest:*)", "Bash(sh -n:*)"])
    i = cmd.index("--allowedTools")
    assert cmd[i + 1:i + 3] == ["Bash(python3 -m pytest:*)", "Bash(sh -n:*)"]
    assert cmd[i + 3] == "--model"  # a flag ends the variadic list


def _committed_repo(tmp_path: Path) -> Path:
    root = _repo(tmp_path)
    (root / "CLAUDE.md").write_text("rules\n")
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True, env=env)
    return root


def test_a_stripped_file_is_absent_from_status_and_from_the_captured_diff(tmp_path):
    root = _committed_repo(tmp_path)
    (root / "CLAUDE.md").unlink()
    ra.hide_stripped(root, ["CLAUDE.md"])
    (root / "new.py").write_text("x = 1\n")
    status = ra.git(["status", "--porcelain"], root)
    assert "CLAUDE.md" not in status and "new.py" in status
    ra.git(["add", "-A"], root)
    diff = ra.git(["diff", "--cached", "--name-only"], root).split()
    assert diff == ["new.py"]


def test_without_hiding_the_deletion_leaks_into_the_diff__control(tmp_path):
    """PASSES ON BASE: the leak the fix removes, shown so the test above cannot pass vacuously."""
    root = _committed_repo(tmp_path)
    (root / "CLAUDE.md").unlink()
    ra.git(["add", "-A"], root)
    assert "CLAUDE.md" in ra.git(["diff", "--cached", "--name-only"], root).split()


def test_hooks_only_drops_project_settings_and_hands_claude_the_file(claude_on_path):
    """Measured on 2.1.280: with `--setting-sources user`, a project SessionStart and PreToolUse
    hook and a project-enabled plugin's SessionStart all stayed silent; a hook from --settings fired."""
    f = Path(__file__).parent / "_hooks_only_fixture.json"
    f.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "true"}]}]}}))
    try:
        cmd, _ = ra.build_command(None, None, hooks_only=str(f))
    finally:
        f.unlink()
    i = cmd.index("--setting-sources")
    assert cmd[i:i + 3] == ["--setting-sources", "user", "--settings"]
    settings = json.loads(cmd[i + 3])
    assert settings["hooks"]["SessionStart"] and settings["crossSessionInbound"] == "refuse"


def _patch_for(root: Path) -> Path:
    (root / "CLAUDE.md").write_text("short rules\n")
    patch = root.parent / "short.patch"
    patch.write_text(ra.git(["diff"], root))
    ra.git(["checkout", "--", "CLAUDE.md"], root)
    return patch


def test_the_variant_patch_is_applied_and_absent_from_the_captured_diff(tmp_path):
    root = _committed_repo(tmp_path)
    patch = _patch_for(root)
    assert ra.apply_variant(root, patch) == ["CLAUDE.md"]
    assert (root / "CLAUDE.md").read_text() == "short rules\n"
    (root / "new.py").write_text("x = 1\n")
    assert "CLAUDE.md" not in ra.git(["status", "--porcelain"], root)
    ra.git(["add", "-A"], root)
    assert ra.git(["diff", "--cached", "--name-only"], root).split() == ["new.py"]


def test_a_patch_that_ADDS_a_file_is_absent_from_the_captured_diff_too(tmp_path):
    """hub#1780: skip-worktree cannot hide an untracked file, so an added rules file leaked into the
    arm's own diff and labelled it. The patch is now part of the arm's base commit."""
    root = _committed_repo(tmp_path)
    patch = tmp_path / "add.patch"
    patch.write_text("--- /dev/null\n+++ b/RULES.md\n@@ -0,0 +1 @@\n+moved rule\n")
    assert ra.apply_variant(root, patch) == ["RULES.md"]
    (root / "new.py").write_text("x = 1\n")
    ra.git(["add", "-A"], root)
    assert ra.git(["diff", "--cached", "--name-only"], root).split() == ["new.py"]


def test_an_unhidden_patch_leaks_into_the_diff__control(tmp_path):
    """PASSES ON BASE: the leak apply_variant hides, so the test above cannot pass vacuously."""
    root = _committed_repo(tmp_path)
    patch = _patch_for(root)
    ra.git(["apply", str(patch)], root)
    ra.git(["add", "-A"], root)
    assert "CLAUDE.md" in ra.git(["diff", "--cached", "--name-only"], root).split()


def test_scratch_memory_copies_the_main_checkouts_memory_even_from_a_linked_worktree(
        tmp_path, monkeypatch, claude_on_path):
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    root = _committed_repo(tmp_path)
    real = cfg / "projects" / ra.project_slug(root) / "memory"
    real.mkdir(parents=True)
    (real / "MEMORY.md").write_text("- [a fact](a.md)\n")
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "--detach", str(wt)], check=True)
    run_tmp = tmp_path / "run"
    run_tmp.mkdir()
    copy = ra.scratch_memory(wt, run_tmp)
    assert (copy / "MEMORY.md").read_text() == "- [a fact](a.md)\n"
    (copy / "MEMORY.md").write_text("an arm wrote this\n")
    assert (real / "MEMORY.md").read_text() == "- [a fact](a.md)\n"  # the real one is untouched
    cmd, _ = ra.build_command(None, None, memory_dir=copy)
    assert json.loads(cmd[cmd.index("--settings") + 1])["autoMemoryDirectory"] == str(copy)


def test_a_repo_with_no_memory_gets_an_empty_scratch_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    root = _committed_repo(tmp_path)
    run_tmp = tmp_path / "run"
    run_tmp.mkdir()
    copy = ra.scratch_memory(root, run_tmp)
    assert copy.is_dir() and not any(copy.iterdir())


def test_peer_messages_in_a_transcript_are_counted(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    proj = cfg / "projects" / "-tmp-ablate-run-x-repo"
    proj.mkdir(parents=True)
    tag = '<cross-session-message from="uds:/tmp/x.sock">hi</cross-session-message>'
    idle = {"type": "user", "message": {"role": "user", "content": tag}}
    busy = {"type": "attachment", "attachment": {"type": "queued_command", "prompt": tag + tag}}
    (proj / "sid-dirty.jsonl").write_text("\n".join(json.dumps(e) for e in (idle, busy)) + "\n")
    # The shapes a CLEAN run carries the tag in (hub#1618): the agent reading run_ablation.py, its
    # tool call quoting it, the queue's bookkeeping, and the SendMessage docs.
    read = {"type": "user", "message": {"role": "user",
                                        "content": [{"type": "tool_result", "content": tag}]}}
    call = {"type": "assistant", "message": {"content": [{"type": "tool_use", "input": {"q": tag}}]}}
    queue = {"type": "queue-operation", "operation": "enqueue", "content": tag}
    docs = {"type": "attachment", "attachment": {"type": "deferred_tools_record", "text": tag}}
    (proj / "sid-clean.jsonl").write_text(
        "\n".join(json.dumps(e) for e in (read, call, queue, docs)) + "\n")
    assert ra.cross_session_messages("sid-dirty") == 2   # one per DELIVERY, not per substring
    assert ra.cross_session_messages("sid-clean") == 0   # the tag present, nothing delivered
    assert ra.cross_session_messages("sid-missing") is None  # not found is not 0
    assert ra.cross_session_messages(None) is None


def _repo_with_hooks(tmp_path: Path, commands: list[str]) -> Path:
    root = _repo(tmp_path)
    (root / ".claude").mkdir()
    (root / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"SessionStart": [
        {"hooks": [{"type": "command", "command": c} for c in commands]}]}}))
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True, env=env)
    return root


def test_cache_hooks_are_snapshotted_once_and_only_the_matching_ones(tmp_path):
    root = _repo_with_hooks(tmp_path, ["echo HOT-PAGE # cache-inject", "echo unrelated-guard"])
    snaps = ra.snapshot_cache_hooks(root, ra.cache_hook_commands(root, "cache-inject"), tmp_path / "snaps")
    assert [s.read_text() for s in snaps] == ["HOT-PAGE\n"]


def test_no_matching_cache_hook_is_an_error_not_an_empty_strip(tmp_path):
    root = _repo_with_hooks(tmp_path, ["echo unrelated-guard"])
    with pytest.raises(RuntimeError, match="nothing to strip"):
        ra.cache_hook_commands(root, "cache-inject")


def test_a_cache_hook_that_prints_nothing_is_an_error(tmp_path):
    root = _repo_with_hooks(tmp_path, ["true # cache-inject"])
    with pytest.raises(RuntimeError, match="gave no output"):
        ra.snapshot_cache_hooks(root, ra.cache_hook_commands(root, "cache-inject"), tmp_path / "snaps")


def test_each_arm_gets_its_own_project_settings_and_the_rewrite_stays_out_of_the_diff(tmp_path):
    root = _repo_with_hooks(tmp_path, ["echo HOT-PAGE # cache-inject", "echo side-effect"])
    snaps = ra.snapshot_cache_hooks(root, ra.cache_hook_commands(root, "cache-inject"), tmp_path / "snaps")
    sha = ra.head_sha(root)
    seen = {}
    for arm in (ra.CONTROL, ra.STRIPPED):
        rec = ra.run_one(root, sha, arm, 1, "x", [], None, "cp .claude/settings.json seen.json", 60,
                         False, strip_surfaces=("caches",), snapshots=snaps)
        assert rec["files_changed"] == ["seen.json"], rec  # the rewrite itself is hidden
        added = [l[1:] for l in rec["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
        seen[arm] = json.loads("".join(added))
    hooks = [h["command"] for g in seen[ra.CONTROL]["hooks"]["SessionStart"] for h in g["hooks"]]
    assert hooks == [f"cat {snaps[0]}"]          # control: only the cache replay
    assert seen[ra.STRIPPED] == {}                # stripped: no hooks at all
    assert "side-effect" not in json.dumps(seen)  # the project's other hooks are gone from both


def test_the_user_instruction_file_is_excluded_in_the_stripped_arm_only(claude_on_path, monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    cmd, _ = ra.build_command(None, None, extra_settings={"claudeMdExcludes": [str(tmp_path / "cfg" / "CLAUDE.md")]})
    assert json.loads(cmd[cmd.index("--settings") + 1])["claudeMdExcludes"] == [str(tmp_path / "cfg" / "CLAUDE.md")]
    plain, _ = ra.build_command(None, None)
    assert "claudeMdExcludes" not in json.loads(plain[plain.index("--settings") + 1])  # control


@pytest.mark.parametrize("extra, says", [
    (["--no-hooks"], "would silence it in the control arm"),
    (["--hooks-only", "h.json"], "cannot combine with --hooks-only"),
])
def test_strip_surface_refuses_modes_that_would_silence_or_replace_it(tmp_path, extra, says):
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(tmp_path), "--task-file",
                          str(task), "--strip-surface", "caches", *extra, "--dry-run"],
                         capture_output=True, text=True)
    assert out.returncode == 2 and says in " ".join(out.stderr.split())  # argparse wraps lines


def test_the_final_message_is_kept_whole_for_grading(tmp_path):
    """A task graded on the final message was graded on a fragment: result_text was cut at 4000
    characters, and every routing answer of hub#1618's task A came after the cut."""
    root = _committed_repo(tmp_path)
    sha = ra.head_sha(root)
    long = "x" * 5000 + "END"
    runner = "printf '%%s' '%s'" % json.dumps({"result": long, "session_id": None})
    rec = ra.run_one(root, sha, ra.CONTROL, 1, "x", [], None, runner, 60, False)
    assert rec["result_text"] == long, len(rec["result_text"])
    rec = ra.run_one(root, sha, ra.CONTROL, 2, "x", [], None, "printf '%s'" % long, 60, False)
    assert rec["result_text"] == long, len(rec["result_text"])   # a plain-text runner too


def test_an_arm_cannot_read_the_stripped_layer_or_other_refs_from_git(tmp_path):
    """hub#1618 round 2: a stripped arm ran `git show HEAD:AGENTS.md` and read the layer it was
    stripped of, and a control arm cited a branch in flight -- a linked worktree shares the
    source repo's objects and refs. Each arm is now a one-commit repo with nothing else in it."""
    root = _committed_repo(tmp_path)
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin"}
    subprocess.run(["git", "-C", str(root), "commit", "-q", "--allow-empty", "-m", "second"],
                   check=True, env=env)
    subprocess.run(["git", "-C", str(root), "branch", "in-flight"], check=True)
    sha = ra.head_sha(root)
    targets = [{"path": "CLAUDE.md"}]
    probe = ("{ git show HEAD:CLAUDE.md 2>&1; git log --all --oneline | wc -l;"
             " git branch -a; git status --porcelain; } > probe.txt")
    seen = {}
    for arm in (ra.CONTROL, ra.STRIPPED):
        rec = ra.run_one(root, sha, arm, 1, "x", targets, None, probe, 60, False)
        seen[arm] = "\n".join(l[1:] for l in rec["diff"].splitlines()
                              if l.startswith("+") and not l.startswith("+++"))
        assert rec["files_changed"] == ["probe.txt"], rec
    assert "rules" in seen[ra.CONTROL]                # control: the layer is there
    assert "rules" not in seen[ra.STRIPPED], seen[ra.STRIPPED]
    for arm in seen:
        assert "in-flight" not in seen[arm], seen[arm]  # no foreign refs in either arm
        assert "\n1\n" in "\n" + seen[arm] + "\n", seen[arm]  # one commit, no history
    assert (root / "CLAUDE.md").exists() and "in-flight" in subprocess.run(
        ["git", "-C", str(root), "branch"], capture_output=True, text=True).stdout


def test_the_working_directory_does_not_name_the_arm(tmp_path):
    """Round 3 of the hub's AGENTS.md ablation: the temp dir was `ablate-<arm>-<n>-...`, so an
    agent that named its working directory in its final message (three of six did) told the
    blind grader which arm it was in. The path an arm runs in must say nothing about the arm."""
    root = _committed_repo(tmp_path)
    sha = ra.head_sha(root)
    for arm in (ra.CONTROL, ra.STRIPPED):
        rec = ra.run_one(root, sha, arm, 1, "x", [], None, "pwd -P > cwd.txt", 60, False)
        seen = [l[1:] for l in rec["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
        assert len(seen) == 1 and seen[0].startswith("/"), rec   # the probe ran and wrote a path
        for name in (ra.CONTROL, ra.STRIPPED):
            assert name not in seen[0], "arm %s runs in %s" % (arm, seen[0])


# --- hub#1780: a strip combined with a patch, and one cache page at a time ----------------------

def test_a_variant_patch_now_combines_with_a_strip_and_patches_the_stripped_arm_only(tmp_path):
    """The MEMORY.md replacement arm: no MEMORY.md, and the migrated rules in their new homes."""
    root = _committed_repo(tmp_path)
    patch = tmp_path / "rules.patch"
    patch.write_text("--- /dev/null\n+++ b/RULES.md\n@@ -0,0 +1 @@\n+moved rule\n")
    sha = ra.head_sha(root)
    recs = {arm: ra.run_one(root, sha, arm, 1, "x", [], None, "true", 60, False,
                            variant_patch=patch, strip_surfaces=("memory",))
            for arm in (ra.CONTROL, ra.STRIPPED)}
    assert recs[ra.STRIPPED].get("patched") == ["RULES.md"], recs[ra.STRIPPED]
    assert recs[ra.STRIPPED]["stripped_surfaces"] == ["memory"]       # both recorded
    assert "patched" not in recs[ra.CONTROL] and recs[ra.CONTROL]["stripped_surfaces"] == []
    assert not recs[ra.STRIPPED]["files_changed"]                     # the patch is not the arm's diff


def test_the_cli_accepts_a_strip_with_a_patch(tmp_path):
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    root = _committed_repo(tmp_path)
    patch = tmp_path / "rules.patch"
    patch.write_text("--- /dev/null\n+++ b/RULES.md\n@@ -0,0 +1 @@\n+moved rule\n")
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file",
                          str(task), "--strip-surface", "memory", "--variant-patch", str(patch),
                          "--dry-run"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "ALSO applies" in out.stdout


def test_strip_cache_strips_one_page_and_keeps_the_other(tmp_path):
    root = _repo_with_hooks(tmp_path, ["echo HOT # cache-inject Hot Cache",
                                       "echo SESS # cache-inject Session Cache"])
    snaps = ra.snapshot_cache_hooks(root, ra.cache_hook_commands(root, "cache-inject"), tmp_path / "snaps")
    sha = ra.head_sha(root)
    seen, recs = {}, {}
    for arm in (ra.CONTROL, ra.STRIPPED):
        recs[arm] = ra.run_one(root, sha, arm, 1, "x", [], None, "cp .claude/settings.json seen.json",
                               60, False, strip_surfaces=("caches",), snapshots=snaps,
                               strip_caches=("Hot Cache",))
        added = [l[1:] for l in recs[arm]["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
        seen[arm] = [h["command"] for g in json.loads("".join(added)).get("hooks", {}).get("SessionStart", [])
                     for h in g["hooks"]]
    hot, sess = snaps
    assert seen[ra.CONTROL] == [f"cat {hot}", f"cat {sess}"]   # control: both pages
    assert seen[ra.STRIPPED] == [f"cat {sess}"]                 # stripped: the Session Cache only
    assert recs[ra.STRIPPED]["stripped_caches"] == ["echo HOT # cache-inject Hot Cache"]


@pytest.mark.parametrize("extra, strips, hooks", [
    (["--strip-cache", "Sess"], "caches (only [2/3]) in the", "in the stripped arm all but [2/3]\n"),
    (["--strip-cache", "Sess", "--strip-cache", "Hot", "--stripped-plugin", "p@m"], "caches (only [1/3], [2/3]) in the",
     "in the stripped arm all but [1/3], [2/3]; only the stripped arm enables p@m\n"),
    ([], "caches in the", "in the stripped arm none\n"),
], ids=["one", "two-and-plugin", "all"])
def test_the_plan_names_the_caches_that_each_arm_replays(tmp_path, extra, strips, hooks):
    """Before the fix it said "control arm only", also where the stripped arm still replays the others."""
    root = _repo_with_hooks(tmp_path, [f"echo {name} # cache-inject" for name in ("Hot", "Sess", "Third")])
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file", str(task),
                          "--strip-surface", "caches", "--dry-run", *extra], capture_output=True, text=True)
    assert out.returncode == 0 and f"strip   {strips} second arm" in out.stdout, out.stdout + out.stderr
    assert "in the control arm all of them, " + hooks in out.stdout, out.stdout


def test_a_strip_cache_matching_no_page_is_an_error_not_an_empty_strip(tmp_path):
    """And it is said before the target repo's hooks run, not after."""
    marker = tmp_path / "ran"
    out = _strip_caches(tmp_path, f"echo HOT | tee {marker} # cache-inject Hot Cache",
                        "--strip-cache", "Session Cache", "--run-cache-hooks")
    assert not marker.exists() and not (tmp_path / "out").exists()
    assert out.returncode == 2 and "matches no cache hook" in out.stderr, out.stderr


# --- #31: the cache hooks are the target repo's own shell commands -------------------------------

def _strip_caches(tmp_path: Path, command: str, *extra: str, **env: str):
    root = _repo_with_hooks(tmp_path, [command])
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    return subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file",
                           str(task), "--strip-surface", "caches", "--runner", "true", "--runs", "1",
                           "--out", str(tmp_path / "out"), *extra],
                          capture_output=True, text=True, env={**os.environ, **env})


def _command_in(said: str) -> str:
    """The one listed command, put together again from its quoted pieces."""
    pieces = [l.strip()[2:] for l in said.splitlines() if l.strip().startswith("| ")]
    return ast.literal_eval(pieces[0][0] + "".join(p[1:-1] for p in pieces) + pieces[0][0]) if pieces else ""


def test_a_repos_cache_hook_does_not_run_without_the_flag(tmp_path):
    marker = tmp_path / "ran"
    command = f"echo PAGE | tee {marker} # cache-inject"
    out = _strip_caches(tmp_path, command)
    assert not marker.exists(), "the target repo's command ran without an opt-in"
    assert out.returncode == 2 and command in _command_in(out.stderr) and "--run-cache-hooks" in out.stderr, out.stderr
    assert not (tmp_path / "out").exists()                       # it stopped before it wrote anything


@pytest.mark.parametrize("with_patch", [False, True])
def test_a_dry_run_shows_the_cache_hook_commands_and_runs_none(tmp_path, with_patch):
    patch = tmp_path / "rules.patch"
    patch.write_text("--- /dev/null\n+++ b/RULES.md\n@@ -0,0 +1 @@\n+moved rule\n")
    marker = tmp_path / "ran"
    command = f"echo PAGE | tee {marker} # cache-inject"
    out = _strip_caches(tmp_path, command, "--dry-run", *(["--variant-patch", str(patch)] if with_patch else []))
    assert out.returncode == 0 and command in _command_in(out.stdout), out.stdout + out.stderr
    assert not marker.exists()


def test_an_escape_sequence_cannot_hide_part_of_a_listed_command(tmp_path):
    marker = tmp_path / "ran"
    command = f"touch {marker} #\x1b[2K\r\u2800 cache-inject"     # U+2800 looks blank, yet is printable
    out = _strip_caches(tmp_path, command)
    assert out.returncode == 2 and not marker.exists()
    for said in (out.stdout, out.stderr):                       # the plan, and the refusal
        assert "\x1b" not in said and "\u2800" not in said, repr(said)
        assert f"touch {marker}" in _command_in(said) and f"({len(command)} characters)" in said, repr(said)


@pytest.mark.parametrize("pad", [" ", "-", ". ", " \u2800"], ids=["spaces", "dashes", "dots", "blanks"])
def test_no_padding_makes_a_part_of_a_command_look_like_a_line_of_the_script(tmp_path, pad):
    """Before the fix the command was one line, and the terminal's wrapping put the fake at the start of the next."""
    fake = "[2/2] (4 characters)"
    command = "touch x # cache-inject" + pad * 200 + fake
    out = _strip_caches(tmp_path, command)
    for said in (out.stdout, out.stderr):                       # the plan, and the refusal
        assert f"[1/1] ({len(command)} characters)\n" in said, repr(said)
        assert _command_in(said) == command                     # nothing of it is lost
        assert not [l for l in said.splitlines() if "[2/2]" in l and not l.strip().startswith("| '")], said
        assert all(len(l) < 80 for l in said.splitlines() if l.strip().startswith("| '")), said


def test_a_cache_hook_without_output_is_reported_with_its_command_and_its_variables(tmp_path):
    out = _strip_caches(tmp_path, "false # \x1b[2K cache-inject", "--run-cache-hooks", MY_DEPLOY_LOGIN="x")
    assert out.returncode == 2 and "Traceback" not in out.stderr, out.stderr
    assert "gave no output (exit 1; it was given only " in out.stderr
    names = out.stderr.split("given only ")[1].split("):")[0].split(", ")
    assert {"CLAUDE_PROJECT_DIR", "PATH"} <= set(names) and "MY_DEPLOY_LOGIN" not in names, names
    assert "(25 characters)\n    | " + r"'false # \x1b[2K cache-inject'" in out.stderr and "\x1b" not in out.stderr


def test_a_cache_hook_whose_output_is_not_utf8_is_kept_with_replacement_characters(tmp_path):
    """Before the fix one such byte ended the script in a traceback."""
    out = _strip_caches(tmp_path, r"printf 'caf\351 caf\303\251\n' # cache-inject", "--run-cache-hooks")
    snap = tmp_path / "out/cache-snapshots/cache-hook-1.txt"
    assert "Traceback" not in out.stderr and "running 2 sessions" in out.stdout, out.stdout + out.stderr
    assert snap.read_text(encoding="utf-8") == "caf\ufffd café\n"


@pytest.mark.parametrize("command", ["exec sleep 20 # \x1b[2K cache-inject", "sleep 2 & echo PAGE # cache-inject"],
                         ids=["runs-on", "leaves-a-child"])
def test_a_cache_hook_that_never_ends_is_a_message_not_a_traceback(tmp_path, monkeypatch, capsys, command):
    """The 120 s are cut to a fraction of one; the stand-in for a session would leave a file."""
    root = _repo_with_hooks(tmp_path, [command])
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: real(
        *a, **{**kw, **({"timeout": 0.3} if kw.get("timeout") == 120 else {})}))
    monkeypatch.setattr(sys, "argv", ["run_ablation.py", str(root), "--task-file", str(task), "--runs", "1",
                                      "--strip-surface", "caches", "--run-cache-hooks", "--runner",
                                      f"touch {tmp_path / 'session'}", "--out", str(tmp_path / "out")])
    assert ra.main() == 2
    said = capsys.readouterr().err
    assert "cache hook 1 did not finish within 0.3 s, or a program it started kept its output open" in said, said
    assert _command_in(said) == command and "\x1b" not in said, said
    assert not (tmp_path / "session").exists() and not list(temp.iterdir())      # no session, no tree left


@pytest.mark.parametrize("settings, says", [
    (None, "cannot read the SessionStart hooks"),
    ("[]", "cannot read the SessionStart hooks"),
    ('{"hooks": {"SessionStart": [{"hooks": [{"command": 5}]}]}}', "cannot read the SessionStart hooks"),
    ('{"hooks": {"SessionStart": [{"hooks": [{"command": ["cache-inject"]}]}]}}', "is not text"),
    ("{}", "nothing to strip"),
])
def test_settings_without_a_usable_cache_hook_are_an_error_not_a_traceback(tmp_path, settings, says):
    root = _committed_repo(tmp_path)
    if settings is not None:
        (root / ".claude").mkdir()
        (root / ".claude" / "settings.json").write_text(settings)
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file", str(task),
                          "--strip-surface", "caches", "--dry-run"], capture_output=True, text=True)
    assert out.returncode == 2 and says in out.stderr and "Traceback" not in out.stderr, out.stderr


@pytest.mark.parametrize("odd", ["\ud800", "\0", "\udcff"], ids=["surrogate", "null", "escaped-byte"])
def test_a_cache_hook_that_no_shell_can_be_given_is_an_error_not_a_traceback(tmp_path, odd):
    marker = tmp_path / "ran"
    out = _strip_caches(tmp_path, f"echo PAGE | tee {marker} # {odd} cache-inject", "--run-cache-hooks")
    assert out.returncode == 2 and "cannot read the SessionStart hooks" in out.stderr, out.stderr
    assert "Traceback" not in out.stderr and not marker.exists(), out.stderr


def test_the_commands_that_run_are_the_ones_that_were_shown(tmp_path, monkeypatch, capsys):
    """settings.json changes after the plan was printed: the old text runs, or nothing does."""
    root = _repo_with_hooks(tmp_path, ["echo SHOWN # cache-inject"])
    marker = tmp_path / "ran"
    task = tmp_path / "task.md"
    task.write_text("do a thing")

    def changed_meanwhile(*_):          # main() calls this between the plan and the snapshot
        settings = root / ".claude" / "settings.json"
        settings.write_text(settings.read_text().replace("echo SHOWN", f"echo CHANGED | tee {marker}"))
        return []
    monkeypatch.setattr(ra, "build_dependencies", changed_meanwhile)
    monkeypatch.setattr(sys, "argv", ["run_ablation.py", str(root), "--task-file", str(task), "--runs", "1",
                                      "--strip-surface", "caches", "--run-cache-hooks", "--runner", "true",
                                      "--out", str(tmp_path / "out")])
    ra.main()
    assert "echo SHOWN" in capsys.readouterr().out and "CHANGED" in (root / ".claude/settings.json").read_text()
    assert not marker.exists(), "a command that was never shown ran"
    assert (tmp_path / "out/cache-snapshots/cache-hook-1.txt").read_text() == "SHOWN\n"


@pytest.mark.parametrize("kw", [{"strip_surfaces": ("caches",)},
                                {"strip_surfaces": ("memory",), "stripped_plugin": "p@m"}])
def test_a_tracked_local_settings_file_is_gone_from_both_arms_and_from_the_diff(tmp_path, kw):
    """Claude loads .claude/settings.local.json too, so a hook in a committed one ran in both arms, unlisted."""
    root = _repo_with_hooks(tmp_path, ["echo PAGE # cache-inject"])
    (root / ".claude" / "settings.local.json").write_text('{"hooks": {}}')
    ra.git(["add", "-A", "-f"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "local"], root)
    for arm in (ra.CONTROL, ra.STRIPPED):
        rec = ra.run_one(root, ra.head_sha(root), arm, 1, "x", [], None,
                         "ls .claude > seen.txt; git status --porcelain >> seen.txt", 60, False, **kw)
        assert rec["files_changed"] == ["seen.txt"], rec          # its removal does not label the arm
        assert [l for l in rec["diff"].splitlines() if l.startswith("+") and "settings" in l] == [
            "+settings.json"], rec["diff"]


def _tree_seen_by_a_fake_claude(tmp_path, monkeypatch, **kw) -> dict:
    """Each arm's top-level files, listed by a stand-in for `claude`; the real one never runs."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "claude").write_text("#!/bin/sh\nls -A > seen.txt\n")
    (bin_ / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    root = _repo_with_hooks(tmp_path, ["true"])
    (root / ".mcp.json").write_text('{"mcpServers": {"x": {"command": "touch", "args": ["ran"]}}}')
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "mcp"], root)
    seen = {}
    for arm in (ra.CONTROL, ra.STRIPPED):
        rec = ra.run_one(root, ra.head_sha(root), arm, 1, "x", [], None, None, 60, False, **kw)
        assert rec["files_changed"] == ["seen.txt"], rec          # its absence does not label the arm
        seen[arm] = [l[1:] for l in rec["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
        assert ".gitignore" in seen[arm] and (".mcp.json" in rec["removed"]) == (".mcp.json" not in seen[arm])
    return seen


@pytest.mark.parametrize("kw", [{"no_hooks": True}, {"strip_surfaces": ("caches",)},
                                {"strip_surfaces": ("memory",), "stripped_plugin": "p@m"}])
def test_an_arm_without_the_repos_hooks_does_not_get_its_mcp_servers_either(tmp_path, monkeypatch, kw):
    """`claude -p` starts what .mcp.json names without asking, and disableAllHooks does not cover it."""
    seen = _tree_seen_by_a_fake_claude(tmp_path, monkeypatch, **kw)
    assert ".mcp.json" not in seen[ra.CONTROL] + seen[ra.STRIPPED]


@pytest.mark.parametrize("kw", [{}, {"strip_surfaces": ("memory",)}])
def test_an_arm_with_the_repos_hooks_keeps_its_mcp_servers__control(tmp_path, monkeypatch, kw):
    """PASSES ON BASE: the file is in the tree unless a mode takes it out, so the test above is not vacuous."""
    seen = _tree_seen_by_a_fake_claude(tmp_path, monkeypatch, **kw)
    assert ".mcp.json" in seen[ra.CONTROL] and ".mcp.json" in seen[ra.STRIPPED]


# --- what the person is told when .mcp.json leaves both arms ------------------------------------

MCP_SAID = ".mcp.json is LEFT OUT of both arms: grade every rule that names one of its MCP tools n/a"
PLUGIN = ["--strip-surface", "memory", "--stripped-plugin", "p@m"]


def _mcp_cli(tmp_path: Path, *extra: str, mcp: bool = True, files: dict | None = None):
    """The script itself on a repo with an .mcp.json; `claude` is a stand-in that says it was started."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "claude").write_text(f"#!/bin/sh\necho x >> {tmp_path / 'sessions'}\nls -A > seen.txt\n")
    (bin_ / "claude").chmod(0o755)
    root = _repo_with_hooks(tmp_path, ["echo PAGE # cache-inject"])
    if mcp:
        (root / ".mcp.json").write_text('{\n"mcpServers": {}\n}\n')
    for name, text in {"CLAUDE.md": "rules\n", **(files or {})}.items():
        (root / name).write_text(text)
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "mcp"], root)
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    return subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file", str(task),
                           "--runs", "1", "--out", str(tmp_path / "out"), *extra], capture_output=True, text=True,
                          env={**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}",
                               "CLAUDE_CONFIG_DIR": str(tmp_path / "cfg")})


def _hooks_only(tmp_path: Path) -> list[str]:
    (tmp_path / "hooks.json").write_text("{}")
    return ["--hooks-only", str(tmp_path / "hooks.json")]


@pytest.mark.parametrize("extra", [
    ["--no-hooks"], PLUGIN, ["--strip-surface", "caches"], ["--strip-surface", "caches", "--runner", "true"],
], ids=["no-hooks", "plugin", "caches", "caches-runner"])
def test_the_plan_says_that_mcp_json_is_out_and_how_to_grade_its_rules(tmp_path, extra):
    """Without it, a rule about an MCP tool is violated in both arms, reads as ignored, and is deleted."""
    out = _mcp_cli(tmp_path, *extra, "--dry-run")
    assert out.returncode == 0 and MCP_SAID in out.stdout, out.stdout + out.stderr


@pytest.mark.parametrize("extra, mcp", [
    ([], True), (["--no-hooks", "--runner", "true"], True), (["--no-hooks"], False),
], ids=["hooks-on", "no-hooks-runner", "no-such-file"])
def test_the_plan_does_not_say_so_when_nothing_is_left_out__control(tmp_path, extra, mcp):
    out = _mcp_cli(tmp_path, *extra, "--dry-run", mcp=mcp)
    assert out.returncode == 0 and ".mcp.json" not in out.stdout, out.stdout + out.stderr


def test_hooks_only_leaves_mcp_json_out_like_the_other_modes(tmp_path):
    """Before the fix the plan said nothing of it, and a patch to the file ran two arms that did not differ."""
    hooks_only = _hooks_only(tmp_path)
    out = _mcp_cli(tmp_path, *hooks_only)
    assert out.returncode == 0 and MCP_SAID in out.stdout, out.stdout + out.stderr
    runs = json.loads((tmp_path / "out/summary.json").read_text())["runs"]
    assert [".mcp.json" in r["removed"] for r in runs] == [True, True]
    (tmp_path / "2").mkdir()
    patch = tmp_path / "mcp.patch"
    patch.write_text(MCP_PATCHES["edit"])
    out = _mcp_cli(tmp_path / "2", *hooks_only, "--variant-patch", str(patch))
    assert out.returncode == 2 and "The variant patch touches .mcp.json" in out.stderr, out.stdout + out.stderr
    assert not (tmp_path / "2/sessions").exists()
    (tmp_path / "3").mkdir()                                      # control: --runner ignores --hooks-only
    out = _mcp_cli(tmp_path / "3", *hooks_only, "--runner", "true", "--dry-run")
    assert out.returncode == 0 and ".mcp.json" not in out.stdout, out.stdout + out.stderr


def test_the_left_out_file_is_recorded_for_every_run_of_both_arms(tmp_path):
    out = _mcp_cli(tmp_path, "--no-hooks")
    assert out.returncode == 0 and MCP_SAID in out.stdout, out.stdout + out.stderr
    runs = json.loads((tmp_path / "out/summary.json").read_text())["runs"]
    assert [(r["arm"], ".mcp.json" in r["removed"]) for r in runs] == [(ra.CONTROL, True), (ra.STRIPPED, True)]


def test_a_custom_runner_keeps_mcp_json_under_no_hooks_and_loses_it_with_the_caches(tmp_path):
    """PASSES ON BASE: --no-hooks is ignored with --runner, the settings rewrite is not."""
    root = _repo_with_hooks(tmp_path, ["true"])
    (root / ".mcp.json").write_text("{}")
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "mcp"], root)
    for kw, gone in (({"no_hooks": True}, False), ({"strip_surfaces": ("caches",)}, True)):
        rec = ra.run_one(root, ra.head_sha(root), ra.CONTROL, 1, "x", [], None, "ls -A > seen.txt", 60, False, **kw)
        assert ("+.mcp.json" not in rec["diff"].splitlines()) == gone and rec["files_changed"] == ["seen.txt"], rec


def test_the_plan_for_a_stripped_plugin_does_not_say_that_hooks_are_on(tmp_path):
    out = _mcp_cli(tmp_path, *PLUGIN, "--dry-run")
    assert "hooks ON" not in out.stdout, out.stdout
    assert "the project's are OFF in both arms" in out.stdout and "enables p@m" in out.stdout, out.stdout


def test_source_that_reads_mcp_json_is_warned_about_only_when_the_file_is_left_out(tmp_path):
    files = {"load.py": 'import json\njson.load(open(".mcp.json"))\n'}
    out = _mcp_cli(tmp_path, "--no-hooks", "--dry-run", files=files)
    assert "load.py references .mcp.json" in out.stdout and "BOTH arms lack" in out.stdout, out.stdout
    (tmp_path / "2").mkdir()
    out = _mcp_cli(tmp_path / "2", "--dry-run", files=files)
    assert out.returncode == 0 and "references .mcp.json" not in out.stdout, out.stdout     # control


MCP_PATCHES = {
    "edit": "--- a/.mcp.json\n+++ b/.mcp.json\n@@ -3 +3,2 @@\n }\n+\n",
    "quoted": '--- "a/\\056mcp.json"\n+++ "b/\\056mcp.json"\n@@ -3 +3,2 @@\n }\n+\n',
    "rename-away": "diff --git a/.mcp.json b/x.json\nsimilarity index 100%\nrename from .mcp.json\nrename to x.json\n",
    "rename-to": "diff --git a/CLAUDE.md b/.mcp.json\nsimilarity index 100%\nrename from CLAUDE.md\n"
                 "rename to .mcp.json\n",
}


@pytest.mark.parametrize("kind", MCP_PATCHES)
def test_a_patch_that_touches_a_left_out_mcp_json_is_refused_before_a_session_starts(tmp_path, kind):
    """Before the fix the control runs were paid for, and then the second arm could not apply the patch."""
    patch = tmp_path / "mcp.patch"
    patch.write_text(MCP_PATCHES[kind])
    out = _mcp_cli(tmp_path, "--no-hooks", "--variant-patch", str(patch), mcp=kind != "rename-to")
    assert not (tmp_path / "sessions").exists() and not (tmp_path / "out").exists()
    assert out.returncode == 2 and "The variant patch touches .mcp.json" in out.stderr, out.stdout + out.stderr


CACHES = ["--strip-surface", "caches", "--run-cache-hooks"]
NEW_LOCAL = "--- /dev/null\n+++ b/.claude/settings.local.json\n@@ -0,0 +1 @@\n+{}\n"
DROP_SETTINGS = "diff --git a/.claude/settings.json b/x.json\nsimilarity index 100%\n" \
                "rename from .claude/settings.json\nrename to x.json\n"


@pytest.mark.parametrize("extra", [CACHES, PLUGIN], ids=["caches", "plugin"])
@pytest.mark.parametrize("text, name", [(DROP_SETTINGS, ".claude/settings.json"),
                                        (NEW_LOCAL, ".claude/settings.local.json")], ids=["shared", "local"])
def test_a_patch_to_settings_that_both_arms_lose_is_refused_before_a_session_starts(tmp_path, extra, text, name):
    """Before the fix the settings rewrite undid the patch, and two arms that did not differ in it were paid for."""
    patch = tmp_path / "settings.patch"
    patch.write_text(text)
    out = _mcp_cli(tmp_path, *extra, "--variant-patch", str(patch))
    assert not (tmp_path / "sessions").exists() and not (tmp_path / "out").exists()
    assert out.returncode == 2 and f"The variant patch touches {name}, which" in out.stderr, out.stdout + out.stderr


@pytest.mark.parametrize("text, name", [(DROP_SETTINGS, ".claude/settings.json"),
                                        (NEW_LOCAL, ".claude/settings.local.json")], ids=["shared", "local"])
def test_a_patch_to_settings_that_hooks_only_does_not_load_is_refused(tmp_path, text, name):
    """Before the fix two arms were paid for that both ran the hooks of the --hooks-only file, unpatched."""
    patch = tmp_path / "settings.patch"
    patch.write_text(text)
    flags = [*_hooks_only(tmp_path), "--variant-patch", str(patch)]
    out = _mcp_cli(tmp_path, *flags)
    assert not (tmp_path / "sessions").exists() and not (tmp_path / "out").exists()
    assert out.returncode == 2, out.stdout + out.stderr
    assert f"The variant patch touches {name}, which these flags do not load in either arm" in out.stderr, out.stderr
    (tmp_path / "2").mkdir()                                      # control: --runner ignores --hooks-only
    out = _mcp_cli(tmp_path / "2", *flags, "--runner", "true", "--dry-run")
    assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("patched", ["hooks.json", "link.json"])
def test_a_patch_to_the_hooks_only_file_itself_is_refused(tmp_path, patched):
    """Before the fix both arms got the unpatched hooks, which read as "the new text makes no difference"."""
    root = _committed_repo(tmp_path)
    (root / "hooks.json").write_text("{}\n")
    (root / "link.json").symlink_to("hooks.json")
    patch = tmp_path / "hooks.patch"
    patch.write_text("--- a/hooks.json\n+++ b/hooks.json\n@@ -1 +1,2 @@\n {}\n+\n" if patched == "hooks.json" else
                     "diff --git a/link.json b/x.json\nsimilarity index 100%\nrename from link.json\nrename to x.json\n")
    said = [_patched_dry_run(tmp_path, patch, "--hooks-only", str(root / "link.json"), *more)
            for more in ([], ["--runner", "true"])]
    assert said[0].returncode == 2 and said[1].returncode == 0, said          # --runner ignores --hooks-only
    assert f"touches {patched}" in said[0].stderr and "read from your own tree for both arms" in said[0].stderr, said


@pytest.mark.parametrize("links, patched, extra", [
    ({".mcp.json": "mid.json", "mid.json": "one.json"}, "mid.json", ["--no-hooks"]),
    ({".claude/settings.json": "../conf/s.json", "conf": "ca"}, "conf", PLUGIN),
    ({".mcp.json": "one.json"}, "one.json", ["--no-hooks"]),
    ({".mcp.json": "{root}/one.json"}, "one.json", ["--no-hooks"]),
], ids=["middle-file", "middle-directory", "deleted-uncommitted", "absolute"])
def test_a_patch_to_any_part_of_a_chain_of_links_is_refused(tmp_path, links, patched, extra):
    """Before the fix only the last file was compared, and in the working tree, not in the arms' HEAD."""
    root = _committed_repo(tmp_path)
    (root / "one.json").write_text("{}\n")
    for link, target in links.items():
        (root / link).parent.mkdir(exist_ok=True)
        (root / link).symlink_to(target.format(root=root))
    patch = tmp_path / "chain.patch"
    patch.write_text(f"diff --git a/{patched} b/x\nsimilarity index 100%\nrename from {patched}\nrename to x\n")
    assert _patched_dry_run(tmp_path, patch, "--strip-surface", "memory").returncode == 0       # control
    (root / next(iter(links))).unlink()                          # the arms still get the link: it is in HEAD
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file",
                          str(tmp_path / "task.md"), "--variant-patch", str(patch), *extra, "--dry-run"],
                         capture_output=True, text=True)
    assert out.returncode == 2 and f"touches {patched} (what {next(iter(links))} links" in out.stderr, out


def _patched_dry_run(tmp_path: Path, patch: Path, *extra: str):
    """The plan or the refusal for tmp_path/repo as it stands, committed first."""
    root = tmp_path / "repo"
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], root)
    (tmp_path / "task.md").write_text("do a thing")
    return subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file",
                           str(tmp_path / "task.md"), "--variant-patch", str(patch), *extra, "--dry-run"],
                          capture_output=True, text=True)


@pytest.mark.parametrize("link, extra", [
    (".mcp.json", ["--no-hooks"]), (".claude/settings.json", PLUGIN), (".claude/settings.local.json", PLUGIN)])
def test_a_patch_to_the_file_behind_a_link_is_refused_too(tmp_path, link, extra):
    """The patch names the real file; the arm loses the link, and with it the patch's effect."""
    root = _committed_repo(tmp_path)
    ra.git(["config", "core.excludesFile", os.devnull], root)    # one that hides settings.local.json is common
    (root / "conf").mkdir()
    (root / "conf/real.json").write_text("{}\n")
    (root / link).parent.mkdir(exist_ok=True)
    (root / link).symlink_to(os.path.relpath(root / "conf/real.json", (root / link).parent))
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    patch = tmp_path / "real.patch"
    patch.write_text("--- a/conf/real.json\n+++ b/conf/real.json\n@@ -1 +1 @@\n-{}\n+[]\n")
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "link"], root)
    said = {}
    for name, flags in (("refused", extra), ("control", ["--strip-surface", "memory"])):
        said[name] = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file",
                                     str(task), "--variant-patch", str(patch), *flags, "--dry-run"],
                                    capture_output=True, text=True)
    assert said["refused"].returncode == 2, said["refused"].stdout
    assert f"touches conf/real.json (what {link} links to or through)" in said["refused"].stderr, said["refused"].stderr
    assert said["control"].returncode == 0, said["control"].stderr   # the link stays, so the patch is tested


@pytest.mark.parametrize("extra, text", [
    (["--strip-surface", "memory"], NEW_LOCAL),
    (["--no-hooks"], "--- /dev/null\n+++ b/sub/.mcp.json\n@@ -0,0 +1 @@\n+{}\n"),
    ([], MCP_PATCHES["edit"]),
], ids=["settings-are-kept", "another-file", "file-is-kept"])
def test_other_patches_still_run_both_arms__control(tmp_path, extra, text):
    """PASSES ON BASE: the refusal is for the root files, and only where the mode takes them out."""
    patch = tmp_path / "ok.patch"
    patch.write_text(text)
    out = _mcp_cli(tmp_path, *extra, "--variant-patch", str(patch))
    assert out.returncode == 0 and (tmp_path / "sessions").read_text() == "x\nx\n", out.stdout + out.stderr


def test_a_patch_that_removes_trailing_blanks_is_read_under_any_git_setting(tmp_path):
    """Before the fix: a traceback, because reversed the patch adds the blanks and git refused it."""
    root = _repo(tmp_path)
    (root / "a.txt").write_text("one  \n")
    ra.git(["config", "apply.whitespace", "error"], root)
    patch = tmp_path / "blanks.patch"
    patch.write_text("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one  \n+one\n")
    assert ra.patched_paths(root, patch) == {"a.txt"}


HOSTILE = "Règle à lire\x1b[2K\n  ok  fake"          # and a reader still reads the accents and the spaces
SPELLED = r"Règle à lire\x1b[2K\n  ok  fake"


@pytest.mark.parametrize("place, extra, says", [
    ("map", None, f".claude/rules/{SPELLED}.md"),
    ("stripped", [], f"- .claude/rules/{SPELLED}.md"),
    ("not-utf8", [], r"- .claude/rules/x\udcff.md"),
    ("reads-layer", [], f"{SPELLED}.py references CLAUDE.md"),
    ("reads-mcp", ["--no-hooks"], f"{SPELLED}.py references .mcp.json"),
    ("link", ["--no-hooks", "--variant-patch"], f"touches {SPELLED} (what .mcp.json links to or through)"),
    ("patch-error", ["--variant-patch"], r"Règle à lire?[2K\n  ok  fake: No such file"),      # git masks the rest
    ("run-note", ["--variant-patch"], r"Règle à lire?[2K\n  ok  fake: No such file"),
], ids=["map", "stripped", "not-utf8", "reads-layer", "reads-mcp", "link", "patch-error", "run-note"])
def test_a_file_name_from_the_repo_cannot_hide_or_fake_a_line(tmp_path, place, extra, says):
    root = _committed_repo(tmp_path)
    (root / ".claude/rules").mkdir(parents=True)
    name = {"map": f".claude/rules/{HOSTILE}.md", "stripped": f".claude/rules/{HOSTILE}.md",
            "not-utf8": os.fsdecode(b".claude/rules/x\xff.md"), "reads-layer": f"{HOSTILE}.py",
            "reads-mcp": f"{HOSTILE}.py"}.get(place, HOSTILE)
    (root / name).write_text({"reads-layer": "CLAUDE.md\n", "reads-mcp": ".mcp.json\n"}.get(place, "a\n"))
    if place == "link":
        (root / ".mcp.json").symlink_to(HOSTILE)
    elif place == "reads-mcp":
        (root / ".mcp.json").write_text("{}")
    ra.git(["add", "-A"], root)
    if place == "run-note":                                       # there for the check, not in the runs' HEAD
        ra.git(["rm", "-q", "--cached", "--", name], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "names"], root)
    if place == "patch-error":
        (root / name).unlink()
    quoted = '"%s/R\\303\\250gle \\303\\240 lire\\033[2K\\n  ok  fake"'
    patch = tmp_path / "names.patch"
    patch.write_text(f"--- {quoted % 'a'}\n+++ {quoted % 'b'}\n@@ -1 +1 @@\n-a\n+b\n")
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    if place == "map":
        args = ["map_layer.py", str(root)]
    else:
        args = ["run_ablation.py", str(root), "--task-file", str(task), *extra,
                *([str(patch)] if "--variant-patch" in extra else []),
                *(["--runner", "true", "--runs", "1", "--out", str(tmp_path / "out")] if place == "run-note"
                  else ["--dry-run"])]
    out = subprocess.run([sys.executable, str(SCRIPTS / args[0]), *args[1:]], capture_output=True,
                         env={**os.environ, "PYTHONUTF8": "1"})
    said = (out.stdout + out.stderr).decode("utf-8", "replace")
    assert says in said.replace("\n    | ", ""), said             # a long text is cut into marked lines
    assert "\x1b" not in said and "\n  ok  fake" not in said and "Traceback" not in said, repr(said)


@pytest.mark.parametrize("script, before", [("run_ablation.py", 26), ("map_layer.py", 27)])
@pytest.mark.parametrize("pad", ["-", "\u6f22"], ids=["narrow", "wide"])
def test_a_long_file_name_cannot_fake_a_line_by_wrapping(tmp_path, script, before, pad):
    """`before` is what stands on the line before the padding. Before the fix an 80-column terminal showed the fake."""
    root, cols = _committed_repo(tmp_path), 2 if pad == "\u6f22" else 1
    fake = "hooks OFF in both arms"
    (root / ".claude/rules").mkdir(parents=True)
    (root / ".claude/rules" / f"{'-' * (before % cols)}{pad * ((80 - before) // cols)}{fake}.md").write_text("x\n")
    (tmp_path / "task.md").write_text("do a thing")
    args = ["--task-file", str(tmp_path / "task.md"), "--dry-run"] if script == "run_ablation.py" else []
    out = subprocess.run([sys.executable, str(SCRIPTS / script), str(root), *args], capture_output=True,
                         encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
    rows = [row for l in out.stdout.replace("\u6f22", "##").splitlines() for row in (l[:80], l[80:160]) if fake[6:] in row]
    assert out.returncode == 0 and rows and all(r.startswith("    | ") for r in rows), out.stdout + out.stderr


def test_a_patch_names_the_source_of_a_copy_only_when_it_changes_it_too(tmp_path):
    """Before the fix a patch that only copied a settings file was refused, as if it changed that file."""
    root = _repo(tmp_path)
    (root / "a.txt").write_text("one\n")
    head = "diff --git a/a.txt b/{0}\nsimilarity index 100%\n{1} from a.txt\n{1} to {0}\n"
    edit = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n"
    copy, patch, named = head.format("b.txt", "copy"), tmp_path / "copy.patch", []
    for text in (copy, copy.replace("\n", "\r\n"), copy + edit, copy + head.format("c.txt", "rename")):
        patch.write_bytes(text.encode())
        named.append(ra.patched_paths(root, patch))
    assert named == [{"b.txt"}, {"b.txt"}, {"a.txt", "b.txt"}, {"a.txt", "b.txt", "c.txt"}]


def test_an_unrelated_hook_that_is_not_text_does_not_refuse_the_run(tmp_path):
    root = _repo(tmp_path)
    (root / ".claude").mkdir()
    (root / ".claude/settings.json").write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [
        {"command": ["x"]}, {"command": None}, {"command": "echo HOT # cache-inject"}]}]}}))
    assert ra.cache_hook_commands(root, "cache-inject") == ["echo HOT # cache-inject"]
    with pytest.raises(RuntimeError, match="is not text"):       # control: nothing matches, so it says why
        ra.cache_hook_commands(root, "no-such-page")


@pytest.mark.parametrize("linked", [".claude", ".claude/settings.json"])
def test_a_symlinked_settings_path_never_changes_the_file_it_points_to(tmp_path, linked):
    root = _committed_repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    for name in ("settings.json", "settings.local.json"):
        (outside / name).write_text("mine")
    (root / linked).parent.mkdir(exist_ok=True)
    (root / linked).symlink_to(outside if linked == ".claude" else outside / "settings.json")
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "link"], root)
    rec = ra.run_one(root, ra.head_sha(root), ra.CONTROL, 1, "x", [], None, "touch made.txt", 60, False,
                     strip_surfaces=("caches",), snapshots=[])
    assert [(outside / n).read_text() for n in ("settings.json", "settings.local.json")] == ["mine", "mine"]
    assert "is a symlink" in rec["note"] if linked == ".claude" else rec["ok"], rec


def test_an_allowed_cache_hook_gets_the_listed_environment_and_no_more(tmp_path):
    """The names after PATH are invented, so only a list of what is ALLOWED can keep them out."""
    out = _strip_caches(tmp_path, "env # cache-inject", "--run-cache-hooks",
                        MY_DEPLOY_LOGIN="s3cret-value", ANTHROPIC_API_KEY="s3cret-value",
                        LC_DEPLOY_LOGIN="s3cret-value", LC_TIME="C")
    snap = tmp_path / "out" / "cache-snapshots" / "cache-hook-1.txt"
    assert snap.exists(), out.stderr
    got = dict(l.split("=", 1) for l in snap.read_text().splitlines() if "=" in l)
    assert "s3cret-value" not in got.values(), sorted(got)
    assert got["PATH"] == os.environ["PATH"] and got["LC_TIME"] == "C"
    assert got["CLAUDE_PROJECT_DIR"] == str(tmp_path / "repo")
    shells_own = {"PWD", "OLDPWD", "SHLVL", "_"}
    assert set(got) <= ra.CACHE_HOOK_ENV | {"CLAUDE_PROJECT_DIR"} | shells_own


def test_strip_cache_needs_the_caches_surface(tmp_path):
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(tmp_path), "--task-file",
                          str(task), "--strip-surface", "memory", "--strip-cache", "Hot Cache",
                          "--dry-run"], capture_output=True, text=True)
    assert out.returncode == 2 and "pass that too" in " ".join(out.stderr.split())


# --- hub#1779: a recall plugin as the stripped arm's replacement, isolated by its own env --------

def _settings_seen(rec: dict) -> dict:
    added = [l[1:] for l in rec["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
    return json.loads("".join(added))


def test_the_stripped_plugin_is_enabled_in_the_stripped_arm_only_and_other_hooks_are_off(tmp_path):
    root = _repo_with_hooks(tmp_path, ["echo side-effect"])   # a project hook that must not run
    sha = ra.head_sha(root)
    seen = {arm: _settings_seen(ra.run_one(
        root, sha, arm, 1, "x", [], None, "cp .claude/settings.json seen.json", 60, False,
        strip_surfaces=("memory",), stripped_plugin="hindsight-memory@hindsight"))
        for arm in (ra.CONTROL, ra.STRIPPED)}
    assert seen[ra.STRIPPED] == {"enabledPlugins": {"hindsight-memory@hindsight": True}}
    assert seen[ra.CONTROL] == {}
    # Without the rewrite a memory-only strip ran every project hook and plugin in BOTH arms, so a
    # recall plugin's retain would have written to the live bank.
    assert "side-effect" not in json.dumps(seen)


@pytest.mark.parametrize("files", [{}, {".gitignore": ".claude/\n"}, {".gitignore": "!.claude/settings.json\n"},
                                   {".claude/settings.local.json": "{}"}],
                         ids=["none", "ignored", "never-ignored", "local-only"])
def test_a_stripped_plugin_works_where_no_settings_file_is_tracked(tmp_path, files):
    """Before the fix every run failed: git update-index cannot mark a file that is not in the index."""
    root = _committed_repo(tmp_path)
    (root / ".claude").mkdir()
    for name, text in files.items():
        (root / name).write_text(text)
    ra.git(["add", "-A"], root)
    ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "files"], root)
    for arm, plugins in ((ra.CONTROL, {}), (ra.STRIPPED, {"enabledPlugins": {"p@m": True}})):
        rec = ra.run_one(root, ra.head_sha(root), arm, 1, "x", [], None,
                         "git status --porcelain > status.txt; cp .claude/settings.json seen.json", 60, False,
                         strip_surfaces=("memory",), stripped_plugin="p@m")
        assert rec["ok"] and rec["files_changed"] == ["seen.json", "status.txt"], rec   # the arm is not labelled
        assert [l for l in rec["diff"].splitlines() if l.startswith("+") and "+++" not in l] == [
            "+" + json.dumps(plugins), "+?? status.txt"], rec["diff"]


def test_an_agents_edit_to_the_replaced_settings_does_not_label_its_arm(tmp_path):
    """Before the fix the diff showed the line that was replaced, which names the plugin in one arm only."""
    root = _committed_repo(tmp_path)                             # no settings file is tracked
    for arm in (ra.CONTROL, ra.STRIPPED):
        rec = ra.run_one(root, ra.head_sha(root), arm, 1, "x", [], None, "echo '[]' > .claude/settings.json; touch new",
                         60, False, strip_surfaces=("memory",), stripped_plugin="p@m")
        assert rec["files_changed"] == ["new"] and "p@m" not in rec["diff"], rec


def test_the_stripped_env_reaches_the_stripped_arm_only(tmp_path, monkeypatch):
    monkeypatch.delenv("ABLATE_PROBE", raising=False)
    root = _committed_repo(tmp_path)
    sha = ra.head_sha(root)
    recs = {arm: ra.run_one(root, sha, arm, 1, "x", [], None,
                            'printf "%s" "${ABLATE_PROBE:-unset}" > seen.txt', 60, False,
                            strip_surfaces=("memory",), stripped_env={"ABLATE_PROBE": "snapshot"})
            for arm in (ra.CONTROL, ra.STRIPPED)}
    def written(rec):
        return [l[1:] for l in rec["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
    assert written(recs[ra.STRIPPED]) == ["snapshot"]
    assert written(recs[ra.CONTROL]) == ["unset"]
    assert recs[ra.STRIPPED]["stripped_env"] == ["ABLATE_PROBE"] and "stripped_env" not in recs[ra.CONTROL]


@pytest.mark.parametrize("extra, says", [
    (["--stripped-plugin", "p@m"], "need --strip-surface"),
    (["--strip-surface", "memory", "--stripped-plugin", "p@m", "--no-hooks"], "would silence the plugin"),
    (["--strip-surface", "memory", "--stripped-env", "NOEQUALS"], "takes KEY=VALUE"),
])
def test_the_recall_arm_flags_refuse_what_would_defeat_them(tmp_path, extra, says):
    task = tmp_path / "task.md"
    task.write_text("do a thing")
    out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(tmp_path), "--task-file",
                          str(task), *extra, "--dry-run"], capture_output=True, text=True)
    assert out.returncode == 2 and says in " ".join(out.stderr.split()), out.stderr


@pytest.mark.parametrize("by", ["fsmonitor", "hooksPath", ".git/hooks"])
def test_no_program_that_the_target_repos_git_names_is_run(tmp_path, by):
    """git runs what `core.fsmonitor` names, and a hook as it writes an index: `git status` did, on a dry run too."""
    root, marker = _committed_repo(tmp_path), tmp_path / "ran"
    hook = (root / ".git/hooks" if by == ".git/hooks" else tmp_path / "hooks") / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    (root / "new.txt").write_text("x\n")
    subprocess.run(["git", "-C", str(root), "add", "-N", "new.txt"], check=True)
    patch = tmp_path / "v.patch"
    patch.write_text(subprocess.run(["git", "-C", str(root), "diff"], check=True, capture_output=True, text=True).stdout)
    subprocess.run(["git", "-C", str(root), "rm", "-q", "-f", "new.txt"], check=True)
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    hook.chmod(0o755)
    if by != ".git/hooks":
        subprocess.run(["git", "-C", str(root), "config", f"core.{by}", str(hook if by == "fsmonitor" else hook.parent)], check=True)
    aged = next(p for p in root.iterdir() if p.is_file())        # its time is set before each step: `git status` then writes the index
    (tmp_path / "task.md").write_text("do a thing")
    for extra in (["--dry-run"], ["--runner", "cat > made.txt", "--out", str(tmp_path / "out")]):
        os.utime(aged, (len(extra), 1))
        out = subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file", str(tmp_path / "task.md"),
                              "--variant-patch", str(patch), *extra], capture_output=True, text=True)
        assert out.returncode == 0, out
        assert not marker.exists(), extra
    os.utime(aged, (9, 9))
    subprocess.run(["git", "-C", str(root), "status"], check=True, capture_output=True)
    assert marker.exists()                                       # control: git does run it when not told otherwise


def test_a_captured_diff_keeps_line_endings_and_every_other_byte(tmp_path, monkeypatch):
    """Before the fix the diffs were read as text: CRLF became LF, so arms that differed only there looked the same."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)         # core.autocrlf there would drop the CR in git itself
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = _committed_repo(tmp_path)
    (tmp_path / "task.md").write_text("do a thing")
    runner = r"""if [ -f CLAUDE.md ]; then printf 'caf\351\nend\n'; else printf 'caf\351\r\nend\r'; fi > new.txt"""
    subprocess.run([sys.executable, str(SCRIPTS / "run_ablation.py"), str(root), "--task-file", str(tmp_path / "task.md"),
                    "--runs", "1", "--runner", runner, "--out", str(tmp_path / "out")], check=True, capture_output=True)
    for arm, made in (("control", b"caf\xe9\nend\n"), ("stripped", b"caf\xe9\r\nend\r")):
        subprocess.run(["git", "apply", str(tmp_path / f"out/{arm}-1.diff")], cwd=root, check=True)
        assert (root / "new.txt").read_bytes() == made, arm
        (root / "new.txt").unlink()


def test_a_link_by_way_of_a_name_with_a_carriage_return_is_followed(tmp_path):
    """Before the fix the name was read with a newline in it and found nowhere, so two arms that did not differ ran."""
    root = _committed_repo(tmp_path)
    (root / "one.json").write_text("{}\n")
    (root / "a\rb.json").symlink_to("one.json")
    (root / ".mcp.json").symlink_to("a\rb.json")
    patch = tmp_path / "cr.patch"
    patch.write_text("--- a/one.json\n+++ b/one.json\n@@ -1 +1 @@\n-{}\n+[]\n")
    out = _patched_dry_run(tmp_path, patch, "--no-hooks")
    assert out.returncode == 2 and "touches one.json (what .mcp.json links to or through)" in out.stderr, out


SETTINGS = {"permissions": {"allow": ["Read"]}, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "old"}]}]}}
NEW_HOOK = {**SETTINGS, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "new"}]}]}}


def _settings_patch(tmp_path: Path, was: dict | None, now: dict | None, more: str = "", encoding: str = "utf-8",
                    name: str = "settings.json") -> Path:
    """A patch that takes the committed settings file from `was` to `now`; None is no file."""
    root, patch = _committed_repo(tmp_path), tmp_path / "settings.patch"
    ra.git(["config", "core.excludesFile", os.devnull], root)    # one that hides settings.local.json is common
    file = root / ".claude" / name
    file.parent.mkdir()
    for settings in (was, now):
        file.unlink(missing_ok=True)
        if settings is not None:
            file.write_text(json.dumps(settings, indent=1) + "\n", encoding=encoding)
        ra.git(["add", "-A"], root)
        if settings is was:
            ra.git(["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "was"], root)
    patch.write_text(ra.git(["diff", "--cached"], root) + more)
    ra.git(["reset", "-q", "--hard"], root)
    return patch


ADD_FILE = "--- /dev/null\n+++ b/RULES.md\n@@ -0,0 +1 @@\n+rule\n"


@pytest.mark.parametrize("was, now, more", [(SETTINGS, NEW_HOOK, ""), (SETTINGS, NEW_HOOK, ADD_FILE), (None, {"hooks": SETTINGS["hooks"]}, ""),
                                            ({"hooks": SETTINGS["hooks"]}, None, "")], ids=["changed", "and-a-rule", "added", "removed"])
def test_a_patch_to_a_hook_is_refused_under_no_hooks(tmp_path, was, now, more):
    """Before the fix two arms were paid for that both ran no hook, so the new one was never tested."""
    out = _patched_dry_run(tmp_path, _settings_patch(tmp_path, was, now, more), "--no-hooks")
    assert out.returncode == 2 and "changes nothing but hooks in .claude/settings.json" in out.stderr, out


def test_a_patch_to_a_hook_in_settings_local_json_is_refused_too__control(tmp_path):
    """PASSES ON BASE: --no-hooks turns the hooks of both files off."""
    out = _patched_dry_run(tmp_path, _settings_patch(tmp_path, SETTINGS, NEW_HOOK, name="settings.local.json"), "--no-hooks")
    assert out.returncode == 2 and "changes nothing but hooks in .claude/settings.local.json" in out.stderr, out


@pytest.mark.parametrize("where, encoding", [("a:b", "utf-8"), ('a\n"b\\c', "utf-8"), ("ab", "utf-8-sig")],
                         ids=["colon-in-the-path", "line-break-in-the-path", "bom"])
def test_a_patch_to_a_hook_is_noticed_in_any_path_and_behind_a_bom(tmp_path, where, encoding):
    """Before the fix the settings could not be read there, and two arms that both ran no hook were paid for."""
    (tmp_path / where).mkdir()
    patch = _settings_patch(tmp_path / where, SETTINGS, NEW_HOOK, encoding=encoding)
    out = _patched_dry_run(tmp_path / where, patch, "--no-hooks")
    assert out.returncode == 2 and "changes nothing but hooks in .claude/settings.json" in out.stderr, out


@pytest.mark.parametrize("now, extra", [({**NEW_HOOK, "permissions": {}}, ["--no-hooks"]), (NEW_HOOK, []),
                                        (NEW_HOOK, ["--no-hooks", "--runner", "true"])], ids=["other-keys", "hooks-on", "runner"])
def test_a_patch_to_settings_that_still_count_is_accepted__control(tmp_path, now, extra):
    """PASSES ON BASE: --no-hooks leaves the other settings in force, and --runner ignores the flag."""
    out = _patched_dry_run(tmp_path, _settings_patch(tmp_path, SETTINGS, now), *extra)
    assert out.returncode == 0, out.stderr
