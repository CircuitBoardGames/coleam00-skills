# Sourced FIRST by every script in factory/: where the repository is, and what `git` means.
#
# `git` is factory/safegit.py from here on. Do not write `command git` to get around it: the
# trees these scripts work on were written by a model, and git runs what a tree tells it to.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

git() { python "$ROOT/factory/safegit.py" "$@"; }

# The same switches for whatever calls git without asking us: the agent as it starts, and gh.
if ! _git_env="$(python "$ROOT/factory/safegit.py" env)"; then
  echo "$_git_env" >&2
  mkdir -p "$ROOT/.factory"
  echo "- $(date -u +%FT%TZ)  (git)  $_git_env" >> "$ROOT/.factory/needs-human.md"
  exit 1
fi
eval "$_git_env"
unset _git_env
