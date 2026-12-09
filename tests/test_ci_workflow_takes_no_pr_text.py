"""deepsec: no PR-controlled step output is pasted into a run: script of this repo's python.yml.

The runner substitutes ${{ }} into a run: script's TEXT before bash parses it, so tests_dir (from the PR's
.ci-scope.json) and CI-Scope's targets (the PR's test-file names) ran as shell when they held ";", "$( )" or
a newline. They reach the shell through env: instead. Same fix as the Forge-Tools template (Forge-Tools#325).
"""
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = next(p for p in Path(__file__).resolve().parents if (p / ".forgejo" / "workflows").is_dir())
WORKFLOW = ROOT / ".forgejo" / "workflows" / "python.yml"


def _steps():
    for job in yaml.safe_load(WORKFLOW.read_text())["jobs"].values():
        yield from job.get("steps", [])


def test_no_expression_is_pasted_into_a_run_script():
    runs = [s["run"] for s in _steps() if "run" in s]
    assert len(runs) > 5
    assert [r for r in runs if "${{" in r] == []


def test_the_targets_split_is_never_globbed():
    (step,) = [s for s in _steps() if s.get("name") == "pytest"]
    lines = [l.strip() for l in step["run"].splitlines()]
    assert lines.index("set -f") < next(i for i, l in enumerate(lines) if "$TARGETS" in l)


def _run_cfg(tmp_path, value):
    (script,) = [s["run"] for s in _steps() if s.get("id") == "cfg"]
    (tmp_path / ".ci-scope.json").write_text(json.dumps({"tests_dir": value}))
    out = tmp_path / "out"
    out.write_text("")
    r = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, capture_output=True, text=True,
                       env={**os.environ, "GITHUB_OUTPUT": str(out)})
    assert not (tmp_path / "PWNED").exists()
    return r, out.read_text()


@pytest.mark.parametrize("value", ["tests; touch PWNED #", "$(touch PWNED)", "tests\ntargets=x", "tests/../../outside"])
def test_cfg_step_refuses_anything_but_a_plain_path(tmp_path, value):
    r, out = _run_cfg(tmp_path, value)
    assert r.returncode != 0
    assert out == ""


@pytest.mark.parametrize("value", ["tests", "tests/deploy"])
def test_cfg_step_writes_a_plain_path__control(tmp_path, value):
    """PASSES ON BASE: the old step wrote a plain path too; this pins that the fix still does."""
    r, out = _run_cfg(tmp_path, value)
    assert r.returncode == 0, r.stderr
    assert out == "tests_dir=%s\n" % value
