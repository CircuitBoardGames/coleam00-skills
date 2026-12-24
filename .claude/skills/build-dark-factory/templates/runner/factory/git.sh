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

# For what stops every tick before a workflow is there to escalate it. The notifier is told ONCE, and again
# when the reason is another one or came back after `told_over`; until it has been, each tick tries. What it
# was told is kept in a directory that is this machine's, git-ignored, and out of a node's reach.
tell_once() {           # tell_once <key> <reason> [what does not happen]
  local at="$ROOT/.factory/locks-runtime/told-$1" said
  if [ "$(cat "$at" 2>/dev/null || true)" = "$2" ]; then return 0; fi
  mkdir -p "$ROOT/.factory/locks-runtime" || true
  echo "- $(date -u +%FT%TZ)  ($1)  $2" >> "$ROOT/.factory/needs-human.md" || true
  # In a subshell: git.sh comes before config.sh, and must not set for its caller what that one sets.
  said="$(cd "$ROOT" && . factory/config.sh && factory_notify "$1" "${3:-nothing is dispatched}: $2")" \
    || said="NOT NOTIFIED - factory/config.sh cannot be read or defines no factory_notify"
  echo "$said"
  case "$said" in NOTIFIED*) printf '%s\n' "$2" > "$at" || true ;; esac
}
told_over() {           # told_over <key>
  if [ -e "$ROOT/.factory/locks-runtime/told-$1" ]; then rm -f "$ROOT/.factory/locks-runtime/told-$1" || true; fi
}

# The same switches for whatever calls git without asking us: the agent as it starts, and gh.
if ! _git_env="$(python "$ROOT/factory/safegit.py" env)"; then
  _git_env="${_git_env:-factory/safegit.py did not run; is there a python on PATH?}"
  echo "$_git_env" >&2
  tell_once git "$_git_env" >&2
  exit 1
fi
told_over git
eval "$_git_env"
unset _git_env
