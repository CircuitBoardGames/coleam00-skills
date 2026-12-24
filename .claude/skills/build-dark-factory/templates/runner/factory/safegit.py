"""Every git command the runner runs. FACTORY_RULES.md 9.

    python factory/safegit.py [-C <dir>] <git command...>
    python factory/safegit.py check-tree <dir>     is there a repository inside this worktree?
    python factory/safegit.py filters <ref>        which filters your attributes ask for, and do not get
    python factory/safegit.py check-filters <dir>  did a node change a file that must go through one?
    python factory/safegit.py begins <ref> <file>  is it what that commit has, or the beginning of it?
    python factory/safegit.py env                  the settings below, as shell exports

GIT EXECUTES WHAT A TREE TELLS IT TO, and the runner points git at trees a model wrote. A
repository planted in a worktree has a config of its own, and `git status` in the parent runs
that config's `core.fsmonitor`: the node's program, with your rights, outside every sandbox. A
`.gitattributes` picks which of your filters, diff and merge drivers run, and a driver named by
a relative path is the copy in the node's tree. So, in this order:

  1. A worktree with a `.git` below its top is REFUSED. Nothing a node does needs one.
  2. Everything in git's configuration that names a program is switched off, on the command
     line, where it outranks every file. New names are found by listing the configuration.
  3. A configuration that includes a file from inside the repository is REFUSED: a merge can
     change that file.
  4. The command runs in the jail: no home, no holdout, no network, no environment. `fetch` and
     `push` need the network and your credentials, so they run outside it, from the root
     checkout only, where they open no file of a node's worktree.

Not here, and so not available to the runner: Git LFS and any other filter, and signed commits. A file
that git-crypt would have encrypted must not be committed as it is, so `check-filters` comes before each
commit of a node's work.

The shell scripts get here through git.sh, the Python ones through run().
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from jail import ROOT, Refused, box, hidden, home, safe_path, visible, within

NETWORK = {"fetch", "push"}
# These read refs and configuration and open no file of a work tree, so they need no jail.
PLAIN = {"rev-parse", "merge-base", "remote", "symbolic-ref", "check-attr"}
# Built-ins only: git never lets an alias replace one, so no alias can run.
JAILED = {"add", "branch", "cat-file", "check-ignore", "checkout", "commit", "diff", "grep",
          "hash-object", "log", "ls-files", "ls-tree", "merge", "rebase", "show", "status",
          "update-ref", "worktree"}

OFF = {
    "core.hooksPath": "/dev/null", "core.fsmonitor": "false", "core.pager": "cat",
    "diff.external": "", "diff.submodule": "short", "diff.ignoreSubmodules": "all",
    "status.submoduleSummary": "false", "submodule.recurse": "false",
    "fetch.recurseSubmodules": "false", "push.recurseSubmodules": "no",
    "commit.gpgSign": "false", "tag.gpgSign": "false", "push.gpgSign": "false",
    "log.showSignature": "false", "gc.auto": "0", "maintenance.auto": "false",
    "protocol.ext.allow": "never", "safe.bareRepository": "explicit",
    # `worktree add` and `branch` would otherwise write to .git/config, read-only in the jail.
    "branch.autoSetupMerge": "false",
}
# Settings that exist per name. A merge driver that does nothing would report a clean merge,
# so that one fails and the conflict reaches a human.
NAMED = {
    ("filter", "clean"): "", ("filter", "smudge"): "", ("filter", "process"): "",
    ("filter", "required"): "false", ("diff", "command"): "", ("diff", "textconv"): "",
    ("merge", "driver"): "false", ("hook", "command"): "true", ("hook", "enabled"): "false",
}
# What the jail cannot read for itself, because your home is not in it.
CARRIED = re.compile(r"(user|author|committer)\.(name|email)|core\.(autocrlf|eol|safecrlf|"
                     r"ignorecase|precomposeunicode|longpaths|quotepath)|merge\.conflictstyle")


def _clean_env() -> dict:
    """The environment without what an outer git, or an earlier call of this, left in it."""
    keep = ("GIT_AUTHOR_", "GIT_COMMITTER_", "GIT_SSH", "GIT_ASKPASS", "GIT_CONFIG_KEY_",
            "GIT_CONFIG_VALUE_", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith(keep)}
    # git.sh exports the overrides, so this counts how many entries were there before them.
    env["GIT_CONFIG_COUNT"] = os.environ.get("SAFEGIT_BASE") or \
        os.environ.get("GIT_CONFIG_COUNT") or "0"
    return {**env, "PATH": safe_path(), "LC_ALL": "C", "GIT_PAGER": "cat", "GIT_EDITOR": "true",
            "GIT_SEQUENCE_EDITOR": "true", "GIT_TERMINAL_PROMPT": "0"}


def _raw(cwd, *args: str) -> str:
    """For `rev-parse`, `config --list` and `worktree list`: they read, and start nothing."""
    try:
        p = subprocess.run(["git", *args], cwd=cwd, env=_clean_env(), capture_output=True,
                           text=True, errors="surrogateescape")
    except OSError as e:
        raise Refused(f"cannot start git in {cwd}: {e}")
    if p.returncode != 0:
        raise Refused(f"`git {' '.join(args[:2])}` failed in {cwd}: {p.stderr.strip()[:200]}")
    return p.stdout


def _where(cwd) -> tuple[Path, Path]:
    """The top of the work tree `cwd` is in, and the git directory all its worktrees share."""
    top, common = _raw(cwd, "rev-parse", "--path-format=absolute", "--show-toplevel",
                       "--git-common-dir").splitlines()
    return Path(os.path.realpath(top)), Path(os.path.realpath(common))


def _config(top: Path, common: Path) -> list[tuple[str, str]]:
    """Every setting in force, in order. Refuses one that comes from a file in the repository, or that would once
    a merge has brought the file: git says nothing of an include that finds none."""
    fields = _raw(top, "config", "--list", "--show-origin", "-z").split("\0")
    trees = None
    out = []
    for origin, item in zip(fields[::2], fields[1::2]):
        key, _, value = item.partition("\n")
        out.append((key, value))
        if not origin.startswith("file:"):
            continue
        file = os.path.realpath(top / origin[5:])
        paths = [file]
        if key == "include.path" or key.startswith("includeif.") and key.endswith(".path"):
            paths.append(os.path.realpath(os.path.join(top, os.path.dirname(origin[5:]), os.path.expanduser(value))))
        for path in paths:
            if within(path, common):
                continue
            trees = trees or [ROOT, top, *(Path(os.path.realpath(line[9:])) for line in
                              _raw(top, "worktree", "list", "--porcelain").splitlines()
                              if line.startswith("worktree "))]
            if any(within(path, t) for t in trees):
                raise Refused(f"git's configuration includes {path}, which is inside the repository, "
                              f"so a merged change could make the runner's git run a program. Copy "
                              f"those settings into .git/config and remove the include")
    return out


def one_case() -> bool:
    """Is `Factory/guard.py` the same file as factory/guard.py here, as on a Mac? git finds that out when it makes a
    repository."""
    said = dict(_config(*_where(ROOT))).get("core.ignorecase", "false")       # no value at all is true to git
    return said.lower() not in ("false", "no", "off", "0")


def overrides(config: list[tuple[str, str]]) -> list[tuple[str, str]]:
    out = dict(OFF)
    for key, _ in config:
        section, _, rest = key.partition(".")
        name, dot, _ = rest.rpartition(".")
        if section == "pager":
            out[key] = "false"
        elif dot:
            out.update({f"{s}.{name}.{last}": v for (s, last), v in NAMED.items() if s == section})
    return list(out.items())


def _with(env: dict, pairs: list[tuple[str, str]]) -> dict:
    n = int(env["GIT_CONFIG_COUNT"])
    for i, (k, v) in enumerate(pairs, n):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v
    env["GIT_CONFIG_COUNT"] = str(n + len(pairs))
    return env


def environment() -> dict:
    """os.environ with the overrides in it, for a program that calls git itself, such as gh.

    And with your `safe.directory`: a node's shell sees no home, so not the file that says it.
    Without the diff programs: `command` turns those off with flags, which such a caller does not
    pass, and an empty one is a program git cannot start, so every `git diff` of a node failed.
    """
    config = _config(*_where(ROOT))
    safe = [(k, v) for k, v in config if k == "safe.directory"]
    off = [(k, v) for k, v in overrides(config)
           if not re.fullmatch(r"diff\.(external|.+\.(command|textconv))", k)]
    return _with(_clean_env(), [*safe, *off])


def check_tree(tree) -> None:
    """Refuse a worktree that holds a repository of its own. An unreadable directory is one too."""
    def cannot(e: OSError):
        raise Refused(f"cannot look for a repository inside {tree}: {e}")
    for d, dirs, files in os.walk(tree, onerror=cannot):
        for n in dirs + files:
            if n.lower() == ".git" and Path(d) != Path(tree):
                raise Refused(f"{os.path.join(d, n)} is a git repository inside a worktree. Its "
                              f"configuration can name programs, and git in the worktree would "
                              f"run them outside the sandbox. Nothing was run")


def _filters() -> dict[str, bool]:
    """The filters your configuration sets up: name -> does git refuse to go on without it?"""
    out: dict[str, bool] = {}
    for key, value in _config(*_where(ROOT)):
        section, _, rest = key.partition(".")
        name, dot, last = rest.rpartition(".")
        if section == "filter" and dot:
            out[name] = out.get(name, False)
            if last == "required":
                out[name] = value.lower() not in ("false", "no", "off", "0")
    return out


def _must_run(name: str, known: dict[str, bool]) -> bool:
    """Set to `required`; or git-crypt and its like in a clone where nobody unlocked it, so where nothing is
    set up: git says nothing there, and commits a new secret in plain text."""
    return known.get(name, False) or "crypt" in name.lower()


def filters_off(ref: str) -> str:
    """One line that names each filter the attributes ask for, or nothing."""
    p = run("grep", "-h", "-e", "filter=", ref, "--", ":(glob)**/.gitattributes")
    if p.returncode > 1:
        raise Refused(f"cannot read the .gitattributes of {ref}: {p.stderr.strip()[:200]}")
    lines = p.stdout.splitlines()
    top, common = _where(ROOT)
    yours = dict(_config(top, common)).get("core.attributesfile") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config"), "git/attributes")
    for f in (common / "info/attributes", top / os.path.expanduser(yours), Path("/etc/gitattributes")):
        if f.is_file():
            lines += f.read_text(encoding="utf-8", errors="replace").splitlines()
    known = _filters()
    names = dict.fromkeys(n for line in lines if not line.lstrip().startswith("#")
                          for n in re.findall(r"\sfilter=(\S+)", line))
    said = [n + (" (not set up here)" if n not in known else " (required)" if known[n] else "") for n in names]
    return (f"GIT_FILTERS_OFF {', '.join(said)}: the runner's git runs no filter. In a worktree these files are "
            f"as git stores them, such as a Git LFS pointer, and what a node changes is committed as it is"
            + (". A lap that changes one of a filter that is required, or that encrypts, ends at needs-human"
               if any(_must_run(n, known) for n in names) else "")) if said else ""


def _has_bytes_of(file: Path, blob: str | None) -> bool:
    """Is this regular file, byte for byte, what git has stored? git calls one changed that nobody touched, when it
    was stored with CRLF and .gitattributes says `eol=lf`."""
    if not blob or file.is_symlink() or not file.is_file():
        return False
    data = file.read_bytes()
    return hashlib.new("sha1" if len(blob) == 40 else "sha256", b"blob %d\0" % len(data) + data).hexdigest() == blob


def begins(ref: str, path: str) -> bool:
    """Is this file of the root checkout what `ref` has, or the beginning of it, as a git that was killed leaves it?
    One that is gone counts: git takes the old file away before it writes the new one. `--filters` gives what git
    writes on disk, so with CRLF where .gitattributes or core.autocrlf says so."""
    p, file = run("cat-file", "--filters", f"{ref}:{path}", input=b""), ROOT / path
    if p.returncode != 0 or file.is_symlink():
        return p.returncode == 0 and os.fsencode(os.readlink(file)) == p.stdout
    return not file.exists() or (file.is_file() and file.stat().st_size <= len(p.stdout)
                                 and p.stdout.startswith(file.read_bytes()))


def check_filters(tree) -> None:
    """Refuse when a node changed or added a file whose filter must run. Asked of the attributes in the INDEX,
    which is still the branch as it was: a node can write a .gitattributes."""
    changed = {}
    for how in (("--modified", "--others", "--exclude-standard"), ("--deleted",)):
        p = run("ls-files", "-z", *how, cwd=tree)
        if p.returncode != 0:
            raise Refused(f"cannot list what changed in {tree}: {p.stderr.strip()[:200]}")
        changed[how[0]] = p.stdout.split("\0")[:-1]
    names = [n for n in dict.fromkeys(changed["--modified"]) if n not in set(changed["--deleted"])]
    if not names:
        return
    p = run("check-attr", "--cached", "-z", "--stdin", "filter", cwd=tree, input="".join(n + "\0" for n in names))
    if p.returncode != 0:
        raise Refused(f"cannot read the attributes in {tree}: {p.stderr.strip()[:200]}")
    fields, known = p.stdout.split("\0"), _filters()
    bad = [(path, name) for path, name in zip(fields[::3], fields[2::3]) if _must_run(name, known)]
    if bad:
        p = run("ls-files", "-s", "-z", cwd=tree)
        if p.returncode != 0:
            raise Refused(f"cannot read the index of {tree}: {p.stderr.strip()[:200]}")
        index = {path: meta.split()[1] for meta, _, path in (e.partition("\t") for e in p.stdout.split("\0")[:-1])}
        bad = [(path, name) for path, name in bad if not _has_bytes_of(Path(tree) / path, index.get(path))]
    if bad:
        # One with "crypt" in its name must run whatever `required` says.
        off = ("" if any("crypt" in name.lower() for _, name in bad) else
               "set filter.<name>.required to false in your git configuration, or ")
        raise Refused(f"{len(bad)} file(s) this lap changed must go through a git filter, and the runner runs none: "
                      f"{', '.join(f'{ascii(path)} ({name})' for path, name in bad[:5])}. Committed as they are, a secret would be on the remote in plain text, "
                      f"or an asset in place of its Git LFS pointer. Nothing was committed. Make this change by "
                      f"hand. If the plain file is fine there, {off}take the attribute off it")


def _jailed(args: list[str], cwd: Path, top: Path, common: Path) -> tuple[list[str], dict]:
    config = _config(top, common)
    last = {k: v for k, v in config if CARRIED.fullmatch(k)}
    carried = [*last.items(), *((k, v) for k, v in config if k == "safe.directory")]
    mounts = [("tmpfs", "", home()), ("tmpfs", "", "/tmp"), ("rw", str(top), str(top)),
              ("rw", str(common), str(common))]

    ignore = dict(config).get("core.excludesfile") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.join(home(), ".config"), "git/ignore")
    ignore = os.path.realpath(top / os.path.expanduser(ignore))
    if os.path.isfile(ignore):
        carried.append(("core.excludesFile", ignore))
        mounts.append(("ro", ignore, ignore))
    # Git run by hand later obeys these two, so nothing in here may write them.
    (common / "hooks").mkdir(exist_ok=True)
    mounts += [("ro", str(p), str(p)) for p in (common / "config", common / "hooks") if p.exists()]
    alternates = common / "objects/info/alternates"
    if alternates.is_file():
        mounts += [("ro", p, p) for line in alternates.read_text().splitlines() if line.strip()
                   for p in [os.path.realpath(common / "objects" / line)]]
    exe = os.path.realpath(shutil.which("git", path=safe_path()) or "/usr/bin/git")
    if not visible(exe, mounts):
        prefix = os.path.dirname(os.path.dirname(exe))
        if within(home(), prefix):
            raise Refused(f"git is {exe}, and showing its directory to the jail would show your "
                          f"home. Install git system-wide")
        mounts.append(("ro", prefix, prefix))

    env = {k: v for k, v in _clean_env().items()
           if k in ("PATH", "LC_ALL", "TZ") or
           k.startswith("GIT_") and not k.startswith(("GIT_CONFIG_", "GIT_SSH", "GIT_ASKPASS"))}
    env.update(HOME=home(), GIT_CONFIG_COUNT="0", GIT_CONFIG_NOSYSTEM="1")
    env = _with(env, [*carried, *overrides(config)])
    return [*box(mounts, cwd=str(cwd), hide=hidden()), exe, *args], env


def command(args: list[str], cwd=ROOT) -> tuple[list[str], dict]:
    """The argv and environment that run `git <args>` in `cwd`. Raises Refused."""
    cwd = Path(os.path.realpath(cwd))
    sub, rest = (args[0], list(args[1:])) if args else ("", [])
    if sub not in NETWORK | PLAIN | JAILED:
        raise Refused(f"`git {sub}` is not a command the runner uses. Add it to safegit.py on "
                      f"purpose, after finding out what it can be made to run")
    top, common = _where(cwd)

    if sub in ("diff", "log", "show"):
        flags = ["--no-ext-diff", "--no-textconv"]
        if sub == "diff":
            # Between two commits nothing is run, and a moved submodule must SHOW: the guard and
            # the judge read this. Against the work tree git would look inside each one.
            commits = any(".." in a for a in rest[:rest.index("--") if "--" in rest else None])
            flags.append(f"--ignore-submodules={'none' if commits else 'all'}")
        rest = [*flags, *rest]
    elif sub == "status":
        rest = ["--ignore-submodules=all", *rest]

    if sub in NETWORK:
        if cwd != ROOT:
            raise Refused(f"`git {sub}` runs from the root checkout only, not from {cwd}: a "
                          f"credential helper with a relative path would be the node's copy")
        return ["git", sub, *rest], _with(_clean_env(), overrides(_config(top, common)))
    if sub in PLAIN:
        return ["git", sub, *rest], _with(_clean_env(), overrides(_config(top, common)))
    if top != ROOT:
        check_tree(top)
    return _jailed([sub, *rest], cwd, top, common)


def run(*args: str, cwd=ROOT, **kw) -> subprocess.CompletedProcess:
    """`git <args>`, output captured. Raises Refused; a git failure is a returncode."""
    argv, env = command(list(args), cwd)
    if not isinstance(kw.get("input"), bytes):       # bytes in, bytes out
        kw.update(text=True, errors="surrogateescape")
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, **kw)


def main(argv: list[str]) -> int:
    try:
        if argv == ["env"]:
            env = environment()
            base = _clean_env()["GIT_CONFIG_COUNT"]
            print(f"export SAFEGIT_BASE={shlex.quote(base)}")
            for k, v in env.items():
                if k.startswith("GIT_CONFIG_") or k in ("GIT_PAGER", "GIT_EDITOR",
                                                        "GIT_TERMINAL_PROMPT"):
                    print(f"export {k}={shlex.quote(v)}")
            return 0
        if argv[:1] == ["check-tree"] and len(argv) == 2:
            check_tree(os.path.realpath(argv[1]))
            return 0
        if argv[:1] == ["check-filters"] and len(argv) == 2:
            check_filters(os.path.realpath(argv[1]))
            return 0
        if argv[:1] == ["begins"] and len(argv) == 3:
            return 0 if begins(*argv[1:]) else 1
        if argv[:1] == ["filters"] and len(argv) == 2:
            said = filters_off(argv[1])
            if said:
                print(said)
            return 0
        cwd = os.getcwd()
        if argv[:1] == ["-C"] and len(argv) > 2:
            cwd, argv = os.path.join(cwd, argv[1]), argv[2:]
        cmd, env = command(argv, cwd)
        return subprocess.run(cmd, cwd=cwd, env=env).returncode
    except Refused as e:
        print(f"GIT_REFUSED: {e}", file=sys.stdout if argv == ["env"] else sys.stderr)
        return 128


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
