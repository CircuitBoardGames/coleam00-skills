"""The wall between the holdout and everything a model writes. FACTORY_RULES.md 9.

    python factory/isolation.py check [<base-ref>]       is the holdout somewhere safe?
    python factory/isolation.py settings <cwd> <rundir>  the settings one node runs under
    python factory/isolation.py gate <tree> -- <cmd...>  the full gate, then the holdout

THREE THINGS RUN CODE A MODEL WROTE, and each needs its own wall:

  1. A node's own shell. Claude Code's sandbox covers it, `--quick` gate included: a test
     the node wrote is a child of that shell. `settings` prints what turns it on.
  2. The full gate. The RUNNER starts it, so no agent sandbox applies, and it executes the
     same node-written tests. `gate` starts it in `jail()`, where the holdout is not there.
  3. The app under the holdout. `gate` runs the holdout itself outside the jail, because it
     must be readable to run, and hands it `jail()` as the only way to start the app.

A deny on the Read tool covers none of the three, which is how the first version of this
leaked: `python -c "print(open(...).read())"` is not the Read tool, and neither is
`git show` on a holdout that was committed. That is also why `check` refuses a tracked one.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.path.realpath(__file__)).parent.parent
LEGACY = ".factory/holdout"

# The oldest Claude Code that knows every setting below. An older one ignores the keys it
# does not know, without a word, and runs the node anyway.
MIN_CLAUDE = (2, 1, 314)

MOVE = ("Move it: put the scenarios in a directory outside this repository and its worktrees, "
        "set FACTORY_HOLDOUT_DIR in factory/config.sh to that absolute path, `git rm -r` any "
        "tracked copy, and REWRITE the scenarios, because git history still holds the old "
        "ones. Steps: 'Moving an existing holdout' in the runner README")


class Refused(Exception):
    pass


def git(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE")}
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env={**env, "LC_ALL": "C"})


def git_or_refuse(*args: str, cwd: Path = ROOT) -> str:
    p = git(*args, cwd=cwd)
    if p.returncode != 0:
        raise Refused(f"`git {' '.join(args)}` failed in {cwd}, so where the holdout stands "
                      f"cannot be checked: {p.stderr.strip()[:200]}")
    return p.stdout


def holdout_dir() -> Path:
    raw = os.environ.get("FACTORY_HOLDOUT_DIR", "").strip()
    if not raw:
        raise Refused("FACTORY_HOLDOUT_DIR is empty")
    return Path(os.path.abspath(ROOT / os.path.expanduser(raw)))


def within(inner: Path, outer: Path) -> bool:
    return inner == outer or outer in inner.parents


def overlap(a: Path, b: Path) -> bool:
    """One contains the other, by the path as written or by where its links lead."""
    a2, b2 = Path(os.path.realpath(a)), Path(os.path.realpath(b))
    return any(within(x, y) or within(y, x) for x, y in ((a, b), (a2, b2)))


def extra_writable() -> list[Path]:
    return [Path(os.path.abspath(os.path.expanduser(p)))
            for p in os.environ.get("FACTORY_SANDBOX_WRITE", "").split()]


def hidden() -> list[Path]:
    """What no model-written code may read: the holdout, and the agent's own transcripts.

    The transcripts because a holdout drafted in a Claude Code session is in that session's
    log, word for word, under a directory every later node could open.
    """
    cfg = Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
    paths = [holdout_dir()] + [cfg / n for n in ("projects", "file-history", "history.jsonl")]
    return list(dict.fromkeys(p for q in paths for p in (q, Path(os.path.realpath(q)))))


# ------------------------------------------------------------------------------ check
def check(base: str | None) -> None:
    h = holdout_dir()
    if re.search(r"[*?\[\]!\s]", str(h)):
        raise Refused(f"the holdout path {h} has a space or a wildcard character in it, and the "
                      f"agent's deny rules read those as patterns. Rename it")

    trees = [Path(line[9:]) for line in
             git_or_refuse("worktree", "list", "--porcelain").splitlines()
             if line.startswith("worktree ")]
    common = Path(os.path.abspath(ROOT / git_or_refuse("rev-parse", "--git-common-dir").strip()))
    for tree in [ROOT, common, *trees]:
        if overlap(h, tree):
            raise Refused(f"the holdout {h} is inside the repository or a worktree of it, or "
                          f"contains one ({tree}), so every node can reach it. {MOVE}")

    # The old default, checked even when the setting has moved on: a copy left behind is
    # still readable, and a tracked one is one `git show` away.
    tracked = git_or_refuse("ls-files", "--", LEGACY).split()
    if base and git("rev-parse", "--verify", "--quiet", base).returncode == 0:
        tracked += git_or_refuse("ls-tree", "-r", "--name-only", base, "--", LEGACY).split()
    left = [p for p in (ROOT / LEGACY).rglob("*") if p.is_file()]
    if tracked or left:
        raise Refused(f"holdout files are {'tracked in git' if tracked else 'still on disk'} "
                      f"under {LEGACY}/ in this repository. {MOVE}")

    for w in extra_writable():
        if overlap(h, w):
            raise Refused(f"FACTORY_SANDBOX_WRITE grants {w}, which overlaps the holdout {h}")

    if h.is_dir():
        own = git("ls-files", cwd=h)
        if own.returncode == 0 and own.stdout.strip():
            raise Refused(f"the holdout {h} is tracked in git, and a history is a second copy "
                          f"nothing hides. {MOVE}")
        if own.returncode != 0 and "not a git repository" not in own.stderr:
            raise Refused(f"cannot tell whether the holdout {h} is tracked in git: "
                          f"{own.stderr.strip()[:200]}")
        for p in sorted(h.rglob("*")):
            # appproc.py is the driver, copied from harness/ on purpose. It asserts nothing.
            if not p.is_file() or not p.stat().st_size or p.name == "appproc.py" \
                    or "__pycache__" in p.parts:
                continue
            blob = git_or_refuse("hash-object", "--no-filters", "--", str(p)).strip()
            if git("cat-file", "-e", blob).returncode == 0:
                raise Refused(f"{p} is byte for byte in this repository's git history, so a "
                              f"node can print it with `git show`. Rewrite the scenario; "
                              f"moving it was not enough")

    agent = shutil.which(os.environ.get("FACTORY_AGENT", "claude"))
    if agent and os.path.basename(agent) == "claude":
        out = subprocess.run([agent, "--version"], capture_output=True, text=True).stdout
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
        if not m or tuple(map(int, m.groups())) < MIN_CLAUDE:
            raise Refused(f"{agent} reports version {out.strip()[:60]!r}, and the sandbox "
                          f"settings the nodes run under need Claude Code "
                          f"{'.'.join(map(str, MIN_CLAUDE))} or later. An older one ignores "
                          f"them silently. Update it")

    print(f"HOLDOUT_LOCATION_OK {h}{'' if h.is_dir() else ' (no scenarios there yet)'}")


# --------------------------------------------------------------------------- settings
def node_settings(cwd: Path, rundir: Path) -> dict:
    """What `run-workflow.sh` passes to every node as `--settings`.

    The key names are Claude Code's own: code.claude.com/docs/en/settings-reference.
    """
    project = cwd / ".claude/settings.json"
    if project.exists() and "sandbox" in json.loads(project.read_text(encoding="utf-8")):
        # Lists in settings files MERGE, so a block there can only widen this one. Measured:
        # an `allowWrite` in the project file let a node's shell write into factory/.
        raise Refused(f"{project} has a `sandbox` block, which merges into the one the runner "
                      f"sets and can only loosen it. Remove it; use FACTORY_NODE_DOMAINS and "
                      f"FACTORY_SANDBOX_WRITE in factory/config.sh")

    # A shell that can write any of these gets code run OUTSIDE the sandbox afterwards: the
    # runner's scripts, git's hooks and config, the `.git` file that says where those are,
    # and the run directory, whose files the runner opens for writing.
    guarded = [str(p) for p in (ROOT / "factory", ROOT / ".git", cwd / ".git", rundir)
               if p.exists()]
    deny = []
    for p in hidden():
        deny += [f"Read(/{p})", f"Read(/{p}/**)"]
    return {
        # Hooks run outside the sandbox, and a lint or format hook runs the node's own code.
        "disableAllHooks": True,
        "permissions": {
            # The file tools do not run in the sandbox. This keeps their writes in the node's
            # working directories, and the rules below keep their reads off the holdout.
            "blockWritesOutsideWorkingDirectories": True,
            "deny": [*deny, f"Edit(/{cwd}/.git)", "WebFetch", "WebSearch"],
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,          # no sandbox, no node
            "allowUnsandboxedCommands": False,  # no retry outside it
            "autoAllowBashIfSandboxed": False,  # the node's tool allowlist still decides
            "filesystem": {
                "denyRead": [str(p) for p in hidden()],
                "denyWrite": guarded,
                "allowWrite": [str(p) for p in extra_writable()],
            },
            "network": {
                "allowedDomains": os.environ.get("FACTORY_NODE_DOMAINS", "").split(),
                "strictAllowlist": True,
            },
        },
    }


# ------------------------------------------------------------------------------- jail
def jail(tree: Path) -> list[str]:
    """The argv prefix that runs a command with the holdout absent and only `tree` writable.

    The network is left as it is, because an app under test may need its database. What that
    leaves open is written down in the runner README.
    """
    hide = [p for p in hidden() if p.exists()]
    # Not writable even when `tree` is the root checkout, as it is when a human runs the gate
    # by hand: what these hold is run outside the jail afterwards.
    keep = [p for p in (tree / ".git", ROOT / "factory") if p.exists()]
    if sys.platform == "darwin":
        def sub(paths):
            return " ".join(f"(subpath {json.dumps(os.path.realpath(p))})" for p in paths)
        writable = [tree, *extra_writable(), "/tmp", "/var/folders", "/dev"]
        rules = (f"(version 1)(allow default)(deny file-write*)(allow file-write* {sub(writable)})"
                 f"(deny file-write* {sub(keep)})")
        if hide:
            rules += f"(deny file-read* file-write* {sub(hide)})"
        return ["sandbox-exec", "-p", rules]

    if not shutil.which("bwrap"):
        raise Refused("bubblewrap (`bwrap`) is not installed, so the gate cannot be run away "
                      "from the holdout. Claude Code's sandbox needs it too: "
                      "sudo apt-get install bubblewrap socat")
    argv = ["bwrap", "--die-with-parent", "--unshare-all", "--share-net",
            "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--setenv", "TMPDIR", "/tmp"]
    # The user's service manager starts processes outside any jail on request.
    runtime = f"/run/user/{os.getuid()}"
    if os.path.isdir(runtime):
        argv += ["--tmpfs", runtime]
    argv += ["--ro-bind", str(ROOT), str(ROOT), "--bind", str(tree), str(tree)]
    for w in extra_writable():
        argv += ["--bind", str(w), str(w)]
    for p in keep:
        argv += ["--ro-bind", str(p), str(p)]
    for p in hide:                               # last, so nothing above uncovers it
        real = os.path.realpath(p)
        argv += ["--tmpfs", real] if os.path.isdir(real) else ["--ro-bind", "/dev/null", real]
    return [*argv, "--chdir", str(tree), "--"]


PROBE = """
import os, sys
for p in sys.argv[2:]:
    try:
        seen = os.listdir(p) if os.path.isdir(p) else open(p).read(1)
    except OSError:
        seen = None
    if seen:
        sys.exit("the jail does not hide " + p)
if os.access(sys.argv[1], os.W_OK):
    sys.exit("the jail can write " + sys.argv[1])
print("JAIL_OK")
"""


def gate(tree: Path, cmd: list[str]) -> int:
    """The full gate in the jail, then the holdout, which only this process can read."""
    prefix = jail(tree)
    p = subprocess.run([*prefix, os.path.realpath(sys.executable), "-c", PROBE,
                        str(ROOT / "factory"), *map(str, hidden())],
                       capture_output=True, text=True)
    if p.returncode != 0 or "JAIL_OK" not in p.stdout:
        raise Refused(f"the jail does not work here, so nothing was run: "
                      f"{(p.stderr or p.stdout).strip()[-300:]}")

    run = subprocess.Popen([*prefix, *cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace")
    for line in run.stdout:
        # The tree under test does not get to say what the holdout found.
        if "HOLDOUT_" not in line:
            print(line, end="", flush=True)
    if run.wait() != 0:
        return run.returncode

    h = holdout_dir()
    if not (h / "run.py").is_file():
        print(f"HOLDOUT_ABSENT no run.py in {h} - NOTHING above the independence line ran. "
              f"Every check in this gate is one the builder could read and iterate against.",
              flush=True)
        return 0

    # Only counts reach the gate log, because nodes read the gate log. The detail stays with
    # the scenarios, for a human.
    env = {**os.environ, "FACTORY_APP_ROOT": str(tree), "FACTORY_APP_JAIL": shlex.join(prefix)}
    detail = h / "last-run.log"
    with open(detail, "w", encoding="utf-8") as f:
        try:
            rc = subprocess.run([sys.executable, str(h / "run.py")], cwd=h, env=env, stdout=f,
                                stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                                timeout=300).returncode
        except subprocess.TimeoutExpired:
            rc = 124
    said = re.findall(r"^HOLDOUT_(PASSED|FAILED)((?: (?:scenarios|assertions|failures)=\d+)+)\s*$",
                      detail.read_text(encoding="utf-8", errors="replace"), re.M)
    if rc == 0 and said and said[-1][0] == "PASSED":
        print(f"HOLDOUT_PASSED{said[-1][1]}", flush=True)
        return 0
    print(f"HOLDOUT_FAILED{said[-1][1] if said else ''} exit={rc} - what failed is in "
          f"{detail}, which no node can read", flush=True)
    print("GATE_FAILED: holdout", flush=True)
    return 1


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["check"]:
            check(argv[1] if len(argv) > 1 else None)
            return 0
        if argv[:1] == ["settings"] and len(argv) == 3:
            print(json.dumps(node_settings(Path(argv[1]), Path(argv[2]))))
            return 0
        if argv[:1] == ["gate"] and len(argv) > 3 and argv[2] == "--":
            return gate(Path(os.path.realpath(argv[1])), argv[3:])
    except Refused as e:
        print(f"HOLDOUT_REFUSED: {e}")
        if argv[0] == "gate":
            print("GATE_FAILED: isolation")
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
