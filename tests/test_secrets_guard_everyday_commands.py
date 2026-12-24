"""hooks/pre_tool_use_secrets.py must not refuse what people and agents type every day, and must still see through quotes,
heredocs and wrapper options. Every command here is JSON on the hook's stdin; none is run. All fail on
34e53feae4, the first version that split a line into commands, except test_what_really_shows_a_secret_or_deletes_is_refused:
that one fails on 0927b9db61, before the split, and holds what the split won."""
import importlib.util
import io
import json
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks/pre_tool_use_secrets.py"
_spec = importlib.util.spec_from_file_location("pre_tool_use_secrets_everyday", HOOK)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


@pytest.fixture
def code(monkeypatch):
    """The hook's exit code for a command: 0 allows it, 2 refuses it."""
    def run(command, tool="Bash"):
        payload = {"tool_name": tool, "tool_input": {"command": command}}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        with pytest.raises(SystemExit) as end:
            guard.main()
        return end.value.code
    return run


@pytest.mark.parametrize("command", [
    'if [ ! -f .env ]; then cp .env.example .env; echo "Created .env from .env.example"; fi',
    'cp .env.example .env && echo "wrote .env"',
    "cp .env.example .env && chmod 600 .env",
    'echo ".env" >> .gitignore && git add .gitignore .env.example',
    'git commit -m "chore: rename .env.sample to .env.example"',
    "tee .env < .env.example",
    "install -m 600 .env.example .env",
    "ls -la .env.example .env",
    "grep -qxF .env .gitignore || echo .env >> .gitignore; cp -n .env.example .env",
    "git rm --cached .env && git add .env.example",
    "bash -c 'cp .env.example .env'",
    "sed s/a/b/ .env.example | tee .env",
    "cat > setup.sh <<'EOF'\ncp .env.example .env\necho \"Edit .env now\"\nEOF\nchmod +x setup.sh",
])
def test_setting_up_an_env_file_is_allowed(code, command):
    assert code(command) == 0


@pytest.mark.parametrize("command", [
    "cat > Dockerfile <<'EOF'\nFROM python:3.12\nENV PYTHONUNBUFFERED=1\nEOF",
    "git commit -m \"$(cat <<'EOF'\nfix: call `env` with a prefix\nEOF\n)\"",
    "git commit -m \"$(cat <<'EOF'\nfix: don't call\nexport\nEOF\n)\" && git push",
    "cat > a.md <<'EOF'\n| env | staging |\n| export | csv |\nEOF",
    "gh pr create --body \"$(cat <<'EOF'\n| env | staging |\n\nenv\nEOF\n)\"",
    "cat > a.js <<'EOF'\nconst e = opts || env;\nEOF",
    "cat > doc.md <<'EOF'\nIt also refuses rm -r -f x.\nEOF",
    "sort -t '|' env",
    "case $1 in\n  env) echo a;;\nesac",
])
def test_text_that_mentions_a_command_is_allowed(code, command):
    assert code(command) == 0


@pytest.mark.parametrize("command", [
    "export KUBECONFIG=~/.kube/config",
    "KUBECONFIG=$HOME/.kube/config kubectl get nodes",
    "kubectl --kubeconfig ~/.kube/config get pods",
    "kubectl --kubeconfig=$HOME/.kube/config get pods",
    "sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config && sudo chown $(id -u):$(id -g) $HOME/.kube/config",
    "test -f ~/.npmrc && echo yes",
    "cat > README.md <<'EOF'\nThe login is in ~/.docker/config.json.\nEOF",
])
def test_naming_a_login_without_showing_it_is_allowed(code, command):
    assert code(command) == 0


@pytest.mark.parametrize("command", [
    "find . -name '*.pyc' -exec rm -f {} + -print",
    "git commit -m 'make rm safer, drop the -r and -f flags'",
])
def test_flags_that_are_not_rms_are_allowed(code, command):
    assert code(command) == 0


@pytest.mark.parametrize("command", [
    'echo "(" && env | sort',
    'grep "(" a.txt; env',
    "awk -F '(' '{print $1}' a; env",
    "# don't print it\nenv | sort\n# that's all",
    "# don't print it\nexport -p\n# that's all",
    "sudo -uroot env",
    "sudo --user bob env",
    "env --unset FOO",
    "timeout --signal KILL 5 env",
    "xargs env",
    "ionice -c3 env",
    "su -c env",
    "bash <<< env",
    "echo env | bash",
    "cat <<'EOF' | bash\n# it's\nenv\n# that's\nEOF",
])
def test_a_dump_is_refused_behind_quotes_and_options(code, command):
    assert code(command) == 2


@pytest.mark.parametrize("command", ["rm $'-r' -f /x", 'eval "rm -r /x" -f'])
def test_a_split_flag_delete_is_refused_behind_quotes(code, command):
    assert code(command) == 2


@pytest.mark.parametrize("command", [
    "bash <<EOF\nenv\nEOF",
    "bash -c \"$(cat <<'EOF'\nenv\nEOF\n)\"",
    "cat <<EOF |\nenv\nEOF\nbash",
    "bash <<EOF\nrm -r -f /x\nEOF",
    "docker exec -i web sh <<'EOF'\nenv\nEOF",
    "cat <<EOF\n$(env)\nEOF",
    "cat > a <<EOF\nx\nEOF\nenv",
    "cat <<'EOF'\nx \\\nEOF\nenv",
    "x=$(cat <<EOF\nhi\nEOF)\nenv",
    "echo $((1 << 2))\nenv",
    "sudo -u root env",
    "cat $(echo .env) # .env.example",
    "echo .env | xargs cat; : .env.example",
    "grep .env .env .env.example",
    "tee x < .env; : .env.example",
    "cp -t /tmp .env.example .env",
    "python3 - <<'EOF'\nopen('.env').read()  # .env.example\nEOF",
    "KUBECONFIG=$(cat ~/.kube/config) x",
    "kubectl --kubeconfig ~/.kube/config get po; cat ~/.kube/config",
    "bash -c 'cat ~/.kube/config'",
    "cat /proc//self/environ",
])
def test_what_really_shows_a_secret_or_deletes_is_refused(code, command):
    assert code(command) == 2


def test_a_long_run_of_proc_does_not_stall_the_guard(code):
    """A hook that times out lets the call through. Four times the text may take about four times as long, not sixteen."""
    def seconds(repeats):
        command = ": " + "/proc//proc/" * repeats + "; rm -rf /x"
        started = time.process_time()
        assert code(command) == 2
        return time.process_time() - started

    small = min(seconds(500) for _ in range(3))
    large = min(seconds(2000) for _ in range(3))
    assert large < 8 * small + 0.05, (small, large)


def test_a_command_nested_too_deeply_to_read_is_refused(code):
    """The scanner recurses, and a hook that fails open must not fail here."""
    assert code("true " + "$(" * 5000 + "; env") == 2
