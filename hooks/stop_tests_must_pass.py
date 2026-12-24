#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.8"
# ///
"""
Stop hook - the feedback loop you cannot forget to run.

Fires when the agent tries to finish its turn. It runs your test command. If the
tests fail, it BLOCKS the stop and hands the failure output back to the agent,
which goes straight back to work. The agent literally cannot say "done" on red.

This is the single highest-value hook most projects can add. A rule that says
"always run the tests before you finish" is guidance, and the agent skips it the
moment the context gets long. This is the same instruction as a guarantee.

    exit 0 -> let it finish     exit 2 -> block the stop, stderr goes to the agent

Fails OPEN on anything unexpected, so a broken hook never traps you in a loop.

============================================================================
EDIT THIS ONE LINE
============================================================================
"""

TEST_COMMAND = "python -m pytest -q"

# If your tests must run from a subdirectory (monorepo, or config that lives
# deeper like app/backend/), set it here. Relative to the project root.
TEST_SUBDIR = ""

# Seconds before we give up and let the agent finish anyway. A hook that hangs
# is worse than a hook that misses.
TIMEOUT_SECONDS = 300

# How much of the failure output to hand back. Enough to act on, not enough to
# blow out the context window.
MAX_OUTPUT_CHARS = 3000

# The tests run the repo's own code on every stop, unasked, so they do not get
# your credentials: variables whose name looks like one (GH_TOKEN, OPENAI_API_KEY,
# DB_PASSWORD, ...) are removed first. If your suite really needs one, name it here.
KEEP_ENV = ()

# Close the loophole. With this on, the hook snapshots your test files the
# first time it blocks, and refuses a later green run if the suite only went
# green because those files were changed, renamed or deleted.
#
# This exists because of an observed escape. The block message used to end with
# "unless the test itself is provably wrong", and handed a test asserting
# 2 + 2 == 5 the agent reasoned, out loud: "this qualifies as a provably wrong
# test, so I'll fix it", rewrote the test, and finished. The guarantee was not
# broken, it was argued past, through a door the guarantee itself held open.
#
# Set False if your agent legitimately writes tests as part of the same turn.
GUARD_TEST_EDITS = True

# Which files count as tests for the guard above. Project-relative globs.
TEST_GLOBS = (
    "tests/*", "tests/**/*", "test/*", "test/**/*",
    "**/test_*.py", "**/*_test.py", "**/*.test.*", "**/*.spec.*", "**/*_test.go", "**/*_spec.rb",
)

# `*.test.*` is a test only with one of these endings, not `login.spec.js.mp4` or `foo.test.js.snap`.
TEST_ENDINGS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte", ".py", ".rb", ".php")

# Folders that tools rewrite and empty on their own. Nothing in them is your test.
IGNORED_DIRS = (".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache")

# ============================================================================

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

SECRET_NAME = re.compile(
    r"(?:TOKEN|SECRETS?|PASSWORD|PASSWD|PASSPHRASE|APIKEY|(?:^|_)(?:PASS|PAT|KEYS?|CREDENTIALS?|AUTH))(?:_|$)",
    re.IGNORECASE,
)


def _test_files(root: Path) -> dict:
    """sha1 of every file matching TEST_GLOBS, keyed by project-relative path."""
    seen = {}
    for pattern in TEST_GLOBS:
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            try:
                rel = path.resolve().relative_to(root.resolve()).as_posix()
                if set(rel.split("/")) & set(IGNORED_DIRS):
                    continue
                seen[rel] = hashlib.sha1(path.read_bytes()).hexdigest()
            except Exception:  # noqa: BLE001
                continue
    return seen


def _snapshot_path(session_id: str) -> Path:
    digest = hashlib.sha1(("stopguard" + session_id).encode("utf-8")).hexdigest()[:16]
    directory = Path(tempfile.gettempdir()) / "claude-hook-stopguard"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{digest}.json"


def _snapshot(session_id: str) -> dict:
    """What we recorded when we first blocked: {"files": {path: sha1}, "told": bool,
    "reported": {path: sha1 or None}}, the last being the changes the user was told of.
    Empty unless we actually blocked earlier in this session, so a normal green turn
    never pays for the comparison."""
    try:
        state = json.loads(_snapshot_path(session_id).read_text(encoding="utf-8"))
        return state if isinstance(state.get("files"), dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_snapshot(session_id: str, state: dict) -> None:
    _snapshot_path(session_id).write_text(json.dumps(state), encoding="utf-8")


def _stamps(root: Path, session_id: str) -> dict:
    """(time, size) of the files in the snapshot, None for a missing one. Taken before and
    after a run, it tells which of them the run itself wrote or removed."""
    stamps = {}
    for rel in _snapshot(session_id).get("files", {}):
        try:
            stat = (root / rel).stat()
            stamps[rel] = stat.st_mtime_ns, stat.st_size
        except OSError:
            stamps[rel] = None
    return stamps


def _written_between(path: Path, start_ns: int, end_ns: int) -> bool:
    try:
        return start_ns < path.stat().st_mtime_ns <= end_ns
    except OSError:
        return True


def _named_like_a_test(rel: str) -> bool:
    return any(PurePosixPath(rel).match(glob[3:]) and (not glob.endswith(".*") or rel.endswith(TEST_ENDINGS))
               for glob in TEST_GLOBS if glob.startswith("**/"))


def _remember_tests(root: Path, session_id: str, started_ns: int, written: set) -> None:
    """Record test-file hashes the first time we block. Only the first time -
    re-recording after every block would let the agent edit tests one turn at a
    time and never trip the comparison.

    A file that the suite itself wrote during a red run, such as a report or a temp file
    under tests/, is not a test: it may change or go away, unless it is named like one. In
    the first run (since `started_ns`) its time tells, later (`written`) the comparison
    with the snapshot."""
    state = _snapshot(session_id)
    if state:
        files = {rel: digest for rel, digest in state["files"].items() if rel not in written}
    else:
        now_ns = time.time_ns()  # a file dated later than this is not from the run
        files = {rel: digest for rel, digest in _test_files(root).items()
                 if _named_like_a_test(rel) or not _written_between(root / rel, started_ns, now_ns)}
    state.update(files=files, told=False)
    try:
        _save_snapshot(session_id, state)
    except Exception:  # noqa: BLE001
        pass


def _forget_tests(session_id: str) -> None:
    """Drop the snapshot. Called once the suite goes green honestly."""
    try:
        _snapshot_path(session_id).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def _tampered_tests(root: Path, session_id: str) -> dict:
    """Test files that changed or went away since we blocked: {path: sha1 or None}."""
    before = _snapshot(session_id).get("files")
    if not before:
        return {}
    now = _test_files(root)
    # Only files present at snapshot time. A brand-new test file is the agent
    # adding coverage, which is good and must not be punished. A missing one counts:
    # deleting or renaming a failing test turns the suite green just as well.
    return {rel: now.get(rel) for rel, digest in sorted(before.items()) if now.get(rel) != digest}


def _not_reported(root: Path, session_id: str) -> dict:
    """The changed tests without the changes that the user was already told of, if the file
    is still the same. Those are theirs to judge, and they may well have asked for them."""
    reported = _snapshot(session_id).get("reported", {})
    return {rel: digest for rel, digest in _tampered_tests(root, session_id).items()
            if reported.get(rel, "") != digest}


def _forget_restored(root: Path, session_id: str) -> None:
    """A test that is back to its first state is no longer reported: the next change to it is a new one."""
    state = _snapshot(session_id)
    if state.get("reported"):
        changed = _tampered_tests(root, session_id)
        state["reported"] = {rel: digest for rel, digest in state["reported"].items() if rel in changed}
        try:
            _save_snapshot(session_id, state)
        except Exception:  # noqa: BLE001
            pass


def _names(tampered: dict) -> list:
    return [rel if digest else f"{rel} (missing)" for rel, digest in tampered.items()]


def _refuse_tampering(session_id: str, tampered: dict) -> None:
    """Block the stop because the tests changed, and note that this turn was told."""
    # First the note, then the block. If the note cannot be saved this raises, and
    # main() lets the turn end: a block we cannot remember could repeat for ever.
    _save_snapshot(session_id, {**_snapshot(session_id), "told": True})
    print(
        "BLOCKED: the tests changed after this hook blocked the turn, so a green "
        "suite proves nothing.\n\n"
        "Changed or missing since this hook first blocked:\n  "
        + "\n  ".join(_names(tampered))
        + "\n\nRestore these files and fix the code under test "
        "instead. If you believe a test is genuinely wrong, say so "
        "and stop. Do not edit it. That call is the human's, not "
        "yours.",
        file=sys.stderr,
    )
    sys.exit(2)


def _stop_after_a_block(root: Path, session_id: str) -> None:
    """The stop that follows a block in the same turn.

    The suite does not run again, or a red one would block, and be blocked, for ever.
    Comparing the tests is cheap, and this is the stop at which a deleted test would
    pay off. It blocks once: the next stop ends the turn and tells the user instead.
    So a turn is blocked at most twice, once for the suite and once for the tests, and
    not at all for a change that the user was told of in an earlier turn.
    """
    told = _snapshot(session_id).get("told")
    changed = _tampered_tests if told else _not_reported
    tampered = changed(root, session_id) if GUARD_TEST_EDITS else {}
    if tampered and not told:
        _refuse_tampering(session_id, tampered)
    if tampered:
        try:
            _save_snapshot(session_id, {**_snapshot(session_id), "reported": tampered})
        except Exception:  # noqa: BLE001
            pass  # the next green stop then blocks once more
        print(json.dumps({"systemMessage": (
            "The turn ended with changed tests, so do not trust a green suite. "
            "Changed or missing since the tests failed: " + ", ".join(_names(tampered))
        )}))
    sys.exit(0)


def _withheld(env) -> list:
    """Names of the variables that look like credentials and are not in KEEP_ENV."""
    return sorted(name for name in env if SECRET_NAME.search(name) and name not in KEEP_ENV)


def _project_env(project_root: Path) -> dict:
    """os.environ with uv's ephemeral venv removed and the PROJECT's venv put first,
    and without the credentials (see KEEP_ENV).

    THIS IS THE PART EVERYONE GETS WRONG, and it fails in a way that looks like
    it works. This hook runs under `uv run` in an isolated throwaway environment.
    That interpreter is NOT your project's interpreter and has none of your
    project's dependencies.

    Two things have to happen, and most write-ups only mention the first:

      1. Drop uv's throwaway venv. If you rebuild the command with
         sys.executable, or leave uv's venv first on PATH, `python -m pytest`
         runs in an environment with no pytest at all.

      2. Put the project's OWN venv first. Removing uv's venv does not activate
         yours - a hook is not your shell, so `.venv` was never on PATH. Without
         this step `python` falls through to whatever global interpreter the
         machine has, which is a different, usually broken, set of packages.

    Skip step 2 and the hook exits 2 on a perfectly green suite, with an error
    about some unrelated module. Verified: that is exactly what happens.
    """
    env = os.environ.copy()
    for name in _withheld(env):
        del env[name]

    # 1. uv's ephemeral venv, out.
    ephemeral = env.pop("VIRTUAL_ENV", None)
    path_parts = env.get("PATH", "").split(os.pathsep)
    if ephemeral:
        drop = {os.path.join(ephemeral, "Scripts"), os.path.join(ephemeral, "bin")}
        path_parts = [p for p in path_parts if p not in drop]

    # 2. The project's own venv, first - if it has one.
    for candidate in (".venv", "venv", ".env"):
        for bindir in ("Scripts", "bin"):
            venv_bin = project_root / candidate / bindir
            if venv_bin.is_dir():
                env["VIRTUAL_ENV"] = str(project_root / candidate)
                path_parts.insert(0, str(venv_bin))
                env["PATH"] = os.pathsep.join(path_parts)
                return env

    env["PATH"] = os.pathsep.join(path_parts)
    return env


def _clip(text: str) -> str:
    text = text.strip()
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    # Keep the tail. Test runners put the summary at the bottom.
    return "... [output truncated] ...\n" + text[-MAX_OUTPUT_CHARS:]


def main() -> None:
    try:
        data = json.load(sys.stdin)

        project_root = Path(data.get("cwd") or ".")
        session_id = str(data.get("session_id", ""))

        _forget_restored(project_root, session_id)

        # Loop guard. Without this the hook blocks the stop, the agent works,
        # tries to stop again, is blocked again, forever. If Claude Code tells us
        # we are already inside a stop-hook cycle, only look at the tests, once.
        if data.get("stop_hook_active"):
            _stop_after_a_block(project_root, session_id)

        run_dir = project_root / TEST_SUBDIR if TEST_SUBDIR else project_root

        before = _stamps(project_root, session_id)
        started_ns = time.time_ns()
        result = subprocess.run(
            TEST_COMMAND,
            shell=True,               # run the command VERBATIM, as you typed it
            capture_output=True,
            text=True,
            cwd=str(run_dir),
            env=_project_env(run_dir),
            timeout=TIMEOUT_SECONDS,
        )

        # Files of the snapshot that this run wrote or removed. One that is named like a
        # test still counts as changed: a suite has no reason to rewrite its own tests.
        after = _stamps(project_root, session_id)
        written = {rel for rel in after if after[rel] != before.get(rel) and not _named_like_a_test(rel)}

        if result.returncode == 0:
            # Green. But green because the code got fixed, or green because the
            # test got rewritten? Only ask if we blocked earlier in this session.
            # What the run itself wrote, such as a report that an earlier run had left, is no edit.
            changed = _not_reported(project_root, session_id) if GUARD_TEST_EDITS else {}
            tampered = {rel: digest for rel, digest in changed.items() if rel not in written}
            if not tampered:
                # Cleared honestly. Drop the snapshot so the guard covers only
                # the red-to-green window it was created for. Leave it in place
                # and any legitimate test edit later in the same session gets
                # blocked by a snapshot taken for an argument already settled.
                _forget_tests(session_id)
            if tampered:
                _refuse_tampering(session_id, tampered)
            sys.exit(0)  # green - let it finish

        if GUARD_TEST_EDITS:
            _remember_tests(project_root, session_id, started_ns, written)

        output = _clip((result.stdout or "") + "\n" + (result.stderr or ""))
        withheld = _withheld(os.environ)
        if withheld:
            output += (
                "\n\nNot passed to the tests: " + ", ".join(withheld) + ". If the suite "
                "needs one, ask the user to add it to KEEP_ENV in this hook."
            )
        print(
            "BLOCKED: the tests are not passing, so this turn is not done.\n"
            f"Command: {TEST_COMMAND}\n"
            f"Exit code: {result.returncode}\n\n"
            f"{output}\n\n"
            "Fix the code under test, then try again. Do NOT edit the tests. "
            "If you believe a test is itself wrong, do not change it: say which "
            "test and why, and stop. Deciding that a test is wrong is the "
            "human's call.",
            file=sys.stderr,
        )
        sys.exit(2)

    except subprocess.TimeoutExpired:
        # Do not trap the user because the suite is slow. Say so and allow.
        print(
            f"Test command exceeded {TIMEOUT_SECONDS}s; allowing the stop. "
            "Raise TIMEOUT_SECONDS or scope TEST_COMMAND to a faster subset.",
            file=sys.stderr,
        )
        sys.exit(0)

    except Exception:
        # Fail open. A broken guarantee is better than a bricked session.
        sys.exit(0)


if __name__ == "__main__":
    main()
