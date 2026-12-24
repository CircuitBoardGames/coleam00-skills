"""build-dark-factory: five small scripts that said "fine" or ran something they should not have.

Tickets CircuitBoardGames/coleam00-skills#38 (a file name reached `eval` in factory_notify), #51 (one slow mutated build
ended the whole mutation run in a traceback), #54 (a path with a space armed a cron job that could never run, and
--remove deleted other people's jobs), #56 (a line break in a front-matter value wrote a `state:` past the transition
table) and #32 (the runner's suite did not say that --repo runs that repo's code)."""
import json
import re
import shutil
import subprocess
import sys

import pytest
from test_holdout_isolation import FACTORY, HARNESS, TEMPLATES, repo  # noqa: F401

ISSUE = "issues/0001-widget.md"


# ------------------------------------------------------------------------- #38 factory_notify
def _notify(r, target, command):
    (r.root / "notify.sh").write_text('printf "%s\\n" "$1" > said; cat >> said\n')
    out = r.sh("bash", "-c", '. factory/config.sh; factory_notify "$1" "it broke"', "x", target,
               FACTORY_NOTIFY_CMD=command)[1]
    return out, (r.root / "said").read_text()


def test_a_target_is_an_argument_and_never_shell_text(repo):  # noqa: F811
    target = "issues/x;$(touch ran).md"
    out, said = _notify(repo, target, "bash notify.sh")
    assert not (repo.root / "ran").exists(), "the target's name was run as a command"
    assert "NOTIFIED" in out and said == f"{target}\n{target} needs a human: it broke\n", said


def test_the_command_is_still_shell__control(repo):  # noqa: F811
    """PASSES ON BASE: pipes, quotes and variables in FACTORY_NOTIFY_CMD keep working, with the target after it."""
    out, said = _notify(repo, "gh:pr:7", 'N="notify.sh"; tr a-z A-Z | bash "$N"')
    assert "NOTIFIED" in out and said == "gh:pr:7\nGH:PR:7 NEEDS A HUMAN: IT BROKE\n", said


# ----------------------------------------------------------------------- #51 mutations/run.py
def test_one_build_that_times_out_does_not_end_the_mutation_run(tmp_path):
    (tmp_path / "harness/mutations").mkdir(parents=True)
    (tmp_path / "app").mkdir()
    (tmp_path / "app/a.txt").write_text("one two\n")
    (tmp_path / "harness/ci.py").write_text(
        "import sys, time\ntext = open('app/a.txt').read()\n"
        "if 'SLOW' in text:\n    time.sleep(60)\n"
        "if 'BAD' in text:\n    sys.exit(print('GATE_FAILED: unit') or 1)\n")
    (tmp_path / "harness/mutations/defects.json").write_text(json.dumps({"defects": [
        {"id": "slow", "file": "app/a.txt", "find": "one", "replace": "SLOW", "why": "w"},
        {"id": "bad", "file": "app/a.txt", "find": "two", "replace": "BAD", "why": "w"}]}))
    text = (HARNESS / "mutations/run.py").read_text(encoding="utf-8")
    short = text.replace("TIMEOUT_S = 600", "TIMEOUT_S = 3").replace("timeout=600", "timeout=3")
    assert short != text
    (tmp_path / "harness/mutations/run.py").write_text(short)
    r = subprocess.run([sys.executable, "harness/mutations/run.py"], cwd=tmp_path, capture_output=True, text=True)
    out = r.stdout + r.stderr
    assert "Traceback" not in out and "TIMED_OUT     slow" in out and "CAUGHT        bad" in out, out
    # No verdict is not a catch: with a gate that slow every defect would be one.
    assert r.returncode == 1 and "MUTATIONS_TOTAL=2\nMUTATIONS_CAUGHT=1\n" in out, out


# --------------------------------------------------------------------- #54 install-trigger.sh
CRONTAB = """#!/bin/sh
case "$1" in
  -l) cat "$CRONTAB_FILE" ;;
  -) cat > "$CRONTAB_FILE.new"; mv "$CRONTAB_FILE.new" "$CRONTAB_FILE" ;;
esac
"""


@pytest.fixture
def cron(tmp_path, monkeypatch):
    """trigger(root, action) with a crontab that is a file."""
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "python").symlink_to(sys.executable)
    (shim / "crontab").write_text(CRONTAB)
    (shim / "crontab").chmod(0o755)
    tab = tmp_path / "tab"
    tab.write_text("")
    monkeypatch.setenv("PATH", f"{shim}:/usr/bin:/bin")
    monkeypatch.setenv("CRONTAB_FILE", str(tab))
    monkeypatch.setenv("FACTORY_AUTONOMY", "1")

    def trigger(root, action, **env):
        if not root.exists():
            shutil.copytree(FACTORY, root / "factory", ignore=shutil.ignore_patterns("__pycache__"))
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "factory/orchestrator.sh").write_text('echo "TICK in $PWD"\n')
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        r = subprocess.run(["bash", str(root / "factory/install-trigger.sh"), action], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout
    trigger.tab = tab
    return trigger


def test_the_cron_line_runs_from_a_path_the_shell_would_split(cron, tmp_path):
    root = tmp_path / "it's my repo 50%"
    cron(root, "--install")
    [line] = cron.tab.read_text().splitlines()
    # What cron does with it: the five fields come off, the command ends at a bare %, `\\%` is a percent sign.
    command = re.split(r"(?<!\\)%", line.split(None, 5)[5])[0]
    subprocess.run(["/bin/sh", "-c", command.replace("\\%", "%")], cwd=tmp_path, check=True)
    assert (root / "factory-orchestrator.log").read_text() == f"TICK in {root}\n", line
    assert "ARMED (cron)" in cron(root, "--status")
    cron(root, "--remove")
    assert cron.tab.read_text() == ""


def test_remove_deletes_the_line_this_script_wrote_and_no_other(cron, tmp_path):
    others = "0 1 * * * /opt/app-backup.sh\n0 2 * * * cd /srv/app && make  # app nightly\n"
    cron.tab.write_text(others)
    cron(tmp_path / "repo", "--install", FACTORY_TASK_NAME="app")
    assert len(cron.tab.read_text().splitlines()) == 3, cron.tab.read_text()
    cron(tmp_path / "repo", "--remove", FACTORY_TASK_NAME="app")
    assert cron.tab.read_text() == others


def test_an_entry_an_older_version_wrote_is_replaced__control(cron, tmp_path):
    """PASSES ON BASE: the unquoted line of before ends in the same tag, so --install does not arm a second one."""
    cron.tab.write_text("*/30 * * * * cd /srv/x && bash factory/orchestrator.sh >> /srv/x/l 2>&1  # dark-factory-x\n")
    cron(tmp_path / "x", "--install")
    [line] = cron.tab.read_text().splitlines()
    assert str(tmp_path / "x") in line, line


# -------------------------------------------------------------------------------- #56 state.py
@pytest.mark.parametrize("pair", ["priority=low\nstate: done", "title=x\nstate: done", "note=x\rstate: done",
                                  "note=x\u2028state: done", "title=a --- b", "priority=urgent"])
def test_a_value_that_is_not_one_line_of_front_matter_is_refused(repo, pair):  # noqa: F811
    before = (repo.root / ISSUE).read_text()
    rc, out = repo.sh("python", "factory/state.py", "set", ISSUE, pair)
    assert rc != 0 and "BAD_" in out, out
    assert (repo.root / ISSUE).read_text() == before


def test_an_ordinary_value_is_written__control(repo):  # noqa: F811
    """PASSES ON BASE: colons, quotes and accents are fine in a value."""
    rc, out = repo.sh("python", "factory/state.py", "set", ISSUE, "priority=low", "title=caf\u00e9: a - b")
    assert rc == 0 and "priority: low\n" in (repo.root / ISSUE).read_text(), out


# ------------------------------------------------------------------------- #32 _test_runner.py
def test_the_suite_says_whose_code_it_is_about_to_run():
    suite = TEMPLATES.parent / "scripts/_test_runner.py"
    r = subprocess.run([sys.executable, str(suite), "--repo", str(TEMPLATES / "runner"), "--only", "no-test-has-this"],
                       capture_output=True, text=True)
    said = f"RUNNING THE CODE IN {FACTORY} with your rights"
    assert said in r.stdout and r.stdout.index(said) < r.stdout.index("fixture built"), r.stdout + r.stderr
