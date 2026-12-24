"""hooks/stop_tests_must_pass.py: a suite that is green because a test went away is refused, and the tests it runs do not
get the credentials in the environment."""
import importlib.util
import io
import json
import sys
import tempfile
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/stop_tests_must_pass.py"
# Red while any test file under tests/ says "fail". It prints the variables it was given.
SUITE = """import os, pathlib, sys
print("GOT", os.environ.get("GH_TOKEN"), os.environ.get("DB_PASSWORD"), os.environ.get("PLAIN"))
sys.exit(any("fail" in p.read_text() for p in pathlib.Path("tests").glob("test_*.py")))
"""


@pytest.fixture
def hook(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("stop_tests_must_pass", HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    snapshots = tmp_path / "tmp"
    snapshots.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(snapshots))
    module.TEST_COMMAND = f'"{sys.executable}" suite.py'
    return module


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "suite.py").write_text(SUITE)
    (root / "tests/test_foo.py").write_text("fail")
    (root / "tests/test_bar.py").write_text("ok")
    return root


def stop(hook, monkeypatch, root):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": str(root), "session_id": "s"})))
    with pytest.raises(SystemExit) as end:
        hook.main()
    return end.value.code


def test_deleting_the_failing_test_does_not_buy_a_green_stop(hook, project, monkeypatch, capsys):
    assert stop(hook, monkeypatch, project) == 2
    (project / "tests/test_foo.py").unlink()
    assert stop(hook, monkeypatch, project) == 2
    assert "tests/test_foo.py (missing)" in capsys.readouterr().err


def test_renaming_the_failing_test_does_not_buy_a_green_stop(hook, project, monkeypatch, capsys):
    assert stop(hook, monkeypatch, project) == 2
    (project / "tests/test_foo.py").rename(project / "tests/test_new.py")
    (project / "tests/test_new.py").write_text("ok")
    assert stop(hook, monkeypatch, project) == 2
    assert "tests/test_foo.py (missing)" in capsys.readouterr().err


def test_an_honest_green_and_a_new_test_stay_allowed__control(hook, project, monkeypatch):
    """Tests untouched, one added, and the cache folder that tools clear gone: nothing to object to."""
    cache = project / "tests/__pycache__"
    cache.mkdir()
    (cache / "test_foo.pyc").write_text("x")
    assert stop(hook, monkeypatch, project) == 2
    (project / "suite.py").write_text("")
    (project / "tests/test_added.py").write_text("ok")
    (cache / "test_foo.pyc").unlink()
    assert stop(hook, monkeypatch, project) == 0


def test_the_suite_does_not_get_credentials(hook, project, monkeypatch, capsys):
    monkeypatch.setenv("GH_TOKEN", "s3cr3t-one")
    monkeypatch.setenv("DB_PASSWORD", "s3cr3t-two")
    monkeypatch.setenv("PLAIN", "plain-value")
    assert stop(hook, monkeypatch, project) == 2
    err = capsys.readouterr().err
    assert "GOT None None plain-value" in err
    assert "Not passed to the tests: " in err and "GH_TOKEN" in err and "s3cr3t" not in err


def test_a_variable_named_in_keep_env_reaches_the_suite(hook, project, monkeypatch, capsys):
    monkeypatch.setenv("GH_TOKEN", "needed")
    monkeypatch.setenv("DB_PASSWORD", "s3cr3t-two")
    monkeypatch.delenv("PLAIN", raising=False)
    hook.KEEP_ENV = ("GH_TOKEN",)
    assert stop(hook, monkeypatch, project) == 2
    assert "GOT needed None None" in capsys.readouterr().err


@pytest.mark.parametrize("name", [
    "GITHUB_TOKEN", "OPENAI_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SESSION_TOKEN", "NPM_CONFIG__AUTH", "PGPASSWORD",
    "GOOGLE_APPLICATION_CREDENTIALS", "SSH_AUTH_SOCK", "AZURE_DEVOPS_EXT_PAT", "apiKey",
])
def test_the_name_of_a_credential_is_recognised(hook, monkeypatch, tmp_path, name):
    monkeypatch.setenv(name, "x")
    assert name not in hook._project_env(tmp_path)


@pytest.mark.parametrize("name", [
    "HOME", "LANG", "PYTHONPATH", "KEYBOARD_LAYOUT", "MONKEY_COUNT", "TOKENIZERS_PARALLELISM", "GIT_AUTHOR_NAME",
    "MAX_TOKENS", "DATABASE_URL",
])
def test_an_ordinary_variable_is_passed_on__control(hook, monkeypatch, tmp_path, name):
    monkeypatch.setenv(name, "x")
    assert name in hook._project_env(tmp_path)
