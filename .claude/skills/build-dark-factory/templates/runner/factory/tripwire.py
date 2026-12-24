"""Fail loudly if a builder artifact reached the validator. FACTORY_RULES.md 9.

This should be impossible. The validator runs in its own worktree with its own context,
so the plan and the implementation report are simply not there.

It is checked anyway, because the failure it guards against is silent by construction.
If separation ever breaks -- a shared worktree, a stray copy, a `git add` that swept up
`.claude/plans/`, a future change to the workflow that reuses a directory -- the
validator keeps producing confident verdicts and every one of them is contaminated.
Nothing goes red. The verdicts just quietly start agreeing with the builder.

An independence property that nobody checks is an independence property nobody has.

    python factory/tripwire.py <validator-working-dir> [--base <ref>]
"""
from __future__ import annotations
import fnmatch
import os
import sys

import safegit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Anything that reveals HOW the code was written rather than WHAT it does now, or what an earlier
# validator thought of it. In lower case, and matched without regard to case. A pattern with a
# slash is a path from the top and all below it; the others are a file name in any directory,
# hidden ones included: `glob` skips those, and `.claude/` is where a stray plan lands.
#
# What .gitignore keeps off a branch under .factory/ for this reason has to be here as well.
FORBIDDEN = [
    ".claude/plans/*",
    ".claude/reports/*",
    ".claude/code-reviews/*",
    ".factory/runs/*",
    ".factory/findings/*",
    "implementation-report*.md",
    "*-plan.md",
]
# What keeps an empty directory in git. It says nothing about the code.
KEEPERS = {".gitkeep", ".gitignore"}


def artifacts(root: str) -> list[str]:
    def cannot(e: OSError):
        raise e

    found = []
    for top, dirs, files in os.walk(root, onerror=cannot):
        # A link to a directory is not walked into, so the link itself is what is judged.
        links = [d + "/" for d in dirs if os.path.islink(os.path.join(top, d))]
        for name in files + links:
            path = os.path.relpath(os.path.join(top, name), root).replace("\\", "/")
            path = path + "/" if name.endswith("/") else path
            if name not in KEEPERS and any(
                    fnmatch.fnmatchcase((path if "/" in pat else name.rstrip("/")).lower(), pat)
                    for pat in FORBIDDEN):
                found.append(path)
    return found


def is_on_base(root: str, path: str, base: str) -> bool:
    """True for a file that a NAME pattern found and the base branch has, unchanged: a planning command in
    `.claude/commands/create-plan.md` says nothing about this branch. The directories that only a factory
    writes stay forbidden either way, and so does anything that cannot be compared.

    Two questions, and git answers both: is what the branch committed the base's blob, and is the file on
    disk what was committed. A hash of the file on disk is neither: with `core.autocrlf` a checkout has
    other line endings than the blob, and of a link it is the target that gets hashed.

    git may call a file changed that nobody touched: one stored with CRLF, once .gitattributes says `eol=lf`.
    So a regular file that has the blob's very bytes is unchanged too, whatever `status` says."""
    if any("/" in pat and fnmatch.fnmatchcase(path.lower(), pat) for pat in FORBIDDEN):
        return False
    path = path.rstrip("/")
    try:
        on_base = safegit.run("rev-parse", "--verify", "--quiet", f"{base}:{path}", cwd=root)
        committed = safegit.run("rev-parse", "--verify", "--quiet", f"HEAD:{path}", cwd=root)
        changed = safegit.run("status", "--porcelain", "--", f"./{path}", cwd=root)
        full = os.path.join(root, path)
        same = changed.returncode == 0 and changed.stdout == ""
        if changed.stdout and os.path.isfile(full) and not os.path.islink(full):
            raw = safegit.run("hash-object", "--no-filters", "--", path, cwd=root)
            same = raw.returncode == 0 and raw.stdout.strip() == committed.stdout.strip()
    except safegit.Refused:
        return False
    return (same and on_base.returncode == committed.returncode == 0
            and on_base.stdout.strip() == committed.stdout.strip() != "")


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    root = os.path.abspath(sys.argv[1])
    if not os.path.isdir(root):
        print(f"TRIPWIRE_ERROR: {root} is not a directory. Failing closed.")
        return 2

    try:
        found = artifacts(root)
    except OSError as e:
        print(f"TRIPWIRE_ERROR: cannot read all of {root}: {e}. Failing closed.")
        return 2

    if "--base" in sys.argv:
        base = sys.argv[sys.argv.index("--base") + 1]
        found = [f for f in found if not is_on_base(root, f, base)]

    print(f"TRIPWIRE_PATTERNS_CHECKED={len(FORBIDDEN)}")
    if found:
        print(f"TRIPWIRE_TRIPPED={len(found)}")
        for f in sorted(found):
            print(f"  builder artifact in the validator's tree: {f}")
        print("The validator can see how the code was written. Its verdict is no longer "
              "independent evidence and must not be used to merge. This is a workflow "
              "bug, not a code bug (FACTORY_RULES.md 9).")
        return 1
    print("TRIPWIRE_CLEAR")
    return 0


if __name__ == "__main__":
    sys.exit(main())
