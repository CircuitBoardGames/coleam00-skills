"""build-dark-factory's harness driver `appproc.HttpApp` against a server that talks a lot.

Ticket CircuitBoardGames/coleam00-skills#50: the server's stdout and stderr went to a pipe nothing read while
the journey ran, so a server that logged more than one pipe buffer (64 KB on Linux) blocked inside `write()` and
stopped answering. These start a real server on loopback; `boot_timeout_s` and the request count keep a
regression to a failure within seconds instead of a hang."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1] / ".claude/skills/build-dark-factory/templates/harness"
_spec = importlib.util.spec_from_file_location("bdf_appproc", HARNESS / "appproc.py")
appproc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(appproc)

# Writes BOOT_KB kilobytes to stdout before it binds, then one ~1 KB access-log line to stderr per request:
# the shape of a bundler's boot banner followed by a dev server's request log.
SERVER = r'''
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port, boot_kb = int(sys.argv[1]), int(sys.argv[2])
for i in range(boot_kb):
    print(f"boot {i:06d} " + "x" * 1012, flush=True)
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"status": "ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, fmt, *args):
        sys.stderr.write("access " + (fmt % args) + " " + "y" * 1000 + "\n")
        sys.stderr.flush()
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def _app(tmp_path, body=SERVER, boot_kb=0, boot_timeout_s=10):
    script = tmp_path / "server.py"
    script.write_text(body, encoding="utf-8")
    return appproc.HttpApp({"http": {"start": f"{sys.executable} {script} {{port}} {boot_kb}",
                                     "health_path": "/health", "health_contains": "ok",
                                     "boot_timeout_s": boot_timeout_s}})


@pytest.fixture
def reap(tmp_path, monkeypatch):
    """Kill whatever server a failing test left behind; a leaked one would outlive the run. Its output file goes
    in the test's own directory, which pytest cleans up, so a teardown that forgets it leaves nothing in /tmp."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    apps = []
    yield apps.append
    for app in apps:
        if app.proc and app.proc.poll() is None:
            app.proc.kill()
            app.proc.wait()


def test_a_server_that_logs_a_megabyte_while_booting_still_becomes_healthy(tmp_path, reap):
    """Before the fix: blocked in write() at ~64 KB, never bound its port, AppDidNotStart after boot_timeout_s."""
    app = _app(tmp_path, boot_kb=1024)
    reap(app)
    with app:
        assert app.get("/health")[0] == 200
        assert app.log_path.stat().st_size > 1024 * 1024    # all of it reached the file


def test_a_server_that_logs_every_request_keeps_answering_through_the_journey(tmp_path, reap):
    """Before the fix: the access log filled the pipe after ~60 requests and the next GET timed out after 15 s."""
    app = _app(tmp_path)
    reap(app)
    with app:
        for _ in range(150):                      # ~150 KB of stderr, more than two pipe buffers
            assert app.get("/health")[0] == 200


def test_a_server_that_dies_before_answering_still_reports_the_tail_of_its_output(tmp_path, reap):
    """The early-exit message read the pipe; it now reads the file, and must still carry the cause."""
    app = _app(tmp_path, body="import sys\nprint('z' * 200000)\nsys.exit('the port is already taken')\n")
    reap(app)
    with pytest.raises(appproc.AppDidNotStart) as e:
        app.__enter__()
    assert "exited with 1" in str(e.value)
    assert "the port is already taken" in str(e.value)


def test_a_server_that_never_becomes_healthy_is_torn_down_and_its_log_removed(tmp_path, reap):
    """`with` never calls __exit__ when __enter__ raises: the server outlived the gate, holding its port."""
    app = _app(tmp_path, body="import time\nprint('listening soon', flush=True)\ntime.sleep(600)\n",
               boot_timeout_s=1)
    reap(app)
    with pytest.raises(appproc.AppDidNotStart, match="never became healthy"):
        with app:
            pass
    assert app.proc.poll() is not None, "the never-healthy server was left running"
    assert app.log_path is None


def test_teardown_removes_the_output_file(tmp_path, reap):
    app = _app(tmp_path)
    reap(app)
    with app:
        log = app.log_path
        assert log is not None and log.exists()
        assert log.parent == tmp_path             # the `reap` fixture's doing, not the driver's
    assert not log.exists()
    assert app.proc.poll() is not None


def test_an_unusable_temp_directory_is_an_app_that_did_not_start(tmp_path, monkeypatch):
    """Before the fix: the raw OSError from tempfile, which no caller of the driver expects."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "missing"))
    app = _app(tmp_path)
    with pytest.raises(appproc.AppDidNotStart, match="temp file for the server's output"):
        app.__enter__()
    assert app.proc is None


def test_the_gate_names_the_rung_when_the_app_does_not_start(tmp_path):
    """Before the fix: ci.py ended in a traceback, with no GATE_FAILED line for the runner to name."""
    shutil.copytree(HARNESS, tmp_path / "harness")
    (tmp_path / "server.py").write_text("import sys\nsys.exit('the port is already taken')\n", encoding="utf-8")
    (tmp_path / "harness/harness.config.json").write_text(json.dumps(
        {"driver": "http", "http": {"start": f"{sys.executable} server.py"}}), encoding="utf-8")
    r = subprocess.run([sys.executable, "harness/ci.py"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and r.stdout.endswith("GATE_FAILED: app\n"), r.stdout + r.stderr
    assert "the port is already taken" in r.stdout and "Traceback" not in r.stderr


MISSING = "no-such-program-of-the-harness-tests"


@pytest.mark.parametrize("cfg", [
    {"driver": "http", "http": {"start": MISSING + " {port}"}},
    {"driver": "cli", "cli": {"invoke": MISSING + " {args}"}},
    {"driver": "library", "library": {"import_check": MISSING}},
], ids=lambda c: c["driver"])
def test_a_command_that_names_a_missing_program_is_an_app_that_did_not_start(tmp_path, reap, cfg):
    """Before the fix: the raw FileNotFoundError from subprocess."""
    with pytest.raises(appproc.AppDidNotStart, match=MISSING):
        appproc.make_driver(cfg).__enter__()
    assert not list(tmp_path.glob("app-*.log"))


def test_a_smoke_call_that_times_out_is_an_app_that_did_not_start(tmp_path, monkeypatch):
    """Before the fix: the raw TimeoutExpired. The driver's 60 s are cut to 1 s here."""
    monkeypatch.setattr(appproc.CliApp.run, "__defaults__", ("", "", 1))
    (tmp_path / "slow.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    app = appproc.CliApp({"cli": {"invoke": f"{sys.executable} {tmp_path / 'slow.py'} {{args}}"}})
    with pytest.raises(appproc.AppDidNotStart, match="timed out after 1 seconds"):
        app.__enter__()


def _gate(tmp_path, config, e2e=None, **env):
    shutil.copytree(HARNESS, tmp_path / "harness")
    (tmp_path / "harness/harness.config.json").write_text(json.dumps(config), encoding="utf-8")
    if e2e:
        (tmp_path / "harness/e2e.py").write_text(e2e, encoding="utf-8")
    return subprocess.run([sys.executable, "harness/ci.py"], cwd=tmp_path, capture_output=True, text=True,
                          timeout=60, env={**os.environ, **env})


@pytest.mark.parametrize("cfg", [
    {"driver": "http", "http": {"start": MISSING + " {port}"}},
    {"driver": "cli", "cli": {"invoke": MISSING + " {args}"}},
], ids=lambda c: c["driver"])
def test_the_gate_names_the_rung_when_the_configured_program_is_missing(tmp_path, cfg):
    r = _gate(tmp_path, cfg)
    assert r.returncode == 1 and r.stdout.endswith("GATE_FAILED: app\n"), r.stdout + r.stderr
    assert MISSING in r.stdout and "Traceback" not in r.stderr


@pytest.mark.parametrize("body, says", [
    ("    from appproc import AppDidNotStart\n    raise AppDidNotStart('the second instance')\n",
     "the second instance"),
    ("    app.run('slow.py', timeout=1)\n", "timed out after 1 seconds"),
], ids=["second-instance", "slow-command"])
def test_a_failure_inside_the_journey_is_named_e2e_and_not_app(tmp_path, body, says):
    """Before the fix: `app` although APP_STARTED was printed, and a traceback for the command."""
    (tmp_path / "slow.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    r = _gate(tmp_path, {"driver": "cli", "cli": {"invoke": f"{sys.executable} {{args}}"}},
              e2e="def run_e2e(app):\n" + body)
    assert "APP_STARTED" in r.stdout and says in r.stdout, r.stdout + r.stderr
    assert "in run_e2e\n" in r.stdout, r.stdout                   # which step of the journey it was
    assert r.returncode == 1 and r.stdout.endswith("GATE_FAILED: e2e\n"), r.stdout + r.stderr


def test_output_the_console_cannot_encode_does_not_hide_the_failed_rung(tmp_path):
    """Before the fix: UnicodeEncodeError and no GATE_FAILED line, as on a Windows console."""
    (tmp_path / "server.py").write_text(
        "import sys\nsys.stdout.buffer.write('\\u2717 no port'.encode())\nsys.exit(1)\n", encoding="utf-8")
    r = _gate(tmp_path, {"driver": "http", "http": {"start": f"{sys.executable} server.py"}},
              PYTHONIOENCODING="cp1252")
    assert r.returncode == 1 and r.stdout.endswith("GATE_FAILED: app\n"), r.stdout + r.stderr
    assert r"\u2717 no port" in r.stdout
