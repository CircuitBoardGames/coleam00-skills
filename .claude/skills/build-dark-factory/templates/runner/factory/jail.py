"""A place to run code a model may have written: what it needs is there, and nothing else is.

    python factory/jail.py <spec.json> <cmd...>     used by isolation.py, not by hand

Two callers: `isolation.py` for the gate and the app under the holdout, `safegit.py` for the
runner's git. Both name what goes IN. The first version showed the jail the whole disk and
hid the holdout, so a test the builder wrote could read ~/.ssh and post it.

THE ENVIRONMENT IS REPLACED BEFORE THE JAIL STARTS, not by the jail. `bwrap --clearenv` clears
what the program inherits and leaves the old block in bwrap's own memory, and bwrap is process
1 in there: `cat /proc/1/environ` printed every token. Measured.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

# The system, read-only. Of /etc only what programs look up by name: the rest of it is where
# this machine's services keep their credentials. Anything else is FACTORY_GATE_READ.
SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/nix/store", "/gnu/store",
          *("/etc/" + n for n in (
              "alternatives", "ca-certificates", "debian_version", "fonts", "group", "host.conf",
              "hosts", "ld.so.cache", "ld.so.conf", "ld.so.conf.d", "localtime", "mime.types",
              "nsswitch.conf", "os-release", "passwd", "pki", "protocols", "services", "ssl",
              "terminfo", "timezone"))]

ROOT = Path(os.path.realpath(__file__)).parent.parent
Mount = tuple[str, str, str]        # ("ro" | "rw" | "tmpfs", source, where it appears)


class Refused(Exception):
    pass


def within(inner, outer) -> bool:
    inner, outer = Path(inner), Path(outer)
    return inner == outer or outer in inner.parents


def home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def holdout_dir() -> Path:
    raw = os.environ.get("FACTORY_HOLDOUT_DIR", "").strip()
    if not raw:
        raise Refused("FACTORY_HOLDOUT_DIR is empty")
    return Path(os.path.abspath(ROOT / os.path.expanduser(raw)))


def hidden() -> list[Path]:
    """What no model-written code may read: the holdout, and the agent's own transcripts.

    The transcripts because a holdout drafted in a Claude Code session is in that session's
    log, word for word, under a directory every later node could open.
    """
    cfg = Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
    paths = [cfg / n for n in ("projects", "file-history", "history.jsonl")]
    if os.environ.get("FACTORY_HOLDOUT_DIR", "").strip():
        paths.insert(0, holdout_dir())
    return list(dict.fromkeys(p for q in paths for p in (q, Path(os.path.realpath(q)))))


def safe_path() -> str:
    """PATH without its relative entries, which name a directory in whatever tree is current."""
    return os.pathsep.join(p for p in os.environ.get("PATH", os.defpath).split(os.pathsep)
                           if os.path.isabs(p))


def visible(path: str, mounts: list[Mount]) -> bool:
    """Is `path`, and what it links to, there in the jail? Its home and /tmp start empty."""
    shown = [*SYSTEM, *(dest for mode, _, dest in mounts
                        if mode != "tmpfs" and dest not in (home(), "/tmp"))]
    return all(any(within(p, s) for s in shown) for p in (path, os.path.realpath(path)))


def box(mounts: list[Mount], *, cwd: str, network: bool = False, hide=()) -> list[str]:
    """The argv prefix that runs a command with only SYSTEM and `mounts` on its disk."""
    if sys.platform == "darwin":
        def sub(paths):
            return " ".join(f"(subpath {json.dumps(os.path.realpath(p))})" for p in paths)
        # The last rule that matches wins. sandbox-exec cannot move a path or give a process
        # its own loopback, so macOS denies the places where people keep things instead.
        ro = [s for m, s, _ in mounts if m == "ro"]
        rw = [s for m, s, _ in mounts if m == "rw"]
        rules = (f"(version 1)(allow default)(deny file-write*)(allow file-write* {sub(['/dev'])})"
                 f"(deny file-read-data {sub([home(), '/Users', '/Volumes', '/tmp', '/var/folders'])})")
        if ro:
            rules += f"(allow file-read-data {sub(ro)})"
        if hide:
            rules += f"(deny file-read* file-write* {sub(hide)})"
        rules += f"(allow file-read* file-write* {sub(rw)})"
        kept = [s for m, s, _ in mounts if m == "ro" and any(within(s, w) for w in rw)]
        if kept:
            rules += f"(deny file-write* {sub(kept)})"
        if not network:
            rules += ('(deny network*)(allow network* (local ip "localhost:*"))'
                      '(allow network* (remote ip "localhost:*"))')
        return ["/usr/bin/sandbox-exec", "-p", rules]

    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise Refused("bubblewrap (`bwrap`) is not installed, so nothing here can be run away "
                      "from the holdout. Claude Code's sandbox needs it too: "
                      "sudo apt-get install bubblewrap socat")
    argv = [bwrap, "--die-with-parent", "--new-session", "--unshare-all"]
    if network:
        argv += ["--share-net", "--ro-bind-try", os.path.realpath("/etc/resolv.conf"),
                 "/etc/resolv.conf"]
    for p in SYSTEM:
        if os.path.islink(p) and not p.startswith("/etc/"):
            argv += ["--symlink", os.readlink(p), p]
        else:
            argv += ["--ro-bind-try", p, p]
    argv += ["--proc", "/proc", "--dev", "/dev"]
    for mode, src, dest in mounts:
        argv += ["--tmpfs", dest] if mode == "tmpfs" else \
                ["--ro-bind" if mode == "ro" else "--bind", src, dest]
    for p in hide:                               # last, so nothing above uncovers it
        real = os.path.realpath(p)
        if os.path.exists(real) and any(m != "tmpfs" and s == d and within(real, d)
                                        for m, s, d in mounts):
            argv += ["--tmpfs", real] if os.path.isdir(real) else ["--ro-bind", "/dev/null", real]
    return [*argv, "--chdir", cwd, "--"]


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    spec = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    os.execve(spec["argv"][0], [*spec["argv"], *argv[1:]], spec["env"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
