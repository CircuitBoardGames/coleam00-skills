"""Protected paths, size cap, and the binary-asset ban. Structural, not prompted.

FACTORY_RULES.md 5, 6 and 8. This runs BEFORE any other evaluation, because a change
that can edit the rulebook must not be judged against the edited rulebook.

Usage:
    python factory/guard.py [--base <ref>] [--head <ref>]

Defaults to comparing the working tree against the base branch. Exits:
    0  PROTECTED_OK
    1  PROTECTED_VIOLATION   a protected file was touched -- auto-reject, no fix attempt
    2  GUARD_ERROR           the guard could not run, which is NOT a pass

Exit code 2 matters more than it looks. A guard that cannot determine the diff must fail
closed. Failing open here would mean "we could not check, so we merged", which is the
same class of mistake as counting a skipped check as a passed one.
"""
from __future__ import annotations
import fnmatch
import glob
import os
import re
import sys

import safegit
import state

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Kept here, in code, rather than in a data file the factory could plausibly be asked to
# edit as part of some other task. factory/** is itself protected, so this list is
# protected by the rule it defines.
PROTECTED = [
    # Governance -- the constitution. The agent cannot amend the rules it is judged by.
    "MISSION.md", "FACTORY_RULES.md", "CLAUDE.md", "AGENTS.md", "FACTORY.md",
    # The PRD the mission was compressed from. ADD YOUR PATH.
    "docs/*.prd.md",
    # The locks: thresholds a human chose, and the ratchet floor. Protected so that
    # raising a floor is a deliberate human commit rather than something a builder can
    # do in the same PR that made the floor inconvenient.
    ".factory/locks/*",
    # Where the holdout used to live. It is outside the repo now (factory/isolation.py), and
    # a PR that puts one back is refused like any other protected edit.
    ".factory/holdout/*",
    # What keeps a PR waiting for a human (factory/holds.sh). Ignored by git, and if one is tracked
    # all the same, a PR that deletes it would free another.
    ".factory/holds/*", ".factory/assumptions/*",
    # Which commit was validated (factory/gate.sh). merge.sh merges no other.
    ".factory/validated/*",
    # The locks of what runs now, and what the operator has been told already (factory/git.sh).
    ".factory/locks-runtime/*",
    # `*.py binary` in one of these, in any directory, makes the next PR's code count as no lines
    # and shows the judge "Binary files differ".
    ".gitattributes",
    # What the agent loads at startup. A `sandbox` block or an allow rule in here loosens the
    # sandbox every later node runs in.
    ".claude/settings*.json",
    # The machinery, including this file. factory/* being on its own list is what stops
    # a PR supplying the guard that judges it.
    "factory/*",
    # The gate, and the deliberate-defect set in it. It prints the markers gate.sh reads, and the
    # holdout asks its configuration how to start the app: a builder that can edit it can pass it.
    # New coverage goes in your normal test directory. ADD YOUR PATH if your gate is elsewhere.
    "harness/*",
    # Secrets. Being unable to EDIT one does not stop `git add -A` from publishing one
    # that appears for the first time - see the pre-flight in run-workflow.sh.
    ".env", ".env.*", "*.local", "*credential*", "*secret*",
]

# ADD ANYTHING WITH A BLAST RADIUS YOU CANNOT ABSORB. Auth modules, rate-limit
# constants, payment code, migrations, CI config, Dockerfiles, deploy/ and infra/.
# The interview's R3 (the defaults table) exists to produce this list; seed it, do not just accept
# whatever came back.
PROTECTED += [
    # ".github/*",
    # "deploy/*", "infra/*",
    # "Dockerfile", "docker-compose*.yml",
    # "app/auth/*",
]

# WHAT THE FACTORY ITSELF KNOWS, as files of the root checkout: who is in the queue, what was validated, what holds a
# merge, the stop button, its worktrees, builds and logs. A merged branch could write there what it likes: a record of a
# PR that nobody opened, one that nothing can parse and that ends every tick, or, in place of a directory, a link to
# nowhere. In lower case, and matched so, because on a Mac `.Factory` is the same directory. What stands below one of
# these names is meant too, and `*` ends at a slash. If your project has a `builds/` of its own, take it off this list
# and give BUILDS in deploy.sh another name.
#
# Not in PROTECTED, because the factory writes these in the root checkout all the time: only what the BRANCH committed
# is looked at, against main. So records that are in git already refuse nobody.
OWN_STATE = [".factory", ".worktrees", "builds", "factory-*.log", "factory.log"]
# The queue, where it is files. On GitHub `issues` is a directory like any other.
OWN_STATE_FILES = ["issues/*.md"]
# Settings that name one more such file.
OWN_STATE_SETTINGS = ["FACTORY_STOP_FILE", "FACTORY_E2E_FLOOR_FILE"]
# FACTORY_RULES.md 7.4 has the nodes write down an open decision here. The answers are a human's.
DECISIONS = ".factory/decisions.md"

# Optional: a whole file category banned by extension rather than by intent, for the
# case where a mission says "no imported assets" or "no vendored binaries". Checked by
# extension because "just one placeholder" is how the exception becomes the rule.
# Leave empty if this does not apply to your project.
BINARY_ASSETS: list[str] = [
    # "*.png", "*.jpg", "*.gif", "*.wav", "*.mp3", "*.ttf",
]

# What a judge has to be able to read. One NUL byte near its start makes git call such a file binary,
# whatever .gitattributes says: no line of it is counted, the judge is shown "Binary files differ", and
# most languages run it all the same. ADD WHAT YOURS IS WRITTEN IN. Matched without regard to case.
SOURCE = [
    "*.py", "*.pyi", "*.pyw", "*.ipynb", "*.js", "*.mjs", "*.cjs", "*.jsx", "*.ts", "*.mts", "*.cts", "*.tsx",
    "*.vue", "*.svelte", "*.astro", "*.html", "*.htm", "*.svg", "*.css", "*.scss", "*.sass", "*.less",
    "*.c", "*.h", "*.cc", "*.cpp", "*.cxx", "*.hh", "*.hpp", "*.m", "*.mm", "*.cs", "*.fs", "*.vb", "*.java",
    "*.kt", "*.kts", "*.scala", "*.groovy", "*.gradle", "*.go", "*.rs", "*.zig", "*.swift", "*.dart",
    "*.rb", "*.php", "*.pl", "*.pm", "*.lua", "*.r", "*.jl", "*.ex", "*.exs", "*.erl", "*.clj", "*.hs", "*.ml",
    "*.sh", "*.bash", "*.zsh", "*.fish", "*.ps1", "*.psm1", "*.bat", "*.cmd", "*.sql", "*.graphql", "*.proto",
    "*.json", "*.yml", "*.yaml", "*.toml", "*.ini", "*.cfg", "*.conf", "*.xml", "*.tf", "*.cmake", "*.mk",
    "makefile", "dockerfile", "*.md",
    # Of the .txt files those that a tool acts on, also with a word before the name or in a directory of that name.
    # The others are data, such as a fixture with a NUL byte in it. Any file that was text on the base is source code.
    "cmakelists.txt", "*requirements*.txt", "*constraints*.txt",
]

# Crude, and it works. Unsupervised agents ship 3,000-line PRs nobody can review, and
# "nobody can review it" is where a factory stops being auditable even in principle.
SIZE_CAP = int(os.environ.get("FACTORY_SIZE_CAP", "500"))
SIZE_EXEMPT = [".factory/runs/*", ".factory/locks/*"]

# THE SCOPE LEASH, and it is a file count rather than a line count on purpose.
#
# The failure it catches is specific and it is not size: a cleanup or refactor node with
# no scope will grow a six-file PR into eleven, and introduce a bug in one of the five it
# was never asked to touch. That PR can be well under the line cap the whole way - five
# one-line "while I was in here" edits cost nothing in lines and are exactly the diff no
# reviewer would have approved.
#
# A cap enforced in code beats the same instruction in a prompt, which is a suggestion
# with good manners. Raise it deliberately for a repo whose changes genuinely span more
# files; set it to 0 to disable and accept that the line cap is your only scope control.
FILE_CAP = int(os.environ.get("FACTORY_FILE_CAP", "12"))

# A binary file has no lines, so the line cap counted a blob of any size as zero. Icons and
# screenshots fit under this; 0 disables it.
BINARY_CAP_KB = int(os.environ.get("FACTORY_BINARY_CAP_KB", "1024"))


def git(*args: str) -> tuple[int, str]:
    try:
        p = safegit.run(*args, cwd=ROOT)
    except safegit.Refused as e:
        print(f"GIT_REFUSED: {e}")
        return 128, ""
    return p.returncode, p.stdout


def fields(*args: str) -> list[str] | None:
    """What a git command with `-z` printed, or None when it failed.

    Without `-z` git quotes a name that has a byte above 0x7e in it, and
    `"factory/caf\\303\\251.py"`, quotes and all, matches no protected pattern.
    """
    rc, out = git(*args)
    return None if rc else out.split("\0")[:-1]


def shown(path: str) -> str:
    """A name as one line of plain ASCII. gate.sh reads this output line by line, and a file name
    may hold a newline."""
    return path.encode("unicode_escape").decode("ascii")


def base_ref(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for cand in ("origin/HEAD", "main", "master"):
        rc, out = git("rev-parse", "--verify", "--quiet", cand)
        if rc == 0 and out:
            return cand
    return None


def matches(path: str, patterns: list[str]) -> bool:
    p = path.replace("\\", "/")
    return any(fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(os.path.basename(p), pat)
               for pat in patterns)


def text_of(blob: str) -> list[str] | None:
    """The lines of a file in git, none for one that is not there, or None when it cannot be read."""
    rc, text = git("cat-file", "blob", blob) if blob.strip("0") else (0, "")
    return None if rc else [line.rstrip() for line in text.splitlines()]


def only_asks(was: list[str] | None, now: list[str] | None) -> bool:
    """Does the branch only add open decisions? Then every old line is still there, in its order, and no new one is an
    answer: marked as one, below a heading `Answered`, or a section of its own. A file that is new may have sections."""
    if was is None or now is None:
        return False
    old, depth = 0, 0
    for line in now:
        heading = re.match(r" {0,3}(#+)(.*)", line)
        if heading and (not depth or len(heading[1]) <= depth):
            depth = len(heading[1]) if re.match(r"\W*answered\b", heading[2], re.I) else 0
        if old < len(was) and line == was[old]:
            old += 1
        elif heading and not was:
            continue
        elif line and (depth or heading and len(heading[1]) < 3 or re.match(r" {0,3}(=+|-+)$", line)
                       or re.search(r"(^|\*\*|__)\W*(answer(ed)?|decided)\b\W*:", line, re.I)):
            return False
    return old == len(was)


def own_state(path: str, meta: list[str], files: bool) -> bool:
    """Is this change of the branch one to what the factory itself knows? `meta` is git's: modes, blobs, status."""
    p = path.replace("\\", "/").casefold()
    set_to = [os.path.join(ROOT, v) for v in (os.environ.get(n) for n in OWN_STATE_SETTINGS) if v]
    # By its real directory too, and by what it links to: the setting may lead here by way of a link.
    real = [r for v in set_to for r in (os.path.join(os.path.realpath(os.path.dirname(v)), os.path.basename(v)), os.path.realpath(v))]
    named = [glob.escape(name.casefold()) for name in (*(os.path.relpath(v, ROOT) for v in set_to),
                                                       *(os.path.relpath(v, os.path.realpath(ROOT)) for v in real))]
    # Part by part, as far as both go: so also a link or a file in place of a directory above one of them, and what
    # stands below one. A directory in place of the stop file would be a stop button that does nothing.
    if any(all(map(fnmatch.fnmatchcase, p.split("/"), name.split("/")))
           for name in OWN_STATE + OWN_STATE_FILES * files + named):
        if p.startswith(".factory/runs/"):
            return False                      # tripwire.py refuses these, and says why
        return path != DECISIONS or "120000" in meta[1] or not only_asks(text_of(meta[2]), text_of(meta[3]))
    return False


def main() -> int:
    argv = sys.argv[1:]
    base = base_ref(argv[argv.index("--base") + 1] if "--base" in argv else None)
    head = argv[argv.index("--head") + 1] if "--head" in argv else None

    if base is None:
        print("GUARD_ERROR: no base branch found. The guard fails closed: a diff that "
              "cannot be computed is not a diff that was checked.")
        return 2

    # THREE dots, always. `git diff main` compares the two TIPS, so a branch cut before
    # main moved reports main's later commits as though this branch had made them -- and
    # main's later commits routinely touch factory/** and the locks. Every such branch was
    # auto-rejected under 6.1 for protected files it never went near: a false positive in
    # the most severe gate there is, firing more often the longer a branch lives.
    #
    # `main...HEAD` compares against the MERGE BASE: what this branch actually changed.
    rng = f"{base}...{head}" if head else f"{base}...HEAD"

    # `--no-renames`: a protected file that was moved away is then listed under its old name too.
    raw = fields("diff", "--raw", "--no-abbrev", "--no-renames", "-z", rng)
    stat = fields("diff", "--numstat", "-z", rng)
    if raw is None or stat is None:
        print(f"GUARD_ERROR: git diff {rng} failed. Failing closed.")
        return 2
    # path -> [old mode, new mode, old blob, new blob, status]
    entries = {path: meta.split() for meta, path in zip(raw[::2], raw[1::2])}
    changed = list(entries)

    # The caps are about size, so here a rename is one file, with the lines that changed in it.
    lines, binary, scoped, unreadable = 0, 0, [], []
    rows = iter(stat)
    for row in rows:
        added, deleted, path = row.split("\t", 2)
        old = path
        if not path:                              # a rename: the old name, then the new one
            old, path = next(rows), next(rows)
        if matches(path, SIZE_EXEMPT):
            continue
        scoped.append(path)
        if added != "-":
            lines += int(added) + int(deleted)
            continue
        blob, size = entries[path][3], "0"
        is_source = matches(path.lower(), SOURCE)
        old_mode, was = entries[old][0].lstrip(":"), entries[old][2]
        if (was == blob and old_mode.startswith("100") and entries[path][1].startswith("100")
                and (old == path or matches(old.lower(), SOURCE) or not is_source)):
            continue                              # moved, or made executable: not changed, and not into source code
        if blob.strip("0"):                       # all zeros: deleted
            rc, size = git("cat-file", "-s", blob)
            if rc != 0:
                print(f"GUARD_ERROR: cannot read the size of {shown(path)}. Failing closed.")
                return 2
            # A script needs no extension. One over the cap is refused below, whatever is in it.
            if not is_source and not (BINARY_CAP_KB and int(size) > BINARY_CAP_KB * 1024):
                # What it was counts as well: a script that lost its first line, or anything that was text.
                for side in (blob, was) if was.strip("0") and old_mode != "160000" else (blob,):
                    rc, text = git("cat-file", "blob", side)
                    if rc != 0:
                        print(f"GUARD_ERROR: cannot read {shown(path)}. Failing closed.")
                        return 2
                    is_source = (is_source or text.startswith("#!")
                                 or side == was and text != "" and "\0" not in text)
        if is_source and blob.strip("0"):
            # The old content too: git shows nothing of a change that takes the NUL out. Without one
            # it is the base branch's .gitattributes that says binary, and a human wrote that.
            for side in {was, blob}:
                rc, text = git("cat-file", "blob", side) if side.strip("0") else (0, "")
                if rc != 0:
                    print(f"GUARD_ERROR: cannot read {shown(path)}. Failing closed.")
                    return 2
                if "\0" in text and path not in unreadable:
                    unreadable.append(path)
        binary += int(size)
        print(f"  binary  {shown(path)}  {int(size)} bytes")

    # A three-dot diff only sees COMMITTED work. In the workflow the guard runs after the
    # commit step so that is the whole story, but anything run by hand on a dirty tree
    # would otherwise be checked against nothing and print a confident PROTECTED_OK. The
    # union costs nothing and keeps the guard failing closed rather than blind.
    if not head:
        # `-uall`, and it is not optional. The default (`-unormal`) collapses an untracked
        # DIRECTORY into a single entry - `src/` rather than the forty files inside it. So
        # a node that creates a whole new directory reported one changed file, sailed past
        # any file-count scope cap, and had none of its contents checked against the
        # protected list or the banned categories individually. Found by pointing the new
        # scope leash at thirteen new files in a new folder and watching it report one.
        dirty = fields("status", "--porcelain", "--untracked-files=all", "-z")
        if dirty is None:
            print("GUARD_ERROR: git status failed. Failing closed.")
            return 2
        rows = iter(dirty)
        for row in rows:
            # Two status columns, a space, the path. After a rename the old name follows.
            paths = [row[3:]] + ([next(rows)] if "R" in row[:2] or "C" in row[:2] else [])
            for path in paths:
                if path not in changed:
                    changed.append(path)
                    if not matches(path, SIZE_EXEMPT):
                        scoped.append(path)

    # A gitlink is a pointer to another repository, and git enters a directory that has one.
    # Nothing in the factory makes one on purpose, and no diff a judge reads shows its content.
    gitlinks = [path for path, meta in entries.items() if meta[1] == "160000"]

    print(f"GUARD_START range={rng} files={len(changed)} lines={lines} binary={binary}")

    files = state.backend() != "github"
    fold = str.casefold if safegit.one_case() else str
    protected = [fold(p) for p in PROTECTED]
    violations: list[tuple[str, str]] = []
    for f in changed:
        if f in gitlinks:
            violations.append((f, "a pointer to another git repository, not a file"))
        elif matches(fold(f), protected):
            violations.append((f, "protected file (FACTORY_RULES.md 5)"))
        elif f in entries and own_state(f, entries[f], files):
            violations.append((f, "the factory's own state, which no branch may bring or change (see OWN_STATE)"))
        elif any(p.startswith(fold(f) + "/") for p in protected):     # a link or a file in place of their directory
            violations.append((f, "protected file (FACTORY_RULES.md 5)"))
        elif matches(f, BINARY_ASSETS):
            violations.append((f, "banned file category (see BINARY_ASSETS)"))
        elif f in unreadable:
            violations.append((f, "source code with a NUL byte in it. Git calls that binary, so its lines "
                                  "are not counted and the judge is not shown them (see SOURCE)"))

    for f in changed:
        print(f"  {'BLOCK' if any(v[0] == f for v in violations) else 'ok   '}  {shown(f)}")

    print(f"GUARD_FILES_CHECKED={len(changed)}")

    if violations:
        print(f"PROTECTED_VIOLATION={len(violations)}")
        for f, why in violations:
            print(f"  {shown(f)}: {why}")
        print("Auto-reject, no fix attempt (FACTORY_RULES.md 6). Needing one of these "
              "touched means the scope was misunderstood, which is a triage bug rather "
              "than a code bug -- escalate to needs-human.")
        return 1

    if FILE_CAP and len(scoped) > FILE_CAP:
        print(f"SCOPE_VIOLATION: {len(scoped)} files changed, cap is {FILE_CAP}. "
              "A node that can edit outside its own scope will grow the PR and introduce "
              "a bug in a file nobody asked it to touch. Split the work into a sub-issue.")
        return 1

    if lines > SIZE_CAP:
        print(f"SIZE_VIOLATION: {lines} lines changed, cap is {SIZE_CAP} "
              "(FACTORY_RULES.md 8). Split the work into a sub-issue rather than "
              "shipping something nobody could review even in principle.")
        return 1

    if BINARY_CAP_KB and binary > BINARY_CAP_KB * 1024:
        print(f"SIZE_VIOLATION: {binary} bytes of binary files, cap is {BINARY_CAP_KB} KB "
              "(FACTORY_BINARY_CAP_KB). Nobody can review those either. A human adds a large "
              "asset by hand.")
        return 1

    print("PROTECTED_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
