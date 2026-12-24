"""The wall between the holdout and everything a model writes. FACTORY_RULES.md 9.

    python factory/isolation.py check [<base-ref>]       is the holdout somewhere safe?
    python factory/isolation.py settings <cwd> <rundir>  the settings one node runs under
    python factory/isolation.py gate <tree> -- <cmd...>  the full gate, then the holdout

FOUR THINGS RUN CODE A MODEL WROTE, and each needs its own wall:

  1. A node's own shell. Claude Code's sandbox covers it, `--quick` gate included: a test
     the node wrote is a child of that shell. `settings` prints what turns it on.
  2. The full gate. The RUNNER starts it, so no agent sandbox applies, and it executes the
     same node-written tests. `gate` starts it in `jail()`, where neither the holdout nor
     anything else of yours is there.
  3. The app under the holdout. `gate` runs the holdout itself outside the jail, because it
     must be readable to run, and hands it `jail()` as the only way to start the app.
  4. The runner's git, which runs programs a tree names. That is safegit.py.

A deny on the Read tool covers none of the four, which is how the first version of this
leaked: `python -c "print(open(...).read())"` is not the Read tool, and neither is
`git show` on a holdout that was committed. That is also why `check` refuses a tracked one.
"""
from __future__ import annotations

import ast
import contextlib
import errno
import fnmatch
import glob
import json
import os
import re
import shlex
import shutil
import signal
import site
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import safegit
from jail import ROOT, Mount, Refused, box, hidden, holdout_dir, home, safe_path, visible, within

LEGACY = ".factory/holdout"

# The oldest Claude Code that knows every setting below. An older one ignores the keys it
# does not know, without a word, and runs the node anyway.
MIN_CLAUDE = (2, 1, 314)

MOVE = ("Move it: put the scenarios in a directory outside this repository and its worktrees, "
        "set FACTORY_HOLDOUT_DIR in factory/config.sh to that absolute path, `git rm -r` any "
        "tracked copy, and REWRITE the scenarios, because git history still holds the old "
        "ones. Steps: 'Moving an existing holdout' in the runner README")

# A failed read is not "nothing there". The jail has no network, so git cannot fetch it either.
UNREADABLE = ("some of this repository's git history cannot be read, so the holdout cannot be compared "
              "with it. A partial clone (`--filter`) leaves such files on the remote: get them with "
              "`git fetch --refetch --no-filter`")

git = safegit.run


def git_or_refuse(*args: str, **kw) -> str:
    p = git(*args, **kw)
    if p.returncode != 0:
        raise Refused(f"`git {' '.join(args)}` failed, so where the holdout stands cannot be "
                      f"checked: {p.stderr.strip()[:200]}")
    return p.stdout


def overlap(a: Path, b: Path) -> bool:
    """One contains the other, by the path as written or by where its links lead."""
    a2, b2 = Path(os.path.realpath(a)), Path(os.path.realpath(b))
    return any(within(x, y) or within(y, x) for x, y in ((a, b), (a2, b2)))


def listed(name: str) -> list[Path]:
    """A space-separated list of paths from factory/config.sh."""
    return [Path(os.path.abspath(ROOT / os.path.expanduser(p)))
            for p in os.environ.get(name, "").split()]


def spelled(paths) -> list[str]:
    """Each path as written and where it leads: a home, or something in it, may be a link."""
    return list(dict.fromkeys(str(q) for p in paths for q in (p, os.path.realpath(p))))


def showable(p: Path, whose: str) -> Path:
    """Refuse to show a path that would uncover the home, the holdout or the transcripts."""
    if within(home(), os.path.realpath(p)):
        raise Refused(f"{whose} {p}, which is or contains your home directory")
    for h in hidden():
        if overlap(p, h):
            raise Refused(f"{whose} {p}, which overlaps the holdout or the agent's transcripts ({h})")
    return p


def granted(name: str) -> list[Path]:
    paths = listed(name)
    writes = [*listed("FACTORY_SANDBOX_WRITE"), *always_writable()]
    for p in paths:
        if not p.exists():
            raise Refused(f"{name} names {p}, which does not exist")
        showable(p, f"{name} names")
        if within(ROOT, os.path.realpath(p)):
            raise Refused(f"{name} names {p}, which is or contains the repository, with its .git and "
                          f"what git ignores, such as .env")
        names = [f"{n}/" for n in steps(p)]
        # Looking where it leads is not enough: a node that can write above it puts a link there,
        # and the next node is shown whatever the link names. So nobody may be able to.
        for w in writes:
            if any(n.startswith(f"{os.path.realpath(w)}/") and n != f"{os.path.realpath(w)}/" for n in names):
                raise Refused(f"{name} names {p}, which lies in {w}, where a node can write: one node "
                              f"could put a link there, and the next would be shown where it leads. "
                              f"Name two directories that are not inside each other")
        for c in credentials():
            if any(n.startswith(f"{c}/") for n in names):
                raise Refused(f"{name} names {p}, which is in {c}, where credentials are kept")
    return paths


def steps(path) -> list[str]:
    """Every name looked up on the way to `path`, each link on it included. Whoever can write one of
    them decides where the path leads, wherever it leads now."""
    seen, at, todo, links = [], "/", str(path).split("/"), 0
    while todo:
        part = todo.pop(0)
        if part in ("", ".", ".."):
            at = os.path.dirname(at) if part == ".." else at
            continue
        name = os.path.join(at, part)
        seen.append(name)
        try:
            to = os.readlink(name)
        except OSError:
            at = name
            continue
        links += 1
        if links > 40:                       # a loop, as the kernel counts
            break
        at, todo = "/" if to.startswith("/") else at, to.split("/") + todo
    return seen


def always_writable() -> list[Path]:
    """What a node can write with no grant, and what is still there afterwards. Measured on Claude
    Code 2.1.357: its own temporary directory, the worktree, and the run directory."""
    tmp = [os.environ.get("CLAUDE_CODE_TMPDIR"), os.environ.get("TMPDIR"), "/tmp"]
    return [*(Path(t) / f"claude-{os.getuid()}" for t in tmp if t),
            ROOT / ".worktrees", ROOT / ".factory/runs"]


# Where tools put commands in a home. This shell's PATH may be short, as cron's is, and your next one has these.
COMMANDS = """
    bin .local/bin .cargo/bin go/bin .bun/bin .deno/bin .volta/bin .n/bin .yarn/bin .npm-global/bin
    .npm-packages/bin .config/yarn/global/node_modules/.bin .local/share/pnpm Library/pnpm .nvm/versions/node/*/bin
    .pyenv/shims .pyenv/bin .rbenv/shims .rbenv/bin .nodenv/shims .goenv/shims .jenv/shims .asdf/shims .asdf/bin
    .local/share/mise/shims .rye/shims .pixi/bin miniconda3/bin anaconda3/bin miniforge3/bin .gem/ruby/*/bin
    .dotnet/tools .composer/vendor/bin .config/composer/vendor/bin .sdkman/candidates/*/*/bin .krew/bin
    .pub-cache/bin .cabal/bin .ghcup/bin .opam/*/bin .nix-profile/bin .linuxbrew/bin .foundry/bin .luarocks/bin
    .mix/escripts .claude/local
""".split()
# What sets PATH for the shells to come, and what those run as they start.
STARTUP = """
    ~/.profile ~/.bash_profile ~/.bash_login ~/.bashrc ~/.bash_aliases ~/.zshenv ~/.zprofile ~/.zshrc ~/.zlogin
    ~/.config/fish/config.fish ~/.config/fish/conf.d/*.fish ~/.config/environment.d/*.conf
    /etc/environment /etc/profile /etc/profile.d/*.sh /etc/bash.bashrc /etc/zsh/* /etc/crontab /etc/cron.d/*
""".split()


# `$NAME`, `${NAME}`, `${NAME%/}` or `${NAME:-default}`, and what follows it up to the next variable.
VARIABLE = re.compile(r"\$(?:(\w+)|\{(\w+)(?:(%/)|:?[-=]([^{}]*))?\})([^\s'\"`;|&<>(){}:$]*)")
# `NAME=value`, `${NAME:=value}`, or fish's `set -gx NAME value`. A value is one word, with the quotes in it.
ASSIGNED = re.compile(r"""(?:\bset\s+(?:-[\w-]+\s+)*|\b(?=\w+[:+]?=))(\w+)(?:[:+]?=|\s+)((?:"[^"\n]*"|'[^'\n]*'|[^\s;&|"'])+)""")


def paths_in(text: str, ends: str = "", known: dict | None = None, unknown: list | None = None) -> list[str]:
    """The absolute paths a piece of shell names. Of its variables HOME is filled in, and what `known` has values
    for: a wrapper's $PWD is wherever this node happens to start. `${NAME:-default}` is read as its default too.
    A character of `ends` ends a path too. `unknown` gets the others: the name, and what follows it, but no
    `${NAME%/}`, which is mostly the variable of a loop. In between, and in `known`, such a name stands between two
    \\x01, so that it is still seen when it comes by way of another."""
    def fill(m):
        values = [*((known or {}).get(m[1] or m[2]) or ([""] if m[3] else [f"\x01{m[1] or m[2]}\x01"])), *(m[4] or "").split()]
        return " ".join((v.removesuffix("/") if m[3] else v) + m[5] for v in values)
    text = re.sub("[\0\x01]", "", text)      # a shell skips it, and no path can have one
    text = re.sub(r"(?m)^\s*#(?!!).*|\$HOME\b|\$\{HOME(?:%/|:?[-=][^{}]*)?\}", lambda m: "~" if m[0].startswith("$") else "", text)
    while VARIABLE.search(text):             # a default in a default: from the inside out. No value has a `$` in it
        text = VARIABLE.sub(fill, text)
    if unknown is not None:
        unknown += re.findall(rf"\x01(\w+)\x01([^\s'\"`;|&<>(){{}}\x01{ends}]*)", text)
    text = re.sub(r"\x01\w+\x01", "", text)
    return [os.path.expanduser(p) for p in re.findall(rf"(?:~|(?<![\w.])/)[^\s'\"`;|&<>(){{}}{ends}]*", text)]


def links_in(dirs) -> list[tuple[str, str, bool]]:
    """The links in these directories, as `runs_outside`: a command there may be a link to anywhere."""
    out = []
    for d in dict.fromkeys(dirs):
        with contextlib.suppress(OSError), os.scandir(d) as found:
            out += [("the command", e.path, False) for e in found if e.is_symlink()]
    return out


def other_shells() -> list[tuple[str, str, bool]]:
    """What a later shell of yours finds commands in or runs as it starts, whatever PATH is in this one. As
    `runs_outside`. A node plants `python` there today, and the lap you start by hand tomorrow runs it before
    any check can."""
    top = os.path.expanduser("~")
    out = [("a place for commands,", p, False) for n in COMMANDS
           for p in (glob.glob(os.path.join(glob.escape(top), n)) if "*" in n else [os.path.join(top, n)])]
    files, known = {}, {}
    for f in (f for n in STARTUP for f in glob.glob(os.path.expanduser(n))):
        with contextlib.suppress(OSError):
            files[f] = [line for line in Path(f).read_text(encoding="utf-8", errors="replace").splitlines()
                        if not line.lstrip().startswith("#")]
    # What each variable may be, in whichever file it is set. Again and again, for one that is set by way of a later one.
    assigned = [(name, re.sub("['\"]", "", value)) for lines in files.values() for name, value in ASSIGNED.findall("\n".join(lines))]
    for _ in range(5):
        before, known = known, {}
        for name, value in assigned:
            values, unknown = known.setdefault(name, {}), []
            if len(values) < 50:             # `A=$A/x:$A/y`, line after line, would double them each time
                values.update((p, 1) for p in paths_in(value, ":", before, unknown) if "$" not in p)
                values.update((f"\x01{n}\x01{rest}", 1) for n, rest in unknown)
    for f, lines in files.items():
        lines = [line for line in lines if
                 re.search(r"\bPATH\b|\bpath\s*\+?=|fish_add_path|\beval\b|(^|[\s;&])(\\?\.|source)\s", line)]
        # Without its quotes: in "$HOME"/x they are inside the path.
        text, unknown = re.sub("['\"]", "", "\n".join(lines)), []
        plain = set(paths_in(text, ":"))
        out += [(f"what {f} names{'' if p in plain else ' by a variable, as one of your startup files sets it'},", p, False)
                for p in paths_in(text, ":", known, unknown)]
        # A variable that none of them sets may lead anywhere. To a grant, if what follows it is there.
        out += [(f"what {f} may name by ${name}, which no startup file sets to a path,", f"{at}{rest}", False)
                for name, rest in dict.fromkeys(unknown) if rest.startswith("/") and rest.strip("/.")
                for g in listed("FACTORY_SANDBOX_WRITE") for at in (g, *g.parents[:-1]) if os.path.lexists(f"{at}{rest}")]
    return out + links_in(p for _, p, _ in out)


def agent_path() -> str | None:
    raw = os.environ.get("FACTORY_AGENT", "").strip() or "claude"
    return shutil.which(str(ROOT / raw) if "/" in raw else raw, path=safe_path())


def runs_outside() -> list[tuple[str, str, bool]]:
    """(what, path, is all below it loaded too?) of all that runs or is loaded outside a jail."""
    out = [("the repository", str(ROOT), True), ("its git directory", str(safegit._where(ROOT)[1]), True)]
    path = safe_path().split(os.pathsep)
    # Of a PATH entry only what is directly in it is a command. pnpm keeps its store beside its commands.
    out += [("the PATH entry", p, False) for p in path if p]
    for name in ("PYTHONPATH", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONPYCACHEPREFIX"):
        out += [(f"the {name} entry", p, True) for p in os.environ.get(name, "").split(os.pathsep) if os.path.isabs(p)]
    out += links_in(path)
    out += [("Python's", p, True) for p in (sys.prefix, sys.base_prefix, site.getusersitepackages(),
                                            *sys.path) if os.path.isabs(p)]
    out.append(("the Python that runs the factory,", sys.executable, False))

    said = [os.environ.get(n, "") for n in ("FACTORY_RUNNER", "FACTORY_NOTIFY_CMD", "FACTORY_HEALTH_CMD",
                                            "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "SSH_ASKPASS")]
    agent = agent_path()
    if agent:
        out.append(("the agent", agent, False))
        with contextlib.suppress(OSError), open(agent, "rb") as f:
            head = f.read(65536)
            said += [head.decode("utf-8", "replace")] if head.startswith(b"#!") else []     # a wrapper
    cfg = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    out.append(("the agent's configuration", os.path.abspath(cfg), True))
    # `fetch` and `push` start the programs your git configuration names for them.
    config = safegit._raw(ROOT, "config", "--list", "--show-origin", "-z").split("\0")
    out += [("git's configuration", os.path.join(ROOT, o[5:]), False)
            for o in dict.fromkeys(config[::2]) if o.startswith("file:")]
    said += [item.partition("\n")[2] for item in config[1::2]
             if re.match(r"credential\..*helper\n|core\.(sshcommand|askpass)\n", item)]
    # With its quotes and without: they may be inside a path, and in a program they stand between two.
    text = "\n".join(said)
    out += [("a command that names", p, False) for p in paths_in(text) + paths_in(re.sub("['\"]", "", text))]
    return out + other_shells()


def hard_linked(dirs) -> dict[tuple[int, int], str]:
    """The files below `dirs` that have another name somewhere, by what makes them one file: device and inode."""
    out = {}
    for d in dirs:
        for at, _, files in os.walk(d):
            for f in files:
                with contextlib.suppress(OSError):
                    st = os.lstat(os.path.join(at, f))
                    if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                        out[st.st_dev, st.st_ino] = os.path.join(at, f)
    return out


def installed_by_link() -> dict[tuple[int, int], str]:
    """As `hard_linked`: the commands pnpm installed for you, uv's tools, the agent's virtual environment if it has one,
    and the modules of the Python that runs the factory.
    pnpm and uv make hard links to their store or cache where they can, so who writes a file there in place
    writes the installed one, wherever that is."""
    top = os.path.expanduser("~")
    homes = dict.fromkeys([*safe_path().split(os.pathsep), f"{top}/.local/share/pnpm", f"{top}/Library/pnpm"])
    venv = os.path.dirname(os.path.dirname(os.path.realpath(agent_path() or "/")))
    return hard_linked([*(os.path.join(h, d) for h in homes for d in ("global", "nodejs", ".tools")),
                        os.environ.get("UV_TOOL_DIR") or os.path.join(os.environ.get("XDG_DATA_HOME") or f"{top}/.local/share", "uv/tools"),
                        *([venv] if os.path.isfile(f"{venv}/pyvenv.cfg") else []),
                        *(p for p in sys.path if os.path.isabs(p))])


def run_by_link(outside) -> dict[tuple[int, int], str]:
    """As `hard_linked`: the files that run, and each command in a directory of commands, such as gh. Not one that
    is neither yours nor writable for you, because a node could not write it either. And not one whose names are all
    in these places, as rustup's are: then none is in a cache."""
    places = {os.path.realpath(p) for what, p, below in outside if not below and what != "a command that names"}
    found, names = {os.path.realpath(p) for _, p, _ in outside}, {}
    for d in places:
        with contextlib.suppress(OSError), os.scandir(d) as entries:
            found |= {e.path for e in entries if not e.is_symlink()}         # where those lead is in `outside`
    for f in found:
        with contextlib.suppress(OSError):
            st = os.stat(f)
            if stat.S_ISREG(st.st_mode) and st.st_nlink > 1 and (st.st_uid == os.getuid() or os.access(f, os.W_OK)):
                names.setdefault((st.st_dev, st.st_ino, st.st_nlink), set()).add(f)
    return {(dev, ino): min(at) for (dev, ino, n), at in names.items() if len(at) < n}


def check_nothing_that_runs_is_writable() -> None:
    """A node that can write `python` where the runner looks for it IS the runner: outside every
    wall, with your rights. So nothing that runs out there may lie where a node can write."""
    grants = [(p, os.path.realpath(p)) for p in listed("FACTORY_SANDBOX_WRITE")]
    free = [(p, os.path.realpath(p)) for p in always_writable()]
    outside = runs_outside()
    for what, path, below in outside:
        names, real = steps(path), os.path.realpath(path)
        for p, w in grants:
            if any(f"{n}/".startswith(f"{w}/") for n in names) or below and within(w, real):
                raise Refused(f"FACTORY_SANDBOX_WRITE names {p}, which overlaps {what} {path}, so a "
                              f"node could replace what the runner runs or loads from there. Name "
                              f"only the cache itself, such as ~/.cargo/registry and not ~/.cargo, "
                              f"or a directory outside the repository that holds nothing you run")
        for p, w in free:
            if any(f"{n}/".startswith(f"{w}/") for n in names):
                raise Refused(f"{what} {path} lies in {p}, which every node can write, so a node "
                              f"could replace what the runner runs or loads from there. Move it")
    installed = {**installed_by_link(), **run_by_link(outside)} if grants else {}
    for p, w in grants if installed else []:
        both = next((installed[f] for f in hard_linked([w]) if f in installed), None)
        if both:
            raise Refused(f"FACTORY_SANDBOX_WRITE names {p}, and a file in it is also {both}, by a hard link as pnpm "
                          f"and uv make them, so a node could replace what the runner or you run. Give the factory a "
                          f"store or cache of its own (pnpm's `store-dir`, uv's `UV_CACHE_DIR`)")


# ------------------------------------------------------------------------------ check
# What a secret is usually called. For a line in the log and for nothing else: no name proves one.
SECRET_NAMES = """
    .env .env.* *.env .envrc .netrc .npmrc .pypirc secret.* secrets.* *credentials*.json service-account*.json
    *.pem *.key *.p12 *.pfx *.jks *.keystore id_rsa id_dsa id_ecdsa id_ed25519 *.tfvars *.tfstate
""".split()
NO_SECRET = ("*.example", "*.sample", "*.template", "*.dist", "*.defaults")
VENDORED = {"node_modules", "site-packages", "dist-packages", "vendor"}     # test keys and CA bundles


def readable_secrets() -> list[str]:
    """What looks like a secret in the root checkout, and no node is kept from. Files that git does not track:
    a tracked one is in the history, and FACTORY_SECRET_FILES cannot take that back."""
    named = secret_files(ROOT)
    found = []
    for name in filter(None, git_or_refuse("ls-files", "-z", "--others").split("\0")):
        base = os.path.basename(name).lower()
        if (any(fnmatch.fnmatchcase(base, pat) for pat in SECRET_NAMES)
                and not any(fnmatch.fnmatchcase(base, pat) for pat in NO_SECRET)
                and not VENDORED & set(name.split("/")) and not any(within(ROOT / name, s) for s in named)):
            found.append(name)
    return sorted(found)


def scenario_files(h: Path) -> list[Path]:
    # appproc.py is the driver, copied from harness/ on purpose. It asserts nothing.
    return [p for p in sorted(h.rglob("*"))
            if p.is_file() and p.stat().st_size and p.name not in ("appproc.py", "last-run.log")
            and not {"__pycache__", GATE_DIR} & set(p.relative_to(h).parts)]


def past_holdouts(names: set[str]) -> tuple[int, list[str]]:
    """How many versions of the old holdout git history holds, and the text of those and of
    everything else in history that has a scenario file's name or `holdout` in its path."""
    out = git_or_refuse("log", "--all", "--reflog", "-m", "--format=", "--raw", "--no-abbrev",
                        "--no-renames", "-z", "--", LEGACY, ":(glob)**/*holdout*",
                        ":(glob)**/*holdout*/**", *(f":(glob)**/{n}" for n in sorted(names)))
    fields = iter(out.split("\0"))
    blobs = {}
    for meta in fields:
        if not meta.strip().startswith(":"):
            continue                         # what separates two commits
        blob, path = meta.split()[3], next(fields)
        if blob.strip("0") and os.path.basename(path) != "appproc.py":
            blobs[blob] = blobs.get(blob, False) or path.startswith(LEGACY + "/")
    if not blobs:
        return 0, []
    p = git("cat-file", "--batch", input="".join(b + "\n" for b in blobs).encode())
    raw, texts, at = p.stdout, [], 0
    if p.returncode != 0:
        raise Refused(UNREADABLE)
    while at < len(raw):
        end = raw.index(b"\n", at)
        head = raw[at:end].split()
        at = end + 1
        if head[-1] == b"missing":
            raise Refused(UNREADABLE)
        size = int(head[2])
        if head[1] == b"blob":
            texts.append(raw[at:at + size].decode("utf-8", "replace"))
        at += size + 1
    return sum(blobs.values()), texts


def code_lines(text: str) -> list[str]:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return [line for line in lines if len(line) >= 12 and not line.startswith(("#", "//"))]


def literals(text: str) -> set[str]:
    return {a or b for a, b in re.findall(r"""\"([^"\n]{8,})\"|'([^'\n]{8,})'""", text)}


def units(p: Path) -> list[tuple[int, str, bool]]:
    """(line, text, compare its lines?) of each part: a function or a table, else the file.

    Every holdout made from the template has its imports, `expect` and `main`, so those are left
    out. A rewritten one may keep its scenarios' names, so of a table only the values count.
    """
    text = p.read_text(encoding="utf-8", errors="replace")
    try:
        body = ast.parse(text).body if p.suffix == ".py" else []
    except SyntaxError:
        body = []
    defs = [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.name not in ("main", "expect")]
    if not defs:
        return [(1, text, True)]
    tables = [n for n in body if isinstance(n, (ast.Assign, ast.AnnAssign))]
    return [(n.lineno, ast.get_source_segment(text, n) or "", n in defs) for n in defs + tables]


def barely_changed(files: list[Path], old: list[str], base: str) -> list[str]:
    """Where a scenario is still, by more than half, one that git history holds."""
    old_lines = {line for text in old for line in code_lines(text)}
    old_text = "\n".join(old)
    parts = [(p, *u) for p in files for u in units(p)]
    shared = {v for _, _, text, _ in parts for v in literals(text) if v in old_text}
    if shared:
        # A value the product's own code has, such as a route, says nothing about a scenario.
        # `grep` exits 1 when there is none, and then every shared value counts.
        shared -= set(git("grep", "-h", "-o", "-F", "-f", "-", base + "^{tree}",
                          input="\n".join(sorted(shared))).stdout.splitlines())
    found = []
    for p, line, text, whole in parts:
        lines, values = code_lines(text) if whole else [], literals(text)
        same = sum(x in old_lines for x in lines)
        if len(lines) >= 3 and same * 2 > len(lines):
            found.append(f"{p}:{line} ({same} of {len(lines)} lines)")
        elif len(values & shared) >= 2 and len(values & shared) * 2 > len(values):
            found.append(f"{p}:{line} ({len(values & shared)} of {len(values)} values)")
    return found


def check_agent() -> None:
    """The agent must be a Claude Code new enough for every setting, whatever starts it.

    Asked, not read off the file name: config.sh recommends a wrapper, and a wrapper round an
    old version is an old version. No clear answer is a refusal, because an agent that does not
    know `--settings` runs the node with no sandbox and says nothing.
    """
    raw = os.environ.get("FACTORY_AGENT", "").strip() or "claude"
    need = ".".join(map(str, MIN_CLAUDE))
    agent = agent_path()
    if not agent:
        raise Refused(f"FACTORY_AGENT is {raw!r}, which is not an executable here")
    try:
        p = subprocess.run([agent, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, errors="replace", timeout=60)
        said = p.stdout if p.returncode == 0 else f"exit {p.returncode}"
    except (OSError, subprocess.TimeoutExpired) as e:
        said = type(e).__name__
    m = re.search(r"(\d+)\.(\d+)\.(\d+) \(Claude Code\)", said)
    if not m:
        raise Refused(f"cannot tell whether {agent} honours the sandbox settings the nodes run "
                      f"under: `{agent} --version` answered {said.strip()[:60]!r}, not a Claude "
                      f"Code version. A wrapper has to pass its arguments on: exec claude \"$@\"")
    if tuple(map(int, m.groups())) < MIN_CLAUDE:
        raise Refused(f"{agent} is Claude Code {'.'.join(m.groups())}, and the sandbox settings "
                      f"the nodes run under need {need} or later. An older one ignores them "
                      f"silently. Update it")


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

    for name in ("FACTORY_SANDBOX_WRITE", "FACTORY_GATE_READ"):
        granted(name)
    check_nothing_that_runs_is_writable()

    files = scenario_files(h)
    if h.is_dir():
        # Plain git, in a directory no node can write, which the jail would hide.
        own = subprocess.run(["git", "ls-files"], cwd=h, env=safegit.environment(),
                             capture_output=True, text=True)
        if own.returncode == 0 and own.stdout.strip():
            raise Refused(f"the holdout {h} is tracked in git, and a history is a second copy "
                          f"nothing hides. {MOVE}")
        if own.returncode != 0 and "not a git repository" not in own.stderr:
            raise Refused(f"cannot tell whether the holdout {h} is tracked in git: "
                          f"{own.stderr.strip()[:200]}")
        for p in files:
            blob = git_or_refuse("hash-object", "--no-filters", "--stdin",
                                 input=p.read_bytes()).decode().strip()
            there = git("cat-file", "-e", blob).returncode
            if there == 0:
                raise Refused(f"{p} is byte for byte in this repository's git history, so a "
                              f"node can print it with `git show`. Rewrite the scenario; "
                              f"moving it was not enough")
            if there != 1:
                raise Refused(UNREADABLE)

    versions, old = past_holdouts({p.name for p in files})
    same = barely_changed(files, old, base or "HEAD") if old else []
    if same:
        raise Refused(f"{len(same)} part(s) of the holdout are still mostly what git history "
                      f"holds, where every node can read them: {', '.join(same[:5])}. Rewrite "
                      f"them: same intent, new inputs, new sequences, new expected values. A new "
                      f"header or new names are not a new scenario")

    check_agent()

    print(f"HOLDOUT_LOCATION_OK {h}{'' if files else ' (no scenarios there yet)'}")
    bare = readable_secrets()
    if bare:
        print(f"SECRETS_READABLE {len(bare)} file(s) in this checkout look like secrets, and every node can read them: "
              f"{' '.join(ascii(n)[1:-1] for n in bare[:10])}{' ...' if len(bare) > 10 else ''}. Name each in "
              f"FACTORY_SECRET_FILES in factory/config.sh, and in .gitignore, or keep it outside the repository")
    if versions:
        print(f"HOLDOUT_HISTORY {versions} version(s) of files under {LEGACY}/ are in this "
              f"repository's git history, and every node can read them. "
              + (f"The {len(files)} file(s) in use now were compared with them and are not those. "
                 if files else "Write new scenarios; do not bring those back. ")
              + "Count everything in the old ones as known to the builder. Nothing here rewrites "
                "history, and rewriting one that was pushed does not take it back.")
    if git_or_refuse("rev-parse", "--is-shallow-repository").strip() == "true":
        print("HOLDOUT_HISTORY this is a shallow clone, so older history was not compared")


# --------------------------------------------------------------------------- settings
# What a project's settings may hold. The rest either loosens the sandbox (`sandbox`,
# `additionalDirectories`, `defaultMode`), names a program that runs outside it (`apiKeyHelper`,
# `awsAuthRefresh`, `statusLine`, plugins) or sets the environment those start in (`env`). Hooks
# and MCP servers stay off in a node whatever this file says. A list of what is allowed, so that
# a key a later Claude Code learns is refused until somebody has read what it does.
PROJECT_KEYS = {"$schema", "permissions", "hooks", "disableAllHooks", "enableAllProjectMcpServers",
                "enabledMcpjsonServers", "disabledMcpjsonServers", "attribution",
                "includeCoAuthoredBy", "cleanupPeriodDays", "language", "outputStyle",
                "respectGitignore"}


def check_project_settings(project: Path) -> None:
    if not project.exists():
        return
    try:
        found = json.loads(project.read_text(encoding="utf-8"))
        bad = [f"`{k}`" for k in found if k not in PROJECT_KEYS]
        bad += [f"`permissions.{k}`" for k in found.get("permissions", {})
                if k not in ("allow", "ask", "deny")]
    except (OSError, ValueError, AttributeError) as e:
        raise Refused(f"cannot read {project}, which every node loads: {e}")
    if bad:
        # Lists in settings files MERGE, so a `sandbox` block there can only widen this one.
        # Measured: an `allowWrite` in the project file let a node's shell write into factory/.
        raise Refused(f"{project} sets {', '.join(bad)}. Every node loads that file, and those "
                      f"can loosen its sandbox or run a program outside it. Move them to "
                      f".claude/settings.local.json, which nodes do not load; for hosts and "
                      f"paths use FACTORY_NODE_DOMAINS and FACTORY_SANDBOX_WRITE in "
                      f"factory/config.sh")


# Where credentials are kept in a home. The file tools do not run in the sandbox, and a deny on the
# whole home would take a repository inside it along, so for them these go by name. No grant may be
# in one, so where a tool keeps its cache beside its token, only the token is here.
CREDENTIALS = """
    .ssh .gnupg .config .aws .azure .oci .kube .minikube .docker .password-store
    .terraformrc .terraform.d/credentials.tfrc.json .pulumi/credentials.json .fly .supabase .railway
    .local/share/com.vercel.cli .cache/huggingface/token .cache/huggingface/stored_tokens .kaggle
    .bundle/config .nuget/NuGet .subversion .copilot .zsh_sessions .bash_sessions
    .netrc .git-credentials .gitconfig .npmrc .yarnrc.yml .pypirc .pgpass .my.cnf .s3cfg .boto
    .vault-token .databrickscfg .cargo/credentials .cargo/credentials.toml .gem/credentials
    .m2/settings.xml .gradle/gradle.properties .composer/auth.json .local/share/keyrings
    .mozilla .thunderbird snap/firefox .var/app Library/Keychains .codex .gemini
    .claude.json .claude.json.backup .claude/backups .claude/settings.json .claude/.credentials.json
    .bash_history .zsh_history .histfile .local/share/fish .python_history .node_repl_history
    .psql_history .mysql_history .sqlite_history .rediscli_history .viminfo .lesshst .wget-hsts
    .env .envrc .bashrc .bash_profile .bash_login .bash_aliases .profile .zshrc .zshenv .zprofile
""".split() + ["Library/Application Support"]


def credentials() -> list[str]:
    paths = [os.path.join(h, n) for h in spelled([os.path.expanduser("~")]) for n in CREDENTIALS]
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    if cfg:
        paths += [os.path.join(cfg, n) for n in (".claude.json", ".claude.json.backup", "backups",
                                             "settings.json", ".credentials.json")]
    return spelled(paths)


def secret_files(cwd: Path) -> list[str]:
    """The files FACTORY_SECRET_FILES names, in the root checkout and in the node's own directory.

    There only one that exists: a node that makes itself an .env for its tests may use it.
    """
    names = os.environ.get("FACTORY_SECRET_FILES", "").split()
    found = [p for top in (ROOT, cwd) for n in names for p in glob.glob(os.path.join(glob.escape(str(top)), n))]
    return spelled([*(ROOT / n for n in names), *found])


def shown_to_a_node(cwd: Path, rundir: Path) -> list[str]:
    """What is left of the home for a node's shell. Claude Code lets the narrower rule win, and one
    of these where both name the same path, so none may contain, or be in, what stays hidden."""
    _, common = safegit._where(ROOT)
    paths = [showable(p, "every node has to read") for p in (ROOT, common, cwd, rundir)]
    # The Python that runs the factory, as in the gate.
    paths += [Path(p) for p in (sys.prefix, sys.base_prefix)
              if within(os.path.realpath(p), home()) and os.path.realpath(p) != home()]
    paths += [*granted("FACTORY_GATE_READ"), *granted("FACTORY_SANDBOX_WRITE")]
    shown = spelled(paths)

    quick = os.environ.get("FACTORY_VALIDATE_QUICK", "").split()
    exe = shutil.which(quick[0], path=safe_path()) if quick else None
    for p in (exe, os.path.realpath(exe)) if exe else ():
        if within(p, home()) and not any(within(p, s) for s in shown):
            raise Refused(f"the quick gate's command {quick[0]} is {p}, in your home, which a "
                          f"node's shell does not see. Add the directory its whole toolchain is "
                          f"in, such as ~/.pyenv, to FACTORY_GATE_READ in factory/config.sh, "
                          f"never your home")
    return shown


def node_settings(cwd: Path, rundir: Path) -> dict:
    """What `run-workflow.sh` passes to every node as `--settings`.

    The key names are Claude Code's own: code.claude.com/docs/en/settings-reference.
    """
    holdout_dir()                  # refuses when it is not set; hidden() would just leave it out
    check_nothing_that_runs_is_writable()
    for project in dict.fromkeys((cwd / ".claude/settings.json", ROOT / ".claude/settings.json")):
        check_project_settings(project)
    if (cwd / ".git").is_file():
        # The agent runs git itself as it starts, outside its sandbox, and an earlier node
        # may have written this tree.
        safegit.check_tree(cwd)

    # A shell that can write any of these gets code run OUTSIDE the sandbox afterwards: the
    # runner's scripts, git's hooks and config, the `.git` file that says where those are,
    # and the run directory, whose files the runner opens for writing.
    guarded = [str(p) for p in (ROOT / "factory", ROOT / ".git", cwd / ".git", rundir)
               if p.exists()]
    if home() == "/":
        raise Refused("HOME is /, so there is no home to keep from the nodes. Run the factory as a "
                      "user that has one")
    for c in credentials():
        if within(ROOT, c):
            raise Refused(f"the repository is in {c}, where credentials are kept, so no node may "
                          f"read there. Move the repository")
    secrets = secret_files(cwd)
    deny = []
    for p in [*hidden(), *credentials(), *secrets]:
        deny += [f"Read(/{p})", f"Read(/{p}/**)"]
    # Your git configuration is in the home. On macOS git stops at a file it may not open.
    env = {"GIT_CONFIG_GLOBAL": "/dev/null"}
    if not (cwd / ".git").exists():
        # The run directory. Claude Code covers the `.git` it does not have with an empty file, so
        # that no node plants one, and git stops looking for the repository there.
        env.update(GIT_DIR=str(ROOT / ".git"), GIT_WORK_TREE=str(ROOT))
    return {
        "env": env,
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
                "denyRead": [*spelled([os.path.expanduser("~"), *hidden()]), *secrets],
                "allowRead": shown_to_a_node(cwd, rundir),
                "denyWrite": guarded,
                "allowWrite": spelled(granted("FACTORY_SANDBOX_WRITE")),
            },
            "network": {
                "allowedDomains": os.environ.get("FACTORY_NODE_DOMAINS", "").split(),
                "strictAllowlist": True,
            },
        },
    }


# ------------------------------------------------------------------------------- gate
GATE_DIR = ".gate"                  # in the holdout, so that no node can read it either
GATE_BIN = "/run/factory/bin"
RUNNERS_OWN = ("HOLDOUT_", "PROTECTED_OK", "RUNNER_GATE_EXIT")     # markers only the runner prints in a gate log


def remove(d: Path) -> None:
    """Delete what a gate left, whatever modes it left it in, and however deep."""
    try:
        for top, dirs, _ in os.walk(d):
            for n in dirs:
                p = os.path.join(top, n)
                if not os.path.islink(p):
                    os.chmod(p, 0o700)
        shutil.rmtree(d)
    except (OSError, RecursionError) as e:
        # Python stops where a path gets too long, and a test can nest directories past that.
        subprocess.run(["chmod", "-R", "u+rwX", str(d)], stderr=subprocess.DEVNULL)
        subprocess.run(["rm", "-rf", str(d)], stderr=subprocess.DEVNULL)
        if os.path.lexists(d):
            raise Refused(f"could not delete {d}, where the gate ran: {e}. Delete it by hand")


@contextlib.contextmanager
def private_dir():
    """A new folder for one gate, gone when it ends: all that anything in the jail can write."""
    base = holdout_dir() / GATE_DIR
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    for left in base.iterdir():              # a gate that was killed could not tidy up
        pid = left.name.partition("-")[0]
        try:
            os.kill(int(pid), 0)
        except (ProcessLookupError, ValueError):
            try:
                remove(left)
            except Refused as e:             # no reason to stop this gate: nothing in it sees that
                print(f"GATE_LEFTOVER {e}", flush=True)
        except PermissionError:
            pass
    own = Path(tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=base))
    try:
        yield own
    finally:
        remove(own)


def fresh_tree(tree: Path, dest: Path) -> None:
    """Copy what a commit of `tree` would hold: not what git ignores, so no `.env`, and no .git."""
    dest.mkdir()
    names = git_or_refuse("ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=tree)
    for name in dict.fromkeys(filter(None, names.split("\0"))):
        src, to = tree / name, dest / name
        if os.path.realpath(src.parent) != os.path.join(tree, os.path.dirname(name)).rstrip("/"):
            continue                         # reached through a link, so not a file of this tree
        try:
            mode = src.lstat().st_mode
        except FileNotFoundError:
            continue                         # deleted, not committed yet
        to.parent.mkdir(parents=True, exist_ok=True)
        if stat.S_ISLNK(mode):
            os.symlink(os.readlink(src), to)
        elif stat.S_ISREG(mode):
            shutil.copy2(src, to, follow_symlinks=False)
        elif stat.S_ISDIR(mode):
            to.mkdir(exist_ok=True)          # a submodule: empty, as in a new worktree
        else:
            raise Refused(f"{src} is not a file, a link or a directory")


def copy_cache(src: int, dest: Path) -> None:
    """Copy the open directory `src`, looking up every name in the directory that is open, and following no link.

    Another lap may be running, and its node can write this cache while it is copied. By path, a file that is
    looked at and then opened, or a directory above it, can be a link to the holdout by the time it is opened."""
    dest.mkdir()
    for name in os.listdir(src):
        fd = None
        try:
            mode = os.lstat(name, dir_fd=src).st_mode
            if stat.S_ISLNK(mode):
                os.symlink(os.readlink(name, dir_fd=src), dest / name)
            elif stat.S_ISDIR(mode):
                fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=src)
                copy_cache(fd, dest / name)
            elif stat.S_ISREG(mode):
                # O_NONBLOCK, or a pipe put there since would be waited for.
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src)
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    with open(fd, "rb", closefd=False) as f, open(dest / name, "xb") as t:
                        shutil.copyfileobj(f, t, 1 << 20)
                        t.flush()
                        shutil.copystat(fd, t.fileno())
        except FileNotFoundError:
            continue                         # a build of the other lap took it away
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EINVAL):
                raise Refused(f"{name!r} in a cache that FACTORY_SANDBOX_WRITE names became something else, such "
                              f"as a link, while it was copied for the gate, so nothing was run: {e.strerror}")
            raise
        finally:
            if fd is not None:
                os.close(fd)
    shutil.copystat(src, dest)               # last: a directory may be read-only


def gate_network() -> bool:
    said = os.environ.get("FACTORY_GATE_NETWORK", "").strip().lower()
    if said in ("1", "true", "yes", "on"):
        return True
    if said in ("", "0", "false", "no", "off"):
        return False
    raise Refused(f"FACTORY_GATE_NETWORK is {said!r}; it is 1 or 0")


def jail(tree: Path, own: Path) -> tuple[list[str], list[Mount]]:
    """The argv prefix that runs a command on a copy of `tree`, and what it can see.

    What the copy, the home and /tmp are given is in `own` and goes with it. Your home, your
    credentials, the repository's .git and the runner's .factory are not there at all.
    """
    for d in ("home", "tmp", "bin", "cache"):
        (own / d).mkdir()
    fresh_tree(tree, own / "tree")
    mounts: list[Mount] = [("rw", str(own / "home"), home()), ("rw", str(own / "tmp"), "/tmp"),
                           ("rw", str(own / "tree"), str(tree)), ("ro", str(own / "bin"), GATE_BIN)]
    for p in dict.fromkeys((sys.prefix, sys.base_prefix)):
        if not visible(p, []) and not within(home(), os.path.realpath(p)):
            mounts.append(("ro", p, p))
    mounts += [("ro", str(p), str(p)) for p in granted("FACTORY_GATE_READ")]
    for i, p in enumerate(granted("FACTORY_SANDBOX_WRITE")):
        # A copy, thrown away: in the real one the app could leave the holdout's inputs for the
        # next node, whose shell may write, and so read, the same directory.
        # The way to it may be a link of yours: `granted` has refused one that a node can change.
        top = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
        try:
            copy_cache(top, own / "cache" / str(i))
        finally:
            os.close(top)
        mounts.append(("rw", str(own / "cache" / str(i)), str(p)))

    # `python` in the gate is the one that runs the runner, wherever that comes from.
    exe = next((p for p in (sys.executable, os.path.realpath(sys.executable))
                if visible(p, mounts)), None)
    if not exe:
        raise Refused(f"the gate cannot be shown {sys.executable} without showing it your home. "
                      f"Run the factory with a system Python or one in a virtual environment")
    for n in ("python", "python3"):
        (own / "bin" / n).write_text(f'#!/bin/sh\nexec {shlex.quote(exe)} "$@"\n')
        (own / "bin" / n).chmod(0o755)

    mac = sys.platform == "darwin"
    names = {"LANG", "TZ", "TERM", "USER", "LOGNAME", *os.environ.get("FACTORY_GATE_ENV", "").split()}
    env = {k: v for k, v in os.environ.items() if k in names or k.startswith("LC_")}
    env.update(HOME=str(own / "home") if mac else home(), TMPDIR=str(own / "tmp") if mac else "/tmp",
               PATH=f"{own / 'bin' if mac else GATE_BIN}{os.pathsep}{safe_path()}",
               PYTHONIOENCODING="utf-8")
    argv = box(mounts, cwd=str(own / "tree" if mac else tree), network=gate_network(), hide=hidden())
    # In a file and not on a command line, because `ps` shows those to everybody.
    spec = own / "spec.json"
    spec.touch(mode=0o600)
    spec.write_text(json.dumps({"argv": argv, "env": env}), encoding="utf-8")
    return [sys.executable, "-I", str(ROOT / "factory/jail.py"), str(spec)], mounts


def beside_the_app(cmd: list[str]) -> list[str]:
    """Run the holdout where it can reach the app, which has no network but its own loopback.

    So the holdout goes in a network namespace of its own and the app's jail, started from in
    there, shares that one. The holdout keeps the disk and loses the internet with the app.
    """
    if gate_network() or sys.platform == "darwin":
        return cmd
    return [shutil.which("bwrap"), "--die-with-parent", "--dev-bind", "/", "/", "--unshare-net",
            "--", *cmd]


PROBE = """
import json, os, socket, sys
want = json.loads(sys.argv[1])
for p in want["hidden"]:
    try:
        seen = os.listdir(p) if os.path.isdir(p) else open(p, "rb").read(1)
    except OSError:
        seen = None
    if seen:
        sys.exit("the jail does not hide " + p)
try:
    open(want["mark"], "w").close()        # the caller looks whether this reached the real one
except OSError:
    pass
if want["offline"] and [n for _, n in socket.if_nameindex()] != ["lo"]:
    sys.exit("the jail has a network")
open("/".join([os.environ["HOME"], ".probe"]), "w").close()
os.remove("/".join([os.environ["HOME"], ".probe"]))
print("JAIL_OK")
"""


def gate(tree: Path, cmd: list[str]) -> int:
    """The full gate in the jail, then the holdout, which only this process can read."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))     # so that `own` is removed
    with private_dir() as own:
        return gate_in(own, tree, cmd)


def gate_in(own: Path, tree: Path, cmd: list[str]) -> int:
    network = gate_network()
    prefix, mounts = jail(tree, own)
    prefix_for_app = prefix
    if not network and sys.platform != "darwin":
        # The app shares the namespace `beside_the_app` makes, and that one is empty.
        spec = json.loads((own / "spec.json").read_text(encoding="utf-8"))
        at = spec["argv"].index("--unshare-all") + 1
        spec["argv"].insert(at, "--share-net")
        beside = own / "spec-app.json"
        beside.touch(mode=0o600)
        beside.write_text(json.dumps(spec), encoding="utf-8")
        prefix_for_app = [*prefix[:-1], str(beside)]

    # By where it is in the jail: a cache is a copy, so it comes from somewhere else.
    shown = [d for _, _, d in mounts if d not in (home(), "/tmp")]
    yours = [p for n in os.listdir(home()) for p in [os.path.join(home(), n)]
             if not any(within(p, d) or within(d, p) for d in (*shown, str(tree)))]
    mark = f"factory/.jail-{own.name}"
    want = {"hidden": [*map(str, hidden()), *yours], "mark": str(ROOT / mark),
            "offline": not network and sys.platform != "darwin"}
    # Through the longer way in, which has every part of the shorter one. `-I`, or it would import
    # the tree's own json.py, and the tree could answer for the jail.
    p = subprocess.run(beside_the_app([*prefix_for_app, "python", "-I", "-c", PROBE, json.dumps(want)]),
                       cwd=tree, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if p.returncode != 0 or "JAIL_OK" not in p.stdout:
        raise Refused(f"the jail does not work here, so nothing was run: "
                      f"{(p.stderr or p.stdout).strip()[-300:]}")
    if (ROOT / mark).exists():
        (ROOT / mark).unlink()
        raise Refused(f"the jail can write {ROOT / 'factory'}, so nothing was run")
    (own / "tree" / mark).unlink(missing_ok=True)

    exe = shutil.which(cmd[0], path=safe_path())
    if exe and cmd[0] not in ("python", "python3") and not visible(exe, mounts):
        raise Refused(f"the gate's command {cmd[0]} is {exe}, which the jail does not show. Add "
                      f"the directory it is installed in to FACTORY_GATE_READ in "
                      f"factory/config.sh, never your home")
    if network:
        print("GATE_NETWORK open: FACTORY_GATE_NETWORK is set, so code the builder wrote can "
              "reach the internet and this machine's services, and can send out what the "
              "holdout gives the app", flush=True)

    run = subprocess.Popen([*prefix, *cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace")
    named, line = False, "\n"
    for line in run.stdout:
        line = line.replace("\0", "")        # or a marker with a NUL in it passes the next line
        # The tree under test does not get to say what the holdout or the guard found.
        if not any(m in line for m in RUNNERS_OWN):
            print(line, end="", flush=True)
            named = named or line.startswith("GATE_FAILED: ")
    if not line.endswith("\n"):
        print(flush=True)                    # the runner's own markers start a line of their own
    # gate.sh reads the log and never sees an exit status, so a gate that printed its markers and
    # then died was green. It requires this line; what follows only names the step for a human.
    run.wait()
    print(f"RUNNER_GATE_EXIT={run.returncode}", flush=True)
    if run.returncode != 0:
        if not named:
            print(f"the gate's command exited {run.returncode} and named no step\n"
                  f"GATE_FAILED: exit_status", flush=True)
        return run.returncode

    h = holdout_dir()
    if not (h / "run.py").is_file():
        print(f"HOLDOUT_ABSENT no run.py in {h} - NOTHING above the independence line ran. "
              f"Every check in this gate is one the builder could read and iterate against.",
              flush=True)
        return 0

    # Only counts reach the gate log, because nodes read the gate log. The detail stays with
    # the scenarios, for a human.
    env = {**os.environ, "FACTORY_APP_JAIL": shlex.join(prefix_for_app),
           "FACTORY_APP_ROOT": str(own / "tree" if sys.platform == "darwin" else tree)}
    detail = h / "last-run.log"
    log = own / "holdout.log"       # this gate's own: another may be running, and its verdict is not ours
    with open(log, "w", encoding="utf-8") as f:
        try:
            rc = subprocess.run(beside_the_app([sys.executable, str(h / "run.py")]), cwd=h, env=env,
                                stdout=f, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                                timeout=300).returncode
        except subprocess.TimeoutExpired:
            rc = 124
    said = re.findall(r"^HOLDOUT_(PASSED|FAILED)((?: (?:scenarios|assertions|failures)=\d+)+)\s*$",
                      log.read_text(encoding="utf-8", errors="replace"), re.M)
    os.replace(log, detail)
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
    except (Refused, OSError, RecursionError) as e:      # a full disk is no more a pass than a leak is
        deep = ("a directory in the tree or in a cache that FACTORY_SANDBOX_WRITE names is nested too deep to be "
                "copied. Find it and delete it")
        print(f"HOLDOUT_REFUSED: {deep if isinstance(e, RecursionError) else e}")
        if argv[0] == "gate":
            print("GATE_FAILED: isolation")
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
