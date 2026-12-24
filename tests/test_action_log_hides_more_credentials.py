"""hooks/post_tool_use_log.py masks a credential in the shapes its docstring names, and masks the secret, not the word
before it."""
import importlib.util
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/post_tool_use_log.py"
_spec = importlib.util.spec_from_file_location("post_tool_use_log_more", HOOK)
log = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(log)


def summary(command):
    return log.summarize({"tool_name": "Bash", "tool_input": {"command": command}})["summary"]


@pytest.mark.parametrize("command, kept", [
    ("KEY=HUNTER2222 cmd", " cmd"),
    ("DB_PASS=HUNTER2222 cmd", "DB_PASS="),
    ("export DB_PASS='HUNTER2222 x' && ls", " && ls"),
    ("MYSQL_PWD=HUNTER2222 mysql", " mysql"),
    ('curl -d "{\\"password\\": \\"HUNTER2222\\"}" x.com', '}" x.com'),
    ('curl -H "Authorization: ApiKey HUNTER2222" x.com', '" x.com'),
    ("curl -H 'Authorization: Bot HUNTER2222' x.com", "' x.com"),
    ('curl -d "{\\"Authorization\\": \\"Bot HUNTER2222\\"}" x.com', '" x.com'),
    ("curl 'https://x.com/?a=1&key=HUNTER2222&b=2'", "&b=2'"),
])
def test_a_credential_is_masked_and_the_rest_kept(command, kept):
    text = summary(command)
    assert "HUNTER" not in text and "[redacted]" in text and kept in text


def test_the_name_of_a_variable_after_an_unknown_scheme_stays_readable():
    """PASSES ON BASE: main does not mask it; 34e53feae4 did."""
    command = 'curl -H "Authorization: Bot $BOT_TOKEN" x.com'
    assert summary(command) == command


@pytest.mark.parametrize("command", [
    "OLDPWD=/tmp PWD=/x ls", "COMPASS=1 MONKEY=2 make", 'KEY="$K" cmd', 'curl -H "Authorization: Bearer $T" x.com',
    'curl -d "{\\"password\\": \\"$P\\"}" x.com', "curl 'https://x.com/?key=$K'",
])
def test_ordinary_variables_are_logged_as_typed__control(command):
    assert summary(command) == command
