# Sourced FIRST by every script in factory/: where the repository is, and what `git` means.
#
# `git` is factory/safegit.py from here on. Do not write `command git` to get around it: the
# trees these scripts work on were written by a model, and git runs what a tree tells it to.

# A relative or empty entry in these lists means the CURRENT directory, and for a node's helpers
# that is the tree the node wrote: `PYTHONPATH=:/my/lib` made the runner import its json.py, with
# your rights and outside every wall. Only absolute entries are kept, for everything started from
# here on: python, the agent, gh, and what the nodes and the gate inherit.
_absolute() {           # _absolute <colon-separated list>
  local rest="$1:" kept=""
  while [ -n "$rest" ]; do
    case "$rest" in /*) kept="$kept${kept:+:}${rest%%:*}" ;; esac
    rest="${rest#*:}"
  done
  printf '%s' "$kept"
}
PATH="$(_absolute "$PATH")"
PATH="${PATH:-/usr/bin:/bin}"      # an empty PATH is the current directory again
for _v in PYTHONPATH LD_LIBRARY_PATH; do
  _kept="$(_absolute "${!_v:-}")"
  if [ -n "$_kept" ]; then export "$_v=$_kept"; else unset "$_v"; fi
done
# One directory each, and Python runs code from all three.
for _v in PYTHONHOME PYTHONUSERBASE PYTHONPYCACHEPREFIX; do
  case "${!_v:-}" in /*) ;; *) unset "$_v" ;; esac
done
unset _v _kept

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
