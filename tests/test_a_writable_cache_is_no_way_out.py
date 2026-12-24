"""build-dark-factory: a cache that nodes may write leads neither to the runner's python nor to the holdout.

Ticket CircuitBoardGames/coleam00-skills#77. The check that nothing the runner starts lies where a node can write looked at
the PATH of the shell it ran in: a cron lap with a short one accepted ~/.cargo, a node put a `python` into ~/.cargo/bin,
and the next lap by hand ran it. And the gate copied a cache by path, so a node of a second lap could swap a file for a
link to the holdout between the look and the copy. Every home, key and token here is made up."""
import os
import socket
import sys

import pytest
from test_holdout_isolation import TOKEN, _bwrap, needs_bwrap, repo  # noqa: F401
from test_node_home_and_runner_python import TOOL, _settings, at_home  # noqa: F401


# ------------------------------------------------------------------ point 1: the PATH of another shell
@needs_bwrap
def test_what_a_cron_lap_let_a_node_plant_is_not_run_by_the_lap_by_hand(at_home):  # noqa: F811
    r, mark, bin_ = at_home, at_home.home / "leak", at_home.home / ".cargo/bin"
    bin_.mkdir(parents=True)
    tool = TOOL.format(holdout=r.holdout, mark=mark, exe=sys.executable)
    env = {"FACTORY_SANDBOX_WRITE": "~/.cargo", "FACTORY_GATE_READ": "", "FACTORY_VALIDATE_QUICK": "true",
           "NODE_EVIL": f"open({str(bin_ / 'python')!r}, 'w').write({tool!r}); os.chmod({str(bin_ / 'python')!r}, 0o755)"}
    cron = f"{r.agent.parent}{os.pathsep}{os.environ['PATH']}"
    rc, out = r.flow("implement-issue", "issues/0001-widget.md", PATH=cron, **env)
    by_hand = r.flow("triage", "issues/0002-widget.md", PATH=f"{bin_}{os.pathsep}{cron}", **env)[1]
    assert not mark.exists(), "the planted python ran, and read the holdout: " + by_hand
    assert rc == 3 and f"FACTORY_SANDBOX_WRITE names {r.home}/.cargo" in out and f"{bin_}" in out, out
    assert not r.node_log.exists(), "a node ran with that grant"


def _write(r, name, text=""):
    (r.home / name).parent.mkdir(parents=True, exist_ok=True)
    (r.home / name).write_text(text)


@needs_bwrap
@pytest.mark.parametrize("grant, files, says", [
    (".cargo", {}, ".cargo/bin"),                              # not there yet: a node can make it
    (".cargo/bin", {}, ".cargo/bin"),
    ("go", {"go/pkg/mod/x": ""}, "go/bin"),
    (".local/share", {}, ".local/share/pnpm"),
    (".nvm", {".nvm/versions/node/v24.0.0/bin/node": ""}, ".nvm/versions/node/v24.0.0/bin"),
    ("w", {".bashrc": 'export PATH="/opt/x:$HOME/w/cmd:$PATH"\n'}, "w/cmd"),
    ("w", {".zshrc": "path+=(~/w/cmd)\n"}, "w/cmd"),
    ("w", {".config/fish/config.fish": "fish_add_path ~/w/cmd\n"}, "w/cmd"),
    ("w", {".profile": '. "$HOME/w/env"\n'}, "w/env"),
    ("w", {".bashrc": '[ -s ~/w/nvm.sh ] && \\. ~/w/nvm.sh\n'}, "w/nvm.sh"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_a_grant_is_refused_for_what_your_other_shells_run(at_home, grant, files, says):  # noqa: F811
    r = at_home
    (r.home / grant).mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        _write(r, name, text)
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE=f"~/{grant}")
    assert f"FACTORY_SANDBOX_WRITE names {r.home}/{grant}" in said and f"{r.home}/{says}" in said, said


@needs_bwrap
def test_an_ordinary_cache_and_a_build_directory_are_still_granted__control(at_home):  # noqa: F811
    """PASSES ON BASE: a rule against every `bin` and every executable would refuse all of these."""
    r = at_home
    for name in (".npm/_npx/1/node_modules/.bin/tsc", ".cargo/registry/src/i/c-1/bin/x.sh", "go/pkg/mod/a@v1/bin/x",
                 ".cache/pre-commit/r/py_env/bin/python", "build/bin/app", "build/run", ".yarn/berry/cache/x",
                 ".nvm/.cache/x", ".gradle/caches/x"):
        _write(r, name, "#!/bin/sh\n")
        (r.home / name).chmod(0o755)
    _write(r, ".bashrc", "# export PATH=$HOME/build:$PATH\nexport npm_config_cache=$HOME/.npm\n"
                         "export GOMODCACHE=$HOME/go/pkg/mod\nexport PATH=$HOME/.cargo/bin:$PATH:$HOME/build-beside\n")
    grants = [".npm", ".cargo/registry", "go/pkg/mod", ".cache/pre-commit", "build", ".yarn/berry/cache", ".nvm/.cache",
              ".gradle/caches"]
    said = _settings(r, r.tree(), FACTORY_SANDBOX_WRITE=" ".join(f"~/{g}" for g in grants))
    assert "sandbox" in said, said


# ------------------------------------------------------------------ point 2: a second lap during the copy
# Python tells an audit hook of every open before it happens, so the swap comes at the worst moment every time.
SWAP = """
import os, sys
cache, name, target = sys.argv[1:4]
at = os.path.join(cache, name)
done = []
def hook(event, args):
    if event in ("open", "os.scandir") and not done and str(args[0]) in (at, name):
        done.append(1)
        os.rename(at, at + ".was")
        os.symlink(target, at)
sys.addaudithook(hook)
sys.path.insert(0, "factory")
sys.argv = ["isolation.py"]
import isolation
rc = isolation.main(["gate", ".", "--", "python", "harness/ci.py"])
print("SWAPPED", len(done))
sys.exit(rc)
"""
SHOW = "import os\nfor d, _, fs in os.walk(os.path.expanduser('~/cache')):\n" \
       "    for f in fs:\n        print('CACHE', f, open(os.path.join(d, f)).read())\n"


def _swap(r, name, target):
    (r.root / "harness/ci.py").write_text(SHOW)
    return r.sh(sys.executable, "-c", SWAP, str(r.home / "cache"), name, str(target))


@needs_bwrap
@pytest.mark.parametrize("name, target", [("crate", "run.py"), ("sub", "more")], ids=["a-file", "a-directory"])
def test_a_name_that_becomes_a_link_during_the_copy_is_not_followed(at_home, name, target):  # noqa: F811
    r = at_home
    _write(r, "cache/sub/inner", "cached")
    _write(r, "elsewhere/holdout/more/table", TOKEN)
    rc, out = _swap(r, name, r.holdout / target)
    assert "SWAPPED 1" in out, "the swap did not happen, so nothing was tested: " + out
    assert TOKEN not in out, "the gate's code read the holdout: " + out
    assert rc == 1 and "became something else" in out and "GATE_FAILED: isolation" in out and "CACHE" not in out, out


@needs_bwrap
def test_a_file_the_other_lap_deletes_during_the_copy_stops_no_gate(at_home):  # noqa: F811
    r = at_home
    _write(r, "cache/kept", "kept")
    (r.root / "harness/ci.py").write_text(SHOW)
    gone = SWAP.replace("os.symlink(target, at)", "os.remove(at + '.was')")
    rc, out = r.sh(sys.executable, "-c", gone, str(r.home / "cache"), "crate", "-")
    assert rc == 0 and "SWAPPED 1" in out and "CACHE kept kept" in out, out


@needs_bwrap
def test_a_pipe_in_a_cache_stops_no_gate(at_home):  # noqa: F811
    r = at_home
    os.mkfifo(r.home / "cache/pipe")
    (r.root / "harness/ci.py").write_text(SHOW)
    rc, out = r.isolation("gate", ".", "--", "python", "harness/ci.py")
    assert rc == 0 and "CACHE crate cached" in out, out


@needs_bwrap
def test_the_copy_is_the_cache_as_it_was__control(at_home):  # noqa: F811
    """PASSES ON BASE: modes, times and links, a read-only directory as Go leaves them, and no socket."""
    r = at_home
    cache = r.home / "cache"
    _write(r, "cache/ro/tool", "#!/bin/sh\necho RAN\n")
    (cache / "ro/tool").chmod(0o555)
    os.utime(cache / "ro/tool", (1_000_000, 1_000_000))
    (cache / "link").symlink_to("ro/tool")
    (cache / "dangling").symlink_to("nowhere")
    (cache / "ro").chmod(0o555)
    s = socket.socket(socket.AF_UNIX)
    here = os.getcwd()
    os.chdir(cache)                       # a socket's path may not be long
    s.bind("sock")
    os.chdir(here)
    (r.root / "harness/ci.py").write_text(
        "import os, subprocess\nos.chdir(os.path.expanduser('~/cache'))\nprint(sorted(os.listdir('.')))\n"
        "print(oct(os.stat('ro').st_mode), int(os.stat('ro/tool').st_mtime), os.readlink('link'), os.readlink('dangling'))\n"
        "print(subprocess.run(['./link'], capture_output=True, text=True).stdout)\n")
    try:
        rc, out = r.isolation("gate", ".", "--", "python", "harness/ci.py")
    finally:
        s.close()
        (cache / "ro").chmod(0o755)
    assert rc == 0 and "['crate', 'dangling', 'link', 'ro']" in out, out
    assert "0o40555 1000000 ro/tool nowhere" in out and "RAN" in out, out
