"""hooks/post_tool_use_log.py masks credentials before it writes a line, and keeps its log out of git."""
import importlib.util
import io
import json
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/post_tool_use_log.py"


@pytest.fixture
def hook():
    spec = importlib.util.spec_from_file_location("post_tool_use_log", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def summary(hook, command):
    return hook.summarize({"tool_name": "Bash", "tool_input": {"command": command}})["summary"]


def run(hook, monkeypatch, cwd, command):
    payload = {"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    with pytest.raises(SystemExit) as stop:
        hook.main()
    assert stop.value.code == 0
    return (cwd / "logs/agent-actions.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("command, kept", [
    ("git push https://bot:s3cr3tvalue@git.example.com/a.git", "@git.example.com/a.git"),
    ("git clone https://s3cr3tvalue@git.example.com/a.git", "@git.example.com/a.git"),
    ("psql postgres://app:s3cr3tvalue@db/main", "postgres://app:"),
    ("curl -H 'Authorization: Bearer s3cr3tvalue' example.com", "example.com"),
    ("curl -H 'Authorization: token s3cr3tvalue' example.com", "example.com"),
    ("curl -H 'X-Api-Key: s3cr3tvalue' example.com", "example.com"),
    ("curl -u bot:s3cr3tvalue example.com", "curl -u bot:"),
    ("GH_TOKEN=s3cr3tvalue gh pr list", "gh pr list"),
    ("export DB_PASSWORD='s3cr3tvalue with space'", "export DB_PASSWORD="),
    ("tool --password s3cr3tvalue --verbose", "--verbose"),
    ("curl -d '{\"client_secret\": \"s3cr3tvalue\"}' example.com", "client_secret"),
    ("echo ghp_s3cr3tvalue0123456789abcd", "echo "),
])
def test_a_credential_in_a_command_is_masked(hook, command, kept):
    text = summary(hook, command)
    assert "s3cr3tvalue" not in text and "[redacted]" in text and kept in text


def test_a_credential_is_masked_before_the_line_is_cut(hook):
    """A URL cut in half has no @ left, so masking after the cut would miss it."""
    text = summary(hook, "echo " + "x" * 260 + " https://bot:s3cr3tvalue" + "y" * 60 + "@git.example.com")
    assert "s3cr3t" not in text


@pytest.mark.parametrize("command", [
    "git push https://git.example.com/a.git",
    "git clone ssh://git@git.example.com:2222/a.git",
    "curl -H \"Authorization: Bearer $TOKEN\" https://example.com:8080/a@2x.png",
    "GH_TOKEN=$OTHER gh pr list",
    "docker login --password-stdin",
    "python train.py --max_tokens=100 --tokenizer=bert",
    "grep -rn 'def token' src",
])
def test_a_command_without_a_credential_is_logged_as_typed__control(hook, command):
    assert summary(hook, command) == command


def test_the_full_payload_is_masked_too(hook, monkeypatch, tmp_path):
    hook.FULL_PAYLOAD = True
    line = run(hook, monkeypatch, tmp_path, "GH_TOKEN=s3cr3tvalue gh pr list")
    assert "s3cr3tvalue" not in line
    assert json.loads(line)["tool_input"]["command"] == "GH_TOKEN=[redacted] gh pr list"


def test_git_does_not_see_the_log(hook, monkeypatch, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    run(hook, monkeypatch, tmp_path, "ls")
    status = subprocess.run(["git", "-C", str(tmp_path), "status", "--porcelain", "-uall"],
                            capture_output=True, text=True, check=True).stdout
    assert status == ""


def test_the_projects_own_files_are_left_alone__control(hook, monkeypatch, tmp_path):
    """A .gitignore already in logs/ is not touched, and a log in the project root does not create one there."""
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs/.gitignore").write_text("mine\n")
    run(hook, monkeypatch, tmp_path, "ls")
    assert (tmp_path / "logs/.gitignore").read_text() == "mine\n"

    root = tmp_path / "root"
    root.mkdir()
    hook.LOG_PATH = Path("actions.jsonl")
    with pytest.raises(FileNotFoundError):
        run(hook, monkeypatch, root, "ls")
    assert (root / "actions.jsonl").exists() and not (root / ".gitignore").exists()
