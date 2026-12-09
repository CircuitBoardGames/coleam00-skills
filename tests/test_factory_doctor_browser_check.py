"""build-dark-factory's factory_doctor never runs the browser check it reads from the audited repo.

Ticket CircuitBoardGames/coleam00-skills#24: check_browser_available() shlex-split the repo's
harness/harness.config.json `browser.install_check` and ran it. guard.py does not protect that file, so
whatever an agent-authored change put there ran as the operator on the next doctor run. The doctor may
look the program up on PATH; it must not execute it."""
import importlib.util
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/scripts"
_spec = importlib.util.spec_from_file_location("bdf_factory_doctor", SCRIPTS / "factory_doctor.py")
doctor = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = doctor          # dataclasses resolves the module's annotations through it
_spec.loader.exec_module(doctor)


def _browser_findings(repo, install_check):
    (repo / "harness").mkdir()
    (repo / "harness" / "harness.config.json").write_text(
        json.dumps({"browser": {"install_check": install_check}}), encoding="utf-8")
    rep = doctor.Report()
    doctor.check_browser_available(repo, rep)
    return [f for f in rep.findings if f.check == "browser"]


def test_the_declared_browser_check_is_never_executed(tmp_path):
    marker = tmp_path / "ran"
    probe = tmp_path / "probe.py"
    probe.write_text(f"open({str(marker)!r}, 'w').write('x')\n", encoding="utf-8")
    found = _browser_findings(tmp_path, f"{sys.executable} {probe}")
    assert not marker.exists(), "factory_doctor executed a command read from the audited repo"
    assert [f.level for f in found] == [doctor.OK], found


def test_a_browser_program_missing_from_path_still_fails__control(tmp_path):
    """PASSES ON BASE: the PATH lookup that reports a missing browser is kept unchanged by the fix."""
    found = _browser_findings(tmp_path, "no-such-browser-binary-for-this-test --version")
    assert [f.level for f in found] == [doctor.FAIL], found


def test_git_does_not_run_the_audited_repos_fsmonitor(tmp_path):
    """The doctor's git calls ignore a core.fsmonitor program set in the audited repo's config."""
    import subprocess
    marker = tmp_path / "ran"
    hook = tmp_path / "fsmon.sh"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
    hook.chmod(0o755)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "f").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "core.fsmonitor", str(hook)], check=True)
    doctor.git(repo, "ls-files")
    doctor.git(repo, "check-ignore", "-q", "f")
    assert not marker.exists(), "factory_doctor.git() ran the audited repo's core.fsmonitor program"
